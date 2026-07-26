import json
from datetime import UTC, datetime

import httpx
import respx
from pytest import MonkeyPatch

from app_opportunity_scout.domain.models import MarketSourceName, SourceRunStatus
from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.sources.product_hunt import (
    PRODUCT_HUNT_GRAPHQL_URL,
    PRODUCT_HUNT_MAX_POSTS,
    ProductHuntSource,
)


class FetchContext:
    observed_at = datetime(2026, 7, 25, 7, 17, tzinfo=UTC)


def post_node(post_id: str = "post-1") -> dict[str, object]:
    return {
        "id": post_id,
        "name": "Useful Product",
        "tagline": "A concise product summary",
        "votesCount": 120,
        "commentsCount": 12,
        "topics": {"edges": [{"node": {"name": "Productivity"}}]},
        "createdAt": "2026-07-22T10:00:00Z",
        "url": "https://www.producthunt.com/posts/useful-product",
    }


def response_for(*nodes: dict[str, object]) -> dict[str, object]:
    return {
        "data": {
            "posts": {
                "edges": [{"node": node} for node in nodes],
                "pageInfo": {"hasNextPage": False},
            }
        }
    }


@respx.mock
def test_fetch_normalizes_recent_posts_and_sends_bearer_token() -> None:
    route = respx.post(PRODUCT_HUNT_GRAPHQL_URL).mock(
        return_value=httpx.Response(200, json=response_for(post_node()))
    )

    result = ProductHuntSource(httpx.Client(), token="test-token").fetch(FetchContext())

    assert result.source is MarketSourceName.PRODUCT_HUNT
    assert result.status is SourceRunStatus.SUCCESS
    assert result.error_code is None
    assert len(result.items) == 1
    item = result.items[0]
    assert item.source_item_id == "post-1"
    assert item.title == "Useful Product"
    assert item.summary == "A concise product summary"
    assert item.categories == ("Productivity",)
    assert item.votes_count == 120
    assert item.comments_count == 12
    assert item.published_at == datetime(2026, 7, 22, 10, tzinfo=UTC)
    assert route.calls[0].request.headers["Authorization"] == "Bearer test-token"
    request_body = json.loads(route.calls[0].request.content)
    assert request_body["variables"]["postedAfter"] == "2026-07-18T07:17:00Z"


@respx.mock
def test_fetch_limits_normalized_posts_to_maximum() -> None:
    nodes = tuple(post_node(f"post-{index}") for index in range(PRODUCT_HUNT_MAX_POSTS + 1))
    for index, node in enumerate(nodes):
        node["name"] = f"Product {index}"
    respx.post(PRODUCT_HUNT_GRAPHQL_URL).mock(
        return_value=httpx.Response(200, json=response_for(*nodes))
    )

    result = ProductHuntSource(httpx.Client(), token="test-token").fetch(FetchContext())

    assert result.status is SourceRunStatus.SUCCESS
    assert len(result.items) == PRODUCT_HUNT_MAX_POSTS
    assert result.items[-1].source_item_id == "post-49"


@respx.mock
def test_fetch_handles_empty_result() -> None:
    respx.post(PRODUCT_HUNT_GRAPHQL_URL).mock(return_value=httpx.Response(200, json=response_for()))

    result = ProductHuntSource(httpx.Client(), token="test-token").fetch(FetchContext())

    assert result.status is SourceRunStatus.SUCCESS
    assert result.items == ()


@respx.mock
def test_fetch_returns_partial_result_for_malformed_post() -> None:
    invalid_node = post_node()
    del invalid_node["url"]
    respx.post(PRODUCT_HUNT_GRAPHQL_URL).mock(
        return_value=httpx.Response(200, json=response_for(post_node("post-1"), invalid_node))
    )

    result = ProductHuntSource(httpx.Client(), token="test-token").fetch(FetchContext())

    assert result.status is SourceRunStatus.PARTIAL
    assert result.error_code == ErrorCode.PRODUCT_HUNT_INVALID_RESPONSE
    assert [item.source_item_id for item in result.items] == ["post-1"]


@respx.mock
def test_fetch_returns_failed_result_for_http_error() -> None:
    respx.post(PRODUCT_HUNT_GRAPHQL_URL).mock(return_value=httpx.Response(503))

    result = ProductHuntSource(httpx.Client(), token="test-token").fetch(FetchContext())

    assert result.status is SourceRunStatus.FAILED
    assert result.error_code == ErrorCode.PRODUCT_HUNT_HTTP_ERROR


@respx.mock
def test_fetch_returns_failed_result_for_graphql_error_or_invalid_response() -> None:
    respx.post(PRODUCT_HUNT_GRAPHQL_URL).mock(
        return_value=httpx.Response(200, json={"errors": [{"message": "bad request"}]})
    )

    result = ProductHuntSource(httpx.Client(), token="test-token").fetch(FetchContext())

    assert result.status is SourceRunStatus.FAILED
    assert result.error_code == ErrorCode.PRODUCT_HUNT_INVALID_RESPONSE


def test_fetch_returns_failed_result_without_token(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.delenv("PRODUCT_HUNT_TOKEN", raising=False)

    result = ProductHuntSource(httpx.Client()).fetch(FetchContext())

    assert result.status is SourceRunStatus.FAILED
    assert result.error_code == ErrorCode.PRODUCT_HUNT_TOKEN_MISSING
