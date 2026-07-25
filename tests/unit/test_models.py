from datetime import UTC, datetime

import pytest
from pydantic import HttpUrl
from pydantic_core import ValidationError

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


def test_market_item_rejects_non_utc_observation_time() -> None:
    with pytest.raises(ValidationError, match="observed_at must be UTC"):
        MarketItem(
            source=MarketSourceName.APPLE,
            source_item_id="123",
            title="Example",
            summary="Example summary",
            url=HttpUrl("https://example.com/app"),
            observed_at=datetime(2026, 7, 25),
            categories=("Productivity",),
        )
