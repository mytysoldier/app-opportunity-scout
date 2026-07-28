"""Deterministic, rule-based selection of market items for candidate generation."""

from collections.abc import Iterable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from app_opportunity_scout.config import UserProfile
from app_opportunity_scout.domain.models import MarketItem, MarketSourceName

MAX_ITEMS = 30
MAX_ITEMS_PER_SOURCE = 15
MAX_ITEMS_PER_CATEGORY = 5


class SelectionReason(StrEnum):
    """Stable reasons for including or excluding a market item."""

    APPLE_RANK = "apple_rank"
    PRODUCT_HUNT_ENGAGEMENT = "product_hunt_engagement"
    SOURCE_SUPPLEMENT = "source_supplement"
    DUPLICATE_ID = "duplicate_id"
    DUPLICATE_TITLE = "duplicate_title"
    MISSING_REQUIRED_DATA = "missing_required_data"
    EXCLUDED_DOMAIN = "excluded_domain"
    CATEGORY_LIMIT = "category_limit"


class SelectionRecord(BaseModel):
    """An auditable selection decision for one normalized market item."""

    model_config = ConfigDict(frozen=True)

    item_key: str
    reason: SelectionReason


class SelectionResult(BaseModel):
    """The selected items and the reasons needed for a later run summary."""

    model_config = ConfigDict(frozen=True)

    items: tuple[MarketItem, ...]
    selected: tuple[SelectionRecord, ...]
    excluded: tuple[SelectionRecord, ...]


def select_market_items(items: Iterable[MarketItem], profile: UserProfile) -> SelectionResult:
    """Select at most 30 items using the MVP's deterministic source rules."""
    all_items = tuple(items)
    ordered_by_source = {
        source: _sort_source_items(item for item in all_items if item.source is source)
        for source in MarketSourceName
    }
    excluded: list[SelectionRecord] = []
    candidates: dict[MarketSourceName, list[MarketItem]] = {
        source: [] for source in MarketSourceName
    }
    seen_ids: set[str] = set()
    seen_titles: set[str] = set()
    excluded_domains = {_normalize_text(domain) for domain in profile.excluded_domains}

    for source in MarketSourceName:
        for item in ordered_by_source[source]:
            categories = _normalized_categories(item)
            if _has_missing_required_data(item, categories):
                excluded.append(
                    SelectionRecord(item_key=item.key, reason=SelectionReason.MISSING_REQUIRED_DATA)
                )
                continue
            normalized_title = _normalize_text(item.title)
            if item.key in seen_ids:
                excluded.append(
                    SelectionRecord(item_key=item.key, reason=SelectionReason.DUPLICATE_ID)
                )
                continue
            if normalized_title in seen_titles:
                excluded.append(
                    SelectionRecord(item_key=item.key, reason=SelectionReason.DUPLICATE_TITLE)
                )
                continue
            seen_ids.add(item.key)
            seen_titles.add(normalized_title)
            if any(category in excluded_domains for category in categories):
                excluded.append(
                    SelectionRecord(item_key=item.key, reason=SelectionReason.EXCLUDED_DOMAIN)
                )
                continue
            candidates[source].append(item)

    selected_items: list[MarketItem] = []
    selected: list[SelectionRecord] = []
    category_counts: dict[MarketSourceName, dict[str, int]] = {
        source: {} for source in MarketSourceName
    }
    remaining = {source: list(source_items) for source, source_items in candidates.items()}

    for source in MarketSourceName:
        taken, skipped = _take_items(
            remaining[source],
            category_counts=category_counts[source],
            limit=MAX_ITEMS_PER_SOURCE,
        )
        selected_items.extend(taken)
        selected.extend(
            SelectionRecord(item_key=item.key, reason=_primary_reason(source)) for item in taken
        )
        excluded.extend(
            SelectionRecord(item_key=item.key, reason=SelectionReason.CATEGORY_LIMIT)
            for item in skipped
        )
        remaining[source] = [
            item for item in remaining[source] if item not in taken and item not in skipped
        ]

    for source in MarketSourceName:
        other_source = _other_source(source)
        shortage = MAX_ITEMS_PER_SOURCE - sum(
            item.source is other_source for item in selected_items
        )
        if shortage <= 0 or len(selected_items) >= MAX_ITEMS:
            continue
        taken, skipped = _take_items(
            remaining[source],
            category_counts=category_counts[source],
            limit=min(shortage, MAX_ITEMS - len(selected_items)),
        )
        selected_items.extend(taken)
        selected.extend(
            SelectionRecord(item_key=item.key, reason=SelectionReason.SOURCE_SUPPLEMENT)
            for item in taken
        )
        excluded.extend(
            SelectionRecord(item_key=item.key, reason=SelectionReason.CATEGORY_LIMIT)
            for item in skipped
        )

    return SelectionResult(
        items=tuple(selected_items), selected=tuple(selected), excluded=tuple(excluded)
    )


def _sort_source_items(items: Iterable[MarketItem]) -> list[MarketItem]:
    """Sort each source by its specified priority with a stable ID tie-breaker."""
    source_items = list(items)
    if not source_items:
        return []
    source = source_items[0].source
    if source is MarketSourceName.APPLE:
        return sorted(
            source_items,
            key=lambda item: (item.rank is None, item.rank or 0, item.source_item_id),
        )
    return sorted(
        source_items,
        key=lambda item: (
            -(item.votes_count or 0),
            -(item.comments_count or 0),
            _published_at_sort_value(item),
            item.source_item_id,
        ),
    )


def _take_items(
    items: Iterable[MarketItem],
    *,
    category_counts: dict[str, int],
    limit: int,
) -> tuple[list[MarketItem], list[MarketItem]]:
    taken: list[MarketItem] = []
    skipped: list[MarketItem] = []
    for item in items:
        if len(taken) >= limit:
            break
        categories = _normalized_categories(item)
        if any(
            category_counts.get(category, 0) >= MAX_ITEMS_PER_CATEGORY for category in categories
        ):
            skipped.append(item)
            continue
        taken.append(item)
        for category in categories:
            category_counts[category] = category_counts.get(category, 0) + 1
    return taken, skipped


def _primary_reason(source: MarketSourceName) -> SelectionReason:
    if source is MarketSourceName.APPLE:
        return SelectionReason.APPLE_RANK
    return SelectionReason.PRODUCT_HUNT_ENGAGEMENT


def _other_source(source: MarketSourceName) -> MarketSourceName:
    if source is MarketSourceName.APPLE:
        return MarketSourceName.PRODUCT_HUNT
    return MarketSourceName.APPLE


def _normalize_text(value: str) -> str:
    return " ".join(value.casefold().split())


def _normalized_categories(item: MarketItem) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            normalized for category in item.categories if (normalized := _normalize_text(category))
        )
    )


def _has_missing_required_data(item: MarketItem, categories: tuple[str, ...]) -> bool:
    if not categories:
        return True
    if item.source is MarketSourceName.APPLE:
        return item.rank is None
    return item.votes_count is None or item.comments_count is None or item.published_at is None


def _published_at_sort_value(item: MarketItem) -> float:
    return -(item.published_at.timestamp() if item.published_at is not None else 0)
