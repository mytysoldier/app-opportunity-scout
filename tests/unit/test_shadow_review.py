import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app_opportunity_scout import shadow_review as shadow
from app_opportunity_scout.review_report import InvalidInput


def rows() -> list[dict[str, str]]:
    return [{"id": "r001", "summary_ja": "以前は不便だったが解決した"}]


def labels(**kwargs: Any) -> dict[str, Any]:
    return {
        "predictions": [{"id": "r001", "readable": True, "complaint": True,
                         "request": False, "payment": "none", "conditional_interest": False,
                         **kwargs}]
    }


def fixture_response(**kwargs: Any) -> dict[str, Any]:
    return {
        "status": "completed",
        "usage": {"input_tokens": 1000, "output_tokens": 100},
        "output": [{"type": "message",
                    "content": [{"type": "output_text", "text": json.dumps(labels())}]}],
        **kwargs,
    }


def files(tmp_path: Path) -> list[str]:
    source, reference = tmp_path / "input.json", tmp_path / "reference.json"
    source.write_text(json.dumps(rows()), encoding="utf-8")
    reference.write_text(json.dumps(labels()), encoding="utf-8")
    return [str(source), "--reference", str(reference)]


def test_dry_run_never_accesses_key_or_network(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("dry-run attempted a key lookup or network client")

    args = files(tmp_path)
    monkeypatch.setattr(shadow, "os", SimpleNamespace(environ=SimpleNamespace(get=forbidden)))
    monkeypatch.setattr(shadow, "httpx", SimpleNamespace(Client=forbidden))

    assert shadow.main(args) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["mode"] == "shadow_dry_run"
    assert "以前は不便" not in out


@pytest.mark.parametrize("extra", [["--execute"], ["--execute", "--anonymized"],
                                  ["--execute", "--anonymized", "--max-usd", "0.0001"],
                                  ["--execute", "--anonymized", "--max-usd", "0.16"],
                                  ["--execute", "--anonymized", "--max-usd", "NaN"]])
def test_live_gate_rejects_before_key_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: list[str]
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("invalid opt-in attempted key access")

    args = files(tmp_path)
    monkeypatch.setattr(shadow, "os", SimpleNamespace(environ=SimpleNamespace(get=forbidden)))
    assert shadow.main(args + extra) == 2


@pytest.mark.parametrize("row", [
    {"id": "name", "summary_ja": "要約"},
    {"id": "r001", "summary_ja": "x" * 301},
    {"id": "r001", "summary_ja": "a@example.test"},
    {"id": "r001", "summary_ja": "https://example.test"},
    {"id": "r001", "summary_ja": "要約", "author": "extra"},
])
def test_invalid_rows(row: dict[str, str]) -> None:
    with pytest.raises(InvalidInput):
        shadow.validate_rows([row])


@pytest.mark.parametrize("changed", [
    {"id": "r002"},
    {"readable": 1},
    {"request": 1},
    {"payment": "unknown"},
    {"readable": False},
    {"explanation": "extra"},
])
def test_strict_prediction_validation(changed: dict[str, Any]) -> None:
    with pytest.raises(InvalidInput):
        shadow.validate_predictions(labels(**changed), {"r001"})


def test_unreadable_has_no_guessed_information() -> None:
    data = labels(readable=False, payment="unknown", complaint=None,
                  request=None, conditional_interest=None)

    assert shadow.validate_predictions(data, {"r001"})["r001"]["request"] is None


def test_comparison_reports_ids_and_field_names_only() -> None:
    reference = shadow.validate_predictions(labels(), {"r001"})
    predicted = shadow.validate_predictions(labels(request=True), {"r001"})

    report = shadow.compare(reference, predicted)
    assert report["exact_agreement_count"] == 0
    assert report["disagreements"] == [{"id": "r001", "fields": ["request"]}]


def test_one_mock_request_has_no_reference_or_tools() -> None:
    request = shadow.build_request(rows())
    upper, estimate = shadow.estimate_request(request)
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        payload = json.loads(req.content)
        assert str(req.url) == shadow.ENDPOINT
        assert req.method == "POST"
        assert payload["store"] is False
        assert payload["max_output_tokens"] == shadow.MAX_OUTPUT_TOKENS
        assert payload["text"]["format"]["strict"] is True
        assert "tools" not in payload
        assert json.loads(payload["input"][1]["content"]) == rows()
        assert len(payload["input"]) == 2
        return httpx.Response(200, json=fixture_response())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result, usage, cost = shadow.request_once(client, "mock-only", request, upper, estimate)

    assert len(calls) == 1
    assert shadow.validate_predictions(result, {"r001"})["r001"]["complaint"] is True
    assert usage == {"input_tokens": 1000, "output_tokens": 100}
    assert cost == Decimal("0.0015")


@pytest.mark.parametrize("status", [301, 429, 500])
def test_http_failure_no_redirect_retry_or_error_content(status: int) -> None:
    request = shadow.build_request(rows())
    upper, estimate = shadow.estimate_request(request)
    calls: list[httpx.URL] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url)
        return httpx.Response(
            status, text="private response", headers={"Location": "https://x.test"}
        )

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        with pytest.raises(InvalidInput, match="classification request unsuccessful"):
            shadow.request_once(client, "mock-only", request, upper, estimate)
    assert len(calls) == 1


@pytest.mark.parametrize("response", [
    fixture_response(status="incomplete"),
    fixture_response(usage={"input_tokens": 10**9, "output_tokens": 100}),
    fixture_response(usage={"input_tokens": 100, "output_tokens": 4001}),
    fixture_response(output=[{"type": "message", "content": [{"type": "refusal"}]}]),
    fixture_response(output=[{"type": "tool_call"}]),
])
def test_failed_or_overlimit_response_is_rejected(response: dict[str, Any]) -> None:
    request = shadow.build_request(rows())
    upper, estimate = shadow.estimate_request(request)

    with httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json=response)
    )) as client:
        with pytest.raises(InvalidInput):
            shadow.request_once(client, "mock-only", request, upper, estimate)
