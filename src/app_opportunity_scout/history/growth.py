"""Growth comparisons for market items using saved weekly snapshots."""

from datetime import date, timedelta

from app_opportunity_scout.domain.models import (
    GrowthDeltas,
    GrowthMetrics,
    GrowthValue,
    MarketItem,
    SnapshotV1,
)


def calculate_growth_metrics(
    items: tuple[MarketItem, ...],
    history: tuple[SnapshotV1, ...],
    *,
    snapshot_date: date,
) -> tuple[GrowthMetrics, ...]:
    """Compare current items with the latest snapshots on or before each target week."""
    previous_week = _latest_on_or_before(history, snapshot_date - timedelta(weeks=1))
    four_weeks_ago = _latest_on_or_before(history, snapshot_date - timedelta(weeks=4))
    return tuple(
        GrowthMetrics(
            item_key=item.key,
            previous_week=_deltas(item, previous_week),
            four_weeks_ago=_deltas(item, four_weeks_ago),
            continuous_weeks=_continuous_weeks(item, history, snapshot_date),
        )
        for item in sorted(items, key=lambda current: current.key)
    )


def _latest_on_or_before(history: tuple[SnapshotV1, ...], target: date) -> SnapshotV1 | None:
    return next(
        (snapshot for snapshot in reversed(history) if snapshot.snapshot_date <= target),
        None,
    )


def _deltas(current: MarketItem, reference: SnapshotV1 | None) -> GrowthDeltas:
    if reference is None:
        return GrowthDeltas(
            rank_change=GrowthValue.unknown(),
            rating_count_change=GrowthValue.unknown(),
            votes_change=GrowthValue.unknown(),
            comments_change=GrowthValue.unknown(),
        )
    prior = next((item for item in reference.items if item.key == current.key), None)
    return GrowthDeltas(
        reference_date=reference.snapshot_date,
        rank_change=_change(prior.rank if prior else None, current.rank, invert=True),
        rating_count_change=_change(prior.rating_count if prior else None, current.rating_count),
        votes_change=_change(prior.votes_count if prior else None, current.votes_count),
        comments_change=_change(prior.comments_count if prior else None, current.comments_count),
    )


def _change(previous: int | None, current: int | None, *, invert: bool = False) -> GrowthValue:
    if previous is None or current is None:
        return GrowthValue.unknown()
    return GrowthValue.known(previous - current if invert else current - previous)


def _continuous_weeks(
    item: MarketItem, history: tuple[SnapshotV1, ...], snapshot_date: date
) -> GrowthValue:
    weeks = 1
    expected_date = snapshot_date - timedelta(weeks=1)
    snapshots_by_date = {snapshot.snapshot_date: snapshot for snapshot in history}
    while (snapshot := snapshots_by_date.get(expected_date)) is not None:
        if not any(historical_item.key == item.key for historical_item in snapshot.items):
            break
        weeks += 1
        expected_date -= timedelta(weeks=1)
    return GrowthValue.known(weeks) if weeks > 1 else GrowthValue.unknown()
