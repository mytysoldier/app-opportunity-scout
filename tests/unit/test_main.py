from pathlib import Path

from pytest import MonkeyPatch

from app_opportunity_scout import __main__


def test_main_loads_default_profile(monkeypatch: MonkeyPatch) -> None:
    loaded_paths: list[Path] = []
    configured = False

    def fake_configure_logging() -> None:
        nonlocal configured
        configured = True

    def fake_load_profile(path: Path) -> None:
        loaded_paths.append(path)

    monkeypatch.setattr(__main__, "configure_logging", fake_configure_logging)
    monkeypatch.setattr(__main__, "load_profile", fake_load_profile)

    __main__.main()

    assert configured
    assert loaded_paths == [Path("config/profile.yaml")]
