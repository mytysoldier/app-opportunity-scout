"""Product Hunt GraphQL source for recent product posts."""

import os
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from pydantic import HttpUrl

from app_opportunity_scout.domain.models import (
    MarketItem,
    MarketSourceName,
    SourceResult,
    SourceRunStatus,
)
from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.sources.base import SourceFetchContext

PRODUCT_HUNT_GRAPHQL_URL = "https://api.producthunt.com/v2/api/graphql"
PRODUCT_HUNT_MAX_POSTS = 50
PRODUCT_HUNT_PAGE_SIZE = 20
PRODUCT_HUNT_LOOKBACK_DAYS = 7
PRODUCT_HUNT_POSTS_QUERY = """
query RecentPosts($after: String, $first: Int!, $postedAfter: DateTime!) {
  posts(after: $after, first: $first, postedAfter: $postedAfter) {
    edges {
      node {
        id
        name
        tagline
        votesCount
        commentsCount
        topics(first: 20) {
          edges {
            node {
              name
            }
          }
        }
        createdAt
        url
      }
    }
    pageInfo {
      endCursor
      hasNextPage
    }
  }
}
"""


class ProductHuntSource:
    """Fetch up to 50 recent Product Hunt posts and normalize them."""

    def __init__(self, client: httpx.Client, token: str | None = None) -> None:
        self._client = client
        self._token = token if token is not None else os.environ.get("PRODUCT_HUNT_TOKEN")

    def fetch(self, context: SourceFetchContext) -> SourceResult:
        if not self._token:
            return SourceResult(
                source=MarketSourceName.PRODUCT_HUNT,
                status=SourceRunStatus.FAILED,
                error_code=ErrorCode.PRODUCT_HUNT_TOKEN_MISSING,
            )

        try:
            edges = self._fetch_post_edges(context.observed_at)
        except httpx.HTTPStatusError as error:
            error_code = (
                ErrorCode.PRODUCT_HUNT_AUTH_INVALID
                if error.response.status_code in {401, 403}
                else ErrorCode.PRODUCT_HUNT_HTTP_ERROR
            )
            return SourceResult(
                source=MarketSourceName.PRODUCT_HUNT,
                status=SourceRunStatus.FAILED,
                error_code=error_code,
            )
        except httpx.HTTPError:
            return SourceResult(
                source=MarketSourceName.PRODUCT_HUNT,
                status=SourceRunStatus.FAILED,
                error_code=ErrorCode.PRODUCT_HUNT_HTTP_ERROR,
            )
        except (KeyError, TypeError, ValueError):
            return SourceResult(
                source=MarketSourceName.PRODUCT_HUNT,
                status=SourceRunStatus.FAILED,
                error_code=ErrorCode.PRODUCT_HUNT_INVALID_RESPONSE,
            )

        items: list[MarketItem] = []
        seen_item_ids: set[str] = set()
        seen_titles: set[str] = set()
        partial_error_code: ErrorCode | None = None
        for edge in edges[:PRODUCT_HUNT_MAX_POSTS]:
            try:
                item = self._to_market_item(edge, context.observed_at)
            except (KeyError, TypeError, ValueError):
                partial_error_code = ErrorCode.PRODUCT_HUNT_INVALID_RESPONSE
                continue
            if item.source_item_id in seen_item_ids or item.title in seen_titles:
                continue
            seen_item_ids.add(item.source_item_id)
            seen_titles.add(item.title)
            items.append(item)

        return SourceResult(
            source=MarketSourceName.PRODUCT_HUNT,
            status=SourceRunStatus.PARTIAL if partial_error_code else SourceRunStatus.SUCCESS,
            items=tuple(items),
            error_code=partial_error_code,
        )

    def _fetch_post_edges(self, observed_at: datetime) -> list[dict[str, Any]]:
        edges: list[dict[str, Any]] = []
        seen_cursors: set[str] = set()
        cursor: str | None = None
        posted_after = self._lookback_start(observed_at)

        while len(edges) < PRODUCT_HUNT_MAX_POSTS:
            response = self._client.post(
                PRODUCT_HUNT_GRAPHQL_URL,
                headers={"Authorization": f"Bearer {self._token}"},
                json={
                    "query": PRODUCT_HUNT_POSTS_QUERY,
                    "variables": {
                        "after": cursor,
                        "first": min(PRODUCT_HUNT_PAGE_SIZE, PRODUCT_HUNT_MAX_POSTS - len(edges)),
                        "postedAfter": posted_after,
                    },
                },
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or payload.get("errors"):
                raise ValueError("Product Hunt GraphQL response contains errors")
            posts = payload["data"]["posts"]
            if not isinstance(posts, dict):
                raise ValueError("Product Hunt posts must be an object")
            page_edges = posts["edges"]
            page_info = posts["pageInfo"]
            if not isinstance(page_edges, list) or not isinstance(page_info, dict):
                raise ValueError("Product Hunt posts response has an invalid page")
            edges.extend(page_edges)

            has_next_page = page_info["hasNextPage"]
            if not isinstance(has_next_page, bool):
                raise ValueError("Product Hunt page info has an invalid hasNextPage value")
            if not has_next_page or len(edges) >= PRODUCT_HUNT_MAX_POSTS:
                break
            cursor = page_info["endCursor"]
            if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
                raise ValueError("Product Hunt page info has an invalid end cursor")
            seen_cursors.add(cursor)

        return edges[:PRODUCT_HUNT_MAX_POSTS]

    @staticmethod
    def _lookback_start(observed_at: datetime) -> str:
        if observed_at.tzinfo is None or observed_at.utcoffset() != timedelta(0):
            raise ValueError("observed_at must be UTC")
        return (
            (observed_at - timedelta(days=PRODUCT_HUNT_LOOKBACK_DAYS))
            .isoformat()
            .replace("+00:00", "Z")
        )

    @staticmethod
    def _to_market_item(edge: dict[str, Any], observed_at: datetime) -> MarketItem:
        node = edge["node"]
        if not isinstance(node, dict):
            raise ValueError("Product Hunt edge node must be an object")
        item_id = node["id"]
        title = node["name"]
        summary = node["tagline"]
        url_value = node["url"]
        required_values = (item_id, title, summary, url_value)
        if not all(isinstance(value, str) and value for value in required_values):
            raise ValueError("Product Hunt post is missing required fields")
        votes_count = ProductHuntSource._required_count(node["votesCount"])
        comments_count = ProductHuntSource._required_count(node["commentsCount"])
        published_at = ProductHuntSource._parse_datetime(node["createdAt"])
        if published_at is None:
            raise ValueError("Product Hunt post has an invalid published date")

        return MarketItem(
            source=MarketSourceName.PRODUCT_HUNT,
            source_item_id=item_id,
            title=title,
            summary=summary,
            url=HttpUrl(url_value),
            observed_at=observed_at,
            published_at=published_at,
            categories=ProductHuntSource._parse_topics(node.get("topics")),
            votes_count=votes_count,
            comments_count=comments_count,
        )

    @staticmethod
    def _parse_topics(value: object) -> tuple[str, ...]:
        if not isinstance(value, dict):
            return ()
        edges = value.get("edges")
        if not isinstance(edges, list):
            return ()
        return tuple(
            name
            for edge in edges
            if isinstance(edge, dict)
            and isinstance(edge.get("node"), dict)
            and isinstance((name := edge["node"].get("name")), str)
            and name
        )

    @staticmethod
    def _required_count(value: object) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError("Product Hunt count must be a non-negative integer")
        return value

    @staticmethod
    def _parse_datetime(value: object) -> datetime | None:
        if not isinstance(value, str):
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed.astimezone(UTC)
