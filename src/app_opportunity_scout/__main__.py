"""Batch entry point shared by GitHub Actions and workflow_dispatch."""

from pathlib import Path

from app_opportunity_scout.config import load_profile
from app_opportunity_scout.logging import configure_logging


def main() -> None:
    configure_logging()
    load_profile(Path("config/profile.yaml"))


if __name__ == "__main__":
    main()
