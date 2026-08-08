import json
from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from pydantic import HttpUrl, TypeAdapter

from app_opportunity_scout.ai.schemas import CandidateDraft, EvaluatedCandidate
from app_opportunity_scout.domain.models import DuplicateDecision, MarketItem, MarketSourceName
from app_opportunity_scout.domain.scoring import (
    CandidateScores,
    CandidateScoreSummary,
    RegistrationMinimum,
)
from app_opportunity_scout.errors import ErrorCode
from app_opportunity_scout.notion.client import (
    NOTION_API_URL,
    NOTION_REQUEST_BODY_LIMIT_BYTES,
    NotionCandidateRepository,
    NotionCandidateRepositoryError,
    NotionSettings,
)
from app_opportunity_scout.notion.duplicates import DuplicateAssessment
from app_opportunity_scout.notion.registration import (
    NOTION_RICH_TEXT_CONTENT_LIMIT,
    NOTION_RICH_TEXT_TOTAL_LIMIT,
    RegistrationRequest,
    create_page_payload,
    registration_candidates,
)

URL = TypeAdapter(HttpUrl)


def request(
    candidate_id: str = "scout:v1:one", *, score: float = 85, passes: bool = True
) -> RegistrationRequest:
    draft = CandidateDraft(
        title="Meeting decisions",
        problem="Teams lose decisions made in meetings",
        target_user="Small teams",
        solution_summary="Turn notes into assigned decisions",
        problem_key="meeting decisions",
        audience_key="small teams",
        value_key="assigned decisions",
        recommended_platform="web",
        recommended_technologies=("python",),
        mvp_days=7,
        evidence_ids=("apple:1",),
        confidence=0.9,
        scores=CandidateScores(
            market_demand=9,
            growth_trend=None,
            differentiation=8,
            personal_use=8,
            development_speed=8,
            learning_and_sharing=8,
        ),
        monetization_score=7,
        monetization_idea="Team subscription",
        ai_usage_score=6,
        ai_usage_idea="Summarize meeting notes",
        assumptions=("Users connect their calendar.",),
    )
    return RegistrationRequest(
        candidate=EvaluatedCandidate(
            draft=draft,
            score_summary=CandidateScoreSummary(total_score=score, data_completeness=80),
            registration_minimum=RegistrationMinimum(
                passes=passes,
                total_score_passes=passes,
                evidence_count_passes=passes,
                evidence_url_passes=passes,
                confidence_passes=passes,
                data_completeness_passes=passes,
            ),
        ),
        duplicate_assessment=DuplicateAssessment(
            candidate_id=candidate_id,
            decision=DuplicateDecision.DISTINCT,
            confidence=0.9,
            reason="Different problem and user.",
        ),
        evidence=(
            MarketItem(
                source=MarketSourceName.APPLE,
                source_item_id="1",
                title="Evidence app",
                summary="Evidence",
                url=URL.validate_python("https://example.com/evidence"),
                observed_at=datetime(2026, 8, 2, tzinfo=UTC),
                categories=("Productivity",),
                rank=1,
            ),
        ),
        actions_url=URL.validate_python("https://github.com/example/repo/actions/runs/1"),
        registered_on=date(2026, 8, 2),
    )


def test_selects_at_most_three_eligible_candidates_in_required_order() -> None:
    selected = registration_candidates(
        (
            request("scout:v1:b", score=90),
            request("scout:v1:a", score=90),
            request("scout:v1:c", score=80),
            request("scout:v1:d", score=70),
            request("scout:v1:ineligible", passes=False),
        )
    )

    assert [item.duplicate_assessment.candidate_id for item in selected] == [
        "scout:v1:a",
        "scout:v1:b",
        "scout:v1:c",
    ]


def test_maps_candidate_and_audit_details_without_human_only_properties() -> None:
    payload = create_page_payload(request(), "data-source")

    assert payload["parent"] == {"type": "data_source_id", "data_source_id": "data-source"}
    properties = payload["properties"]
    assert properties["ステータス"]["status"]["name"] == "未着手"
    assert properties["アプリ名"]["title"][0]["text"]["content"] == "Meeting decisions"
    assert properties["需要"] == {"number": 9}
    assert properties["収益性"] == {"number": 7}
    assert properties["対象"] == {"multi_select": [{"name": "Web"}]}
    assert properties["概要"]["rich_text"][0]["text"]["content"] == (
        "課題: Teams lose decisions made in meetings\n"
        "想定ユーザー: Small teams\n"
        "解決策: Turn notes into assigned decisions"
    )
    assert properties["登録元"]["select"]["name"] == "App Opportunity Scout"
    assert properties["Scout候補ID"]["rich_text"][0]["text"]["content"] == "scout:v1:one"
    assert properties["Scout総合点"] == {"number": 85}
    assert "区分" not in properties
    assert "公開優先度" not in properties
    assert "収益化方針" not in properties
    content = "\n".join(
        block[block["type"]]["rich_text"][0]["text"]["content"] for block in payload["children"]
    )
    assert "https://example.com/evidence" in content
    assert "Users connect their calendar." in content
    assert "80.0%" in content
    assert "AI活用度: 6/10 — Summarize meeting notes" in content
    assert "想定ユーザー: Small teams" in content
    assert "https://github.com/example/repo/actions/runs/1" in content


def test_splits_long_property_and_block_text_to_notion_limit() -> None:
    long_text = "x" * (NOTION_RICH_TEXT_CONTENT_LIMIT + 1)
    base_request = request()
    long_request = base_request.model_copy(
        update={
            "candidate": base_request.candidate.model_copy(
                update={
                    "draft": base_request.candidate.draft.model_copy(
                        update={"title": long_text, "assumptions": (long_text,)}
                    )
                }
            )
        }
    )

    payload = create_page_payload(long_request, "data-source")

    title = payload["properties"]["アプリ名"]["title"]
    assert [len(fragment["text"]["content"]) for fragment in title] == [2_000, 1]
    assumptions_heading_index = next(
        index
        for index, block in enumerate(payload["children"])
        if block["type"] == "heading_2"
        and block["heading_2"]["rich_text"][0]["text"]["content"] == "仮定"
    )
    assumptions = payload["children"][assumptions_heading_index + 1]["paragraph"]["rich_text"]
    assert all(
        len(fragment["text"]["content"]) <= NOTION_RICH_TEXT_CONTENT_LIMIT
        for fragment in assumptions
    )


def test_splits_oversized_page_content_into_multiple_blocks() -> None:
    long_text = "x" * (NOTION_RICH_TEXT_TOTAL_LIMIT + 1)
    base_request = request()
    long_request = base_request.model_copy(
        update={
            "candidate": base_request.candidate.model_copy(
                update={
                    "draft": base_request.candidate.draft.model_copy(
                        update={"assumptions": (long_text,)}
                    )
                }
            )
        }
    )

    payload = create_page_payload(long_request, "data-source")

    assumption_heading_index = next(
        index
        for index, block in enumerate(payload["children"])
        if block["type"] == "heading_2"
        and block["heading_2"]["rich_text"][0]["text"]["content"] == "仮定"
    )
    assumption_blocks = payload["children"][
        assumption_heading_index + 1 : assumption_heading_index + 3
    ]
    assert len(assumption_blocks) == 2
    assert all(len(block["paragraph"]["rich_text"]) <= 100 for block in assumption_blocks)


def test_rejects_property_values_exceeding_notion_array_limit() -> None:
    base_request = request()
    long_request = base_request.model_copy(
        update={
            "candidate": base_request.candidate.model_copy(
                update={
                    "draft": base_request.candidate.draft.model_copy(
                        update={"title": "x" * (NOTION_RICH_TEXT_TOTAL_LIMIT + 1)}
                    )
                }
            )
        }
    )

    with pytest.raises(ValueError, match="property value is too long"):
        create_page_payload(long_request, "data-source")


def test_rejects_platform_without_an_existing_app_candidate_option() -> None:
    base_request = request()
    unsupported_request = base_request.model_copy(
        update={
            "candidate": base_request.candidate.model_copy(
                update={
                    "draft": base_request.candidate.draft.model_copy(
                        update={"recommended_platform": "desktop"}
                    )
                }
            )
        }
    )

    with pytest.raises(ValueError, match="recommended platform"):
        create_page_payload(unsupported_request, "data-source")


@respx.mock
def test_rejects_oversized_utf8_create_request_before_posting() -> None:
    base_request = request()
    oversized_request = base_request.model_copy(
        update={
            "candidate": base_request.candidate.model_copy(
                update={
                    "draft": base_request.candidate.draft.model_copy(
                        update={"assumptions": ("あ" * 180_000,)}
                    )
                }
            )
        }
    )
    respx.post(f"{NOTION_API_URL}/data-source/query").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    create_route = respx.post("https://api.notion.com/v1/pages").mock()
    repository = NotionCandidateRepository(httpx.Client(), NotionSettings("token", "data-source"))

    with pytest.raises(NotionCandidateRepositoryError) as error:
        repository.create_selected((oversized_request,))

    assert error.value.error_code is ErrorCode.NOTION_INVALID_RESPONSE
    assert not create_route.called


def test_uses_notion_decimal_500_kilobyte_request_limit() -> None:
    assert NOTION_REQUEST_BODY_LIMIT_BYTES == 500_000


@respx.mock
def test_adds_only_missing_scout_schema_properties() -> None:
    data_source_url = f"{NOTION_API_URL}/data-source"
    respx.get(data_source_url).mock(
        return_value=httpx.Response(
            200,
            json={
                "properties": {
                    "アプリ名": {"type": "title"},
                    "ステータス": {"type": "status"},
                    "登録日": {"type": "date"},
                    "需要": {"type": "number"},
                    "自分利用": {"type": "number"},
                    "開発速度": {"type": "number"},
                    "収益性": {"type": "number"},
                    "収益化案": {"type": "rich_text"},
                    "AI活用度": {"type": "number"},
                    "対象": {"type": "multi_select"},
                    "概要": {"type": "rich_text"},
                    "次アクション": {"type": "rich_text"},
                    "Scout候補ID": {"type": "rich_text"},
                }
            },
        )
    )
    patch_route = respx.patch(data_source_url).mock(return_value=httpx.Response(200, json={}))
    repository = NotionCandidateRepository(httpx.Client(), NotionSettings("token", "data-source"))

    repository.ensure_scout_properties()

    additions = json.loads(patch_route.calls[0].request.content)["properties"]
    assert set(additions) == {"登録元", "Scout総合点"}
    assert additions["登録元"]["select"]["options"][0]["name"] == "App Opportunity Scout"


@respx.mock
def test_rejects_existing_scout_property_with_incompatible_type() -> None:
    data_source_url = f"{NOTION_API_URL}/data-source"
    respx.get(data_source_url).mock(
        return_value=httpx.Response(
            200,
            json={"properties": {"Scout候補ID": {"type": "number"}}},
        )
    )
    patch_route = respx.patch(data_source_url).mock()
    repository = NotionCandidateRepository(httpx.Client(), NotionSettings("token", "data-source"))

    with pytest.raises(NotionCandidateRepositoryError) as error:
        repository.ensure_scout_properties()

    assert error.value.error_code is ErrorCode.NOTION_INVALID_RESPONSE
    assert not patch_route.called


@respx.mock
def test_skips_existing_ids_and_creates_each_remaining_candidate_once() -> None:
    query_route = respx.post(f"{NOTION_API_URL}/data-source/query").mock(
        side_effect=[
            httpx.Response(200, json={"results": [{"id": "existing"}]}),
            httpx.Response(200, json={"results": []}),
        ]
    )
    create_route = respx.post("https://api.notion.com/v1/pages").mock(
        return_value=httpx.Response(200, json={"url": "https://notion.so/new"})
    )
    repository = NotionCandidateRepository(httpx.Client(), NotionSettings("token", "data-source"))

    created = repository.create_selected((request("scout:v1:existing"), request("scout:v1:new")))

    assert [item.candidate_id for item in created] == ["scout:v1:new"]
    assert len(query_route.calls) == 2
    assert len(create_route.calls) == 1
    query = json.loads(query_route.calls[0].request.content)
    assert query["filter"]["rich_text"]["equals"] == "scout:v1:existing"


@respx.mock
def test_reports_pages_created_before_a_later_create_failure() -> None:
    respx.post(f"{NOTION_API_URL}/data-source/query").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    respx.post("https://api.notion.com/v1/pages").mock(
        side_effect=[
            httpx.Response(200, json={"url": "https://notion.so/first"}),
            httpx.Response(500),
        ]
    )
    repository = NotionCandidateRepository(httpx.Client(), NotionSettings("token", "data-source"))

    with pytest.raises(NotionCandidateRepositoryError) as error:
        repository.create_selected((request("scout:v1:first"), request("scout:v1:second")))

    assert error.value.error_code is ErrorCode.NOTION_REQUEST_FAILED
    assert [item.candidate_id for item in error.value.created_candidates] == ["scout:v1:first"]
