from __future__ import annotations

import json
import time

import httpx

from landfall.analysis.policy import classify_ai_policy
from landfall.llm.ollama import OPTIONS, OllamaClient
from landfall.llm.prompts import Excerpt
from landfall.llm.schemas import AI_POLICY_SCHEMA
from tests.test_policy import VITE_QUOTE, vite_excerpts, vite_valid_response


def _chat_body(request: httpx.Request) -> dict:
    return json.loads(request.content.decode("utf-8"))


def test_ollama_valid_response_transport_payload_and_health_check():
    excerpts = vite_excerpts()
    seen: list[httpx.Request] = []
    posts: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "GET" and request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "fake-model"}]})
        if request.method == "POST" and request.url.path == "/api/chat":
            posts.append(_chat_body(request))
            return httpx.Response(
                200,
                json={
                    "model": "fake-model",
                    "message": {"role": "assistant", "content": vite_valid_response()},
                    "done": True,
                },
            )
        raise AssertionError(f"unexpected {request.method} {request.url}")

    client = OllamaClient(
        "http://ollama.test",
        "fake-model",
        transport=httpx.MockTransport(handler),
    )
    result = classify_ai_policy(excerpts, llm=client)

    assert result.source == "model"
    assert result.stance == "conditional"
    assert [quote.text for quote in result.quotes] == [VITE_QUOTE]
    assert client.calls == 1
    assert client.health_calls == 1
    assert len(posts) == 1

    body = posts[0]
    assert body["model"] == "fake-model"
    assert body["stream"] is False
    assert body["format"] == AI_POLICY_SCHEMA
    assert body["options"] == OPTIONS
    assert body["options"] == {
        "temperature": 0,
        "seed": 42,
        "num_ctx": 8192,
        "num_predict": 700,
    }
    assert [message["role"] for message in body["messages"]] == ["system", "user"]
    assert "=== FILE: CONTRIBUTING.md ===" in body["messages"][1]["content"]
    assert seen[0].method == "GET"
    assert str(seen[0].url) == "http://ollama.test/api/tags"


def test_health_check_is_cached_for_the_client_instance():
    excerpts = vite_excerpts()
    counts = {"tags": 0, "chat": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            counts["tags"] += 1
            return httpx.Response(200, json={"models": []})
        counts["chat"] += 1
        return httpx.Response(
            200,
            json={"message": {"content": vite_valid_response()}},
        )

    client = OllamaClient(
        "http://ollama.test",
        "fake-model",
        transport=httpx.MockTransport(handler),
    )
    first = classify_ai_policy(excerpts, llm=client)
    second = classify_ai_policy(excerpts, llm=client)

    assert first.source == second.source == "model"
    assert counts == {"tags": 1, "chat": 2}
    assert client.health_calls == 1


def test_malformed_json_twice_falls_back_to_heuristic_under_ten_seconds():
    excerpts = vite_excerpts()
    posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        posts += 1
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": "Sure! This project probably allows AI tools.",
                }
            },
        )

    client = OllamaClient(
        "http://ollama.test",
        "fake-model",
        transport=httpx.MockTransport(handler),
    )
    started = time.monotonic()
    result = classify_ai_policy(excerpts, llm=client)
    elapsed = time.monotonic() - started

    assert result.source == "heuristic"
    assert result.needs_review is True
    assert posts == 2
    assert elapsed < 10.0


def test_connection_refused_on_health_check_degraded_immediately_no_chat():
    excerpts = vite_excerpts()
    counts = {"tags": 0, "chat": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            counts["tags"] += 1
            raise httpx.ConnectError("connection refused", request=request)
        counts["chat"] += 1
        raise AssertionError("chat must not be called when health fails")

    client = OllamaClient(
        "http://127.0.0.1:1",
        "fake-model",
        transport=httpx.MockTransport(handler),
    )
    result = classify_ai_policy(excerpts, llm=client)

    assert result.source == "heuristic"
    assert result.degraded is True
    assert result.degraded_reason == "model_unavailable"
    assert result.needs_review is True
    assert counts == {"tags": 1, "chat": 0}
    assert client.calls == 0
    assert client.retries == 0


def test_failed_health_check_is_cached_between_classifications():
    excerpts = vite_excerpts()
    tags = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal tags
        tags += 1
        raise httpx.ConnectError("connection refused", request=request)

    client = OllamaClient(
        "http://127.0.0.1:1",
        "fake-model",
        transport=httpx.MockTransport(handler),
    )
    first = classify_ai_policy(excerpts, llm=client)
    second = classify_ai_policy(excerpts, llm=client)

    assert first.degraded is True
    assert second.degraded is True
    assert tags == 1
    assert client.calls == 0


def test_connection_refused_on_chat_has_no_retry():
    excerpts = vite_excerpts()
    posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        posts += 1
        raise httpx.ConnectError("connection refused", request=request)

    client = OllamaClient(
        "http://ollama.test",
        "fake-model",
        transport=httpx.MockTransport(handler),
    )
    result = classify_ai_policy(excerpts, llm=client)

    assert result.source == "heuristic"
    assert result.degraded is True
    assert posts == 1
    assert client.calls == 1
    assert client.retries == 0


def test_timeout_retries_once_on_network_error_then_succeeds():
    excerpts = vite_excerpts()
    posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        posts += 1
        if posts == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(
            200,
            json={"message": {"content": vite_valid_response()}},
        )

    client = OllamaClient(
        "http://ollama.test",
        "fake-model",
        transport=httpx.MockTransport(handler),
    )
    result = classify_ai_policy(excerpts, llm=client)

    assert result.source == "model"
    assert posts == 2
    assert client.calls == 2
    assert client.retries == 1


def test_timeout_twice_degrades_to_heuristic():
    excerpts = vite_excerpts()
    posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        posts += 1
        raise httpx.ReadTimeout("timed out", request=request)

    client = OllamaClient(
        "http://ollama.test",
        "fake-model",
        transport=httpx.MockTransport(handler),
    )
    result = classify_ai_policy(excerpts, llm=client)

    assert result.source == "heuristic"
    assert result.degraded is True
    assert posts == 2


def test_http_error_from_ollama_degrades_without_retry():
    excerpts = vite_excerpts()
    posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        posts += 1
        return httpx.Response(500, text="model crashed")

    client = OllamaClient(
        "http://ollama.test",
        "fake-model",
        transport=httpx.MockTransport(handler),
    )
    result = classify_ai_policy(excerpts, llm=client)

    assert result.source == "heuristic"
    assert result.degraded is True
    assert posts == 1


def test_prefilter_never_touches_ollama_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no HTTP request should be made")

    client = OllamaClient(
        "http://ollama.test",
        "fake-model",
        transport=httpx.MockTransport(handler),
    )
    result = classify_ai_policy(
        [Excerpt("README.md", "Open a discussion first.")], llm=client
    )
    assert result.source == "prefilter"
    assert client.health_calls == 0
    assert client.calls == 0
