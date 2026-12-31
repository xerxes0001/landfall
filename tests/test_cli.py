from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from typer.testing import CliRunner

from landfall.cli import app


def test_no_token_exits_1_and_prints_token_url(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    result = CliRunner().invoke(app, ["analyse", "o/r"])

    output = result.output
    stderr = getattr(result, "stderr", "")
    if stderr:
        output += stderr

    assert result.exit_code == 1
    assert "https://github.com/settings/tokens?type=beta" in output


def _component(weight: int, present: bool) -> SimpleNamespace:
    return SimpleNamespace(weight=weight, present=present)


def _fake_result(exit_code: int = 0, *, include_json: bool = False):
    document = SimpleNamespace(
        newcomer_acceptance=None,
        degraded_reasons=[],
        repo=SimpleNamespace(full_name="o/r", stars=1234),
        window=SimpleNamespace(
            requested_days=90, effective_days=90, truncated=False
        ),
        newcomers=SimpleNamespace(
            is_estimate=False,
            newcomer_share=0.1,
            newcomer_landings=2,
            total_merged_prs=20,
            bot_prs_excluded=1,
        ),
        latency=SimpleNamespace(
            median_days=2.5, p90_days=10.0, sample_size=2
        ),
        ai_policy=SimpleNamespace(
            stance="conditional",
            confidence=0.8,
            source="model",
            one_line="AI use is permitted only under the stated conditions.",
            quotes=[SimpleNamespace(path="CONTRIBUTING.md")],
            needs_review=False,
        ),
        claim_gate=SimpleNamespace(
            gate="comment_claim",
            confidence=0.7,
            source="model",
            how_to_claim="Comment on the issue to claim it before opening a pull request.",
            quotes=[SimpleNamespace(source="CONTRIBUTING.md")],
            needs_review=False,
        ),
        score=SimpleNamespace(
            total=50,
            verdict="long_shot",
            confidence="medium",
            components=SimpleNamespace(
                newcomer=_component(45, True),
                latency=_component(25, True),
                gate=_component(15, True),
                ai=_component(15, True),
            ),
            weight_denominator=100,
            why="Two first-time authors landed in 90 days at a 2.5-day median.",
        ),
        budget=SimpleNamespace(
            rest_core=2, rest_search=1, graphql=1, cache_hits=0
        ),
        degraded=exit_code == 2,
    )
    if include_json:
        document.model_dump_json = lambda indent=2: json.dumps(
            {"degraded": document.degraded, "exit_code": exit_code}, indent=indent
        )
    return SimpleNamespace(
        document=document,
        json_path=Path("reports/o__r.json"),
        elapsed_seconds=1.2,
        exit_code=exit_code,
    )


def test_cli_wires_no_llm_and_model_and_prints_ai_policy(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    captured = {}

    def fake_run_analysis(repo, **kwargs):
        captured["repo"] = repo
        captured.update(kwargs)
        return _fake_result()

    monkeypatch.setattr("landfall.cli.run_analysis", fake_run_analysis)

    result = CliRunner().invoke(
        app, ["analyse", "o/r", "--no-llm", "--model", "custom-model"]
    )

    assert result.exit_code == 0
    assert captured["repo"] == "o/r"
    assert captured["no_llm"] is True
    assert captured["acceptance"] is False
    assert captured["model"] == "custom-model"
    assert "(estimate)" not in result.output
    assert "AI policy" in result.output
    assert "conditional (0.80)" in result.output
    assert "from CONTRIBUTING.md" in result.output
    assert "claim gate          comment_claim (0.70)" in result.output
    assert "Comment on the issue to claim it before opening a pull request." in result.output
    assert "weight denominator 100 of 100" in result.output


def test_cli_json_stdout_on_degraded_run_prints_json_and_exits_2(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setattr(
        "landfall.cli.run_analysis",
        lambda repo, **kwargs: _fake_result(exit_code=2, include_json=True),
    )

    result = CliRunner().invoke(app, ["analyse", "o/r", "--json-stdout"])

    assert result.exit_code == 2
    payload = json.loads(result.output)
    assert payload["degraded"] is True
    assert "AI policy" not in result.output
