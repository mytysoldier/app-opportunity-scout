import logging

from app_opportunity_scout.logging import SecretRedactionFilter, configure_logging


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


def test_secret_redaction_filter_leaves_non_string_messages_unchanged() -> None:
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg={"event": "started"},
        args=(),
        exc_info=None,
    )

    SecretRedactionFilter().filter(record)

    assert record.msg == {"event": "started"}


def test_configure_logging_installs_redaction_filter() -> None:
    configure_logging()

    assert any(
        isinstance(log_filter, SecretRedactionFilter)
        for handler in logging.getLogger().handlers
        for log_filter in handler.filters
    )
