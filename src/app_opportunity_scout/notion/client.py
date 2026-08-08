"""Read, configure, and create app-candidate pages in a Notion data source."""

import json
import os
from typing import cast

import httpx
from pydantic import HttpUrl

from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.notion.duplicates import ExistingCandidate
from app_opportunity_scout.notion.registration import (
    CreatedCandidate,
    RegistrationRequest,
    create_page_payload,
    registration_candidates,
)

NOTION_API_URL = "https://api.notion.com/v1/data_sources"
NOTION_VERSION = "2026-03-11"
NOTION_REQUEST_BODY_LIMIT_BYTES = 500_000

_SCOUT_PROPERTY_SCHEMA: dict[str, object] = {
    "登録元": {
        "select": {
            "options": [
                {"name": "App Opportunity Scout", "color": "blue"},
                {"name": "手動", "color": "gray"},
            ]
        }
    },
    "Scout候補ID": {"rich_text": {}},
    "Scout総合点": {"number": {"format": "number"}},
}

_SCOUT_PROPERTY_TYPES = {
    "登録元": "select",
    "Scout候補ID": "rich_text",
    "Scout総合点": "number",
}

_CANDIDATE_PROPERTY_TYPES = {
    "アプリ名": "title",
    "ステータス": "status",
    "登録日": "date",
    "需要": "number",
    "自分利用": "number",
    "開発速度": "number",
    "収益性": "number",
    "収益化案": "rich_text",
    "AI活用度": "number",
    "対象": "multi_select",
    "概要": "rich_text",
    "次アクション": "rich_text",
}


class NotionCandidateRepositoryError(RuntimeError):
    """A stable error that never contains Notion responses or credentials."""

    def __init__(
        self, error_code: ErrorCode, created_candidates: tuple[CreatedCandidate, ...] = ()
    ) -> None:
        super().__init__(error_code.value)
        self.error_code = error_code
        self.created_candidates = created_candidates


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
    """Read candidates and create selected Scout candidates without updating existing pages."""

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
                if not cursor or cursor in seen_cursors:
                    raise ValueError("Notion pagination cursor is invalid")
                seen_cursors.add(cursor)
        except httpx.HTTPError:
            raise NotionCandidateRepositoryError(ErrorCode.NOTION_REQUEST_FAILED) from None
        except (KeyError, TypeError, ValueError):
            raise NotionCandidateRepositoryError(ErrorCode.NOTION_INVALID_RESPONSE) from None

    def ensure_scout_properties(self) -> None:
        """Add the three Issue #9 properties, preserving all existing schema entries."""
        try:
            response = self._client.get(self._data_source_url, headers=self._headers)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("properties"), dict):
                raise ValueError("Notion data source schema is invalid")
            properties = data["properties"]
            _validate_property_types(properties, _CANDIDATE_PROPERTY_TYPES)
            _validate_property_types(properties, _SCOUT_PROPERTY_TYPES)
            additions = {
                name: definition
                for name, definition in _SCOUT_PROPERTY_SCHEMA.items()
                if name not in properties
            }
            if additions:
                response = self._client.patch(
                    self._data_source_url,
                    headers=self._headers,
                    json={"properties": additions},
                )
                response.raise_for_status()
        except httpx.HTTPError:
            raise NotionCandidateRepositoryError(ErrorCode.NOTION_REQUEST_FAILED) from None
        except (TypeError, ValueError):
            raise NotionCandidateRepositoryError(ErrorCode.NOTION_INVALID_RESPONSE) from None

    def create_selected(
        self, requests: tuple[RegistrationRequest, ...]
    ) -> tuple[CreatedCandidate, ...]:
        """Recheck each stable ID immediately before creating at most three pages."""
        created: list[CreatedCandidate] = []
        try:
            for request in registration_candidates(requests):
                candidate_id = request.duplicate_assessment.candidate_id
                if self._candidate_id_exists(candidate_id):
                    continue
                payload = create_page_payload(request, self._settings.data_source_id)
                if _request_body_size(payload) > NOTION_REQUEST_BODY_LIMIT_BYTES:
                    raise ValueError("Notion create-page request is too large")
                response = self._client.post(
                    "https://api.notion.com/v1/pages",
                    headers=self._headers,
                    json=payload,
                )
                response.raise_for_status()
                data = response.json()
                page_url = data.get("url") if isinstance(data, dict) else None
                if not isinstance(page_url, str) or not page_url:
                    raise ValueError("Notion created page lacks a URL")
                created.append(
                    CreatedCandidate(candidate_id=candidate_id, page_url=cast(HttpUrl, page_url))
                )
            return tuple(created)
        except httpx.HTTPError:
            raise NotionCandidateRepositoryError(
                ErrorCode.NOTION_REQUEST_FAILED, tuple(created)
            ) from None
        except (TypeError, ValueError):
            raise NotionCandidateRepositoryError(
                ErrorCode.NOTION_INVALID_RESPONSE, tuple(created)
            ) from None

    @property
    def _data_source_url(self) -> str:
        return f"{NOTION_API_URL}/{self._settings.data_source_id}"

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._settings.token}",
            "Notion-Version": NOTION_VERSION,
        }

    def _candidate_id_exists(self, candidate_id: str) -> bool:
        response = self._client.post(
            f"{self._data_source_url}/query",
            headers=self._headers,
            json={
                "page_size": 1,
                "filter": {
                    "property": "Scout候補ID",
                    "rich_text": {"equals": candidate_id},
                },
            },
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise ValueError("Notion candidate query is invalid")
        return bool(data["results"])


def _request_body_size(payload: dict[str, object]) -> int:
    """Measure the compact UTF-8 JSON body before it is sent to Notion."""
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _validate_property_types(properties: dict[str, object], expected_types: dict[str, str]) -> None:
    """Reject missing or incompatible properties required by the registration contract."""
    for name, expected_type in expected_types.items():
        existing = properties.get(name)
        if existing is None and name in _SCOUT_PROPERTY_TYPES:
            continue
        if not isinstance(existing, dict) or existing.get("type") != expected_type:
            raise ValueError(f"Notion property {name} has an incompatible type")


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
    overview = _plain_text(properties.get("概要"))
    problem, target_user, solution_summary = _overview_fields(overview)
    return ExistingCandidate(
        page_url=page_url,
        title=_title(properties),
        problem=problem,
        target_user=target_user,
        solution_summary=solution_summary,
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


def _overview_fields(overview: str) -> tuple[str, str, str]:
    """Read the structured overview stored for Scout pages, with a legacy fallback."""
    lines = overview.splitlines()
    prefixes = ("課題: ", "想定ユーザー: ", "解決策: ")
    if len(lines) == len(prefixes) and all(
        line.startswith(prefix) for line, prefix in zip(lines, prefixes, strict=True)
    ):
        problem, target_user, solution_summary = lines
        return (
            problem.removeprefix("課題: "),
            target_user.removeprefix("想定ユーザー: "),
            solution_summary.removeprefix("解決策: "),
        )
    return overview, "", overview
