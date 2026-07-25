from datetime import UTC, datetime

from pydantic import HttpUrl

from app_opportunity_scout.domain.models import MarketItem, MarketSourceName


def test_market_item_has_stable_source_key() -> None:
    item = MarketItem(
        source=MarketSourceName.APPLE,
        source_item_id="123",
        title="Example",
        summary="Example summary",
        url=HttpUrl("https://example.com/app"),
        observed_at=datetime(2026, 7, 25, tzinfo=UTC),
        categories=("Productivity",),
    )

    assert item.key == "apple:123"
