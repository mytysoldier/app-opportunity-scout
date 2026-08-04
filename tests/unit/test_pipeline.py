from pathlib import Path

import httpx
from pydantic import HttpUrl
from pytest import MonkeyPatch

from app_opportunity_scout.config import UserProfile
from app_opportunity_scout.domain.models import (
    MarketSourceName,
    RunOutcome,
    SourceResult,
    SourceRunStatus,
)
from app_opportunity_scout.pipeline import WeeklyPipeline, _outcome


def profile() -> UserProfile:
    return UserProfile(
        preferred_platforms=("web",),
        preferred_technologies=("python",),
        interests=(),
        excluded_domains=(),
        max_mvp_days=14,
        existing_apps=(),
    )


def test_missing_required_setting_stops_before_market_fetch(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    fetched = False

    def unexpected_fetch(*_: object) -> SourceResult:
        nonlocal fetched
        fetched = True
        raise AssertionError("market fetch must not start with invalid configuration")

    monkeypatch.delenv("PRODUCT_HUNT_TOKEN", raising=False)
    monkeypatch.setattr("app_opportunity_scout.pipeline.AppleRankingSource.fetch", unexpected_fetch)

    with httpx.Client() as client:
        result = WeeklyPipeline(
            profile=profile(),
            data_dir=tmp_path,
            actions_url=HttpUrl("https://github.com/example/repo/actions/runs/1"),
            client=client,
        ).run()

    assert result == 2
    assert not fetched


def test_one_failed_source_is_partial_success() -> None:
    results = (
        SourceResult(source=MarketSourceName.APPLE, status=SourceRunStatus.SUCCESS),
        SourceResult(source=MarketSourceName.PRODUCT_HUNT, status=SourceRunStatus.FAILED),
    )

    assert _outcome(results, generated_count=1, failure=None) is RunOutcome.PARTIAL_SUCCESS
