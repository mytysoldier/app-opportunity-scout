import json
import signal
import ssl
import time
import urllib.request
from decimal import Decimal
from email.message import Message
from http.client import BadStatusLine, IncompleteRead
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, Mock
from urllib.response import addinfourl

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
    monkeypatch.setattr(shadow, "build_managed_opener", forbidden)

    assert shadow.main(args) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["mode"] == "shadow_dry_run"
    assert "以前は不便" not in out


@pytest.mark.parametrize("extra", [["--execute"], ["--execute", "--anonymized"],
                                  ["--execute", "--anonymized", "--max-usd", "0.15"],
                                  ["--execute", "--anonymized", "--max-usd", "0.0001",
                                   "--managed-network"],
                                  ["--execute", "--anonymized", "--max-usd", "0.16",
                                   "--managed-network"],
                                  ["--execute", "--anonymized", "--max-usd", "NaN",
                                   "--managed-network"]])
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


class FakeResponse(BytesIO):
    def __init__(self, status: int, payload: bytes) -> None:
        super().__init__(payload)
        self.status = status


def fake_response(**kwargs: Any) -> FakeResponse:
    return FakeResponse(200, json.dumps(fixture_response(**kwargs)).encode())


def test_one_mock_request_has_no_reference_or_tools() -> None:
    request = shadow.build_request(rows())
    upper, estimate = shadow.estimate_request(request)
    calls: list[urllib.request.Request] = []

    def handler(req: urllib.request.Request, timeout: int) -> FakeResponse:
        calls.append(req)
        assert timeout == shadow.SOCKET_TIMEOUT
        assert isinstance(req.data, bytes)
        payload = json.loads(req.data)
        assert req.full_url == shadow.ENDPOINT
        assert req.get_method() == "POST"
        assert req.get_header("Authorization") == "Bearer mock-placeholder"
        assert payload["store"] is False
        assert payload["max_output_tokens"] == shadow.MAX_OUTPUT_TOKENS
        assert payload["text"]["format"]["strict"] is True
        assert "tools" not in payload
        assert json.loads(payload["input"][1]["content"]) == rows()
        assert len(payload["input"]) == 2
        return fake_response()

    opener = Mock()
    opener.open.side_effect = handler
    result, usage, cost = shadow.request_once(
        opener, "mock-placeholder", request, upper, estimate
    )

    assert len(calls) == 1
    assert shadow.validate_predictions(result, {"r001"})["r001"]["complaint"] is True
    assert usage == {"input_tokens": 1000, "output_tokens": 100}
    assert cost == Decimal("0.0015")


@pytest.mark.parametrize("status", [301, 429, 500])
def test_http_failure_no_redirect_retry_or_error_content(status: int) -> None:
    request = shadow.build_request(rows())
    upper, estimate = shadow.estimate_request(request)
    opener = Mock()
    opener.open.return_value = FakeResponse(status, b"private response")

    with pytest.raises(InvalidInput, match="classification request unsuccessful"):
        shadow.request_once(opener, "mock-only", request, upper, estimate)

    opener.open.assert_called_once()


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
    opener = Mock()
    opener.open.return_value = FakeResponse(200, json.dumps(response).encode())

    with pytest.raises(InvalidInput):
        shadow.request_once(opener, "mock-only", request, upper, estimate)


def test_explicit_managed_proxy_and_tls(monkeypatch: pytest.MonkeyPatch) -> None:
    proxy = "http://managed-proxy.example:8080"
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {"https": proxy})
    monkeypatch.setattr(urllib.request, "proxy_bypass", lambda _: False)

    opener = shadow.build_managed_opener(proxy)

    handlers = getattr(opener, "handlers")
    assert any(isinstance(handler, shadow.NoRedirect) for handler in handlers)
    proxy_handler = next(h for h in handlers if isinstance(h, urllib.request.ProxyHandler))
    assert getattr(proxy_handler, "proxies") == {"https": proxy}
    https_handler = next(h for h in handlers if isinstance(h, urllib.request.HTTPSHandler))
    context = getattr(https_handler, "_context")
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


@pytest.mark.parametrize("proxies, trusted, bypass", [
    ({"https": "http://other.example:8080"}, None, False),
    ({"https": "http://other.example:8080"}, "http://managed.example:8080", False),
    ({"https": "http://managed.example:8080"}, "http://managed.example:8080", True),
    ({"https": "http://user:secret@managed.example:8080"},
     "http://user:secret@managed.example:8080", False),
    ({"all": "socks5://other.example:8080"}, None, False),
    ({}, "http://managed.example:8080", False),
])
def test_unknown_or_bypassed_proxy_fails_closed(
    monkeypatch: pytest.MonkeyPatch, proxies: dict[str, str], trusted: str | None, bypass: bool
) -> None:
    monkeypatch.setattr(urllib.request, "getproxies", lambda: proxies)
    monkeypatch.setattr(urllib.request, "proxy_bypass", lambda _: bypass)

    with pytest.raises(InvalidInput):
        shadow.build_managed_opener(trusted)


def test_attested_transparent_managed_egress(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})

    opener = shadow.build_managed_opener(None)

    assert not any(isinstance(h, urllib.request.ProxyHandler) for h in getattr(opener, "handlers"))
    assert any(isinstance(h, shadow.NoRedirect) for h in getattr(opener, "handlers"))


def test_total_request_deadline_interrupts_slow_response() -> None:
    previous = signal.getsignal(signal.SIGALRM)

    with pytest.raises(InvalidInput, match="total deadline"):
        with shadow.total_deadline(0.02):
            time.sleep(1)

    assert signal.getsignal(signal.SIGALRM) == previous
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)


def test_managed_execution_uses_only_explicit_shadow_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[str] = []

    def get_key(name: str) -> str:
        seen.append(name)
        return "simulated-placeholder"

    def handler(req: urllib.request.Request, timeout: int) -> FakeResponse:
        assert req.get_header("Authorization") == "Bearer simulated-placeholder"
        return fake_response()

    opener = Mock()
    opener.open.side_effect = handler
    monkeypatch.setattr(shadow, "os", SimpleNamespace(environ=SimpleNamespace(get=get_key)))
    monkeypatch.setattr(shadow, "build_managed_opener", lambda _: opener)
    args = files(tmp_path)

    assert shadow.main(args + [
        "--execute", "--managed-network", "--anonymized", "--max-usd", "0.15",
    ]) == 0

    assert seen == [shadow.KEY_ENV]
    out = capsys.readouterr().out
    assert "simulated-placeholder" not in out
    assert json.loads(out)["exact_agreement_count"] == 1
    opener.open.assert_called_once()


def test_real_urllib_redirect_handler_rejects_redirect_without_network() -> None:
    calls: list[str] = []

    class FakeHTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req: urllib.request.Request) -> Any:
            calls.append(req.full_url)
            headers = Message()
            headers["Location"] = "https://unapproved.example/test"
            response = addinfourl(BytesIO(b"private"), headers, req.full_url, 302)
            setattr(response, "msg", "Found")
            return response

    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), FakeHTTPSHandler(), shadow.NoRedirect()
    )
    request = shadow.build_request(rows())
    upper, estimate = shadow.estimate_request(request)

    with pytest.raises(InvalidInput, match="classification request or result failed"):
        shadow.request_once(opener, "mock-only", request, upper, estimate)

    assert calls == [shadow.ENDPOINT]


@pytest.mark.parametrize(
    "error", [BadStatusLine("private status"), IncompleteRead(b"private body")]
)
def test_protocol_error_is_sanitized(error: Exception) -> None:
    request = shadow.build_request(rows())
    upper, estimate = shadow.estimate_request(request)
    opener = Mock()
    if isinstance(error, BadStatusLine):
        opener.open.side_effect = error
    else:
        response = Mock()
        response.status = 200
        response.read.side_effect = error
        context = MagicMock()
        context.__enter__.return_value = response
        opener.open.return_value = context

    with pytest.raises(InvalidInput, match="^classification request or result failed$") as raised:
        shadow.request_once(opener, "mock-only", request, upper, estimate)

    assert "private" not in str(raised.value)
    opener.open.assert_called_once()
