from pathlib import Path

import pytest

from app_opportunity_scout.config import ProfileConfigError, load_profile, profile_as_mapping


def test_load_profile_validates_sample_profile() -> None:
    profile = load_profile(Path("config/profile.yaml"))

    assert profile.preferred_platforms == ("web",)
    assert profile.max_mvp_days == 14
    assert profile_as_mapping(profile)["preferred_platforms"] == ["web"]


def test_load_profile_rejects_unknown_keys_without_exposing_values(tmp_path: Path) -> None:
    profile_path = tmp_path / "profile.yaml"
    profile_path.write_text(
        """preferred_platforms: []
preferred_technologies: []
interests: []
excluded_domains: []
max_mvp_days: 0
existing_apps: []
api_key: secret-value
""",
        encoding="utf-8",
    )

    with pytest.raises(ProfileConfigError, match="Profile validation failed") as error:
        load_profile(profile_path)

    assert "secret-value" not in str(error.value)
    assert error.value.__cause__ is None


def test_load_profile_hides_contents_when_file_cannot_be_read(tmp_path: Path) -> None:
    missing_path = tmp_path / "secret-profile.yaml"

    with pytest.raises(ProfileConfigError, match="Unable to read profile"):
        load_profile(missing_path)


def test_load_profile_converts_invalid_utf8_to_profile_error(tmp_path: Path) -> None:
    profile_path = tmp_path / "profile.yaml"
    profile_path.write_bytes(b"\xff\xfe")

    with pytest.raises(ProfileConfigError, match="Unable to read profile") as error:
        load_profile(profile_path)

    assert error.value.__cause__ is None


@pytest.mark.parametrize("value", ['"14"', "true", "14.0"])
def test_load_profile_rejects_non_integer_mvp_days(tmp_path: Path, value: str) -> None:
    profile_path = tmp_path / "profile.yaml"
    profile_path.write_text(
        f"""preferred_platforms: []
preferred_technologies: []
interests: []
excluded_domains: []
max_mvp_days: {value}
existing_apps: []
""",
        encoding="utf-8",
    )

    with pytest.raises(ProfileConfigError, match="Profile validation failed"):
        load_profile(profile_path)
