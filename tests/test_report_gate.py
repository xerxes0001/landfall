from __future__ import annotations

import json
from datetime import date

import httpx

from landfall.config import Settings
from landfall.llm.prompts import CLAIM_GATE_SYSTEM
from landfall.report import run_analysis
from landfall.store.cache import Cache
from landfall.store.db import Database
from tests.helpers import (
    FakeChatModel,
    FixtureServer,
    make_gate_response,
    make_issue,
)

END = date(2026, 12, 18)
CHECKBOX_REPO = "example/checkbox"
COMMENT_REPO = "example/comment"
CHECKBOX_LABEL = "I am going to work on fixing this issue"
COMMENT_QUOTE = "comment on the issue saying you are working on it"
INTENT_BODY = (
    "### What happened?\n"
    "The app crashes on start.\n\n"
    "### Contribution intent\n"
    f"- [x] {CHECKBOX_LABEL}\n"
)


def _settings() -> Settings:
    return Settings(github_token="test-token", model="fake-model")


def test_checkbox_fixture_report_uses_heuristic_and_names_checkbox(tmp_path):
    server = FixtureServer(
        "gate_checkbox",
        CHECKBOX_REPO,
        issues=[
            make_issue(302, "PR that must be filtered", is_pr=True),
            make_issue(301, "Crash on start", body=INTENT_BODY, comments=0),
        ],
    )
    result = run_analysis(
        CHECKBOX_REPO,
        out_dir=tmp_path / "reports",
        settings=_settings(),
        cache=Cache(tmp_path / "cache.json"),
        db=Database(tmp_path / "cache.db"),
        no_llm=True,
        transport=httpx.MockTransport(server.handler),
        end_date=END,
    )

    doc = result.document
    assert result.exit_code == 0
    assert doc.degraded is False
    assert doc.ai_policy.stance == "unknown"
    assert doc.ai_policy.source == "prefilter"
    assert doc.claim_gate is not None
    assert doc.claim_gate.gate == "checkbox_acknowledgement"
    assert doc.claim_gate.source == "heuristic"
    assert doc.claim_gate.confidence == 0.35
    assert doc.claim_gate.needs_review is True
    assert doc.claim_gate.quotes[0].source == ".github/ISSUE_TEMPLATE/bug.yml"
    assert doc.claim_gate.quotes[0].text == CHECKBOX_LABEL
    assert CHECKBOX_LABEL in doc.claim_gate.how_to_claim
    assert "checkbox" in doc.claim_gate.how_to_claim
    assert doc.claim_gate.claimed_examples == [301]
    assert doc.score.components.gate.present is True
    assert doc.score.components.gate.value == 0.7
    assert doc.score.components.gate.weight == 15
    assert doc.score.weight_denominator == 100
    assert server.counts["issues"] == 1
    assert doc.budget.rest_core == 3

    payload = json.loads(result.json_path.read_text(encoding="utf-8"))
    assert payload["claim_gate"]["gate"] == "checkbox_acknowledgement"
    assert payload["claim_gate"]["quotes"] == [
        {
            "source": ".github/ISSUE_TEMPLATE/bug.yml",
            "text": CHECKBOX_LABEL,
        }
    ]
    assert payload["claim_gate"]["claimed_examples"] == [301]
    assert payload["claim_gate"]["needs_review"] is True


def test_comment_claim_fixture_model_response_is_verified_and_filtered(tmp_path):
    server = FixtureServer(
        "gate_comment",
        COMMENT_REPO,
        issues=[
            make_issue(501, "Broken parser", body="The parser rejects valid input."),
        ],
    )
    fake = FakeChatModel(
        [
            make_gate_response(
                gate="comment_claim",
                confidence=0.8,
                quotes=[
                    {"source": "CONTRIBUTING.md", "text": COMMENT_QUOTE},
                    {"source": "CONTRIBUTING.md", "text": "Not in file."},
                ],
                how_to_claim="Comment on the issue to claim it, then open a pull request.",
                claimed_examples=[501, 999],
            )
        ]
    )
    result = run_analysis(
        COMMENT_REPO,
        out_dir=tmp_path / "reports",
        settings=_settings(),
        cache=Cache(tmp_path / "cache.json"),
        db=Database(tmp_path / "cache.db"),
        llm=fake,
        transport=httpx.MockTransport(server.handler),
        end_date=END,
    )

    doc = result.document
    assert result.exit_code == 0
    assert doc.ai_policy.source == "prefilter"
    assert doc.claim_gate is not None
    assert doc.claim_gate.gate == "comment_claim"
    assert doc.claim_gate.source == "model"
    assert doc.claim_gate.confidence == 0.6
    assert doc.claim_gate.needs_review is False
    assert [quote.text for quote in doc.claim_gate.quotes] == [COMMENT_QUOTE]
    assert doc.claim_gate.claimed_examples == [501]
    assert doc.score.components.gate.value == 0.55
    assert doc.score.weight_denominator == 100
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["messages"][0] == {
        "role": "system",
        "content": CLAIM_GATE_SYSTEM,
    }
    assert "=== CONTRIBUTION GUIDANCE ===" in call["messages"][1]["content"]
    assert "comment on the issue saying you are working on it" in call["messages"][1]["content"]
    assert "#501 | Broken parser" in call["messages"][1]["content"]


def test_issue_fetch_failure_drops_gate_signal_and_exits_2(tmp_path):
    server = FixtureServer("gate_comment", COMMENT_REPO)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/repos/{COMMENT_REPO}/issues":
            return httpx.Response(403, json={"message": "Forbidden"})
        return server.handler(request)

    result = run_analysis(
        COMMENT_REPO,
        out_dir=tmp_path / "reports",
        settings=_settings(),
        cache=Cache(tmp_path / "cache.json"),
        db=Database(tmp_path / "cache.db"),
        no_llm=True,
        transport=httpx.MockTransport(handler),
        end_date=END,
    )

    doc = result.document
    assert result.exit_code == 2
    assert doc.claim_gate is None
    assert doc.degraded is True
    assert doc.degraded_reasons == ["issues_unavailable"]
    assert doc.score.components.gate.present is False
    assert doc.score.weight_denominator == 85
    payload = json.loads(result.json_path.read_text(encoding="utf-8"))
    assert payload["claim_gate"] is None
    assert payload["degraded"] is True
    assert payload["degraded_reasons"] == ["issues_unavailable"]
    assert payload["score"]["weight_denominator"] == 85
