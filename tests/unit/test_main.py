from pathlib import Path

from pytest import MonkeyPatch

from app_opportunity_scout import __main__
from app_opportunity_scout.config import ProfileConfigError
from app_opportunity_scout.errors import ErrorCode


def test_main_loads_default_profile(monkeypatch: MonkeyPatch) -> None:
    loaded_paths: list[Path] = []
    configured = False

    def fake_configure_logging() -> None:
        nonlocal configured
        configured = True

    def fake_load_profile(path: Path) -> None:
        loaded_paths.append(path)

    class FakePipeline:
        def __init__(self, **_: object) -> None:
            pass

        def run(self) -> int:
            return 0

    monkeypatch.setattr(__main__, "configure_logging", fake_configure_logging)
    monkeypatch.setattr(__main__, "load_profile", fake_load_profile)
    monkeypatch.setattr(__main__, "WeeklyPipeline", FakePipeline)

    exit_code = __main__.main()

    assert configured
    assert loaded_paths == [Path("config/profile.yaml")]
    assert exit_code == 0


def test_main_returns_configuration_error_exit_code(monkeypatch: MonkeyPatch) -> None:
    notified_codes: list[ErrorCode] = []
    monkeypatch.setattr(__main__, "configure_logging", lambda: None)

    def raise_config_error(_: Path) -> None:
        raise ProfileConfigError("Profile validation failed")

    monkeypatch.setattr(__main__, "load_profile", raise_config_error)
    monkeypatch.setattr(
        __main__,
        "notify_configuration_failure",
        lambda _, __, error_code=ErrorCode.CONFIG_INVALID: notified_codes.append(error_code),
    )

    assert __main__.main() == 2
    assert notified_codes == [ErrorCode.CONFIG_INVALID]
