"""Pure scoring and registration-threshold rules for Scout candidates."""

from pydantic import BaseModel, ConfigDict, Field


class CandidateScores(BaseModel):
    """The six scored axes returned by candidate generation.

    Growth is nullable because a newly observed market item has no historical
    comparison yet. All other axes are always scored from 1 through 10.
    """

    model_config = ConfigDict(frozen=True)

    market_demand: int = Field(ge=1, le=10)
    growth_trend: int | None = Field(default=None, ge=1, le=10)
    differentiation: int = Field(ge=1, le=10)
    personal_use: int = Field(ge=1, le=10)
    development_speed: int = Field(ge=1, le=10)
    learning_and_sharing: int = Field(ge=1, le=10)


class CandidateScoreSummary(BaseModel):
    """Scores recalculated locally instead of trusting model-provided totals."""

    model_config = ConfigDict(frozen=True)

    total_score: float = Field(ge=0, le=100)
    data_completeness: float = Field(ge=0, le=100)


class RegistrationMinimum(BaseModel):
    """Result of threshold checks that do not depend on duplicate assessment."""

    model_config = ConfigDict(frozen=True)

    passes: bool
    total_score_passes: bool
    evidence_count_passes: bool
    evidence_url_passes: bool
    confidence_passes: bool
    data_completeness_passes: bool


_WEIGHTS: dict[str, int] = {
    "market_demand": 25,
    "growth_trend": 20,
    "differentiation": 15,
    "personal_use": 15,
    "development_speed": 15,
    "learning_and_sharing": 10,
}


def calculate_score_summary(scores: CandidateScores) -> CandidateScoreSummary:
    """Calculate the weighted score using only axes whose value is known."""
    known_scores = {
        axis: value
        for axis, weight in _WEIGHTS.items()
        if (value := getattr(scores, axis)) is not None and weight > 0
    }
    known_weight = sum(_WEIGHTS[axis] for axis in known_scores)
    total = (
        round(
            sum((score / 10) * _WEIGHTS[axis] for axis, score in known_scores.items())
            / known_weight
            * 100,
            1,
        )
        if known_weight
        else 0.0
    )
    return CandidateScoreSummary(
        total_score=total,
        data_completeness=round(known_weight / sum(_WEIGHTS.values()) * 100, 1),
    )


def evaluate_registration_minimum(
    summary: CandidateScoreSummary,
    *,
    evidence_count: int,
    evidence_url_count: int,
    confidence: float,
) -> RegistrationMinimum:
    """Apply threshold rules that are available before Issue #8 deduplication."""
    checks = {
        "total_score_passes": summary.total_score >= 70,
        "evidence_count_passes": evidence_count >= 2,
        "evidence_url_passes": evidence_url_count >= 1,
        "confidence_passes": confidence >= 0.7,
        "data_completeness_passes": summary.data_completeness >= 50,
    }
    return RegistrationMinimum(passes=all(checks.values()), **checks)
