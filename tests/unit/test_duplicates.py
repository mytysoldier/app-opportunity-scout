from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app_opportunity_scout.ai.client import OpenAISettings
from app_opportunity_scout.ai.schemas import (
    CandidateDraft,
    EvaluatedCandidate,
    SemanticDuplicateBatch,
    SemanticDuplicateResult,
)
from app_opportunity_scout.domain.models import DuplicateDecision
from app_opportunity_scout.domain.scoring import (
    CandidateScores,
    calculate_score_summary,
    evaluate_registration_minimum,
)
from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.notion.duplicates import (
    DuplicateAssessmentError,
    DuplicateAssessor,
    ExistingCandidate,
    scout_candidate_id_for,
)


class FakeResponses:
    def __init__(self, response: object) -> None:
        self._response = response

    def parse(self, **_: object) -> object:
        if callable(self._response):
            return self._response()
        return self._response


class FakeClient:
    def __init__(self, response: object) -> None:
        self.responses = FakeResponses(response)


def candidate() -> EvaluatedCandidate:
    candidate_draft = CandidateDraft(
        title="Focused notes",
        problem="People lose decisions in meeting notes.",
        target_user="Small product teams",
        solution_summary="Turn notes into assigned decisions.",
        problem_key="lost decisions",
        audience_key="small product teams",
        value_key="assigned decisions",
        recommended_platform="web",
        recommended_technologies=("python",),
        mvp_days=10,
        evidence_ids=("apple:one", "apple:two"),
        confidence=0.8,
        scores=CandidateScores(
            market_demand=8,
            differentiation=7,
            personal_use=8,
            development_speed=8,
            learning_and_sharing=7,
        ),
        monetization_score=6,
        monetization_idea="Team subscription",
        ai_usage_score=7,
        ai_usage_idea="Extract decision candidates",
        assumptions=("Teams will connect their notes manually.",),
    )
    summary = calculate_score_summary(candidate_draft.scores)
    return EvaluatedCandidate(
        draft=candidate_draft,
        score_summary=summary,
        registration_minimum=evaluate_registration_minimum(
            summary, evidence_count=2, evidence_url_count=2, confidence=0.8
        ),
    )


def assessor(response: object) -> DuplicateAssessor:
    return DuplicateAssessor(
        OpenAISettings(api_key="test-key", model="test-model"),
        client_factory=lambda _: FakeClient(response),
    )


def test_exact_scout_id_skips_semantic_openai_call() -> None:
    evaluated = candidate()
    candidate_id = scout_candidate_id_for(evaluated)
    result = assessor(None).assess(
        (evaluated,),
        (
            ExistingCandidate(
                page_url="https://notion.so/existing",
                title="Existing",
                scout_candidate_id=candidate_id,
            ),
        ),
    )

    assert result[0].decision is DuplicateDecision.DUPLICATE
    assert result[0].confidence == 1.0
    assert result[0].registration_allowed is False


def test_marks_later_generated_candidate_with_same_scout_id_as_duplicate() -> None:
    evaluated = candidate()
    later_candidate = evaluated.model_copy(
        update={"draft": evaluated.draft.model_copy(update={"title": "Later focused notes"})}
    )
    candidate_id = scout_candidate_id_for(evaluated)
    response = SimpleNamespace(
        status="completed",
        output_parsed=SemanticDuplicateBatch(
            assessments=(
                SemanticDuplicateResult(
                    candidate_id=candidate_id,
                    decision=DuplicateDecision.DISTINCT,
                    confidence=0.9,
                    reason="No existing Notion match.",
                ),
            )
        ),
    )

    result = assessor(response).assess((evaluated, later_candidate), ())

    assert len(result) == 2
    assert [assessment.decision for assessment in result] == [
        DuplicateDecision.DISTINCT,
        DuplicateDecision.DUPLICATE,
    ]


@pytest.mark.parametrize("separator", ("|", "｜"))
def test_rejects_pipe_character_in_scout_candidate_key(separator: str) -> None:
    invalid_payload = candidate().draft.model_dump()
    invalid_payload["problem_key"] = f"problem{separator}with separator"

    with pytest.raises(ValidationError, match="candidate keys must not contain"):
        CandidateDraft.model_validate(invalid_payload)


def test_rejects_scout_candidate_key_that_normalizes_to_empty() -> None:
    invalid_payload = candidate().draft.model_dump()
    invalid_payload["problem_key"] = " \u3000\n "

    with pytest.raises(ValidationError, match="candidate keys must not normalize to empty"):
        CandidateDraft.model_validate(invalid_payload)


def test_distinct_high_confidence_is_the_only_registration_safe_semantic_result() -> None:
    evaluated = candidate()
    candidate_id = scout_candidate_id_for(evaluated)
    response = SimpleNamespace(
        status="completed",
        output_parsed=SemanticDuplicateBatch(
            assessments=(
                SemanticDuplicateResult(
                    candidate_id=candidate_id,
                    decision=DuplicateDecision.DISTINCT,
                    confidence=0.9,
                    reason="Different problem and target user.",
                ),
            )
        ),
    )

    result = assessor(response).assess((evaluated,), ())

    assert result[0].registration_allowed is True


@pytest.mark.parametrize(
    ("decision", "confidence"),
    (
        (DuplicateDecision.UNCERTAIN, 0.99),
        (DuplicateDecision.DUPLICATE, 0.9),
        (DuplicateDecision.DISTINCT, 0.84),
    ),
)
def test_ambiguous_or_low_confidence_results_are_not_registration_safe(
    decision: DuplicateDecision, confidence: float
) -> None:
    evaluated = candidate()
    response = SimpleNamespace(
        status="completed",
        output_parsed=SemanticDuplicateBatch(
            assessments=(
                SemanticDuplicateResult(
                    candidate_id=scout_candidate_id_for(evaluated),
                    decision=decision,
                    confidence=confidence,
                    reason="Conservative result.",
                ),
            )
        ),
    )

    result = assessor(response).assess((evaluated,), ())

    assert result[0].registration_allowed is False
    expected_decision = decision if confidence >= 0.85 else DuplicateDecision.UNCERTAIN
    assert result[0].decision is expected_decision


def test_classifies_schema_invalid_semantic_output_as_invalid_response() -> None:
    def invalid_response() -> object:
        SemanticDuplicateResult.model_validate(
            {
                "candidate_id": "candidate",
                "decision": "distinct",
                "confidence": 1.1,
                "reason": "Invalid confidence.",
            }
        )
        raise AssertionError("Validation must fail")

    with pytest.raises(DuplicateAssessmentError) as error:
        assessor(invalid_response).assess((candidate(),), ())

    assert error.value.error_code is ErrorCode.OPENAI_INVALID_RESPONSE


def test_rejects_semantic_response_missing_a_candidate() -> None:
    evaluated = candidate()
    response = SimpleNamespace(
        status="completed", output_parsed=SemanticDuplicateBatch(assessments=())
    )

    with pytest.raises(DuplicateAssessmentError) as error:
        assessor(response).assess((evaluated,), ())

    assert error.value.error_code is ErrorCode.OPENAI_INVALID_RESPONSE


def test_rejects_semantic_response_that_names_unknown_notion_page() -> None:
    evaluated = candidate()
    response = SimpleNamespace(
        status="completed",
        output_parsed=SemanticDuplicateBatch(
            assessments=(
                SemanticDuplicateResult(
                    candidate_id=scout_candidate_id_for(evaluated),
                    decision=DuplicateDecision.DUPLICATE,
                    confidence=0.9,
                    matching_page_url="https://notion.so/not-supplied",
                    reason="Claims an unknown match.",
                ),
            )
        ),
    )

    with pytest.raises(DuplicateAssessmentError) as error:
        assessor(response).assess((evaluated,), ())

    assert error.value.error_code is ErrorCode.OPENAI_INVALID_RESPONSE
