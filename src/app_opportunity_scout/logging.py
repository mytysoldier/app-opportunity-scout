"""Structured logging helpers that redact common secret representations."""

import logging
import re
from datetime import UTC, datetime
from json import dumps
from typing import Any

_SECRET_PATTERN = re.compile(
    r"(?ix)(openai_api_key|product_hunt_token|notion_token|slack_webhook_url)"
    r"[\"']?\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\s,}\]]+)"
)


class SecretRedactionFilter(logging.Filter):
    """Redact secret assignments before a log record is formatted."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        record.msg = _SECRET_PATTERN.sub(r"\1=[REDACTED]", message)
        record.args = ()
        return True


class JsonLinesFormatter(logging.Formatter):
    """Format log records as sanitized JSON Lines for batch diagnostics."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "run_id": getattr(record, "run_id", None),
            "stage": getattr(record, "stage", None),
            "level": record.levelname,
            "event": getattr(record, "event", "log"),
            "error_code": getattr(record, "error_code", None),
            "message": record.getMessage(),
        }
        return dumps(payload, ensure_ascii=False, sort_keys=True)


def configure_logging() -> None:
    """Configure the batch logger with a secret-redaction filter."""
    handler = logging.StreamHandler()
    handler.addFilter(SecretRedactionFilter())
    handler.setFormatter(JsonLinesFormatter())
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(logging.INFO)
