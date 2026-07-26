from datetime import UTC, datetime

import httpx
import respx

from app_opportunity_scout.domain.models import MarketSourceName, SourceRunStatus
from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.sources.apple import (
    APPLE_LOOKUP_URL,
    APPLE_TOP_FREE_URL,
    AppleRankingSource,
)


class FetchContext:
    observed_at = datetime(2026, 7, 25, 7, 17, tzinfo=UTC)


def ranking_entry(item_id: str = "123") -> dict[str, object]:
    return {
        "id": item_id,
        "name": "RSS App",
        "url": "https://apps.apple.com/jp/app/rss-app/id123",
        "artistName": "RSS Developer",
        "genres": [{"name": "Utilities"}],
    }


def lookup_entry() -> dict[str, object]:
    return {
        "trackName": "Lookup App",
        "trackId": 123,
        "trackViewUrl": "https://apps.apple.com/jp/app/lookup-app/id123",
        "artistName": "Lookup Developer",
        "description": "App description",
        "genres": ["Productivity"],
        "averageUserRating": 4.5,
        "userRatingCount": 42,
        "currentVersionReleaseDate": "2026-07-20T10:00:00Z",
    }


@respx.mock
def test_fetch_normalizes_ranking_and_lookup_data() -> None:
    respx.get(APPLE_TOP_FREE_URL).mock(
        return_value=httpx.Response(200, json={"feed": {"results": [ranking_entry()]}})
    )
    respx.get(APPLE_LOOKUP_URL, params={"id": "123", "country": "jp"}).mock(
        return_value=httpx.Response(200, json={"results": [lookup_entry()]})
    )

    result = AppleRankingSource(httpx.Client()).fetch(FetchContext())

    assert result.source is MarketSourceName.APPLE
    assert result.status is SourceRunStatus.SUCCESS
    assert result.error_code is None
    assert len(result.items) == 1
    item = result.items[0]
    assert item.source_item_id == "123"
    assert item.title == "Lookup App"
    assert str(item.url) == "https://apps.apple.com/jp/app/lookup-app/id123"
    assert item.rank == 1
    assert item.categories == ("Productivity",)
    assert item.developer == "Lookup Developer"
    assert item.rating == 4.5
    assert item.rating_count == 42
    assert item.published_at == datetime(2026, 7, 20, 10, tzinfo=UTC)


@respx.mock
def test_fetch_limits_rss_entries_to_first_100() -> None:
    entries = [ranking_entry(str(index)) for index in range(101)]
    for index, entry in enumerate(entries):
        entry["name"] = f"RSS App {index}"
    respx.get(APPLE_TOP_FREE_URL).mock(
        return_value=httpx.Response(200, json={"feed": {"results": entries}})
    )
    lookup_route = respx.get(APPLE_LOOKUP_URL).mock(
        return_value=httpx.Response(200, json={"results": [lookup_entry()]})
    )

    result = AppleRankingSource(httpx.Client()).fetch(FetchContext())

    assert len(result.items) == 100
    assert result.items[-1].source_item_id == "99"
    assert result.items[-1].rank == 100
    assert lookup_route.call_count == 1
    assert lookup_route.calls[0].request.url.params["id"] == ",".join(
        str(index) for index in range(100)
    )


@respx.mock
def test_fetch_keeps_first_item_when_ranking_has_duplicate_id_or_title() -> None:
    duplicate_id = ranking_entry("123")
    duplicate_title = ranking_entry("456")
    duplicate_title["name"] = "RSS App"
    respx.get(APPLE_TOP_FREE_URL).mock(
        return_value=httpx.Response(
            200,
            json={"feed": {"results": [ranking_entry("123"), duplicate_id, duplicate_title]}},
        )
    )
    respx.get(APPLE_LOOKUP_URL).mock(
        return_value=httpx.Response(200, json={"results": [lookup_entry()]})
    )

    result = AppleRankingSource(httpx.Client()).fetch(FetchContext())

    assert result.status is SourceRunStatus.SUCCESS
    assert [(item.source_item_id, item.rank) for item in result.items] == [("123", 1)]


@respx.mock
def test_fetch_returns_partial_result_when_lookup_fails() -> None:
    respx.get(APPLE_TOP_FREE_URL).mock(
        return_value=httpx.Response(200, json={"feed": {"results": [ranking_entry()]}})
    )
    respx.get(APPLE_LOOKUP_URL).mock(return_value=httpx.Response(500))

    result = AppleRankingSource(httpx.Client()).fetch(FetchContext())

    assert result.status is SourceRunStatus.PARTIAL
    assert result.error_code == ErrorCode.APPLE_HTTP_ERROR
    assert result.items[0].summary == "Apple App Store ranking entry."
    assert result.items[0].rank == 1


@respx.mock
def test_fetch_returns_failed_result_for_rss_http_error() -> None:
    respx.get(APPLE_TOP_FREE_URL).mock(return_value=httpx.Response(503))

    result = AppleRankingSource(httpx.Client()).fetch(FetchContext())

    assert result.status is SourceRunStatus.FAILED
    assert result.items == ()
    assert result.error_code == ErrorCode.APPLE_HTTP_ERROR


@respx.mock
def test_fetch_returns_failed_result_for_invalid_rss_response() -> None:
    respx.get(APPLE_TOP_FREE_URL).mock(
        return_value=httpx.Response(200, json={"feed": {"results": {}}})
    )

    result = AppleRankingSource(httpx.Client()).fetch(FetchContext())

    assert result.status is SourceRunStatus.FAILED
    assert result.error_code == ErrorCode.APPLE_INVALID_RESPONSE


@respx.mock
def test_fetch_returns_failed_result_for_empty_rss_feed() -> None:
    respx.get(APPLE_TOP_FREE_URL).mock(
        return_value=httpx.Response(200, json={"feed": {"results": []}})
    )

    result = AppleRankingSource(httpx.Client()).fetch(FetchContext())

    assert result.status is SourceRunStatus.FAILED
    assert result.items == ()
    assert result.error_code == ErrorCode.APPLE_INVALID_RESPONSE


@respx.mock
def test_fetch_returns_failed_result_when_rss_required_key_is_missing() -> None:
    respx.get(APPLE_TOP_FREE_URL).mock(return_value=httpx.Response(200, json={"feed": {}}))

    result = AppleRankingSource(httpx.Client()).fetch(FetchContext())

    assert result.status is SourceRunStatus.FAILED
    assert result.error_code == ErrorCode.APPLE_INVALID_RESPONSE


@respx.mock
def test_fetch_returns_partial_result_when_ranking_entry_key_is_missing() -> None:
    invalid_entry = ranking_entry()
    del invalid_entry["id"]
    respx.get(APPLE_TOP_FREE_URL).mock(
        return_value=httpx.Response(200, json={"feed": {"results": [invalid_entry]}})
    )

    result = AppleRankingSource(httpx.Client()).fetch(FetchContext())

    assert result.status is SourceRunStatus.PARTIAL
    assert result.items == ()
    assert result.error_code == ErrorCode.APPLE_INVALID_RESPONSE
