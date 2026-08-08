from datetime import UTC, datetime
from pathlib import Path

import httpx
from pydantic import HttpUrl, TypeAdapter
from pytest import LogCaptureFixture, MonkeyPatch

from app_opportunity_scout.ai.client import CandidateGenerationError
from app_opportunity_scout.ai.schemas import CandidateDraft, EvaluatedCandidate
from app_opportunity_scout.config import UserProfile
from app_opportunity_scout.domain.models import (
    DuplicateDecision,
    MarketItem,
    MarketSourceName,
    RunOutcome,
    SourceResult,
    SourceRunStatus,
)
from app_opportunity_scout.domain.scoring import (
    CandidateScores,
    CandidateScoreSummary,
    RegistrationMinimum,
)
from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.notifications.slack import SlackRunReport
from app_opportunity_scout.notion.duplicates import DuplicateAssessment
from app_opportunity_scout.notion.registration import (
    CreatedCandidate,
    RegistrationRequest,
    registration_candidates,
)
from app_opportunity_scout.pipeline import WeeklyPipeline, _outcome

URL = TypeAdapter(HttpUrl)


def profile() -> UserProfile:
    return UserProfile(
        preferred_platforms=("web",),
        preferred_technologies=("python",),
        interests=(),
        excluded_domains=(),
        max_mvp_days=14,
        existing_apps=(),
    )


def test_missing_required_setting_stops_before_market_fetch(
    monkeypatch: MonkeyPatch, tmp_path: Path, caplog: LogCaptureFixture
) -> None:
    fetched = False
    reports: list[object] = []

    def unexpected_fetch(*_: object) -> SourceResult:
        nonlocal fetched
        fetched = True
        raise AssertionError("market fetch must not start with invalid configuration")

    monkeypatch.delenv("PRODUCT_HUNT_TOKEN", raising=False)
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/test")
    monkeypatch.setattr("app_opportunity_scout.pipeline.AppleRankingSource.fetch", unexpected_fetch)
    monkeypatch.setattr(
        "app_opportunity_scout.pipeline.SlackNotifier.send",
        lambda _, report: reports.append(report),
    )

    with httpx.Client() as client:
        result = WeeklyPipeline(
            profile=profile(),
            data_dir=tmp_path,
            actions_url=HttpUrl("https://github.com/example/repo/actions/runs/1"),
            client=client,
        ).run()

    assert result == 2
    assert not fetched
    assert len(reports) == 1
    assert any(
        getattr(record, "error_code", None) == "product_hunt_token_missing"
        for record in caplog.records
    )


def test_one_failed_source_is_partial_success() -> None:
    results = (
        SourceResult(source=MarketSourceName.APPLE, status=SourceRunStatus.SUCCESS),
        SourceResult(source=MarketSourceName.PRODUCT_HUNT, status=SourceRunStatus.FAILED),
    )

    assert _outcome(results, generated_count=1, failure=None) is RunOutcome.PARTIAL_SUCCESS


def test_one_degraded_source_with_no_candidates_is_partial_success() -> None:
    results = (
        SourceResult(source=MarketSourceName.APPLE, status=SourceRunStatus.PARTIAL),
        SourceResult(source=MarketSourceName.PRODUCT_HUNT, status=SourceRunStatus.SUCCESS),
    )

    assert _outcome(results, generated_count=0, failure=None) is RunOutcome.PARTIAL_SUCCESS


def market_item(source: MarketSourceName, item_id: str) -> MarketItem:
    return MarketItem(
        source=source,
        source_item_id=item_id,
        title=f"{source} item {item_id}",
        summary="Market signal",
        url=URL.validate_python(f"https://example.com/{source}/{item_id}"),
        observed_at=datetime(2026, 8, 8, tzinfo=UTC),
        categories=("Productivity",),
        rank=1,
    )


def candidate(index: int) -> EvaluatedCandidate:
    return EvaluatedCandidate(
        draft=CandidateDraft(
            title=f"Candidate {index}",
            problem=f"Problem {index}",
            target_user="Solo developers",
            solution_summary="A focused solution",
            problem_key=f"problem {index}",
            audience_key="solo developers",
            value_key=f"value {index}",
            recommended_platform="web",
            recommended_technologies=("python",),
            mvp_days=7,
            evidence_ids=("apple:1",),
            confidence=0.9,
            scores=CandidateScores(
                market_demand=9,
                growth_trend=None,
                differentiation=8,
                personal_use=8,
                development_speed=8,
                learning_and_sharing=8,
            ),
            monetization_score=8,
            monetization_idea="Subscription",
            ai_usage_score=7,
            ai_usage_idea="Summaries",
            assumptions=(),
        ),
        score_summary=CandidateScoreSummary(total_score=90 - index, data_completeness=90),
        registration_minimum=RegistrationMinimum(
            passes=True,
            total_score_passes=True,
            evidence_count_passes=True,
            evidence_url_passes=True,
            confidence_passes=True,
            data_completeness_passes=True,
        ),
    )


def configure_pipeline_fakes(
    monkeypatch: MonkeyPatch,
    *,
    source_results: tuple[SourceResult, SourceResult],
    generated: tuple[EvaluatedCandidate, ...] = (),
    generation_error: CandidateGenerationError | None = None,
    uncertain_ids: frozenset[str] = frozenset(),
) -> tuple[list[SlackRunReport], set[str]]:
    reports: list[SlackRunReport] = []
    created_ids: set[str] = set()

    monkeypatch.setenv("PRODUCT_HUNT_TOKEN", "product-hunt-token")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-test")
    monkeypatch.setenv("NOTION_TOKEN", "notion-token")
    monkeypatch.setenv("NOTION_DATA_SOURCE_ID", "data-source")
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/test")

    class FakeAppleSource:
        def __init__(self, _: object) -> None:
            pass

        def fetch(self, _: object) -> SourceResult:
            return source_results[0]

    class FakeProductHuntSource:
        def __init__(self, _: object, *, token: str) -> None:
            assert token == "product-hunt-token"

        def fetch(self, _: object) -> SourceResult:
            return source_results[1]

    class FakeGenerator:
        def __init__(self, _: object) -> None:
            pass

        def generate(self, *_: object) -> tuple[EvaluatedCandidate, ...]:
            if generation_error is not None:
                raise generation_error
            return generated

    class FakeAssessor:
        def __init__(self, _: object) -> None:
            pass

        def assess(
            self, candidates: tuple[EvaluatedCandidate, ...], _: tuple[object, ...]
        ) -> tuple[DuplicateAssessment, ...]:
            return tuple(
                DuplicateAssessment(
                    candidate_id=f"scout:v1:{index}",
                    decision=(
                        DuplicateDecision.UNCERTAIN
                        if f"scout:v1:{index}" in uncertain_ids
                        else DuplicateDecision.DISTINCT
                    ),
                    confidence=0.9,
                    reason="E2E test assessment",
                )
                for index, _candidate in enumerate(candidates, start=1)
            )

    class FakeRepository:
        def __init__(self, _: object, __: object) -> None:
            pass

        def ensure_scout_properties(self) -> None:
            pass

        def list_all(self) -> tuple[object, ...]:
            return ()

        def create_selected(
            self, requests: tuple[RegistrationRequest, ...]
        ) -> tuple[CreatedCandidate, ...]:
            selected = registration_candidates(requests)
            created: list[CreatedCandidate] = []
            for request in selected:
                candidate_id = request.duplicate_assessment.candidate_id
                if candidate_id not in created_ids:
                    created_ids.add(candidate_id)
                    created.append(
                        CreatedCandidate(
                            candidate_id=candidate_id,
                            page_url=URL.validate_python(f"https://notion.so/{candidate_id}"),
                        )
                    )
            return tuple(created)

    monkeypatch.setattr("app_opportunity_scout.pipeline.AppleRankingSource", FakeAppleSource)
    monkeypatch.setattr("app_opportunity_scout.pipeline.ProductHuntSource", FakeProductHuntSource)
    monkeypatch.setattr("app_opportunity_scout.pipeline.CandidateGenerator", FakeGenerator)
    monkeypatch.setattr("app_opportunity_scout.pipeline.DuplicateAssessor", FakeAssessor)
    monkeypatch.setattr("app_opportunity_scout.pipeline.NotionCandidateRepository", FakeRepository)

    def fake_send(_: object, report: SlackRunReport) -> None:
        reports.append(report)

    monkeypatch.setattr("app_opportunity_scout.pipeline.SlackNotifier.send", fake_send)
    return reports, created_ids


def run_pipeline(tmp_path: Path) -> int:
    with httpx.Client() as client:
        return WeeklyPipeline(
            profile=profile(),
            data_dir=tmp_path,
            actions_url=HttpUrl("https://github.com/example/repo/actions/runs/1"),
            client=client,
        ).run()


def test_e2e_registers_at_most_three_and_is_idempotent(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    class FrozenDateTime:
        @classmethod
        def now(cls, tz: object) -> datetime:
            assert tz is UTC
            return datetime(2026, 8, 8, tzinfo=UTC)

    monkeypatch.setattr("app_opportunity_scout.pipeline.datetime", FrozenDateTime)
    reports, created_ids = configure_pipeline_fakes(
        monkeypatch,
        source_results=(
            SourceResult(
                source=MarketSourceName.APPLE,
                status=SourceRunStatus.SUCCESS,
                items=(market_item(MarketSourceName.APPLE, "1"),),
            ),
            SourceResult(
                source=MarketSourceName.PRODUCT_HUNT,
                status=SourceRunStatus.SUCCESS,
                items=(market_item(MarketSourceName.PRODUCT_HUNT, "1"),),
            ),
        ),
        generated=tuple(candidate(index) for index in range(1, 6)),
        uncertain_ids=frozenset({"scout:v1:5"}),
    )

    assert run_pipeline(tmp_path) == 0
    assert created_ids == {"scout:v1:1", "scout:v1:2", "scout:v1:3"}
    assert reports[-1].summary.outcome is RunOutcome.SUCCESS
    assert reports[-1].uncertain_duplicate_count == 1
    assert reports[-1].registration_limit_count == 1
    assert (tmp_path / "snapshots/2026/2026-08-08.json").is_file()

    assert run_pipeline(tmp_path) == 0
    assert created_ids == {"scout:v1:1", "scout:v1:2", "scout:v1:3"}
    assert len(reports[-1].registered_candidates) == 0


def test_e2e_no_candidates_and_partial_source_failure_notify(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    reports, _ = configure_pipeline_fakes(
        monkeypatch,
        source_results=(
            SourceResult(
                source=MarketSourceName.APPLE,
                status=SourceRunStatus.SUCCESS,
                items=(market_item(MarketSourceName.APPLE, "1"),),
            ),
            SourceResult(source=MarketSourceName.PRODUCT_HUNT, status=SourceRunStatus.SUCCESS),
        ),
    )

    assert run_pipeline(tmp_path) == 0
    assert reports[-1].summary.outcome is RunOutcome.SUCCESS_NO_CANDIDATES

    reports, _ = configure_pipeline_fakes(
        monkeypatch,
        source_results=(
            SourceResult(
                source=MarketSourceName.APPLE,
                status=SourceRunStatus.SUCCESS,
                items=(market_item(MarketSourceName.APPLE, "1"),),
            ),
            SourceResult(
                source=MarketSourceName.PRODUCT_HUNT,
                status=SourceRunStatus.FAILED,
                error_code="product_hunt_http_error",
            ),
        ),
        generated=(candidate(1),),
    )

    assert run_pipeline(tmp_path) == 0
    assert reports[-1].summary.outcome is RunOutcome.PARTIAL_SUCCESS


def test_e2e_stops_before_registration_when_all_sources_or_openai_fail(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    reports, created_ids = configure_pipeline_fakes(
        monkeypatch,
        source_results=(
            SourceResult(source=MarketSourceName.APPLE, status=SourceRunStatus.FAILED),
            SourceResult(source=MarketSourceName.PRODUCT_HUNT, status=SourceRunStatus.FAILED),
        ),
        generated=(candidate(1),),
    )

    assert run_pipeline(tmp_path) == 3
    assert not created_ids
    assert reports[-1].failed_stage == "market_sources"

    reports, created_ids = configure_pipeline_fakes(
        monkeypatch,
        source_results=(
            SourceResult(
                source=MarketSourceName.APPLE,
                status=SourceRunStatus.SUCCESS,
                items=(market_item(MarketSourceName.APPLE, "1"),),
            ),
            SourceResult(source=MarketSourceName.PRODUCT_HUNT, status=SourceRunStatus.SUCCESS),
        ),
        generation_error=CandidateGenerationError(ErrorCode.OPENAI_REQUEST_FAILED),
    )

    assert run_pipeline(tmp_path) == 4
    assert not created_ids
    assert reports[-1].failed_stage == "candidate_generation"
