from app_opportunity_scout.errors import ErrorCode


def test_error_codes_are_stable_strings() -> None:
    assert ErrorCode.CONFIG_INVALID.value == "config_invalid"
    assert ErrorCode.APPLE_HTTP_ERROR.value == "apple_http_error"
