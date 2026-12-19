from __future__ import annotations

import json
from datetime import date

import httpx

from landfall.config import Settings
from landfall.github.raw import RawClient
from landfall.llm.ollama import OllamaClient
from landfall.report import run_analysis
from landfall.store.cache import Cache
from landfall.store.db import Database
from tests.helpers import (
    FIXTURES,
    FakeChatModel,
    FixtureServer,
    load_fixture_files,
    make_ai_response,
    make_gate_response,
)

END = date(2026, 12, 18)

VITE_REPO = "vitejs/vite"
WERKZEUG_REPO = "pallets/werkzeug"
VITE_QUOTE = (
    "**Never let an LLM think for you** - only submit contributions "
    "you fully understand and can explain."
)


def _settings() -> Settings:
    return Settings(github_token="test-token", model="fake-model")


def _vite_response() -> str:
    return make_ai_response(
        stance="conditional",
        confidence=0.8,
        quotes=[{"path": "CONTRIBUTING.md", "text": VITE_QUOTE}],
        conditions=["AI tools are welcome only when a human understands the code."],
        one_line="AI tools are welcome only when the contributor understands every line.",
    )


def _vite_gate_response() -> str:
    return make_gate_response(
        gate="none",
        confidence=0.85,
        quotes=[],
        how_to_claim="No claim step is required; open a pull request when ready.",
    )


def test_vite_fixture_returns_human_conditional_stance_with_verbatim_quote(tmp_path):
    server = FixtureServer("vite", VITE_REPO)
    transport = httpx.MockTransport(server.handler)
    fake = FakeChatModel([_vite_response(), _vite_gate_response()])
    cache_path = tmp_path / "cache.json"
    db_path = tmp_path / "cache.db"

    result = run_analysis(
        VITE_REPO,
        out_dir=tmp_path / "reports",
        settings=_settings(),
        cache=Cache(cache_path),
        db=Database(db_path),
        llm=fake,
        transport=transport,
        end_date=END,
    )

    doc = result.document
    meta = json.loads(
        (FIXTURES / "vite" / "meta.json").read_text(encoding="utf-8")
    )
    assert result.exit_code == 0
    assert doc.ai_policy.stance == meta["human_stance"] == "conditional"
    assert doc.ai_policy.source == "model"
    assert doc.ai_policy.confidence == 0.8
    assert doc.ai_policy.needs_review is False
    assert len(doc.ai_policy.quotes) == 1
    quote = doc.ai_policy.quotes[0]
    assert quote.path == meta["evidence_path"] == "CONTRIBUTING.md"
    assert quote.text == meta["evidence_quote"] == VITE_QUOTE

    fixture_text = load_fixture_files("vite")["CONTRIBUTING.md"]
    assert quote.text in fixture_text

    assert doc.claim_gate is not None
    assert doc.claim_gate.gate == "none"
    assert doc.claim_gate.source == "model"
    assert doc.claim_gate.confidence == 0.85
    assert doc.claim_gate.quotes == []
    assert doc.claim_gate.claimed_examples == []
    assert doc.claim_gate.needs_review is False

    assert doc.score.components.ai.present is True
    assert doc.score.components.ai.weight == 15
    assert doc.score.components.ai.value == 0.55
    assert doc.score.components.gate.present is True
    assert doc.score.components.gate.weight == 15
    assert doc.score.components.gate.value == 1.0
    assert doc.score.weight_denominator == 100
    assert doc.degraded is False
    assert doc.degraded_reasons == []
    assert doc.budget.rest_core == 3
    assert doc.budget.rest_search == 1
    assert doc.budget.graphql == 1
    assert doc.budget.cache_hits == 0
    assert len(fake.calls) == 2

    payload = json.loads(result.json_path.read_text(encoding="utf-8"))
    assert payload["ai_policy"]["stance"] == "conditional"
    assert payload["ai_policy"]["source"] == "model"
    assert payload["ai_policy"]["quotes"] == [
        {"path": "CONTRIBUTING.md", "text": VITE_QUOTE}
    ]
    assert payload["claim_gate"]["gate"] == "none"
    assert payload["claim_gate"]["source"] == "model"
    assert payload["claim_gate"]["quotes"] == []
    assert payload["score"]["components"]["ai"] == {
        "weight": 15,
        "value": 0.55,
        "present": True,
    }
    assert payload["score"]["components"]["gate"] == {
        "weight": 15,
        "value": 1.0,
        "present": True,
    }
    assert payload["score"]["weight_denominator"] == 100
    assert payload["degraded"] is False


def test_second_run_reuses_file_blobs_and_llm_cache_without_model_call(tmp_path):
    server = FixtureServer("vite", VITE_REPO)
    transport = httpx.MockTransport(server.handler)
    cache_path = tmp_path / "cache.json"
    db_path = tmp_path / "cache.db"
    out_dir = tmp_path / "reports"

    first_fake = FakeChatModel([_vite_response(), _vite_gate_response()])
    first = run_analysis(
        VITE_REPO,
        out_dir=out_dir,
        settings=_settings(),
        cache=Cache(cache_path),
        db=Database(db_path),
        llm=first_fake,
        transport=transport,
        end_date=END,
    )
    assert len(first_fake.calls) == 2
    raw_after_first = server.counts["raw"]

    second_fake = FakeChatModel([])
    second = run_analysis(
        VITE_REPO,
        out_dir=out_dir,
        settings=_settings(),
        cache=Cache(cache_path),
        db=Database(db_path),
        llm=second_fake,
        transport=transport,
        end_date=END,
    )

    assert second_fake.calls == []
    assert server.counts["raw"] == raw_after_first
    assert second.document.ai_policy == first.document.ai_policy
    assert second.document.claim_gate == first.document.claim_gate
    assert second.document.budget.rest_core == 0
    assert second.document.budget.rest_search == 0
    assert second.document.budget.graphql == 0
    assert second.document.budget.cache_hits >= 9


def test_stopped_ollama_degrades_and_exits_2_but_writes_json(tmp_path):
    server = FixtureServer("vite", VITE_REPO)

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    llm = OllamaClient(
        "http://127.0.0.1:1",
        "fake-model",
        transport=httpx.MockTransport(refused),
    )
    result = run_analysis(
        VITE_REPO,
        out_dir=tmp_path / "reports",
        settings=_settings(),
        cache=Cache(tmp_path / "cache.json"),
        db=Database(tmp_path / "cache.db"),
        llm=llm,
        transport=httpx.MockTransport(server.handler),
        end_date=END,
    )

    doc = result.document
    assert result.exit_code == 2
    assert doc.ai_policy.source == "heuristic"
    assert doc.ai_policy.needs_review is True
    assert doc.claim_gate is not None
    assert doc.claim_gate.gate == "none"
    assert doc.claim_gate.source == "heuristic"
    assert doc.claim_gate.confidence == 0.2
    assert doc.claim_gate.needs_review is True
    assert doc.degraded is True
    assert doc.degraded_reasons == ["model_unavailable"]
    assert doc.score.components.ai.present is True
    assert doc.score.components.gate.present is True
    assert doc.score.weight_denominator == 100
    assert llm.calls == 0

    payload = json.loads(result.json_path.read_text(encoding="utf-8"))
    assert payload["ai_policy"]["source"] == "heuristic"
    assert payload["degraded"] is True
    assert payload["degraded_reasons"] == ["model_unavailable"]


def test_no_llm_uses_heuristic_without_degraded_exit(tmp_path):
    server = FixtureServer("vite", VITE_REPO)
    fake = FakeChatModel([_vite_response()])
    result = run_analysis(
        VITE_REPO,
        out_dir=tmp_path / "reports",
        settings=_settings(),
        cache=Cache(tmp_path / "cache.json"),
        db=Database(tmp_path / "cache.db"),
        llm=fake,
        no_llm=True,
        transport=httpx.MockTransport(server.handler),
        end_date=END,
    )
    doc = result.document
    assert fake.calls == []
    assert doc.ai_policy.source == "heuristic"
    assert doc.ai_policy.needs_review is True
    assert doc.claim_gate is not None
    assert doc.claim_gate.source == "heuristic"
    assert doc.claim_gate.needs_review is True
    assert doc.score.weight_denominator == 100
    assert doc.degraded is False
    assert result.exit_code == 0


def test_werkzeug_fixture_prefilter_skips_ai_model_but_classifies_gate(tmp_path):
    server = FixtureServer("werkzeug", WERKZEUG_REPO)
    fake = FakeChatModel(
        [make_gate_response(gate="none", confidence=0.8, quotes=[])]
    )
    result = run_analysis(
        WERKZEUG_REPO,
        out_dir=tmp_path / "reports",
        settings=_settings(),
        cache=Cache(tmp_path / "cache.json"),
        db=Database(tmp_path / "cache.db"),
        llm=fake,
        transport=httpx.MockTransport(server.handler),
        end_date=END,
    )
    doc = result.document
    meta = json.loads(
        (FIXTURES / "werkzeug" / "meta.json").read_text(encoding="utf-8")
    )
    assert len(fake.calls) == 1
    assert doc.ai_policy.stance == meta["human_stance"] == "unknown"
    assert doc.ai_policy.source == "prefilter"
    assert doc.ai_policy.quotes == []
    assert doc.ai_policy.needs_review is False
    assert doc.ai_policy.one_line == "No stated AI contribution policy was found."
    assert doc.score.components.ai.present is True
    assert doc.score.components.ai.value == 0.6
    assert doc.claim_gate is not None
    assert doc.claim_gate.source == "model"
    assert doc.score.components.gate.present is True
    assert doc.score.weight_denominator == 100
    assert doc.degraded is False
    assert result.exit_code == 0
    assert server.counts["raw"] == 4


def test_raw_client_fetches_raw_host_without_api_budget():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "raw.githubusercontent.com"
        assert request.url.path == "/o/r/abc123/CONTRIBUTING.md"
        return httpx.Response(200, text="hello")

    client = RawClient(transport=httpx.MockTransport(handler))
    assert client.get_file("o/r", "abc123", "CONTRIBUTING.md") == "hello"
    client.close()
