from datetime import UTC, datetime, timedelta

from pydantic import HttpUrl

from app_opportunity_scout.config import UserProfile
from app_opportunity_scout.domain.models import MarketItem, MarketSourceName
from app_opportunity_scout.selection import SelectionReason, select_market_items

OBSERVED_AT = datetime(2026, 7, 26, tzinfo=UTC)


def profile(*, excluded_domains: tuple[str, ...] = ()) -> UserProfile:
    return UserProfile(
        preferred_platforms=("web",),
        preferred_technologies=("python",),
        interests=(),
        excluded_domains=excluded_domains,
        max_mvp_days=14,
        existing_apps=(),
    )


def item(
    source: MarketSourceName,
    item_id: str,
    *,
    title: str | None = None,
    categories: tuple[str, ...] = ("Productivity",),
    rank: int | None = None,
    votes: int | None = None,
    comments: int | None = None,
    published_at: datetime | None = None,
) -> MarketItem:
    return MarketItem(
        source=source,
        source_item_id=item_id,
        title=title or f"Item {item_id}",
        summary="Summary",
        url=HttpUrl(f"https://example.com/{source}/{item_id}"),
        observed_at=OBSERVED_AT,
        categories=categories,
        rank=rank,
        votes_count=votes,
        comments_count=comments,
        published_at=published_at,
    )


def test_selects_apple_by_rank_and_product_hunt_by_engagement() -> None:
    selected = select_market_items(
        (
            item(MarketSourceName.APPLE, "second", rank=2),
            item(MarketSourceName.APPLE, "first", rank=1),
            item(
                MarketSourceName.PRODUCT_HUNT,
                "older",
                votes=10,
                comments=5,
                published_at=OBSERVED_AT - timedelta(days=2),
            ),
            item(
                MarketSourceName.PRODUCT_HUNT,
                "newer",
                votes=10,
                comments=5,
                published_at=OBSERVED_AT - timedelta(days=1),
            ),
        ),
        profile(),
    )

    assert [item.source_item_id for item in selected.items] == ["first", "second", "newer", "older"]
    assert [record.reason for record in selected.selected] == [
        SelectionReason.APPLE_RANK,
        SelectionReason.APPLE_RANK,
        SelectionReason.PRODUCT_HUNT_ENGAGEMENT,
        SelectionReason.PRODUCT_HUNT_ENGAGEMENT,
    ]


def test_selects_items_from_each_source_when_given_a_generator() -> None:
    source_items = (
        item(MarketSourceName.APPLE, "apple", rank=1),
        item(
            MarketSourceName.PRODUCT_HUNT,
            "product-hunt",
            votes=1,
            comments=0,
            published_at=OBSERVED_AT,
        ),
    )

    selected = select_market_items((market_item for market_item in source_items), profile())

    assert [market_item.source_item_id for market_item in selected.items] == [
        "apple",
        "product-hunt",
    ]


def test_removes_duplicate_ids_and_titles_before_selection() -> None:
    selected = select_market_items(
        (
            item(MarketSourceName.APPLE, "1", rank=1, title="Same title"),
            item(MarketSourceName.APPLE, "1", rank=2, title="Different title"),
            item(
                MarketSourceName.PRODUCT_HUNT,
                "2",
                votes=1,
                comments=0,
                published_at=OBSERVED_AT,
                title="  same TITLE  ",
            ),
        ),
        profile(),
    )

    assert [item.source_item_id for item in selected.items] == ["1"]
    assert [record.reason for record in selected.excluded] == [
        SelectionReason.DUPLICATE_ID,
        SelectionReason.DUPLICATE_TITLE,
    ]


def test_excludes_configured_domains_from_categories() -> None:
    selected = select_market_items(
        (
            item(MarketSourceName.APPLE, "casino", rank=1, categories=("Casino",)),
            item(MarketSourceName.APPLE, "notes", rank=2, categories=("Productivity",)),
        ),
        profile(excluded_domains=(" casino ",)),
    )

    assert [item.source_item_id for item in selected.items] == ["notes"]
    assert selected.excluded[0].reason is SelectionReason.EXCLUDED_DOMAIN


def test_excludes_items_missing_required_categories_or_source_data() -> None:
    selected = select_market_items(
        (
            item(MarketSourceName.APPLE, "no-category", rank=1, categories=()),
            item(MarketSourceName.APPLE, "blank-category", rank=2, categories=("   ",)),
            item(MarketSourceName.APPLE, "no-rank", rank=None),
            item(MarketSourceName.PRODUCT_HUNT, "no-published-at", votes=1, comments=1),
        ),
        profile(),
    )

    assert selected.items == ()
    assert [record.reason for record in selected.excluded] == [
        SelectionReason.MISSING_REQUIRED_DATA,
        SelectionReason.MISSING_REQUIRED_DATA,
        SelectionReason.MISSING_REQUIRED_DATA,
        SelectionReason.MISSING_REQUIRED_DATA,
    ]


def test_keeps_a_valid_item_when_an_earlier_title_match_is_invalid() -> None:
    selected = select_market_items(
        (
            item(MarketSourceName.APPLE, "invalid", rank=None, title="Same title"),
            item(
                MarketSourceName.PRODUCT_HUNT,
                "valid",
                title="same TITLE",
                votes=1,
                comments=0,
                published_at=OBSERVED_AT,
            ),
        ),
        profile(),
    )

    assert [market_item.source_item_id for market_item in selected.items] == ["valid"]
    assert selected.excluded[0].reason is SelectionReason.MISSING_REQUIRED_DATA


def test_limits_each_source_category_to_five_items() -> None:
    selected = select_market_items(
        tuple(item(MarketSourceName.APPLE, str(index), rank=index) for index in range(1, 8)),
        profile(),
    )

    assert len(selected.items) == 5
    assert [record.reason for record in selected.excluded] == [
        SelectionReason.CATEGORY_LIMIT,
        SelectionReason.CATEGORY_LIMIT,
    ]


def test_counts_a_repeated_category_only_once_per_item() -> None:
    selected = select_market_items(
        tuple(
            item(
                MarketSourceName.APPLE,
                str(index),
                rank=index,
                categories=("Games", " games "),
            )
            for index in range(1, 6)
        ),
        profile(),
    )

    assert len(selected.items) == 5
    assert selected.excluded == ()


def test_supplements_with_the_other_source_when_one_has_fewer_than_fifteen() -> None:
    apple_items = tuple(
        item(MarketSourceName.APPLE, f"apple-{index}", rank=index, categories=(f"a-{index}",))
        for index in range(1, 6)
    )
    product_hunt_items = tuple(
        item(
            MarketSourceName.PRODUCT_HUNT,
            f"ph-{index}",
            votes=100 - index,
            comments=0,
            published_at=OBSERVED_AT,
            categories=(f"ph-{index}",),
        )
        for index in range(1, 26)
    )

    selected = select_market_items(apple_items + product_hunt_items, profile())

    assert len(selected.items) == 30
    assert sum(item.source is MarketSourceName.APPLE for item in selected.items) == 5
    assert sum(item.source is MarketSourceName.PRODUCT_HUNT for item in selected.items) == 25
    assert [record.reason for record in selected.selected[-10:]] == [
        SelectionReason.SOURCE_SUPPLEMENT
    ] * 10


def test_never_selects_more_than_thirty_items() -> None:
    apple_items = tuple(
        item(MarketSourceName.APPLE, f"apple-{index}", rank=index, categories=(f"a-{index}",))
        for index in range(1, 31)
    )
    product_hunt_items = tuple(
        item(
            MarketSourceName.PRODUCT_HUNT,
            f"ph-{index}",
            votes=100 - index,
            comments=0,
            published_at=OBSERVED_AT,
            categories=(f"ph-{index}",),
        )
        for index in range(1, 31)
    )

    selected = select_market_items(apple_items + product_hunt_items, profile())

    assert len(selected.items) == 30
