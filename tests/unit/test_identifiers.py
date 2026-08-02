from app_opportunity_scout.domain.identifiers import scout_candidate_id


def test_scout_candidate_id_normalizes_nfkc_case_and_whitespace() -> None:
    normalized = scout_candidate_id("lost decisions", "small teams", "assigned notes")

    assert (
        scout_candidate_id("  LOST\u3000DECISIONS ", "Small  Teams", "assigned\nnotes")
        == normalized
    )
    assert normalized.startswith("scout:v1:")
    assert len(normalized) == len("scout:v1:") + 64
