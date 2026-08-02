"""Send one safe, human-readable Slack notification for each batch run."""

import os
from html import escape

import httpx
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter

from app_opportunity_scout.domain.models import RunOutcome, RunSummary
from app_opportunity_scout.errors import ErrorCode

MAX_REGISTERED_CANDIDATES = 3
MAX_NOTIFICATION_TITLE_LENGTH = 400
_HTTP_URL = TypeAdapter(HttpUrl)


class SlackNotificationError(RuntimeError):
    """A stable Slack failure that never exposes the webhook URL or response body."""

    def __init__(self, error_code: ErrorCode) -> None:
        super().__init__(error_code.value)
        self.error_code = error_code


class SlackSettings(BaseModel):
    """The Slack Incoming Webhook setting, loaded only from the environment."""

    model_config = ConfigDict(frozen=True)

    webhook_url: HttpUrl

    @classmethod
    def from_environment(cls) -> "SlackSettings":
        value = os.getenv("SLACK_WEBHOOK_URL", "").strip()
        if not value:
            raise SlackNotificationError(ErrorCode.SLACK_SETTINGS_INVALID)
        try:
            return cls(webhook_url=_HTTP_URL.validate_python(value))
        except ValueError:
            raise SlackNotificationError(ErrorCode.SLACK_SETTINGS_INVALID) from None


class RegisteredCandidateNotification(BaseModel):
    """The registration details that make a successful run actionable in Slack."""

    model_config = ConfigDict(frozen=True)

    title: str = Field(min_length=1)
    score: float = Field(ge=0, le=100)
    notion_url: HttpUrl


class SlackRunReport(BaseModel):
    """Non-sensitive pipeline facts needed to render one Slack notification."""

    model_config = ConfigDict(frozen=True)

    summary: RunSummary
    generated_count: int = Field(ge=0)
    duplicate_count: int = Field(ge=0)
    uncertain_duplicate_count: int = Field(ge=0)
    insufficient_evidence_count: int = Field(ge=0)
    threshold_rejection_count: int = Field(ge=0)
    registration_limit_count: int = Field(ge=0)
    registered_candidates: tuple[RegisteredCandidateNotification, ...] = ()
    actions_url: HttpUrl
    failed_stage: str | None = None
    failure_code: str | None = None


class SlackNotifier:
    """Post exactly once to a Slack Incoming Webhook without retries."""

    def __init__(self, client: httpx.Client, settings: SlackSettings) -> None:
        self._client = client
        self._settings = settings

    def send(self, report: SlackRunReport) -> None:
        try:
            response = self._client.post(
                str(self._settings.webhook_url),
                json=build_slack_payload(report),
            )
            response.raise_for_status()
        except httpx.HTTPError:
            raise SlackNotificationError(ErrorCode.SLACK_REQUEST_FAILED) from None


def build_slack_payload(report: SlackRunReport) -> dict[str, object]:
    """Build a plain-text fallback and blocks without Slack mentions or secrets."""
    outcome = _outcome_label(report.summary.outcome)
    status_lines = _source_status_lines(report)
    detail_lines = _detail_lines(report)
    failure_lines = _failure_lines(report)
    registration_lines = _registration_lines(report)
    text_lines = [f"App Opportunity Scout: {outcome}", *status_lines, *detail_lines]
    if failure_lines:
        text_lines.extend(failure_lines)
    if registration_lines:
        text_lines.extend(registration_lines)
    text_lines.append(f"Actions: {report.actions_url}")
    blocks: list[dict[str, object]] = [
        {"type": "header", "text": {"type": "plain_text", "text": f"Scout: {outcome}"}}
    ]
    if status_lines:
        blocks.append(
            {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(status_lines)}}
        )
    blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(detail_lines)}})
    if failure_lines:
        blocks.append(
            {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(failure_lines)}}
        )
    if registration_lines:
        blocks.extend(
            {"type": "section", "text": {"type": "mrkdwn", "text": line}}
            for line in registration_lines
        )
    blocks.append(
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"<{report.actions_url}|GitHub Actions の実行結果>"},
        }
    )
    return {"text": "\n".join(text_lines), "blocks": blocks}


def _outcome_label(outcome: RunOutcome) -> str:
    return {
        RunOutcome.SUCCESS: "成功",
        RunOutcome.SUCCESS_NO_CANDIDATES: "新規候補 0 件",
        RunOutcome.PARTIAL_SUCCESS: "部分成功",
        RunOutcome.FAILED: "失敗",
    }[outcome]


def _source_status_lines(report: SlackRunReport) -> list[str]:
    labels = {"success": "成功", "partial": "部分成功", "failed": "失敗"}
    return [
        f"*{result.source.value}*: {labels[result.status.value]}（取得 {len(result.items)}件）"
        + (f" / `{result.error_code}`" if result.error_code else "")
        for result in report.summary.source_results
    ]


def _detail_lines(report: SlackRunReport) -> list[str]:
    return [
        f"生成: {report.generated_count}件 / 登録: {len(report.registered_candidates)}件",
        f"重複: {report.duplicate_count}件 / 要確認: {report.uncertain_duplicate_count}件"
        f" / 根拠不足: {report.insufficient_evidence_count}件"
        f" / 基準未達: {report.threshold_rejection_count}件"
        f" / 登録上限: {report.registration_limit_count}件",
    ]


def _failure_lines(report: SlackRunReport) -> list[str]:
    if report.summary.outcome is not RunOutcome.FAILED:
        return []
    stage = report.failed_stage or "不明"
    code = report.failure_code or "不明"
    return [f"失敗stage: {stage}", f"最初の失敗原因: `{code}`"]


def _registration_lines(report: SlackRunReport) -> list[str]:
    if len(report.registered_candidates) > MAX_REGISTERED_CANDIDATES:
        raise ValueError("Slack notification cannot contain more than three registrations")
    return [
        "登録: "
        f"*{_notification_title(candidate.title)}*（{candidate.score:g}点） "
        f"<{candidate.notion_url}|Notion>"
        for candidate in report.registered_candidates
    ]


def _notification_title(title: str) -> str:
    """Keep external titles safe for Slack mrkdwn and a section text object."""
    if len(title) > MAX_NOTIFICATION_TITLE_LENGTH:
        title = f"{title[: MAX_NOTIFICATION_TITLE_LENGTH - 1]}…"
    return escape(title, quote=False)
