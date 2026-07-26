"""Application errors with stable, non-sensitive error codes."""

from enum import StrEnum


class ErrorCode(StrEnum):
    CONFIG_INVALID = "config_invalid"
    INTERNAL_ERROR = "internal_error"
    APPLE_HTTP_ERROR = "apple_http_error"
    APPLE_INVALID_RESPONSE = "apple_invalid_response"
