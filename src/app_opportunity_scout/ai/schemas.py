"""Pydantic Structured Output contracts for candidate generation."""

from pydantic import BaseModel, ConfigDict, Field

from app_opportunity_scout.domain.scoring import (
    CandidateScores,
    CandidateScoreSummary,
    RegistrationMinimum,
)


class CandidateDraft(BaseModel):
    """A candidate as proposed by OpenAI, before local rule evaluation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str = Field(min_length=1)
    problem: str = Field(min_length=1)
    target_user: str = Field(min_length=1)
    solution_summary: str = Field(min_length=1)
    problem_key: str = Field(min_length=1)
    audience_key: str = Field(min_length=1)
    value_key: str = Field(min_length=1)
    recommended_platform: str = Field(min_length=1)
    recommended_technologies: tuple[str, ...]
    mvp_days: int = Field(ge=1)
    evidence_ids: tuple[str, ...]
    confidence: float = Field(ge=0, le=1)
    scores: CandidateScores
    monetization_score: int = Field(ge=1, le=10)
    monetization_idea: str = Field(min_length=1)
    ai_usage_score: int = Field(ge=1, le=10)
    ai_usage_idea: str = Field(min_length=1)
    assumptions: tuple[str, ...]


class CandidateBatch(BaseModel):
    """The one-call Structured Output contract; it permits zero to five drafts."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    candidates: tuple[CandidateDraft, ...] = Field(max_length=5)


class EvaluatedCandidate(BaseModel):
    """A generated draft plus values recomputed by the application."""

    model_config = ConfigDict(frozen=True)

    draft: CandidateDraft
    score_summary: CandidateScoreSummary
    registration_minimum: RegistrationMinimum
