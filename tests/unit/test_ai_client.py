from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pydantic import HttpUrl, ValidationError

from app_opportunity_scout.ai.client import (
    CandidateGenerationError,
    CandidateGenerator,
    OpenAISettings,
)
from app_opportunity_scout.ai.schemas import CandidateBatch, CandidateDraft
from app_opportunity_scout.config import UserProfile
from app_opportunity_scout.domain.models import (
    GrowthDeltas,
    GrowthMetrics,
    GrowthValue,
    MarketItem,
    MarketSourceName,
)
from app_opportunity_scout.domain.scoring import CandidateScores
from app_opportunity_scout.errors import ErrorCode


def profile() -> UserProfile:
    return UserProfile(
        preferred_platforms=("web",),
        preferred_technologies=("python",),
        interests=(),
        excluded_domains=(),
        max_mvp_days=14,
        existing_apps=(),
    )


def item(item_id: str) -> MarketItem:
    return MarketItem(
        source=MarketSourceName.APPLE,
        source_item_id=item_id,
        title=f"Item {item_id}",
        summary="Market fact",
        url=HttpUrl(f"https://example.com/{item_id}"),
        observed_at=datetime(2026, 8, 2, tzinfo=UTC),
        categories=("Productivity",),
        rank=1,
    )


def draft(
    *,
    evidence_ids: tuple[str, ...] = ("apple:one", "apple:two"),
    growth_trend: int | None = None,
) -> CandidateDraft:
    return CandidateDraft(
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
        evidence_ids=evidence_ids,
        confidence=0.8,
        scores=CandidateScores(
            market_demand=8,
            growth_trend=growth_trend,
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


class FakeResponses:
    def __init__(self, response: object) -> None:
        self._response = response
        self.calls: list[dict[str, object]] = []

    def parse(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if callable(self._response):
            return self._response()
        return self._response


class FakeClient:
    def __init__(self, response: object) -> None:
        self.responses = FakeResponses(response)


def known_growth(item_key: str) -> GrowthMetrics:
    deltas = GrowthDeltas(
        rank_change=GrowthValue.known(1),
        rating_count_change=GrowthValue.unknown(),
        votes_change=GrowthValue.unknown(),
        comments_change=GrowthValue.unknown(),
    )
    return GrowthMetrics(
        item_key=item_key,
        previous_week=deltas,
        four_weeks_ago=deltas,
        continuous_weeks=GrowthValue.unknown(),
    )


def test_generates_candidates_with_required_responses_api_options() -> None:
    client = FakeClient(
        SimpleNamespace(status="completed", output_parsed=CandidateBatch(candidates=(draft(),)))
    )
    generator = CandidateGenerator(
        OpenAISettings(api_key="test-key", model="test-model"), client_factory=lambda _: client
    )

    candidates = generator.generate(profile(), (item("one"), item("two")), ())

    assert candidates[0].score_summary.total_score == 76.9
    assert candidates[0].score_summary.data_completeness == 80.0
    assert candidates[0].registration_minimum.passes is True
    request = client.responses.calls[0]
    assert request["model"] == "test-model"
    assert request["text_format"] is CandidateBatch
    assert request["store"] is False
    assert request["truncation"] == "disabled"


@pytest.mark.parametrize(
    "response",
    (
        SimpleNamespace(status="incomplete", output_parsed=None),
        SimpleNamespace(status="completed", output_parsed=None),
    ),
)
def test_rejects_incomplete_or_unparsed_responses(response: object) -> None:
    generator = CandidateGenerator(
        OpenAISettings(api_key="test-key", model="test-model"),
        client_factory=lambda _: FakeClient(response),
    )

    with pytest.raises(CandidateGenerationError) as error:
        generator.generate(profile(), (), ())

    assert error.value.error_code is ErrorCode.OPENAI_INVALID_RESPONSE


def test_rejects_evidence_id_not_in_input() -> None:
    response = SimpleNamespace(
        status="completed", output_parsed=CandidateBatch(candidates=(draft(evidence_ids=("bad",)),))
    )
    generator = CandidateGenerator(
        OpenAISettings(api_key="test-key", model="test-model"),
        client_factory=lambda _: FakeClient(response),
    )

    with pytest.raises(CandidateGenerationError) as error:
        generator.generate(profile(), (item("one"),), ())

    assert error.value.error_code is ErrorCode.OPENAI_INVALID_RESPONSE


def test_rejects_growth_score_without_known_growth_evidence() -> None:
    response = SimpleNamespace(
        status="completed",
        output_parsed=CandidateBatch(candidates=(draft(growth_trend=8),)),
    )
    generator = CandidateGenerator(
        OpenAISettings(api_key="test-key", model="test-model"),
        client_factory=lambda _: FakeClient(response),
    )

    with pytest.raises(CandidateGenerationError) as error:
        generator.generate(profile(), (item("one"), item("two")), ())

    assert error.value.error_code is ErrorCode.OPENAI_INVALID_RESPONSE


def test_accepts_growth_score_when_an_evidence_item_has_known_growth() -> None:
    response = SimpleNamespace(
        status="completed",
        output_parsed=CandidateBatch(candidates=(draft(growth_trend=8),)),
    )
    generator = CandidateGenerator(
        OpenAISettings(api_key="test-key", model="test-model"),
        client_factory=lambda _: FakeClient(response),
    )

    candidates = generator.generate(
        profile(),
        (item("one"), item("two")),
        (known_growth("apple:one"),),
    )

    assert candidates[0].score_summary.data_completeness == 100.0


def test_rejects_duplicate_evidence_ids_in_structured_output() -> None:
    with pytest.raises(ValidationError, match="evidence_ids must be unique"):
        draft(evidence_ids=("apple:one", "apple:one"))


def test_classifies_structured_output_validation_failure_as_invalid_response() -> None:
    invalid_payload = draft().model_dump()
    invalid_payload["evidence_ids"] = ("apple:one", "apple:one")
    generator = CandidateGenerator(
        OpenAISettings(api_key="test-key", model="test-model"),
        client_factory=lambda _: FakeClient(lambda: CandidateDraft.model_validate(invalid_payload)),
    )

    with pytest.raises(CandidateGenerationError) as error:
        generator.generate(profile(), (item("one"), item("two")), ())

    assert error.value.error_code is ErrorCode.OPENAI_INVALID_RESPONSE


def test_rejects_more_than_thirty_market_items_before_api_call() -> None:
    generator = CandidateGenerator(
        OpenAISettings(api_key="test-key", model="test-model"),
        client_factory=lambda _: pytest.fail("OpenAI must not be called"),
    )

    with pytest.raises(ValueError, match="at most 30"):
        generator.generate(profile(), tuple(item(str(index)) for index in range(31)), ())


def test_reads_required_openai_settings_without_exposing_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_MODEL", "test-model")

    with pytest.raises(CandidateGenerationError) as error:
        OpenAISettings.from_environment()

    assert error.value.error_code is ErrorCode.OPENAI_SETTINGS_INVALID
