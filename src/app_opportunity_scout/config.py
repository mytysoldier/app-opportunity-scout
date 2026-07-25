"""Configuration models and safe profile loading."""

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError


class ProfileConfigError(ValueError):
    """Raised when the user profile is missing or invalid without exposing its values."""


class UserProfile(BaseModel):
    """Preferences used to evaluate generated app candidates."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    preferred_platforms: tuple[str, ...]
    preferred_technologies: tuple[str, ...]
    interests: tuple[str, ...]
    excluded_domains: tuple[str, ...]
    max_mvp_days: StrictInt = Field(ge=1)
    existing_apps: tuple[str, ...]


def load_profile(path: Path) -> UserProfile:
    """Load and validate a YAML profile without putting its contents in exceptions."""
    try:
        content = path.read_text(encoding="utf-8")
        loaded = yaml.safe_load(content)
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        raise ProfileConfigError(f"Unable to read profile at {path}") from None

    if not isinstance(loaded, dict):
        raise ProfileConfigError("Profile must be a YAML mapping")

    try:
        return UserProfile.model_validate(loaded)
    except ValidationError:
        raise ProfileConfigError("Profile validation failed") from None


def profile_as_mapping(profile: UserProfile) -> dict[str, Any]:
    """Return a serializable profile mapping for future internal use."""
    return profile.model_dump(mode="json")
