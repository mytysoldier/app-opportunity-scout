"""Read all existing app-candidate pages from a Notion data source."""

import os

import httpx

from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.notion.duplicates import ExistingCandidate

NOTION_API_URL = "https://api.notion.com/v1/data_sources"
NOTION_VERSION = "2026-03-11"


class NotionCandidateRepositoryError(RuntimeError):
    """A stable error that never contains Notion responses or credentials."""

    def __init__(self, error_code: ErrorCode) -> None:
        super().__init__(error_code.value)
        self.error_code = error_code


class NotionSettings:
    """Required Notion settings kept separate from source-controlled profile data."""

    def __init__(self, token: str, data_source_id: str) -> None:
        self.token = token
        self.data_source_id = data_source_id

    @classmethod
    def from_environment(cls) -> "NotionSettings":
        token = os.getenv("NOTION_TOKEN", "").strip()
        data_source_id = os.getenv("NOTION_DATA_SOURCE_ID", "").strip()
        if not token or not data_source_id:
            raise NotionCandidateRepositoryError(ErrorCode.NOTION_SETTINGS_INVALID)
        return cls(token=token, data_source_id=data_source_id)


class NotionCandidateRepository:
    """List all pages for duplicate detection without changing any existing page."""

    def __init__(self, client: httpx.Client, settings: NotionSettings) -> None:
        self._client = client
        self._settings = settings

    def list_all(self) -> tuple[ExistingCandidate, ...]:
        results: list[ExistingCandidate] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        try:
            while True:
                payload: dict[str, object] = {"page_size": 100}
                if cursor is not None:
                    payload["start_cursor"] = cursor
                response = self._client.post(
                    f"{NOTION_API_URL}/{self._settings.data_source_id}/query",
                    headers={
                        "Authorization": f"Bearer {self._settings.token}",
                        "Notion-Version": NOTION_VERSION,
                    },
                    json=payload,
                )
                response.raise_for_status()
                data = response.json()
                pages, has_more, cursor = _parse_page(data)
                results.extend(_to_existing_candidate(page) for page in pages)
                if not has_more:
                    return tuple(results)
                if cursor is None or cursor in seen_cursors:
                    raise ValueError("Notion pagination cursor is invalid")
                seen_cursors.add(cursor)
        except httpx.HTTPError:
            raise NotionCandidateRepositoryError(ErrorCode.NOTION_REQUEST_FAILED) from None
        except (KeyError, TypeError, ValueError):
            raise NotionCandidateRepositoryError(ErrorCode.NOTION_INVALID_RESPONSE) from None


def _parse_page(payload: object) -> tuple[list[dict[str, object]], bool, str | None]:
    if not isinstance(payload, dict):
        raise ValueError("Notion response must be an object")
    raw_results = payload["results"]
    has_more = payload["has_more"]
    next_cursor = payload.get("next_cursor")
    if not isinstance(raw_results, list) or not isinstance(has_more, bool):
        raise ValueError("Notion response has invalid pagination fields")
    if next_cursor is not None and not isinstance(next_cursor, str):
        raise ValueError("Notion cursor must be a string")
    if not all(isinstance(result, dict) for result in raw_results):
        raise ValueError("Notion result must be an object")
    return raw_results, has_more, next_cursor


def _to_existing_candidate(page: dict[str, object]) -> ExistingCandidate:
    page_url = page["url"]
    properties = page["properties"]
    if not isinstance(page_url, str) or not page_url or not isinstance(properties, dict):
        raise ValueError("Notion page lacks required fields")
    return ExistingCandidate(
        page_url=page_url,
        title=_title(properties),
        problem=_plain_text(properties.get("概要")),
        target_user=_plain_text(properties.get("対象")),
        solution_summary=_plain_text(properties.get("概要")),
        scout_candidate_id=_plain_text(properties.get("Scout候補ID")) or None,
    )


def _title(properties: dict[str, object]) -> str:
    for property_value in properties.values():
        if isinstance(property_value, dict) and property_value.get("type") == "title":
            value = _plain_text(property_value)
            if value:
                return value
    return "Untitled Notion candidate"


def _plain_text(property_value: object) -> str:
    if not isinstance(property_value, dict):
        return ""
    property_type = property_value.get("type")
    if property_type not in {"title", "rich_text"}:
        return ""
    fragments = property_value.get(property_type)
    if not isinstance(fragments, list):
        return ""
    return "".join(
        fragment["plain_text"]
        for fragment in fragments
        if isinstance(fragment, dict) and isinstance(fragment.get("plain_text"), str)
    ).strip()
