import json

import httpx
import pytest
import respx

from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.notion.client import (
    NOTION_API_URL,
    NOTION_VERSION,
    NotionCandidateRepository,
    NotionCandidateRepositoryError,
    NotionSettings,
)


def page(
    url: str, *, candidate_id: str | None = None, scout_overview: bool = False
) -> dict[str, object]:
    return {
        "url": url,
        "properties": {
            "名前": {"type": "title", "title": [{"plain_text": "Meeting decisions"}]},
            "概要": {
                "type": "rich_text",
                "rich_text": [
                    {
                        "plain_text": (
                            "課題: Teams lose decisions\n"
                            "想定ユーザー: Small teams\n"
                            "解決策: Turn notes into assigned decisions"
                            if scout_overview
                            else "Turn notes into assigned decisions"
                        )
                    }
                ],
            },
            "Scout候補ID": {
                "type": "rich_text",
                "rich_text": [] if candidate_id is None else [{"plain_text": candidate_id}],
            },
        },
    }


@respx.mock
def test_lists_all_notion_pages_including_manual_candidates() -> None:
    route = respx.post(f"{NOTION_API_URL}/data-source/query").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "results": [
                        page(
                            "https://notion.so/one",
                            candidate_id="scout:v1:one",
                            scout_overview=True,
                        )
                    ],
                    "has_more": True,
                    "next_cursor": "next",
                },
            ),
            httpx.Response(
                200,
                json={
                    "results": [page("https://notion.so/two")],
                    "has_more": False,
                    "next_cursor": None,
                },
            ),
        ]
    )
    repository = NotionCandidateRepository(
        httpx.Client(), NotionSettings("test-token", "data-source")
    )

    candidates = repository.list_all()

    assert [candidate.page_url for candidate in candidates] == [
        "https://notion.so/one",
        "https://notion.so/two",
    ]
    assert candidates[0].scout_candidate_id == "scout:v1:one"
    assert candidates[1].scout_candidate_id is None
    assert candidates[0].target_user == "Small teams"
    assert candidates[0].problem == "Teams lose decisions"
    assert candidates[0].solution_summary == "Turn notes into assigned decisions"
    assert route.calls[0].request.headers["Notion-Version"] == NOTION_VERSION
    assert json.loads(route.calls[1].request.content)["start_cursor"] == "next"


@respx.mock
def test_converts_notion_http_failures_to_safe_error_code() -> None:
    respx.post(f"{NOTION_API_URL}/data-source/query").mock(return_value=httpx.Response(500))
    repository = NotionCandidateRepository(httpx.Client(), NotionSettings("token", "data-source"))

    with pytest.raises(NotionCandidateRepositoryError) as error:
        repository.list_all()

    assert error.value.error_code is ErrorCode.NOTION_REQUEST_FAILED


@respx.mock
def test_rejects_repeated_notion_pagination_cursor() -> None:
    respx.post(f"{NOTION_API_URL}/data-source/query").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "results": [page("https://notion.so/one")],
                    "has_more": True,
                    "next_cursor": "same",
                },
            ),
            httpx.Response(
                200,
                json={
                    "results": [page("https://notion.so/two")],
                    "has_more": True,
                    "next_cursor": "same",
                },
            ),
        ]
    )
    repository = NotionCandidateRepository(httpx.Client(), NotionSettings("token", "data-source"))

    with pytest.raises(NotionCandidateRepositoryError) as error:
        repository.list_all()

    assert error.value.error_code is ErrorCode.NOTION_INVALID_RESPONSE


@respx.mock
def test_rejects_empty_notion_pagination_cursor() -> None:
    route = respx.post(f"{NOTION_API_URL}/data-source/query").mock(
        return_value=httpx.Response(
            200,
            json={"results": [page("https://notion.so/one")], "has_more": True, "next_cursor": ""},
        )
    )
    repository = NotionCandidateRepository(httpx.Client(), NotionSettings("token", "data-source"))

    with pytest.raises(NotionCandidateRepositoryError) as error:
        repository.list_all()

    assert error.value.error_code is ErrorCode.NOTION_INVALID_RESPONSE
    assert len(route.calls) == 1


def test_rejects_missing_notion_environment_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NOTION_TOKEN", raising=False)
    monkeypatch.setenv("NOTION_DATA_SOURCE_ID", "source")

    with pytest.raises(NotionCandidateRepositoryError) as error:
        NotionSettings.from_environment()

    assert error.value.error_code is ErrorCode.NOTION_SETTINGS_INVALID
