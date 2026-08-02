"""Conservative exact and semantic duplicate assessment."""

import json
from collections.abc import Callable
from typing import Any, cast

from openai import OpenAI
from pydantic import BaseModel, ValidationError

from app_opportunity_scout.ai.client import OpenAISettings
from app_opportunity_scout.ai.schemas import (
    EvaluatedCandidate,
    SemanticDuplicateBatch,
    SemanticDuplicateResult,
)
from app_opportunity_scout.domain.identifiers import scout_candidate_id
from app_opportunity_scout.domain.models import DuplicateDecision
from app_opportunity_scout.errors import ErrorCode


class DuplicateAssessmentError(RuntimeError):
    """A non-sensitive error raised when duplicate assessment cannot continue."""

    def __init__(self, error_code: ErrorCode) -> None:
        super().__init__(error_code.value)
        self.error_code = error_code


class ExistingCandidate(BaseModel):
    """Minimal existing Notion candidate data needed for duplicate comparison."""

    model_config = {"frozen": True}

    page_url: str
    title: str
    problem: str = ""
    target_user: str = ""
    solution_summary: str = ""
    scout_candidate_id: str | None = None


class DuplicateAssessment(BaseModel):
    """Audit-friendly assessment with a decision safe for registration filtering."""

    model_config = {"frozen": True}

    candidate_id: str
    decision: DuplicateDecision
    confidence: float
    matching_page_url: str | None = None
    reason: str

    @property
    def registration_allowed(self) -> bool:
        return self.decision is DuplicateDecision.DISTINCT and self.confidence >= 0.85


OpenAIClientFactory = Callable[[OpenAISettings], Any]


class DuplicateAssessor:
    """Assess exact IDs locally, then compare all remaining candidates once with OpenAI."""

    def __init__(
        self,
        settings: OpenAISettings,
        *,
        client_factory: OpenAIClientFactory | None = None,
    ) -> None:
        self._settings = settings
        self._client_factory = client_factory or _create_openai_client

    def assess(
        self,
        candidates: tuple[EvaluatedCandidate, ...],
        existing: tuple[ExistingCandidate, ...],
    ) -> tuple[DuplicateAssessment, ...]:
        identified = tuple(
            (scout_candidate_id_for(candidate), candidate) for candidate in candidates
        )
        existing_ids = {
            candidate.scout_candidate_id for candidate in existing if candidate.scout_candidate_id
        }
        generated_ids: set[str] = set()
        assessments: list[DuplicateAssessment | None] = [None] * len(identified)
        unmatched: list[tuple[int, str, EvaluatedCandidate]] = []
        for index, (candidate_id, candidate) in enumerate(identified):
            if candidate_id in generated_ids:
                assessments[index] = DuplicateAssessment(
                    candidate_id=candidate_id,
                    decision=DuplicateDecision.DUPLICATE,
                    confidence=1.0,
                    reason="Scout candidate ID exactly matches an earlier candidate in this run.",
                )
                continue
            generated_ids.add(candidate_id)
            if candidate_id in existing_ids:
                match = next(item for item in existing if item.scout_candidate_id == candidate_id)
                assessments[index] = DuplicateAssessment(
                    candidate_id=candidate_id,
                    decision=DuplicateDecision.DUPLICATE,
                    confidence=1.0,
                    matching_page_url=match.page_url,
                    reason="Scout candidate ID exactly matches an existing Notion page.",
                )
            else:
                unmatched.append((index, candidate_id, candidate))
        if not unmatched:
            return tuple(cast(DuplicateAssessment, assessment) for assessment in assessments)

        semantic_input = [(candidate_id, candidate) for _, candidate_id, candidate in unmatched]
        semantic = _parsed_batch(self._request(semantic_input, existing))
        results = {assessment.candidate_id: assessment for assessment in semantic.assessments}
        unmatched_ids = {candidate_id for _, candidate_id, _ in unmatched}
        if len(results) != len(semantic.assessments) or set(results) != unmatched_ids:
            raise DuplicateAssessmentError(ErrorCode.OPENAI_INVALID_RESPONSE)
        page_urls = {candidate.page_url for candidate in existing}
        for index, candidate_id, _ in unmatched:
            result = results[candidate_id]
            if result.matching_page_url is not None and result.matching_page_url not in page_urls:
                raise DuplicateAssessmentError(ErrorCode.OPENAI_INVALID_RESPONSE)
            assessments[index] = _to_assessment(result)
        if any(assessment is None for assessment in assessments):
            raise DuplicateAssessmentError(ErrorCode.OPENAI_INVALID_RESPONSE)
        return tuple(cast(DuplicateAssessment, assessment) for assessment in assessments)

    def _request(
        self,
        candidates: list[tuple[str, EvaluatedCandidate]],
        existing: tuple[ExistingCandidate, ...],
    ) -> Any:
        try:
            return self._client_factory(self._settings).responses.parse(
                model=self._settings.model,
                input=[
                    {
                        "role": "system",
                        "content": (
                            "Compare every Scout candidate with the supplied Notion candidates and "
                            "the other Scout candidates in this same run. "
                            "For every candidate_id return duplicate, distinct, or uncertain. "
                            "Use duplicate only for materially the same problem, user, and value. "
                            "Use uncertain when evidence is insufficient. Do not omit candidates."
                        ),
                    },
                    {"role": "user", "content": _semantic_input(candidates, existing)},
                ],
                text_format=SemanticDuplicateBatch,
                store=False,
                truncation="disabled",
            )
        except ValidationError:
            raise DuplicateAssessmentError(ErrorCode.OPENAI_INVALID_RESPONSE) from None
        except Exception:
            raise DuplicateAssessmentError(ErrorCode.OPENAI_REQUEST_FAILED) from None


def scout_candidate_id_for(candidate: EvaluatedCandidate) -> str:
    """Derive a stable ID from the keys supplied in the generated draft."""
    draft = candidate.draft
    return scout_candidate_id(draft.problem_key, draft.audience_key, draft.value_key)


def _create_openai_client(settings: OpenAISettings) -> OpenAI:
    return OpenAI(api_key=settings.api_key, timeout=120.0, max_retries=0)


def _parsed_batch(response: Any) -> SemanticDuplicateBatch:
    if getattr(response, "status", None) != "completed":
        raise DuplicateAssessmentError(ErrorCode.OPENAI_INVALID_RESPONSE)
    parsed = getattr(response, "output_parsed", None)
    if not isinstance(parsed, SemanticDuplicateBatch):
        raise DuplicateAssessmentError(ErrorCode.OPENAI_INVALID_RESPONSE)
    return parsed


def _semantic_input(
    candidates: list[tuple[str, EvaluatedCandidate]], existing: tuple[ExistingCandidate, ...]
) -> str:
    return json.dumps(
        {
            "new_candidates": [
                {
                    "candidate_id": candidate_id,
                    "title": candidate.draft.title,
                    "problem": candidate.draft.problem,
                    "target_user": candidate.draft.target_user,
                    "solution_summary": candidate.draft.solution_summary,
                }
                for candidate_id, candidate in candidates
            ],
            "existing_candidates": [candidate.model_dump() for candidate in existing],
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def _to_assessment(result: SemanticDuplicateResult) -> DuplicateAssessment:
    return DuplicateAssessment(
        candidate_id=result.candidate_id,
        decision=(result.decision if result.confidence >= 0.85 else DuplicateDecision.UNCERTAIN),
        confidence=result.confidence,
        matching_page_url=result.matching_page_url,
        reason=result.reason,
    )
