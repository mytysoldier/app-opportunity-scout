"""Prompt construction for the candidate-generation call."""

import json

from app_opportunity_scout.config import UserProfile, profile_as_mapping
from app_opportunity_scout.domain.models import GrowthMetrics, MarketItem

SYSTEM_PROMPT = """You generate app opportunities for an individual developer.
Use only the supplied market facts as evidence. Clearly keep market facts separate
from your own hypotheses in assumptions. Return zero to five candidates. Every
evidence_ids entry must exactly match a supplied evidence_id. Score each axis from
1 through 10; set growth_trend to null when the supplied growth data is unknown.
Do not provide an overall score or registration decision: the application calculates
those values. Prefer ideas achievable within the user's max_mvp_days."""


def build_candidate_input(
    profile: UserProfile,
    items: tuple[MarketItem, ...],
    growth_metrics: tuple[GrowthMetrics, ...],
) -> str:
    """Serialize only selected market facts and profile preferences for OpenAI."""
    growth_by_key = {metric.item_key: metric for metric in growth_metrics}
    market_facts = [
        {
            "evidence_id": item.key,
            "source": item.source,
            "title": item.title,
            "summary": item.summary,
            "url": str(item.url),
            "categories": item.categories,
            "developer": item.developer,
            "rank": item.rank,
            "rating": item.rating,
            "rating_count": item.rating_count,
            "votes_count": item.votes_count,
            "comments_count": item.comments_count,
            "published_at": item.published_at.isoformat() if item.published_at else None,
            "growth": _serialized_growth(growth_by_key.get(item.key)),
        }
        for item in items
    ]
    return json.dumps(
        {"profile": profile_as_mapping(profile), "market_facts": market_facts},
        ensure_ascii=False,
        sort_keys=True,
    )


def _serialized_growth(metric: GrowthMetrics | None) -> dict[str, object] | None:
    return metric.model_dump(mode="json") if metric is not None else None
