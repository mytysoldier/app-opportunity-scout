from app_opportunity_scout.domain.scoring import (
    CandidateScores,
    calculate_score_summary,
    evaluate_registration_minimum,
)


def test_calculates_weighted_total_and_reweights_unknown_growth() -> None:
    summary = calculate_score_summary(
        CandidateScores(
            market_demand=8,
            growth_trend=None,
            differentiation=6,
            personal_use=9,
            development_speed=7,
            learning_and_sharing=5,
        )
    )

    assert summary.total_score == 72.5
    assert summary.data_completeness == 80.0


def test_registration_minimum_requires_every_pre_duplicate_threshold() -> None:
    summary = calculate_score_summary(
        CandidateScores(
            market_demand=7,
            growth_trend=7,
            differentiation=7,
            personal_use=7,
            development_speed=7,
            learning_and_sharing=7,
        )
    )

    result = evaluate_registration_minimum(
        summary, evidence_count=2, evidence_url_count=1, confidence=0.7
    )

    assert result.passes is True
    assert result.total_score_passes is True


def test_registration_minimum_rejects_insufficient_evidence() -> None:
    summary = calculate_score_summary(
        CandidateScores(
            market_demand=10,
            growth_trend=10,
            differentiation=10,
            personal_use=10,
            development_speed=10,
            learning_and_sharing=10,
        )
    )

    result = evaluate_registration_minimum(
        summary, evidence_count=1, evidence_url_count=1, confidence=1.0
    )

    assert result.passes is False
    assert result.evidence_count_passes is False
