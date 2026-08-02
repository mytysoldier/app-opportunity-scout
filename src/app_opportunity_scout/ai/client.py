"""OpenAI Responses API adapter for candidate generation."""

import os
from collections.abc import Callable
from typing import Any

from openai import OpenAI
from pydantic import BaseModel, ValidationError

from app_opportunity_scout.ai.prompts import SYSTEM_PROMPT, build_candidate_input
from app_opportunity_scout.ai.schemas import CandidateBatch, EvaluatedCandidate
from app_opportunity_scout.config import UserProfile
from app_opportunity_scout.domain.models import GrowthMetrics, GrowthState, MarketItem
from app_opportunity_scout.domain.scoring import (
    calculate_score_summary,
    evaluate_registration_minimum,
)
from app_opportunity_scout.errors import ErrorCode


class CandidateGenerationError(RuntimeError):
    """A safe, stable failure raised when candidate generation cannot continue."""

    def __init__(self, error_code: ErrorCode) -> None:
        super().__init__(error_code.value)
        self.error_code = error_code


class OpenAISettings(BaseModel):
    """Required OpenAI settings, loaded without leaking secret values."""

    model_config = {"frozen": True}

    api_key: str
    model: str

    @classmethod
    def from_environment(cls) -> "OpenAISettings":
        api_key = os.getenv("OPENAI_API_KEY", "").strip()
        model = os.getenv("OPENAI_MODEL", "").strip()
        if not api_key or not model:
            raise CandidateGenerationError(ErrorCode.OPENAI_SETTINGS_INVALID)
        return cls(api_key=api_key, model=model)


OpenAIClientFactory = Callable[[OpenAISettings], Any]


class CandidateGenerator:
    """Generate and locally validate a maximum of five app candidates."""

    def __init__(
        self,
        settings: OpenAISettings,
        *,
        client_factory: OpenAIClientFactory | None = None,
    ) -> None:
        self._settings = settings
        self._client_factory = client_factory or _create_openai_client

    def generate(
        self,
        profile: UserProfile,
        items: tuple[MarketItem, ...],
        growth_metrics: tuple[GrowthMetrics, ...],
    ) -> tuple[EvaluatedCandidate, ...]:
        """Call Responses once and recompute all downstream decision values."""
        if len(items) > 30:
            raise ValueError("Candidate generation accepts at most 30 market items")
        response = self._request(profile, items, growth_metrics)
        batch = _parsed_batch(response)
        evidence_urls = {item.key: str(item.url) for item in items}
        growth_by_item_key = {metric.item_key: metric for metric in growth_metrics}
        evaluated: list[EvaluatedCandidate] = []
        for draft in batch.candidates:
            if not set(draft.evidence_ids).issubset(evidence_urls):
                raise CandidateGenerationError(ErrorCode.OPENAI_INVALID_RESPONSE)
            if draft.scores.growth_trend is not None and not _has_known_growth(
                draft.evidence_ids, growth_by_item_key
            ):
                raise CandidateGenerationError(ErrorCode.OPENAI_INVALID_RESPONSE)
            summary = calculate_score_summary(draft.scores)
            minimum = evaluate_registration_minimum(
                summary,
                evidence_count=len(draft.evidence_ids),
                evidence_url_count=sum(
                    1 for evidence_id in draft.evidence_ids if evidence_urls[evidence_id]
                ),
                confidence=draft.confidence,
            )
            evaluated.append(
                EvaluatedCandidate(
                    draft=draft,
                    score_summary=summary,
                    registration_minimum=minimum,
                )
            )
        return tuple(evaluated)

    def _request(
        self,
        profile: UserProfile,
        items: tuple[MarketItem, ...],
        growth_metrics: tuple[GrowthMetrics, ...],
    ) -> Any:
        try:
            return self._client_factory(self._settings).responses.parse(
                model=self._settings.model,
                input=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": build_candidate_input(profile, items, growth_metrics),
                    },
                ],
                text_format=CandidateBatch,
                store=False,
                truncation="disabled",
            )
        except CandidateGenerationError:
            raise
        except ValidationError:
            raise CandidateGenerationError(ErrorCode.OPENAI_INVALID_RESPONSE) from None
        except Exception:
            raise CandidateGenerationError(ErrorCode.OPENAI_REQUEST_FAILED) from None


def _create_openai_client(settings: OpenAISettings) -> OpenAI:
    return OpenAI(api_key=settings.api_key, timeout=120.0, max_retries=0)


def _parsed_batch(response: Any) -> CandidateBatch:
    if getattr(response, "status", None) != "completed":
        raise CandidateGenerationError(ErrorCode.OPENAI_INVALID_RESPONSE)
    parsed = getattr(response, "output_parsed", None)
    if not isinstance(parsed, CandidateBatch):
        raise CandidateGenerationError(ErrorCode.OPENAI_INVALID_RESPONSE)
    return parsed


def _has_known_growth(
    evidence_ids: tuple[str, ...], growth_by_item_key: dict[str, GrowthMetrics]
) -> bool:
    return any(
        metric is not None and _growth_metric_has_known_value(metric)
        for evidence_id in evidence_ids
        if (metric := growth_by_item_key.get(evidence_id)) is not None
    )


def _growth_metric_has_known_value(metric: GrowthMetrics) -> bool:
    values = (
        metric.previous_week.rank_change,
        metric.previous_week.rating_count_change,
        metric.previous_week.votes_change,
        metric.previous_week.comments_change,
        metric.four_weeks_ago.rank_change,
        metric.four_weeks_ago.rating_count_change,
        metric.four_weeks_ago.votes_change,
        metric.four_weeks_ago.comments_change,
        metric.continuous_weeks,
    )
    return any(value.state is GrowthState.KNOWN for value in values)
