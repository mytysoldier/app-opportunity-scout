"""Application errors with stable, non-sensitive error codes."""

from enum import StrEnum


class ErrorCode(StrEnum):
    CONFIG_INVALID = "config_invalid"
    INTERNAL_ERROR = "internal_error"
    APPLE_HTTP_ERROR = "apple_http_error"
    APPLE_INVALID_RESPONSE = "apple_invalid_response"
    PRODUCT_HUNT_HTTP_ERROR = "product_hunt_http_error"
    PRODUCT_HUNT_INVALID_RESPONSE = "product_hunt_invalid_response"
    PRODUCT_HUNT_TOKEN_MISSING = "product_hunt_token_missing"
    PRODUCT_HUNT_AUTH_INVALID = "product_hunt_auth_invalid"
    OPENAI_SETTINGS_INVALID = "openai_settings_invalid"
    OPENAI_REQUEST_FAILED = "openai_request_failed"
    OPENAI_INVALID_RESPONSE = "openai_invalid_response"
    NOTION_SETTINGS_INVALID = "notion_settings_invalid"
    NOTION_REQUEST_FAILED = "notion_request_failed"
    NOTION_INVALID_RESPONSE = "notion_invalid_response"
    SLACK_SETTINGS_INVALID = "slack_settings_invalid"
    SLACK_REQUEST_FAILED = "slack_request_failed"
