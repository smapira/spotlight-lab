"""T5 local reasoning provider tests: loopback-only privacy-safe transport."""

import json
import urllib.error

import pytest

from spotlight_lab import compiler, reasoning, rewriters

def _fake_urlopen(content, *, model="fake-local", tokens=123):
    calls = []

    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps({
                "model": model,
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": tokens - 20,
                          "completion_tokens": 20,
                          "total_tokens": tokens},
            }).encode("utf-8")

    def urlopen(request, timeout=None):
        calls.append({
            "url": request.full_url,
            "timeout": timeout,
            "headers": dict(request.header_items()),
            "payload": json.loads(request.data.decode("utf-8")),
        })
        return FakeResponse()

    return urlopen, calls


def test_local_provider_loopback_transport_and_analysis():
    request = reasoning.build_reasoning_request(
        round_index=1,
        query_terms=["amber", "invoice"],
        feedback_excerpts=["amber invoice receipt cobalt cobalt"],
        max_terms=3,
    )
    content = json.dumps({
        "concepts": ["cobalt"],
        "ambiguities": ["invoice"],
        "alternative_interpretations": ["receipt"],
        "missed_facets": ["garnet"],
        "proposed_terms": ["cobalt", "receipt"],
    })
    urlopen, calls = _fake_urlopen(content)
    provider = reasoning.LocalReasoningProvider(
        base_url="http://127.0.0.1:8080/v1", model="fake-local",
        timeout_s=5, urlopen=urlopen)
    analysis = provider.analyze(request)
    assert analysis["provider"] == "local"
    assert analysis["model"] == "fake-local"
    assert analysis["real_reasoning"] is True
    assert analysis["tokens"] == 123
    assert analysis["cost"] == 0.0
    assert analysis["malformed"] is False
    assert analysis["concepts"] == ["cobalt"]
    assert analysis["proposed_terms"] == ["cobalt", "receipt"]
    assert analysis["prompt_hash"]
    assert len(calls) == 1
    call = calls[0]
    assert call["url"] == "http://127.0.0.1:8080/v1/chat/completions"
    assert call["timeout"] == 5.0
    messages = call["payload"]["messages"]
    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"
    sent = json.loads(messages[1]["content"])
    assert sent == request
    # Only the ID-free bounded request is sent; no paths or document IDs.
    serialized = json.dumps(call["payload"], ensure_ascii=False)
    assert "relpath" not in serialized and ".txt" not in serialized
    assert "feedback" in sent and "excerpt" in sent["feedback"][0]


def test_local_provider_rejects_non_loopback_and_credentials():
    for url in (
        "http://100.82.6.111:8000/v1",
        "https://example.com/v1",
        "http://user:pass@127.0.0.1:8080/v1",
        "http://127.0.0.1:8080",
    ):
        with pytest.raises(rewriters.LLMUnavailableError):
            reasoning.LocalReasoningProvider(base_url=url)
    # Localhost and ::1 loopback forms are accepted.
    reasoning.LocalReasoningProvider(base_url="http://localhost:8080/v1")
    reasoning.LocalReasoningProvider(base_url="http://[::1]:8080/v1")


def test_local_provider_accepts_bare_term_array_and_bounds_prompt():
    request = reasoning.build_reasoning_request(
        round_index=1, query_terms=["amber"],
        feedback_excerpts=["amber cobalt silver"], max_terms=3)
    urlopen, calls = _fake_urlopen('["cobalt", "silver"]')
    analysis = reasoning.LocalReasoningProvider(
        base_url="http://127.0.0.1:8080/v1", urlopen=urlopen).analyze(request)
    assert analysis["malformed"] is False
    assert analysis["proposed_terms"] == ["cobalt", "silver"]
    system_prompt = calls[0]["payload"]["messages"][0]["content"]
    assert "at most 4" in system_prompt
    assert "120 tokens" in system_prompt
    assert calls[0]["payload"]["max_tokens"] == 512
    response_format = calls[0]["payload"]["response_format"]
    assert response_format["type"] == "json_schema"
    schema = response_format["json_schema"]["schema"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["proposed_terms"]["maxItems"] == 4


def test_local_provider_malformed_and_unavailable():
    request = reasoning.build_reasoning_request(
        round_index=1, query_terms=["amber"],
        feedback_excerpts=["amber cobalt"], max_terms=3)
    urlopen, _ = _fake_urlopen("not a json object")
    analysis = reasoning.LocalReasoningProvider(
        base_url="http://127.0.0.1:8080/v1", urlopen=urlopen).analyze(request)
    assert analysis["malformed"] is True
    assert analysis["concepts"] == []
    assert analysis["tokens"] == 123

    def unavailable(request, timeout=None):
        raise urllib.error.URLError("connection refused")

    with pytest.raises(rewriters.LLMUnavailableError, match="unavailable"):
        reasoning.LocalReasoningProvider(
            base_url="http://127.0.0.1:8080/v1",
            urlopen=unavailable).analyze(request)


def test_local_provider_schema_and_factory(monkeypatch):
    monkeypatch.setenv(reasoning.LOCAL_REASONING_URL_ENV,
                       "http://127.0.0.1:8080/v1")
    monkeypatch.setenv(reasoning.LOCAL_REASONING_MODEL_ENV, "local-test")
    strategy = {
        "schema_version": 1, "source": ["filename"],
        "extractor": "tokens", "max_terms": 2,
        "fields": ["kMDItemFSName"], "operator": "OR",
        "max_queries": 2, "rewriter": "thinkqe",
        "rewriter_params": {"reasoning_provider": "local"},
    }
    normalized = compiler.validate_strategy(strategy)
    assert normalized["rewriter_params"]["reasoning_provider"] == "local"
    provider = reasoning.create_reasoning_provider("local")
    assert isinstance(provider, reasoning.LocalReasoningProvider)
    assert provider.model == "local-test"
    assert provider.real_reasoning is True
    assert reasoning.provider_metadata("local")["real_reasoning"] is True
