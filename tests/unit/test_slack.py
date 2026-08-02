import json
from typing import Any, cast

import httpx
import pytest
import respx
from pydantic import HttpUrl, TypeAdapter

from app_opportunity_scout.domain.models import (
    MarketSourceName,
    RunOutcome,
    RunSummary,
    SourceResult,
    SourceRunStatus,
)
from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.notifications.slack import (
    MAX_NOTIFICATION_TITLE_LENGTH,
    RegisteredCandidateNotification,
    SlackNotificationError,
    SlackNotifier,
    SlackRunReport,
    SlackSettings,
    build_slack_payload,
)

URL = TypeAdapter(HttpUrl)
WEBHOOK_URL = "https://hooks.slack.com/services/test"


def report(*, outcome: RunOutcome = RunOutcome.SUCCESS) -> SlackRunReport:
    return SlackRunReport(
        summary=RunSummary(
            run_id="run-1",
            outcome=outcome,
            source_results=(
                SourceResult(
                    source=MarketSourceName.APPLE,
                    status=SourceRunStatus.SUCCESS,
                ),
                SourceResult(
                    source=MarketSourceName.PRODUCT_HUNT,
                    status=SourceRunStatus.PARTIAL,
                    error_code="product_hunt_invalid_response",
                ),
            ),
        ),
        generated_count=2,
        duplicate_count=1,
        uncertain_duplicate_count=1,
        insufficient_evidence_count=0,
        threshold_rejection_count=0,
        registration_limit_count=0,
        registered_candidates=(
            RegisteredCandidateNotification(
                title="Decision helper",
                score=88,
                notion_url=URL.validate_python("https://notion.so/candidate"),
            ),
        ),
        actions_url=URL.validate_python("https://github.com/example/repo/actions/runs/1"),
        failed_stage="openai" if outcome is RunOutcome.FAILED else None,
        failure_code="openai_request_failed" if outcome is RunOutcome.FAILED else None,
    )


def test_builds_success_payload_with_fallback_and_actionable_blocks() -> None:
    payload = build_slack_payload(report())

    text = str(payload["text"])
    assert "成功" in text
    assert "apple" in text
    assert "product_hunt" in text
    assert "重複: 1件 / 要確認: 1件 / 根拠不足: 0件 / 基準未達: 0件 / 登録上限: 0件" in text
    assert "Decision helper" in text
    assert "https://notion.so/candidate" in text
    assert "https://github.com/example/repo/actions/runs/1" in text
    assert isinstance(payload["blocks"], list)
    assert "@here" not in str(payload)
    assert "@channel" not in str(payload)


def test_builds_failed_payload_with_first_failure_details() -> None:
    payload = build_slack_payload(report(outcome=RunOutcome.FAILED))

    text = str(payload["text"])
    assert "失敗stage: openai" in text
    assert "openai_request_failed" in text


def test_omits_source_block_when_a_failure_happens_before_any_source_runs() -> None:
    empty_sources = report(outcome=RunOutcome.FAILED).model_copy(
        update={
            "summary": report(outcome=RunOutcome.FAILED).summary.model_copy(
                update={"source_results": ()}
            )
        }
    )

    payload = build_slack_payload(empty_sources)

    assert '"text": ""' not in json.dumps(payload)


def test_escapes_candidate_title_and_reports_threshold_rejections() -> None:
    base = report().model_copy(
        update={
            "registered_candidates": (
                RegisteredCandidateNotification(
                    title="Alert <!here> & <@U123>",
                    score=88,
                    notion_url=URL.validate_python("https://notion.so/candidate"),
                ),
            ),
            "threshold_rejection_count": 2,
            "registration_limit_count": 1,
        }
    )

    text = str(build_slack_payload(base)["text"])

    assert "<!here>" not in text
    assert "<@U123>" not in text
    assert "&lt;!here&gt; &amp; &lt;@U123&gt;" in text
    assert "基準未達: 2件 / 登録上限: 1件" in text


def test_preserves_quotes_and_bounds_each_registered_candidate_block() -> None:
    long_title = "<'&\"" * (MAX_NOTIFICATION_TITLE_LENGTH + 1)
    base = report().model_copy(
        update={
            "registered_candidates": tuple(
                RegisteredCandidateNotification(
                    title=long_title,
                    score=88,
                    notion_url=URL.validate_python("https://notion.so/candidate"),
                )
                for _ in range(3)
            )
        }
    )

    payload = build_slack_payload(base)
    blocks = cast(list[dict[str, Any]], payload["blocks"])
    registration_blocks = [
        block
        for block in blocks
        if isinstance(block, dict)
        and isinstance(block.get("text"), dict)
        and str(block["text"].get("text", "")).startswith("登録:")
    ]

    assert len(registration_blocks) == 3
    assert all(len(str(block["text"]["text"])) < 3_000 for block in registration_blocks)
    assert "&#x27;" not in str(payload)
    assert "&quot;" not in str(payload)


@pytest.mark.parametrize(
    ("outcome", "expected_label"),
    [
        (RunOutcome.SUCCESS, "成功"),
        (RunOutcome.SUCCESS_NO_CANDIDATES, "新規候補 0 件"),
        (RunOutcome.PARTIAL_SUCCESS, "部分成功"),
        (RunOutcome.FAILED, "失敗"),
    ],
)
def test_labels_every_required_run_outcome(outcome: RunOutcome, expected_label: str) -> None:
    assert expected_label in str(build_slack_payload(report(outcome=outcome))["text"])


@respx.mock
def test_posts_the_payload_once() -> None:
    route = respx.post(WEBHOOK_URL).mock(return_value=httpx.Response(200, text="ok"))
    notifier = SlackNotifier(
        httpx.Client(), SlackSettings(webhook_url=URL.validate_python(WEBHOOK_URL))
    )

    notifier.send(report())

    assert route.call_count == 1
    assert json.loads(route.calls[0].request.content) == build_slack_payload(report())


@respx.mock
def test_never_exposes_webhook_or_response_body_when_post_fails() -> None:
    secret_url = "https://hooks.slack.com/services/super-secret"
    respx.post(secret_url).mock(return_value=httpx.Response(500, text="also-secret"))
    notifier = SlackNotifier(
        httpx.Client(), SlackSettings(webhook_url=URL.validate_python(secret_url))
    )

    with pytest.raises(SlackNotificationError) as error:
        notifier.send(report())

    assert error.value.error_code is ErrorCode.SLACK_REQUEST_FAILED
    assert secret_url not in str(error.value)
    assert "also-secret" not in str(error.value)


def test_loads_webhook_from_environment_without_exposing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SLACK_WEBHOOK_URL", WEBHOOK_URL)

    assert str(SlackSettings.from_environment().webhook_url) == WEBHOOK_URL


def test_rejects_missing_webhook_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)

    with pytest.raises(SlackNotificationError) as error:
        SlackSettings.from_environment()

    assert error.value.error_code is ErrorCode.SLACK_SETTINGS_INVALID
