"""Batch entry point shared by GitHub Actions and workflow_dispatch."""

import logging
import os
from pathlib import Path

import httpx
from pydantic import HttpUrl

from app_opportunity_scout.config import ProfileConfigError, load_profile
from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.logging import configure_logging
from app_opportunity_scout.pipeline import WeeklyPipeline


def main() -> int:
    configure_logging()
    try:
        profile = load_profile(Path("config/profile.yaml"))
    except ProfileConfigError:
        logging.getLogger(__name__).error(
            "Profile validation failed",
            extra={
                "stage": "configuration",
                "event": "configuration_invalid",
                "error_code": ErrorCode.CONFIG_INVALID,
            },
        )
        return 2
    actions_url = os.getenv("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    repository = os.getenv("GITHUB_REPOSITORY", "local/app-opportunity-scout")
    run_id = os.getenv("GITHUB_RUN_ID", "local")
    with httpx.Client(timeout=30.0) as client:
        return WeeklyPipeline(
            profile=profile,
            data_dir=Path(os.getenv("SCOUT_DATA_DIR", ".scout-data")),
            actions_url=HttpUrl(f"{actions_url}/{repository}/actions/runs/{run_id}"),
            client=client,
        ).run()


if __name__ == "__main__":
    raise SystemExit(main())
