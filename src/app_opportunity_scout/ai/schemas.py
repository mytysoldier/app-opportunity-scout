"""Pydantic Structured Output contracts for candidate generation."""

import re
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app_opportunity_scout.domain.models import DuplicateDecision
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

    @field_validator("evidence_ids")
    @classmethod
    def evidence_ids_must_be_unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Prevent one market fact from being counted as multiple evidence items."""
        if len(value) != len(set(value)):
            raise ValueError("evidence_ids must be unique")
        return value

    @field_validator("problem_key", "audience_key", "value_key")
    @classmethod
    def candidate_key_must_not_contain_separator(cls, value: str) -> str:
        """Keep pipe-joined Scout ID components unambiguous."""
        normalized = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip()
        if not normalized:
            raise ValueError("candidate keys must not normalize to empty")
        if "|" in normalized:
            raise ValueError("candidate keys must not contain '|'")
        return value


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


class SemanticDuplicateResult(BaseModel):
    """One model assessment for an exact-ID-unmatched Scout candidate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_id: str = Field(min_length=1)
    decision: DuplicateDecision
    confidence: float = Field(ge=0, le=1)
    matching_page_url: str | None = None
    reason: str = Field(min_length=1)


class SemanticDuplicateBatch(BaseModel):
    """Structured Output contract for the one semantic duplicate call."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    assessments: tuple[SemanticDuplicateResult, ...]
