import json
import logging

from app_opportunity_scout.logging import (
    JsonLinesFormatter,
    SecretRedactionFilter,
    configure_logging,
)


def test_secret_redaction_filter_hides_secret_assignment() -> None:
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="SLACK_WEBHOOK_URL=https://hooks.slack.com/services/secret",
        args=(),
        exc_info=None,
    )

    SecretRedactionFilter().filter(record)

    assert record.msg == "SLACK_WEBHOOK_URL=[REDACTED]"


def test_secret_redaction_filter_formats_messages_before_redacting() -> None:
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Fetched %d items with OPENAI_API_KEY=%s",
        args=(5, "secret-value"),
        exc_info=None,
    )

    SecretRedactionFilter().filter(record)

    assert record.msg == "Fetched 5 items with OPENAI_API_KEY=[REDACTED]"


def test_secret_redaction_filter_redacts_dictionary_messages() -> None:
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg={"OPENAI_API_KEY": "secret-value"},
        args=(),
        exc_info=None,
    )

    SecretRedactionFilter().filter(record)

    assert "secret-value" not in record.msg


def test_json_lines_formatter_emits_required_fields() -> None:
    record = logging.LogRecord(
        name="test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Profile validation failed",
        args=(),
        exc_info=None,
    )
    record.run_id = "run-123"
    record.stage = "configuration"
    record.event = "configuration_invalid"
    record.error_code = "config_invalid"

    rendered = json.loads(JsonLinesFormatter().format(record))

    assert rendered["run_id"] == "run-123"
    assert rendered["stage"] == "configuration"
    assert rendered["event"] == "configuration_invalid"
    assert rendered["error_code"] == "config_invalid"
    assert rendered["level"] == "ERROR"


def test_configure_logging_installs_redaction_filter() -> None:
    configure_logging()

    assert any(
        isinstance(log_filter, SecretRedactionFilter)
        for handler in logging.getLogger().handlers
        for log_filter in handler.filters
    )
