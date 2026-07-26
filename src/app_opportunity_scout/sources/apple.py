"""Apple App Store Top Free ranking source backed by Apple's public APIs."""

from datetime import UTC, datetime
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

APPLE_TOP_FREE_URL = "https://rss.marketingtools.apple.com/api/v2/jp/apps/top-free/100/apps.json"
APPLE_LOOKUP_URL = "https://itunes.apple.com/lookup"
FALLBACK_SUMMARY = "Apple App Store ranking entry."
LOOKUP_BATCH_SIZE = 100


class AppleRankingSource:
    """Fetch Japan's Top Free apps and normalize them into market items."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def fetch(self, context: SourceFetchContext) -> SourceResult:
        try:
            ranking_entries = self._fetch_ranking_entries()
        except httpx.HTTPError:
            return SourceResult(
                source=MarketSourceName.APPLE,
                status=SourceRunStatus.FAILED,
                error_code=ErrorCode.APPLE_HTTP_ERROR,
            )
        except (KeyError, TypeError, ValueError):
            return SourceResult(
                source=MarketSourceName.APPLE,
                status=SourceRunStatus.FAILED,
                error_code=ErrorCode.APPLE_INVALID_RESPONSE,
            )

        partial_error_code: ErrorCode | None = None
        seen_item_ids: set[str] = set()
        seen_titles: set[str] = set()
        normalized_entries: list[tuple[int, str, str, HttpUrl, str | None, tuple[str, ...]]] = []
        for rank, entry in enumerate(ranking_entries[:100], start=1):
            try:
                item_id, title, url, developer, categories = self._parse_ranking_entry(entry)
            except (KeyError, TypeError, ValueError):
                partial_error_code = ErrorCode.APPLE_INVALID_RESPONSE
                continue
            if item_id in seen_item_ids or title in seen_titles:
                continue
            seen_item_ids.add(item_id)
            seen_titles.add(title)
            normalized_entries.append((rank, item_id, title, url, developer, categories))

        lookup_results: dict[str, dict[str, Any]] = {}
        try:
            lookup_results = self._fetch_lookups(tuple(entry[1] for entry in normalized_entries))
        except httpx.HTTPError:
            partial_error_code = ErrorCode.APPLE_HTTP_ERROR
        except (KeyError, TypeError, ValueError):
            partial_error_code = ErrorCode.APPLE_INVALID_RESPONSE

        items: list[MarketItem] = []
        for rank, item_id, title, url, developer, categories in normalized_entries:
            lookup = lookup_results.get(item_id)
            if lookup is None:
                if partial_error_code is None:
                    partial_error_code = ErrorCode.APPLE_INVALID_RESPONSE
                items.append(
                    MarketItem(
                        source=MarketSourceName.APPLE,
                        source_item_id=item_id,
                        title=title,
                        summary=FALLBACK_SUMMARY,
                        url=url,
                        observed_at=context.observed_at,
                        categories=categories,
                        developer=developer,
                        rank=rank,
                    )
                )
                continue
            try:
                items.append(
                    self._to_market_item(
                        lookup=lookup,
                        item_id=item_id,
                        title=title,
                        url=url,
                        developer=developer,
                        categories=categories,
                        rank=rank,
                        observed_at=context.observed_at,
                    )
                )
            except (KeyError, TypeError, ValueError):
                partial_error_code = ErrorCode.APPLE_INVALID_RESPONSE
                items.append(
                    MarketItem(
                        source=MarketSourceName.APPLE,
                        source_item_id=item_id,
                        title=title,
                        summary=FALLBACK_SUMMARY,
                        url=url,
                        observed_at=context.observed_at,
                        categories=categories,
                        developer=developer,
                        rank=rank,
                    )
                )

        return SourceResult(
            source=MarketSourceName.APPLE,
            status=SourceRunStatus.PARTIAL if partial_error_code else SourceRunStatus.SUCCESS,
            items=tuple(items),
            error_code=partial_error_code,
        )

    def _fetch_ranking_entries(self) -> list[dict[str, Any]]:
        response = self._client.get(APPLE_TOP_FREE_URL)
        response.raise_for_status()
        payload = response.json()
        entries = payload["feed"]["results"]
        if not isinstance(entries, list) or not entries:
            raise ValueError("Apple RSS results must be a non-empty list")
        return entries

    def _fetch_lookups(self, item_ids: tuple[str, ...]) -> dict[str, dict[str, Any]]:
        if not item_ids:
            return {}
        if len(item_ids) > LOOKUP_BATCH_SIZE:
            raise ValueError("Apple lookup batch exceeds maximum size")

        response = self._client.get(
            APPLE_LOOKUP_URL,
            params={"id": ",".join(item_ids), "country": "jp"},
        )
        response.raise_for_status()
        payload = response.json()
        results = payload["results"]
        if not isinstance(results, list):
            raise ValueError("Apple lookup results must be a list")

        normalized_results: dict[str, dict[str, Any]] = {}
        for result in results:
            if not isinstance(result, dict):
                raise ValueError("Apple lookup result must be an object")
            track_id = result["trackId"]
            if not isinstance(track_id, (int, str)) or isinstance(track_id, bool):
                raise ValueError("Apple lookup result has an invalid track ID")
            normalized_results[str(track_id)] = result
        return normalized_results

    @staticmethod
    def _parse_ranking_entry(
        entry: dict[str, Any],
    ) -> tuple[str, str, HttpUrl, str | None, tuple[str, ...]]:
        item_id = entry["id"]
        title = entry["name"]
        url_value = entry["url"]
        if not all(isinstance(value, str) and value for value in (item_id, title, url_value)):
            raise ValueError("Apple RSS entry is missing required fields")
        url = HttpUrl(url_value)

        developer = entry.get("artistName")
        if not isinstance(developer, str) or not developer:
            developer = None
        categories = tuple(
            genre["name"]
            for genre in entry.get("genres", [])
            if isinstance(genre, dict) and isinstance(genre.get("name"), str) and genre["name"]
        )
        return item_id, title, url, developer, categories

    @staticmethod
    def _to_market_item(
        *,
        lookup: dict[str, Any],
        item_id: str,
        title: str,
        url: HttpUrl,
        developer: str | None,
        categories: tuple[str, ...],
        rank: int,
        observed_at: datetime,
    ) -> MarketItem:
        lookup_categories = lookup.get("genres")
        if isinstance(lookup_categories, list):
            normalized_categories = tuple(
                category for category in lookup_categories if isinstance(category, str) and category
            )
            if normalized_categories:
                categories = normalized_categories

        summary = lookup.get("description")
        if not isinstance(summary, str) or not summary:
            summary = FALLBACK_SUMMARY
        lookup_developer = lookup.get("artistName")
        if isinstance(lookup_developer, str) and lookup_developer:
            developer = lookup_developer

        return MarketItem(
            source=MarketSourceName.APPLE,
            source_item_id=item_id,
            title=AppleRankingSource._optional_string(lookup.get("trackName")) or title,
            summary=summary,
            url=HttpUrl(
                AppleRankingSource._optional_string(lookup.get("trackViewUrl")) or str(url)
            ),
            observed_at=observed_at,
            published_at=AppleRankingSource._parse_datetime(
                lookup.get("currentVersionReleaseDate")
            ),
            categories=categories,
            developer=developer,
            rank=rank,
            rating=AppleRankingSource._optional_float(lookup.get("averageUserRating")),
            rating_count=AppleRankingSource._optional_int(lookup.get("userRatingCount")),
        )

    @staticmethod
    def _optional_string(value: object) -> str | None:
        return value if isinstance(value, str) and value else None

    @staticmethod
    def _optional_float(value: object) -> float | None:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None
        return float(value)

    @staticmethod
    def _optional_int(value: object) -> int | None:
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return None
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
