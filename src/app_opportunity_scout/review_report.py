"""Offline evidence summary for already anonymized public App Store review summaries."""

from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

MAX_BYTES = 128 * 1024
MAX_REVIEWS = 100
MAX_SUMMARY_CHARS = 300
LABELS = frozenset(
    {
        "不満",
        "欲しい機能",
        "支払理由",
        "既存競合解決済み",
        "RRMの機会",
        "MOTION INKの機会",
        "購入体験",
        "判読不能",
    }
)
PAYMENT_EVIDENCE = frozenset({"none", "購入報告のみ・支払理由推定不確か", "明示的支払理由"})
FIELDS = frozenset(
    {
        "app_id",
        "region",
        "date",
        "rating",
        "summary_ja",
        "labels",
        "theme",
        "payment_evidence",
        "source_url",
        "primary",
        "category",
    }
)


class InvalidInput(ValueError):
    """Invalid input; messages deliberately never contain supplied values."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise InvalidInput(message)


def parse_date(value: Any) -> date:
    require(isinstance(value, str), "invalid date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise InvalidInput("invalid date") from None
    require(parsed.isoformat() == value, "date must be YYYY-MM-DD")
    return parsed


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split())


def build_report(data: Any) -> dict[str, Any]:
    """Validate a bounded anonymized seed and report counts, not source text."""
    require(isinstance(data, dict), "expected a JSON object")
    require(data.get("schema_version") == "0.1", "unsupported schema version")
    checked = parse_date(data.get("checked_date_jst"))
    reviews = data.get("reviews")
    require(isinstance(reviews, list), "reviews must be an array")
    require(len(reviews) <= MAX_REVIEWS, "review limit exceeded")
    unique: dict[tuple[int, str, str, int, str], dict[str, Any]] = {}
    dates: list[date] = []
    for row in reviews:
        require(isinstance(row, dict), "invalid review object")
        require(set(row) == FIELDS, "missing or unexpected review fields")
        app_id, region = row["app_id"], row["region"]
        rating, summary = row["rating"], row["summary_ja"]
        labels, payment = row["labels"], row["payment_evidence"]
        review_date = parse_date(row["date"])
        require(review_date <= checked, "review date is later than checked date")
        require(type(app_id) is int and 0 < app_id <= 10**12, "invalid app id")
        require(region in ("jp", "us"), "region must be jp or us")
        require(type(rating) is int and 1 <= rating <= 5, "invalid rating")
        require(isinstance(summary, str), "invalid summary")
        require(0 < len(normalize(summary)) <= MAX_SUMMARY_CHARS, "invalid summary length")
        require(len(summary) <= MAX_SUMMARY_CHARS, "invalid summary length")
        require(isinstance(labels, list) and bool(labels), "invalid labels")
        require(
            all(isinstance(label, str) and label in LABELS for label in labels), "invalid label"
        )
        require(len(labels) == len(set(labels)), "duplicate label")
        require(
            isinstance(payment, str) and payment in PAYMENT_EVIDENCE, "invalid payment evidence"
        )
        require(type(row["primary"]) is bool, "invalid primary flag")
        require(row["category"] in ("RRM", "MOTION INK"), "invalid category")
        theme = row["theme"]
        require(theme is None or isinstance(theme, str) and 0 < len(theme) <= 80, "invalid theme")
        if "判読不能" in labels:
            require(
                labels == ["判読不能"] and theme is None and payment == "none",
                "unreadable review cannot contain interpreted evidence",
            )
        else:
            require(theme is not None, "interpretable review requires a theme")
        require(
            ("支払理由" in labels) == (payment == "明示的支払理由"),
            "payment reason label and evidence disagree",
        )
        source = (
            f"https://itunes.apple.com/{region}/rss/customerreviews/page=1/"
            f"id={app_id}/sortby=mostrecent/json"
        )
        require(row["source_url"] == source, "source URL does not match app and region")
        key = (app_id, region, row["date"], rating, normalize(summary))
        if key in unique:
            previous = unique[key]
            consistent = set(previous["labels"]) == set(labels) and all(
                previous[field] == row[field]
                for field in ("primary", "category", "theme", "payment_evidence")
            )
            require(consistent, "conflicting duplicate evidence")
            continue
        unique[key] = row
        dates.append(review_date)
    rows = list(unique.values())
    readable = [row for row in rows if "判読不能" not in row["labels"]]
    primary = [row for row in rows if row["primary"]]
    usable = [row for row in primary if "判読不能" not in row["labels"]]
    primary_regions = Counter(row["region"] for row in primary)
    usable_regions = Counter(row["region"] for row in usable)
    by_category = Counter(row["category"] for row in primary)
    by_label = Counter(label for row in usable for label in row["labels"])
    return {
        "mode": "offline_evidence_only",
        "checked_date_jst": checked.isoformat(),
        "input_count": len(reviews),
        "unique_count": len(rows),
        "duplicate_count": len(reviews) - len(rows),
        "primary_count": len(primary),
        "primary_usable_count": len(usable),
        "supplemental_count": len(rows) - len(primary),
        "unreadable_count": len(rows) - len(readable),
        "primary_by_region": {region: primary_regions[region] for region in ("jp", "us")},
        "primary_usable_by_region": {region: usable_regions[region] for region in ("jp", "us")},
        "primary_by_category": dict(sorted(by_category.items())),
        "primary_usable_by_label": dict(sorted(by_label.items())),
        "payment_reason_evidence_count": sum(
            row["payment_evidence"] == "明示的支払理由" for row in usable
        ),
        "purchase_report_without_confirmed_reason_count": sum(
            row["payment_evidence"] == "購入報告のみ・支払理由推定不確か" for row in usable
        ),
        "older_than_365_days_count": sum((checked - day).days > 365 for day in dates),
        "oldest_review_date": min(dates).isoformat() if dates else None,
        "newest_review_date": max(dates).isoformat() if dates else None,
        "limitations": [
            "Only supplied, anonymized summaries were evaluated; sources were not fetched.",
            "Labels and payment evidence come from the input, not independent verification.",
            "Counts describe this sample only; they do not measure demand, sales, or CVR.",
            "Normalized summaries may merge distinct reviews; deduplication is conservative.",
        ],
    }


def unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject contradictory or ambiguous JSON keys rather than silently overwrite."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON object key")
        result[key] = value
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="already anonymized review seed JSON")
    args = parser.parse_args(argv)
    try:
        with args.input.open("rb") as stream:
            payload = stream.read(MAX_BYTES + 1)
        require(len(payload) <= MAX_BYTES, "input size limit exceeded")
        report = build_report(json.loads(payload, object_pairs_hook=unique_json_object))
    except InvalidInput as error:
        print(f"review_report: {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError, RecursionError):
        print("review_report: cannot read valid JSON input", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
