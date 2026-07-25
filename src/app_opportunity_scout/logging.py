"""Structured logging helpers that redact common secret representations."""

import logging
import re

_SECRET_PATTERN = re.compile(
    r"(?i)(openai_api_key|product_hunt_token|notion_token|slack_webhook_url)"
    r"\s*[:=]\s*[^\s,]+"
)


class SecretRedactionFilter(logging.Filter):
    """Redact secret assignments before a log record is formatted."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _SECRET_PATTERN.sub(r"\1=[REDACTED]", record.msg)
            record.args = ()
        return True


def configure_logging() -> None:
    """Configure the batch logger with a secret-redaction filter."""
    handler = logging.StreamHandler()
    handler.addFilter(SecretRedactionFilter())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(logging.INFO)
