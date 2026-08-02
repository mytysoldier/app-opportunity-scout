import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic import HttpUrl

from app_opportunity_scout.domain.models import (
    GrowthState,
    MarketItem,
    MarketSourceName,
    SnapshotItem,
    SnapshotSourceResult,
    SnapshotV1,
    SourceRunStatus,
)
from app_opportunity_scout.history.growth import calculate_growth_metrics
from app_opportunity_scout.history.repository import HistoryRepository, HistoryStorageError


def market_item(
    *,
    rank: int | None = 10,
    rating_count: int | None = 20,
    votes: int | None = 30,
    comments: int | None = 4,
) -> MarketItem:
    return MarketItem(
        source=MarketSourceName.APPLE,
        source_item_id="item-1",
        title="Do not persist this title",
        summary="Do not persist this summary",
        url=HttpUrl("https://example.com/item-1"),
        observed_at=datetime(2026, 7, 26, tzinfo=UTC),
        categories=("Productivity",),
        rank=rank,
        rating_count=rating_count,
        votes_count=votes,
        comments_count=comments,
    )


def snapshot(
    snapshot_date: date,
    *,
    rank: int | None = 10,
    rating_count: int | None = 20,
    votes: int | None = 30,
    comments: int | None = 4,
) -> SnapshotV1:
    return SnapshotV1(
        run_id=f"run-{snapshot_date.isoformat()}",
        collected_at=datetime(
            snapshot_date.year, snapshot_date.month, snapshot_date.day, tzinfo=UTC
        ),
        source_results=(
            SnapshotSourceResult(
                source=MarketSourceName.APPLE, status=SourceRunStatus.SUCCESS, item_count=1
            ),
        ),
        items=(
            SnapshotItem(
                source=MarketSourceName.APPLE,
                source_item_id="item-1",
                rank=rank,
                rating_count=rating_count,
                votes_count=votes,
                comments_count=comments,
            ),
        ),
    )


def test_save_replaces_same_day_snapshot_with_deterministic_minimal_json(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path)
    saved_path = repository.save(snapshot(date(2026, 7, 26), rank=9))
    repository.save(snapshot(date(2026, 7, 26), rank=8))

    payload = json.loads(saved_path.read_text(encoding="utf-8"))

    assert saved_path == tmp_path / "snapshots/2026/2026-07-26.json"
    assert payload["schema_version"] == 1
    assert payload["items"][0]["rank"] == 8
    assert "title" not in payload["items"][0]
    assert "summary" not in payload["items"][0]
    assert "url" not in payload["items"][0]


def test_load_before_orders_snapshots_and_excludes_current_date(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path)
    repository.save(snapshot(date(2026, 7, 26)))
    repository.save(snapshot(date(2026, 7, 19)))
    repository.save(snapshot(date(2026, 8, 2)))

    loaded = repository.load_before(date(2026, 8, 2))

    assert [record.snapshot_date for record in loaded] == [date(2026, 7, 19), date(2026, 7, 26)]


def test_load_before_rejects_invalid_snapshots(tmp_path: Path) -> None:
    path = tmp_path / "snapshots/2026/2026-07-26.json"
    path.parent.mkdir(parents=True)
    path.write_text("{}", encoding="utf-8")

    with pytest.raises(HistoryStorageError, match="Unable to read history snapshot"):
        HistoryRepository(tmp_path).load_before(date(2026, 8, 2))


def test_growth_uses_prior_week_and_four_weeks_independently() -> None:
    current = market_item(rank=5, rating_count=30, votes=45, comments=7)
    metrics = calculate_growth_metrics(
        (current,),
        (
            snapshot(date(2026, 7, 5), rank=15, rating_count=10, votes=20, comments=2),
            snapshot(date(2026, 7, 26), rank=8, rating_count=25, votes=40, comments=6),
        ),
        snapshot_date=date(2026, 8, 2),
    )[0]

    assert metrics.previous_week.reference_date == date(2026, 7, 26)
    assert metrics.previous_week.rank_change.value == 3
    assert metrics.previous_week.rating_count_change.value == 5
    assert metrics.four_weeks_ago.reference_date == date(2026, 7, 5)
    assert metrics.four_weeks_ago.votes_change.value == 25
    assert metrics.continuous_weeks.state is GrowthState.KNOWN
    assert metrics.continuous_weeks.value == 2


def test_growth_marks_missing_history_and_values_unknown() -> None:
    metrics = calculate_growth_metrics(
        (market_item(rank=None, rating_count=None),), (), snapshot_date=date(2026, 8, 2)
    )[0]

    assert metrics.previous_week.rank_change.state is GrowthState.UNKNOWN
    assert metrics.four_weeks_ago.comments_change.state is GrowthState.UNKNOWN
    assert metrics.continuous_weeks.state is GrowthState.UNKNOWN


def test_growth_counts_consecutive_weekly_appearances() -> None:
    current = market_item()
    metrics = calculate_growth_metrics(
        (current,),
        (snapshot(date(2026, 7, 19)), snapshot(date(2026, 7, 26))),
        snapshot_date=date(2026, 8, 2),
    )[0]

    assert metrics.continuous_weeks.state is GrowthState.KNOWN
    assert metrics.continuous_weeks.value == 3
