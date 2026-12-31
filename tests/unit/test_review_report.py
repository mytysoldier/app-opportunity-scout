import json
from pathlib import Path
from typing import Any

import pytest

from app_opportunity_scout.review_report import MAX_BYTES, InvalidInput, build_report, main


def row(**kwargs: Any) -> dict[str, Any]:
    value = {
        "app_id": 123456789,
        "region": "jp",
        "date": "2026-12-01",
        "rating": 5,
        "summary_ja": "使い方が簡単",
        "labels": ["既存競合解決済み"],
        "theme": "導入",
        "payment_evidence": "none",
        "source_url": (
            "https://itunes.apple.com/jp/rss/customerreviews/page=1/"
            "id=123456789/sortby=mostrecent/json"
        ),
        "primary": True,
        "category": "RRM",
    }
    return {**value, **kwargs}


def seed(*reviews: dict[str, Any]) -> dict[str, Any]:
    return {"schema_version": "0.1", "checked_date_jst": "2026-12-31", "reviews": list(reviews)}


def test_counts_distinguish_usable_and_unreadable() -> None:
    data = seed(
        row(),
        row(date="2024-12-31", summary_ja="判読不可", labels=["判読不能"], theme=None),
        row(date="2026-01-01", summary_ja="補足", primary=False),
    )

    report = build_report(data)

    assert report["primary_count"] == 2
    assert report["primary_usable_count"] == 1
    assert report["unreadable_count"] == 1
    assert report["supplemental_count"] == 1
    assert report["older_than_365_days_count"] == 1
    assert report["primary_by_region"] == {"jp": 2, "us": 0}
    assert report["payment_reason_evidence_count"] == 0
    assert "使い方が簡単" not in json.dumps(report, ensure_ascii=False)


def test_deduplication_is_conservative() -> None:
    data = seed(row(), row(summary_ja=" 使い方が簡単　"))

    report = build_report(data)

    assert report["unique_count"] == 1
    assert report["duplicate_count"] == 1


def test_conflicting_duplicates_are_rejected() -> None:
    data = seed(row(), row(labels=["不満"]))

    with pytest.raises(InvalidInput, match="conflicting duplicate"):
        build_report(data)


@pytest.mark.parametrize(
    "changed",
    [
        {"rating": True},
        {"date": "2027-01-01"},
        {"region": "zz"},
        {"source_url": "https://example.org/not-apple"},
        {"author": "not allowed"},
        {"summary_ja": "x" * 301},
        {"labels": ["判読不能"]},
        {"labels": ["支払理由"]},
        {"payment_evidence": "invented"},
    ],
)
def test_invalid_rows_fail_closed(changed: dict[str, Any]) -> None:
    with pytest.raises(InvalidInput):
        build_report(seed(row(**changed)))


def test_empty_seed_is_not_market_absence() -> None:
    report = build_report(seed())

    assert report["unique_count"] == 0
    assert report["oldest_review_date"] is None
    assert report["primary_by_region"] == {"jp": 0, "us": 0}


def test_cli_never_emits_review_contents(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "seed.json"
    path.write_text(json.dumps(seed(row())), encoding="utf-8")

    assert main([str(path)]) == 0
    captured = capsys.readouterr()

    assert json.loads(captured.out)["mode"] == "offline_evidence_only"
    assert "使い方が簡単" not in captured.out
    assert not captured.err


def test_cli_rejects_oversized_input(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "large.json"
    path.write_bytes(b"x" * (MAX_BYTES + 1))

    assert main([str(path)]) == 2
    captured = capsys.readouterr()

    assert not captured.out
    assert "input size limit exceeded" in captured.err


def test_cli_rejects_duplicate_json_keys(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "duplicate.json"
    payload = json.dumps(seed(row()), ensure_ascii=False).replace(
        '"primary": true', '"primary": false, "primary": true'
    )
    path.write_text(payload, encoding="utf-8")

    assert main([str(path)]) == 2
    captured = capsys.readouterr()

    assert not captured.out
    assert captured.err == "review_report: duplicate JSON object key\n"


def test_cli_rejects_huge_integer_without_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "integer.json"
    payload = json.dumps(seed(row())).replace('"rating": 5', '"rating": ' + "9" * 4301)
    path.write_text(payload, encoding="utf-8")

    assert main([str(path)]) == 2
    captured = capsys.readouterr()

    assert not captured.out
    assert captured.err == "review_report: cannot read valid JSON input\n"
