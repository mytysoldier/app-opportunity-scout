"""Batch entry point shared by GitHub Actions and workflow_dispatch."""

import logging
from pathlib import Path

from app_opportunity_scout.config import ProfileConfigError, load_profile
from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.logging import configure_logging


def main() -> int:
    configure_logging()
    try:
        load_profile(Path("config/profile.yaml"))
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
