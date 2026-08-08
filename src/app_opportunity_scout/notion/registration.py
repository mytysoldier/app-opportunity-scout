"""Create eligible Scout candidates in Notion without modifying existing pages."""

from collections.abc import Iterable
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, HttpUrl

from app_opportunity_scout.ai.schemas import EvaluatedCandidate
from app_opportunity_scout.domain.models import MarketItem
from app_opportunity_scout.notion.duplicates import DuplicateAssessment

MAX_REGISTRATIONS_PER_RUN = 3
SCOUT_SOURCE_NAME = "App Opportunity Scout"
NOTION_RICH_TEXT_CONTENT_LIMIT = 2_000
NOTION_RICH_TEXT_ARRAY_LIMIT = 100
NOTION_RICH_TEXT_TOTAL_LIMIT = NOTION_RICH_TEXT_CONTENT_LIMIT * NOTION_RICH_TEXT_ARRAY_LIMIT


class RegistrationRequest(BaseModel):
    """Everything needed to create one auditable Notion candidate page."""

    model_config = ConfigDict(frozen=True)

    candidate: EvaluatedCandidate
    duplicate_assessment: DuplicateAssessment
    evidence: tuple[MarketItem, ...]
    actions_url: HttpUrl
    registered_on: date


class CreatedCandidate(BaseModel):
    """The minimal result required by the pipeline and notification stages."""

    model_config = ConfigDict(frozen=True)

    candidate_id: str
    page_url: HttpUrl


def registration_candidates(
    requests: Iterable[RegistrationRequest],
) -> tuple[RegistrationRequest, ...]:
    """Apply the registration and conservative-duplicate gates in a stable order."""
    eligible = [
        request
        for request in requests
        if request.candidate.registration_minimum.passes
        and request.duplicate_assessment.registration_allowed
    ]
    return tuple(
        sorted(
            eligible,
            key=lambda request: (
                -request.candidate.score_summary.total_score,
                request.duplicate_assessment.candidate_id,
            ),
        )[:MAX_REGISTRATIONS_PER_RUN]
    )


def create_page_payload(request: RegistrationRequest, data_source_id: str) -> dict[str, Any]:
    """Map a selected candidate to the existing app-candidate data source and detail page."""
    draft = request.candidate.draft
    scores = draft.scores
    assessment = request.duplicate_assessment
    properties: dict[str, Any] = {
        "アプリ名": _title(draft.title),
        "ステータス": {"status": {"name": "未着手"}},
        "登録元": {"select": {"name": SCOUT_SOURCE_NAME}},
        "Scout候補ID": _rich_text(assessment.candidate_id),
        "Scout総合点": {"number": request.candidate.score_summary.total_score},
        "登録日": {"date": {"start": request.registered_on.isoformat()}},
        "需要": {"number": scores.market_demand},
        "自分利用": {"number": scores.personal_use},
        "開発速度": {"number": scores.development_speed},
        "収益性": {"number": draft.monetization_score},
        "収益化案": _rich_text(draft.monetization_idea),
        "AI活用度": {"number": draft.ai_usage_score},
        "対象": {"multi_select": [{"name": _platform_option(draft.recommended_platform)}]},
        "概要": _rich_text(
            _overview_text(draft.problem, draft.target_user, draft.solution_summary)
        ),
        "次アクション": _rich_text("候補の課題と根拠を確認し、MVPの検証方針を決める。"),
    }
    return {
        "parent": {"type": "data_source_id", "data_source_id": data_source_id},
        "properties": properties,
        "children": _page_children(request),
    }


def _page_children(request: RegistrationRequest) -> list[dict[str, Any]]:
    draft = request.candidate.draft
    assessment = request.duplicate_assessment
    evidence = (
        "\n".join(
            f"- {item.title}: {item.url}"
            for item in request.evidence
            if item.key in draft.evidence_ids
        )
        or "- 根拠データなし"
    )
    assumptions = "\n".join(f"- {assumption}" for assumption in draft.assumptions) or "- なし"
    growth_score = draft.scores.growth_trend
    growth_text = str(growth_score) if growth_score is not None else "不明"
    match_text = (
        f"\n一致候補: {assessment.matching_page_url}" if assessment.matching_page_url else ""
    )
    children = [
        _heading("Scout評価"),
        *_paragraphs(f"需要: {draft.scores.market_demand}/10"),
        *_paragraphs(f"成長性・トレンド: {growth_text}"),
        *_paragraphs(f"差別化余地: {draft.scores.differentiation}/10"),
        *_paragraphs(f"自分利用: {draft.scores.personal_use}/10"),
        *_paragraphs(f"開発速度: {draft.scores.development_speed}/10"),
        *_paragraphs(f"学習・発信価値: {draft.scores.learning_and_sharing}/10"),
        *_paragraphs(f"収益性: {draft.monetization_score}/10 — {draft.monetization_idea}"),
        *_paragraphs(f"AI活用度: {draft.ai_usage_score}/10 — {draft.ai_usage_idea}"),
        _heading("候補の概要"),
        *_paragraphs(f"想定ユーザー: {draft.target_user}"),
        *_paragraphs(f"課題: {draft.problem}"),
        *_paragraphs(f"解決策: {draft.solution_summary}"),
        _heading("市場根拠"),
        *_paragraphs(evidence),
        _heading("仮定"),
        *_paragraphs(assumptions),
        _heading("データ充足率"),
        *_paragraphs(f"{request.candidate.score_summary.data_completeness:.1f}%"),
        _heading("重複判定"),
        *_paragraphs(
            f"{assessment.decision} ({assessment.confidence:.2f}): {assessment.reason}" + match_text
        ),
        _heading("GitHub Actions"),
        *_paragraphs(str(request.actions_url)),
    ]
    if len(children) > NOTION_RICH_TEXT_ARRAY_LIMIT:
        raise ValueError("Notion page has too many blocks")
    return children


def _platform_option(platform: str) -> str:
    """Map the generated platform to an existing アプリ候補 multi-select option."""
    options = {"ios": "iOS", "android": "Android", "web": "Web", "ai": "AI"}
    try:
        return options[platform.casefold()]
    except KeyError:
        raise ValueError("recommended platform is not supported by アプリ候補") from None


def _overview_text(problem: str, target_user: str, solution_summary: str) -> str:
    """Keep duplicate-comparison fields in the query-visible existing overview property."""
    return "\n".join(
        (
            f"課題: {_one_line(problem)}",
            f"想定ユーザー: {_one_line(target_user)}",
            f"解決策: {_one_line(solution_summary)}",
        )
    )


def _one_line(value: str) -> str:
    return " ".join(value.split())


def _title(value: str) -> dict[str, Any]:
    return {"title": _text(value)}


def _rich_text(value: str) -> dict[str, Any]:
    return {"rich_text": _text(value)}


def _heading(value: str) -> dict[str, Any]:
    return {"object": "block", "type": "heading_2", "heading_2": {"rich_text": _text(value)}}


def _paragraph(value: str) -> dict[str, Any]:
    return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": _text(value)}}


def _text(value: str) -> list[dict[str, Any]]:
    """Split content into Notion's maximum 2,000-character rich-text fragments."""
    if len(value) > NOTION_RICH_TEXT_TOTAL_LIMIT:
        raise ValueError("Notion property value is too long")
    return [
        {"type": "text", "text": {"content": value[index : index + NOTION_RICH_TEXT_CONTENT_LIMIT]}}
        for index in range(0, len(value), NOTION_RICH_TEXT_CONTENT_LIMIT)
    ]


def _paragraphs(value: str) -> list[dict[str, Any]]:
    """Keep rich-text arrays valid by splitting large page content into blocks."""
    return [
        _paragraph(value[index : index + NOTION_RICH_TEXT_TOTAL_LIMIT])
        for index in range(0, len(value), NOTION_RICH_TEXT_TOTAL_LIMIT)
    ]
