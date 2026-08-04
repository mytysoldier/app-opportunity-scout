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
    PRODUCT_HUNT_PAGE_SIZE,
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


def response_for(
    *nodes: dict[str, object], has_next_page: bool = False, end_cursor: str | None = None
) -> dict[str, object]:
    return {
        "data": {
            "posts": {
                "edges": [{"node": node} for node in nodes],
                "pageInfo": {"endCursor": end_cursor, "hasNextPage": has_next_page},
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
    assert request_body["variables"]["first"] == PRODUCT_HUNT_PAGE_SIZE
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
def test_fetch_paginates_in_pages_of_twenty_until_maximum() -> None:
    pages: list[list[dict[str, object]]] = []
    for start, count in ((0, 20), (20, 20), (40, 10)):
        page = [post_node(f"post-{index}") for index in range(start, start + count)]
        for index, node in enumerate(page, start=start):
            node["name"] = f"Product {index}"
        pages.append(page)
    route = respx.post(PRODUCT_HUNT_GRAPHQL_URL).mock(
        side_effect=[
            httpx.Response(
                200, json=response_for(*pages[0], has_next_page=True, end_cursor="page-1")
            ),
            httpx.Response(
                200, json=response_for(*pages[1], has_next_page=True, end_cursor="page-2")
            ),
            httpx.Response(200, json=response_for(*pages[2])),
        ]
    )

    result = ProductHuntSource(httpx.Client(), token="test-token").fetch(FetchContext())

    assert result.status is SourceRunStatus.SUCCESS
    assert len(result.items) == PRODUCT_HUNT_MAX_POSTS
    request_bodies = [json.loads(call.request.content) for call in route.calls]
    assert [body["variables"]["first"] for body in request_bodies] == [20, 20, 10]
    assert [body["variables"]["after"] for body in request_bodies] == [None, "page-1", "page-2"]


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
def test_fetch_returns_auth_error_for_rejected_token() -> None:
    respx.post(PRODUCT_HUNT_GRAPHQL_URL).mock(return_value=httpx.Response(401))

    result = ProductHuntSource(httpx.Client(), token="invalid-token").fetch(FetchContext())

    assert result.status is SourceRunStatus.FAILED
    assert result.error_code == ErrorCode.PRODUCT_HUNT_AUTH_INVALID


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
