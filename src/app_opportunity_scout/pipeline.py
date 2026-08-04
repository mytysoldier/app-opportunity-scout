"""Orchestrate the weekly Scout batch in the agreed dependency order."""

import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
from pydantic import HttpUrl

from app_opportunity_scout.ai.client import (
    CandidateGenerationError,
    CandidateGenerator,
    OpenAISettings,
)
from app_opportunity_scout.ai.schemas import EvaluatedCandidate
from app_opportunity_scout.config import UserProfile
from app_opportunity_scout.domain.models import (
    RunOutcome,
    RunSummary,
    SnapshotItem,
    SnapshotSourceResult,
    SnapshotV1,
    SourceResult,
    SourceRunStatus,
)
from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.history.growth import calculate_growth_metrics
from app_opportunity_scout.history.repository import HistoryRepository, HistoryStorageError
from app_opportunity_scout.notifications.slack import (
    RegisteredCandidateNotification,
    SlackNotificationError,
    SlackNotifier,
    SlackRunReport,
    SlackSettings,
)
from app_opportunity_scout.notion.client import (
    NotionCandidateRepository,
    NotionCandidateRepositoryError,
    NotionSettings,
)
from app_opportunity_scout.notion.duplicates import DuplicateAssessmentError, DuplicateAssessor
from app_opportunity_scout.notion.registration import CreatedCandidate, RegistrationRequest
from app_opportunity_scout.selection import select_market_items
from app_opportunity_scout.sources.apple import AppleRankingSource
from app_opportunity_scout.sources.product_hunt import ProductHuntSource

logger = logging.getLogger(__name__)


class PipelineFailure(RuntimeError):
    """A stable failure that records only the stage and safe error code."""

    def __init__(self, stage: str, error_code: str, exit_code: int) -> None:
        super().__init__(error_code)
        self.stage = stage
        self.error_code = error_code
        self.exit_code = exit_code


class FetchContext:
    """UTC timestamp shared by both independent source fetches."""

    def __init__(self, observed_at: datetime) -> None:
        self.observed_at = observed_at


def notify_configuration_failure(client: httpx.Client, actions_url: HttpUrl) -> None:
    """Send a safe profile/configuration failure report when Slack is available."""
    run_id = str(uuid4())
    summary = RunSummary(run_id=run_id, outcome=RunOutcome.FAILED, source_results=())
    report = SlackRunReport(
        summary=summary,
        generated_count=0,
        duplicate_count=0,
        uncertain_duplicate_count=0,
        insufficient_evidence_count=0,
        threshold_rejection_count=0,
        registration_limit_count=0,
        actions_url=actions_url,
        failed_stage="configuration",
        failure_code=ErrorCode.CONFIG_INVALID.value,
    )
    try:
        SlackNotifier(client, SlackSettings.from_environment()).send(report)
    except SlackNotificationError as error:
        logger.error(
            "Slack notification failed",
            extra={
                "run_id": run_id,
                "stage": "notifications",
                "event": "slack_notification_failed",
                "error_code": error.error_code,
            },
        )


class WeeklyPipeline:
    """Run the market-to-Notion flow and always attempt one Slack notification."""

    def __init__(
        self,
        *,
        profile: UserProfile,
        data_dir: Path,
        actions_url: HttpUrl,
        client: httpx.Client,
    ) -> None:
        self._profile = profile
        self._data_dir = data_dir
        self._actions_url = actions_url
        self._client = client

    def run(self) -> int:
        run_id = str(uuid4())
        source_results: tuple[SourceResult, ...] = ()
        generated_count = duplicate_count = uncertain_count = insufficient_count = 0
        threshold_count = limit_count = 0
        registered: tuple[RegisteredCandidateNotification, ...] = ()
        failure: PipelineFailure | None = None
        notifier: SlackNotifier | None = None
        try:
            try:
                slack_settings = SlackSettings.from_environment()
            except SlackNotificationError as error:
                raise PipelineFailure("configuration", error.error_code.value, 2) from error
            notifier = SlackNotifier(self._client, slack_settings)
            product_hunt_token = os.getenv("PRODUCT_HUNT_TOKEN", "").strip()
            if not product_hunt_token:
                raise PipelineFailure(
                    "configuration", ErrorCode.PRODUCT_HUNT_TOKEN_MISSING.value, 2
                )
            try:
                openai_settings = OpenAISettings.from_environment()
                notion_settings = NotionSettings.from_environment()
            except CandidateGenerationError as error:
                raise PipelineFailure("configuration", error.error_code.value, 2) from error
            except NotionCandidateRepositoryError as error:
                raise PipelineFailure("configuration", error.error_code.value, 2) from error

            repository = NotionCandidateRepository(self._client, notion_settings)
            now = datetime.now(UTC)
            context = FetchContext(now)
            source_results = (
                AppleRankingSource(self._client).fetch(context),
                ProductHuntSource(self._client, token=product_hunt_token).fetch(context),
            )
            if any(
                result.error_code == ErrorCode.PRODUCT_HUNT_AUTH_INVALID
                for result in source_results
            ):
                raise PipelineFailure("configuration", ErrorCode.PRODUCT_HUNT_AUTH_INVALID.value, 2)
            if all(result.status is SourceRunStatus.FAILED for result in source_results):
                raise PipelineFailure("market_sources", "all_market_sources_failed", 3)

            history = HistoryRepository(self._data_dir)
            snapshot = _snapshot(run_id, now, source_results)
            try:
                prior = history.load_before(snapshot.snapshot_date)
                history.save(snapshot)
            except HistoryStorageError as error:
                raise PipelineFailure("history", "history_storage_failed", 3) from error

            selected = select_market_items(
                (item for result in source_results for item in result.items), self._profile
            ).items
            growth = calculate_growth_metrics(selected, prior, snapshot_date=snapshot.snapshot_date)
            try:
                generated = CandidateGenerator(openai_settings).generate(
                    self._profile, selected, growth
                )
            except CandidateGenerationError as error:
                exit_code = 2 if error.error_code is ErrorCode.OPENAI_SETTINGS_INVALID else 4
                raise PipelineFailure(
                    "candidate_generation", error.error_code.value, exit_code
                ) from error
            generated_count = len(generated)

            try:
                repository.ensure_scout_properties()
                assessments = DuplicateAssessor(openai_settings).assess(
                    generated, repository.list_all()
                )
            except NotionCandidateRepositoryError as error:
                exit_code = 2 if error.error_code is ErrorCode.NOTION_SETTINGS_INVALID else 5
                raise PipelineFailure(
                    "notion_read_or_duplicate", error.error_code.value, exit_code
                ) from error
            except DuplicateAssessmentError as error:
                raise PipelineFailure(
                    "notion_read_or_duplicate", error.error_code.value, 4
                ) from error

            duplicate_count = sum(
                assessment.decision.value == "duplicate" for assessment in assessments
            )
            uncertain_count = sum(
                assessment.decision.value == "uncertain" for assessment in assessments
            )
            insufficient_count = sum(
                not candidate.registration_minimum.evidence_count_passes for candidate in generated
            )
            threshold_count = sum(
                not candidate.registration_minimum.passes for candidate in generated
            )
            requests = tuple(
                RegistrationRequest(
                    candidate=candidate,
                    duplicate_assessment=assessment,
                    evidence=tuple(
                        item for item in selected if item.key in candidate.draft.evidence_ids
                    ),
                    actions_url=self._actions_url,
                    registered_on=now.date(),
                )
                for candidate, assessment in zip(generated, assessments, strict=True)
            )
            eligible = [
                request
                for request in requests
                if request.candidate.registration_minimum.passes
                and request.duplicate_assessment.registration_allowed
            ]
            limit_count = max(0, len(eligible) - 3)
            by_id = {
                assessment.candidate_id: candidate
                for candidate, assessment in zip(generated, assessments, strict=True)
            }
            try:
                created = repository.create_selected(requests)
            except NotionCandidateRepositoryError as error:
                registered = _registered_notifications(error.created_candidates, by_id)
                raise PipelineFailure("notion_registration", error.error_code.value, 5) from error
            registered = _registered_notifications(created, by_id)
        except PipelineFailure as error:
            failure = error
            _log_failure(run_id, error)
        except Exception:
            failure = PipelineFailure("internal", ErrorCode.INTERNAL_ERROR.value, 7)
            _log_failure(run_id, failure)

        outcome = _outcome(source_results, generated_count, failure)
        summary = RunSummary(run_id=run_id, outcome=outcome, source_results=source_results)
        report = SlackRunReport(
            summary=summary,
            generated_count=generated_count,
            duplicate_count=duplicate_count,
            uncertain_duplicate_count=uncertain_count,
            insufficient_evidence_count=insufficient_count,
            threshold_rejection_count=threshold_count,
            registration_limit_count=limit_count,
            registered_candidates=registered,
            actions_url=self._actions_url,
            failed_stage=failure.stage if failure else None,
            failure_code=failure.error_code if failure else None,
        )
        if notifier is None:
            return failure.exit_code if failure is not None else 7
        try:
            notifier.send(report)
        except SlackNotificationError:
            logger.error(
                "Slack notification failed",
                extra={
                    "run_id": run_id,
                    "stage": "notifications",
                    "event": "slack_notification_failed",
                    "error_code": ErrorCode.SLACK_REQUEST_FAILED,
                },
            )
            return 6 if failure is None else failure.exit_code
        return 0 if failure is None else failure.exit_code


def _snapshot(run_id: str, collected_at: datetime, results: tuple[SourceResult, ...]) -> SnapshotV1:
    return SnapshotV1(
        run_id=run_id,
        collected_at=collected_at,
        source_results=tuple(
            SnapshotSourceResult(
                source=result.source,
                status=result.status,
                item_count=len(result.items),
                error_code=result.error_code,
            )
            for result in results
        ),
        items=tuple(
            SnapshotItem(
                source=item.source,
                source_item_id=item.source_item_id,
                rank=item.rank,
                rating=item.rating,
                rating_count=item.rating_count,
                votes_count=item.votes_count,
                comments_count=item.comments_count,
                published_at=item.published_at,
            )
            for result in results
            for item in result.items
        ),
    )


def _outcome(
    results: tuple[SourceResult, ...], generated_count: int, failure: PipelineFailure | None
) -> RunOutcome:
    if failure is not None:
        return RunOutcome.FAILED
    if any(result.status is not SourceRunStatus.SUCCESS for result in results):
        return RunOutcome.PARTIAL_SUCCESS
    if generated_count == 0:
        return RunOutcome.SUCCESS_NO_CANDIDATES
    return RunOutcome.SUCCESS


def _log_failure(run_id: str, failure: PipelineFailure) -> None:
    """Log only safe diagnostics needed when notification delivery also fails."""
    logger.error(
        "Pipeline failed",
        extra={
            "run_id": run_id,
            "stage": failure.stage,
            "event": "pipeline_failed",
            "error_code": failure.error_code,
        },
    )


def _registered_notifications(
    created: tuple[CreatedCandidate, ...], candidates: dict[str, EvaluatedCandidate]
) -> tuple[RegisteredCandidateNotification, ...]:
    return tuple(
        RegisteredCandidateNotification(
            title=candidates[item.candidate_id].draft.title,
            score=candidates[item.candidate_id].score_summary.total_score,
            notion_url=item.page_url,
        )
        for item in created
    )
