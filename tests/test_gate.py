from __future__ import annotations

import json

import httpx
import pytest
from pydantic import ValidationError

from landfall.analysis.gate import (
    classify_claim_gate,
    discover_issue_template_paths,
    extract_issue_guidance,
    gate_source_texts,
    gather_gate_material,
    render_issue_template,
)
from landfall.analysis.policy import SourceFile
from landfall.github import rest
from landfall.github.client import GitHubClient, Pool
from landfall.github.models import IssueSample, RepoTree
from landfall.llm.heuristic import classify_claim_gate_heuristic
from landfall.llm.ollama import ModelUnavailable
from landfall.llm.prompts import (
    CLAIM_GATE_SYSTEM,
    QUOTE_RETRY_INSTRUCTION,
    REPAIR_INSTRUCTION,
    Excerpt,
    GateMaterial,
    RenderedTemplate,
    build_claim_gate_input,
    format_issue_sample,
)
from landfall.llm.schemas import (
    CLAIM_GATE_SCHEMA,
    DEFAULT_HOW_TO_CLAIM,
    ClaimGateOutput,
    GateQuote,
    truncate_how_to_claim,
    validate_how_to_claim,
)
from landfall.llm.verify import normalize_source, verify_gate_quotes
from landfall.store.db import Database
from tests.helpers import (
    FakeChatModel,
    load_fixture_files,
    load_tree,
    make_gate_response,
    make_issue,
)

CHECKBOX_LABEL = "I am going to work on fixing this issue"
COMMENT_SENTENCE = (
    "To claim an open issue, comment on the issue saying you are working on it "
    "before opening a pull request."
)
INTENT_BODY = (
    "### What happened?\n"
    "The app crashes on start.\n\n"
    "### Contribution intent\n"
    f"- [x] {CHECKBOX_LABEL}\n"
)


def files_for(fixture: str) -> list[SourceFile]:
    return [
        SourceFile(path, content)
        for path, content in load_fixture_files(fixture).items()
    ]


def material_for(
    fixture: str, issues: list[IssueSample] | None = None
) -> GateMaterial:
    return gather_gate_material(files_for(fixture), list(issues or []))


def checkbox_material() -> GateMaterial:
    return material_for(
        "gate_checkbox",
        [
            IssueSample.from_rest(
                make_issue(301, "Crash on start", body=INTENT_BODY)
            )
        ],
    )


def test_discover_issue_template_paths_only_matches_issue_template_blobs():
    tree = RepoTree.model_validate(load_tree("gate_checkbox"))
    assert discover_issue_template_paths(tree) == [
        ".github/ISSUE_TEMPLATE/bug.yml",
        ".github/ISSUE_TEMPLATE/config.yml",
    ]


def test_yaml_issue_form_renders_checkboxes_and_textareas_not_raw_yaml():
    files = load_fixture_files("gate_checkbox")
    rendered = render_issue_template(
        ".github/ISSUE_TEMPLATE/bug.yml",
        files[".github/ISSUE_TEMPLATE/bug.yml"],
    )
    assert rendered is not None
    assert rendered.text.splitlines() == [
        "[textarea] What happened?",
        "[checkbox] Contribution intent",
        f"[checkbox] {CHECKBOX_LABEL}",
        "[checkbox] I have read the contributing guide",
    ]
    assert "attributes:" not in rendered.text
    assert "type:" not in rendered.text
    assert rendered.checkbox_labels == (
        "Contribution intent",
        CHECKBOX_LABEL,
        "I have read the contributing guide",
    )
    assert (
        render_issue_template(
            ".github/ISSUE_TEMPLATE/config.yml",
            files[".github/ISSUE_TEMPLATE/config.yml"],
        )
        is None
    )


def test_markdown_issue_template_stays_as_plain_markdown():
    rendered = render_issue_template(
        ".github/ISSUE_TEMPLATE/bug.md", "---\nname: Bug\n---\n\n- [ ] No\n"
    )
    assert rendered is not None
    assert rendered.text == "---\nname: Bug\n---\n\n- [ ] No"
    assert rendered.checkbox_labels == ()


def test_issue_guidance_extracts_only_issue_relevant_paragraphs():
    vite = extract_issue_guidance(files_for("vite"))
    assert vite
    assert all(excerpt.path == "CONTRIBUTING.md" for excerpt in vite)
    assert any(
        "You do not need to ask for permission to work on an open issue."
        in excerpt.text
        for excerpt in vite
    )
    assert all("AI" not in excerpt.text or "issue" in excerpt.text.lower() for excerpt in vite)

    commented = extract_issue_guidance(files_for("gate_comment"))
    assert [excerpt.text for excerpt in commented] == [COMMENT_SENTENCE]


def test_gate_material_includes_guidance_templates_and_issue_samples():
    issues = [IssueSample.from_rest(make_issue(301, "Crash on start", body=INTENT_BODY, comments=2))]
    material = material_for("gate_checkbox", issues)
    assert [excerpt.path for excerpt in material.guidance] == ["CONTRIBUTING.md"]
    assert [template.path for template in material.templates] == [
        ".github/ISSUE_TEMPLATE/bug.yml"
    ]
    assert material.issues == issues

    prompt = build_claim_gate_input(material)
    assert "=== CONTRIBUTION GUIDANCE ===" in prompt
    assert "=== ISSUE TEMPLATES ===" in prompt
    assert "=== RECENT OPEN ISSUES ===" in prompt
    assert "[checkbox] Contribution intent" in prompt
    assert f"[checkbox] {CHECKBOX_LABEL}" in prompt
    assert "#301 | Crash on start | assignees: none | comments: 2 | body:" in prompt
    assert prompt.endswith("Decide.")


def test_issue_sample_formats_assignees_comments_and_caps_body():
    issue = IssueSample.from_rest(
        make_issue(
            77,
            "A title\nwith whitespace",
            body=("x" * 500) + "\nsecond line",
            assignees=["alice", "bob"],
            comments=3,
        )
    )
    line = format_issue_sample(issue)
    assert line.startswith(
        "#77 | A title with whitespace | assignees: alice, bob | comments: 3 | body: "
    )
    body = line.split(" | body: ", 1)[1]
    assert len(body) == 400
    assert "\n" not in line


def test_gate_material_input_is_capped_at_5000_characters():
    material = GateMaterial(
        guidance=[
            Excerpt("CONTRIBUTING.md", "Claim the issue first. " + ("g" * 4000))
        ],
        templates=[
            RenderedTemplate(".github/ISSUE_TEMPLATE/bug.yml", "t" * 3000)
        ],
        issues=[
            IssueSample(number=1, title="Title", body="b" * 1000)
        ],
    )
    prompt = build_claim_gate_input(material)
    material_text = prompt.split("\n\n", 1)[1].rsplit("\n\nDecide.", 1)[0]
    assert len(material_text) <= 5000
    assert material_text.startswith("=== CONTRIBUTION GUIDANCE ===")


def test_gate_source_texts_combines_multiple_excerpts_from_one_file():
    material = GateMaterial(
        guidance=[
            Excerpt("CONTRIBUTING.md", "First claim instruction."),
            Excerpt("CONTRIBUTING.md", "Comment on the issue to claim it."),
        ]
    )
    sources = gate_source_texts(material)
    assert sources["CONTRIBUTING.md"] == (
        "First claim instruction.\n\nComment on the issue to claim it."
    )
    verification = verify_gate_quotes(
        [
            GateQuote(
                source="CONTRIBUTING.md", text="First claim instruction."
            )
        ],
        sources,
    )
    assert verification.dropped == 0
    assert verification.quotes[0].text == "First claim instruction."


def test_gate_quote_verification_normalises_issue_and_path_sources():
    sources = {
        "#123": "#123 | Crash | assignees: none | comments: 0 | body: It fails",
        "CONTRIBUTING.md": "Comment on the issue to claim it.",
    }
    quotes = [
        GateQuote(source="issue 123", text="Crash"),
        GateQuote(source="Issue #123", text="It fails"),
        GateQuote(source="123", text="#123 | Crash"),
        GateQuote(source="./CONTRIBUTING.md", text="Comment on the issue"),
        GateQuote(source="CONTRIBUTING.md", text="not present"),
    ]
    verification = verify_gate_quotes(quotes, sources)
    assert [quote.source for quote in verification.quotes] == [
        "#123",
        "#123",
        "#123",
        "CONTRIBUTING.md",
    ]
    assert verification.dropped == 1
    assert normalize_source("issue #77") == "#77"
    assert normalize_source("issue 77") == "#77"
    assert normalize_source("77") == "#77"
    assert normalize_source("./CONTRIBUTING.md") == "CONTRIBUTING.md"


def test_checkbox_gate_heuristic_quotes_template_and_names_checkbox():
    material = checkbox_material()
    result = classify_claim_gate_heuristic(material)

    assert result.gate == "checkbox_acknowledgement"
    assert result.confidence == 0.35
    assert result.source == "heuristic"
    assert result.needs_review is True
    assert result.quotes == [
        GateQuote(
            source=".github/ISSUE_TEMPLATE/bug.yml",
            text=CHECKBOX_LABEL,
        )
    ]
    assert CHECKBOX_LABEL in result.quotes[0].text
    assert result.quotes[0].text in material.templates[0].text
    assert CHECKBOX_LABEL in result.how_to_claim
    assert "checkbox" in result.how_to_claim
    assert result.claimed_examples == [301]


def test_markdown_checkbox_intent_template_is_detected_near_checkbox():
    text = (
        "---\nname: Bug report\n---\n\n"
        "**Are you going to work on fixing this?**\n\n"
        "- [ ] Yes\n"
        "- [x] No\n"
    )
    template = render_issue_template(
        ".github/ISSUE_TEMPLATE/bug_report.md", text
    )
    assert template is not None
    material = GateMaterial(templates=[template])
    result = classify_claim_gate_heuristic(material)
    assert result.gate == "checkbox_acknowledgement"
    assert result.quotes[0].source == ".github/ISSUE_TEMPLATE/bug_report.md"
    assert result.quotes[0].text == "Are you going to work on fixing this?"
    assert result.how_to_claim.count("Are you going to work on fixing this?") == 1
    assert "checkbox" in result.how_to_claim


def test_rendered_checkbox_text_is_scanned_without_label_metadata():
    template = RenderedTemplate(
        ".github/ISSUE_TEMPLATE/bug.yml",
        "[checkbox] I intend to fix this issue\n",
    )
    result = classify_claim_gate_heuristic(GateMaterial(templates=[template]))
    assert result.gate == "checkbox_acknowledgement"
    assert result.quotes == [
        GateQuote(
            source=".github/ISSUE_TEMPLATE/bug.yml",
            text="I intend to fix this issue",
        )
    ]
    assert "I intend to fix this issue" in result.how_to_claim


def test_comment_assignment_and_invite_heuristics():
    comment = classify_claim_gate_heuristic(material_for("gate_comment"))
    assert comment.gate == "comment_claim"
    assert comment.confidence == 0.35
    assert comment.source == "heuristic"
    assert comment.needs_review is True
    assert comment.quotes == [
        GateQuote(source="CONTRIBUTING.md", text=COMMENT_SENTENCE)
    ]
    assert comment.how_to_claim == DEFAULT_HOW_TO_CLAIM["comment_claim"]

    assignment = classify_claim_gate_heuristic(
        GateMaterial(
            guidance=[
                Excerpt(
                    "CONTRIBUTING.md",
                    "Please wait until a maintainer assigns the issue to you.",
                )
            ]
        )
    )
    assert assignment.gate == "assignment_required"
    assert assignment.quotes[0].text == (
        "Please wait until a maintainer assigns the issue to you."
    )

    invite = classify_claim_gate_heuristic(
        GateMaterial(
            guidance=[
                Excerpt(
                    "CONTRIBUTING.md",
                    "We only accept pull requests from invited contributors.",
                )
            ]
        )
    )
    assert invite.gate == "maintainer_invite_only"
    assert invite.source == "heuristic"


def test_gate_heuristic_falls_back_to_none_with_low_confidence():
    material = material_for("vite")
    result = classify_claim_gate_heuristic(material)
    assert result.gate == "none"
    assert result.confidence == 0.2
    assert result.source == "heuristic"
    assert result.quotes == []
    assert result.claimed_examples == []
    assert result.needs_review is True


def test_how_to_claim_truncates_at_last_sentence_and_substitutes_defaults():
    long = "First sentence. " + "word " * 30
    assert truncate_how_to_claim(long) == "First sentence."
    assert truncate_how_to_claim("word " * 30) == " ".join(["word"] * 25)
    assert validate_how_to_claim("", "none") == ""
    assert validate_how_to_claim("", "comment_claim") == (
        DEFAULT_HOW_TO_CLAIM["comment_claim"]
    )
    checkbox = validate_how_to_claim(
        "", "checkbox_acknowledgement", checkbox_label=CHECKBOX_LABEL
    )
    assert CHECKBOX_LABEL in checkbox
    assert "checkbox" in checkbox
    assert len(checkbox.split()) <= 25


def test_model_gate_output_is_validated_verified_and_filters_examples(tmp_path):
    material = checkbox_material()
    fake = FakeChatModel(
        [
            make_gate_response(
                gate="checkbox_acknowledgement",
                confidence=0.9,
                quotes=[
                    {
                        "source": ".github/ISSUE_TEMPLATE/bug.yml",
                        "text": CHECKBOX_LABEL,
                    }
                ],
                how_to_claim="Tick the intent checkbox before starting.",
                claimed_examples=[301, 999, 301],
            )
        ]
    )
    db = Database(tmp_path / "cache.db")

    result = classify_claim_gate(material, llm=fake, cache=db)

    assert result.gate == "checkbox_acknowledgement"
    assert result.source == "model"
    assert result.confidence == 0.9
    assert result.needs_review is False
    assert result.quotes == [
        GateQuote(source=".github/ISSUE_TEMPLATE/bug.yml", text=CHECKBOX_LABEL)
    ]
    assert result.claimed_examples == [301]
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["schema"] == CLAIM_GATE_SCHEMA
    assert call["messages"][0] == {"role": "system", "content": CLAIM_GATE_SYSTEM}
    assert call["messages"][1]["role"] == "user"
    assert "=== CONTRIBUTION GUIDANCE ===" in call["messages"][1]["content"]
    assert f"[checkbox] {CHECKBOX_LABEL}" in call["messages"][1]["content"]
    assert "#301 | Crash on start" in call["messages"][1]["content"]
    db.close()


def test_model_gate_empty_how_to_claim_uses_checkbox_label_default(tmp_path):
    material = checkbox_material()
    fake = FakeChatModel(
        [
            make_gate_response(
                gate="checkbox_acknowledgement",
                confidence=0.8,
                quotes=[
                    {
                        "source": ".github/ISSUE_TEMPLATE/bug.yml",
                        "text": CHECKBOX_LABEL,
                    }
                ],
                how_to_claim="",
                claimed_examples=[],
            )
        ]
    )
    result = classify_claim_gate(material, llm=fake)
    assert CHECKBOX_LABEL in result.how_to_claim
    assert "checkbox" in result.how_to_claim


def test_model_gate_partial_quote_drop_downgrades_confidence():
    material = checkbox_material()
    fake = FakeChatModel(
        [
            make_gate_response(
                gate="checkbox_acknowledgement",
                confidence=0.8,
                quotes=[
                    {"source": "CONTRIBUTING.md", "text": "Not in the text."},
                    {
                        "source": ".github/ISSUE_TEMPLATE/bug.yml",
                        "text": CHECKBOX_LABEL,
                    },
                ],
            )
        ]
    )
    result = classify_claim_gate(material, llm=fake)
    assert result.source == "model"
    assert result.confidence == pytest.approx(0.6)
    assert [quote.text for quote in result.quotes] == [CHECKBOX_LABEL]


def test_model_gate_missing_quotes_retries_then_accepts_valid_quote():
    material = checkbox_material()
    fake = FakeChatModel(
        [
            make_gate_response(
                gate="checkbox_acknowledgement",
                confidence=0.9,
                quotes=[{"source": "CONTRIBUTING.md", "text": "Fabricated claim."}],
                how_to_claim="Tick the checkbox.",
            ),
            make_gate_response(
                gate="checkbox_acknowledgement",
                confidence=0.85,
                quotes=[
                    {
                        "source": ".github/ISSUE_TEMPLATE/bug.yml",
                        "text": CHECKBOX_LABEL,
                    }
                ],
                how_to_claim="Tick the intent checkbox.",
            ),
        ]
    )
    result = classify_claim_gate(material, llm=fake)
    assert result.source == "model"
    assert result.confidence == 0.85
    assert len(fake.calls) == 2
    retry_messages = fake.calls[1]["messages"]
    assert retry_messages[-2]["role"] == "assistant"
    assert "Fabricated claim." in retry_messages[-2]["content"]
    assert retry_messages[-1] == {
        "role": "user",
        "content": QUOTE_RETRY_INSTRUCTION,
    }


def test_model_gate_two_fabricated_quotes_fall_back_to_heuristic():
    material = checkbox_material()
    fake = FakeChatModel(
        [
            make_gate_response(
                gate="checkbox_acknowledgement",
                confidence=0.9,
                quotes=[{"source": "CONTRIBUTING.md", "text": "Fake one."}],
            ),
            make_gate_response(
                gate="checkbox_acknowledgement",
                confidence=0.9,
                quotes=[{"source": "CONTRIBUTING.md", "text": "Fake two."}],
            ),
        ]
    )
    result = classify_claim_gate(material, llm=fake)
    assert result.source == "heuristic"
    assert result.gate == "checkbox_acknowledgement"
    assert result.needs_review is True
    assert result.confidence == 0.35
    assert len(fake.calls) == 2


def test_model_gate_malformed_json_twice_repairs_once_then_heuristic():
    material = material_for("gate_comment")
    fake = FakeChatModel(["Not JSON.", "Still not JSON."])
    result = classify_claim_gate(material, llm=fake)
    assert result.source == "heuristic"
    assert result.gate == "comment_claim"
    assert len(fake.calls) == 2
    assert fake.calls[1]["messages"][-2] == {
        "role": "assistant",
        "content": "Not JSON.",
    }
    assert fake.calls[1]["messages"][-1] == {
        "role": "user",
        "content": REPAIR_INSTRUCTION,
    }


def test_model_gate_none_needs_no_quote_and_rejects_unknown_fields():
    material = material_for("gate_comment")
    fake = FakeChatModel(
        [
            make_gate_response(
                gate="none",
                confidence=0.85,
                quotes=[],
                how_to_claim="Open a pull request whenever you are ready.",
            )
        ]
    )
    result = classify_claim_gate(material, llm=fake)
    assert result.gate == "none"
    assert result.source == "model"
    assert result.confidence == 0.85
    assert result.quotes == []
    assert len(fake.calls) == 1
    with pytest.raises(ValidationError):
        ClaimGateOutput.model_validate(
            {
                "gate": "maybe",
                "confidence": 0.5,
                "quotes": [],
                "how_to_claim": "",
                "claimed_examples": [],
            }
        )


def test_model_gate_none_drops_quote_without_downgrading_confidence():
    material = material_for("gate_comment")
    fake = FakeChatModel(
        [
            make_gate_response(
                gate="none",
                confidence=0.85,
                quotes=[{"source": "CONTRIBUTING.md", "text": "Fabricated."}],
                how_to_claim="Open a pull request whenever you are ready.",
            )
        ]
    )
    result = classify_claim_gate(material, llm=fake)
    assert result.source == "model"
    assert result.confidence == 0.85
    assert result.quotes == []
    assert len(fake.calls) == 1


def test_model_gate_unavailable_returns_degraded_heuristic():
    material = checkbox_material()
    fake = FakeChatModel(error=ModelUnavailable("model_unavailable", "stopped"))
    result = classify_claim_gate(material, llm=fake)
    assert result.source == "heuristic"
    assert result.gate == "checkbox_acknowledgement"
    assert result.degraded is True
    assert result.degraded_reason == "model_unavailable"
    assert len(fake.calls) == 1


def test_gate_cache_avoids_second_model_call_and_invalid_outputs_not_cached(tmp_path):
    material = checkbox_material()
    db = Database(tmp_path / "cache.db")
    first_fake = FakeChatModel(
        [
            make_gate_response(
                gate="checkbox_acknowledgement",
                confidence=0.9,
                quotes=[
                    {
                        "source": ".github/ISSUE_TEMPLATE/bug.yml",
                        "text": CHECKBOX_LABEL,
                    }
                ],
                claimed_examples=[301],
            )
        ]
    )
    first = classify_claim_gate(material, llm=first_fake, cache=db)
    second_fake = FakeChatModel([])
    second = classify_claim_gate(material, llm=second_fake, cache=db)
    assert second == first
    assert len(first_fake.calls) == 1
    assert second_fake.calls == []
    assert db.hits == 1

    bad_material = material_for("gate_comment")
    bad_fake = FakeChatModel(["not json", "not json"])
    bad = classify_claim_gate(bad_material, llm=bad_fake, cache=db)
    assert bad.source == "heuristic"
    retry_fake = FakeChatModel(["not json", "not json"])
    retried = classify_claim_gate(bad_material, llm=retry_fake, cache=db)
    assert retried.source == "heuristic"
    assert len(retry_fake.calls) == 2
    db.close()


def test_get_recent_issues_skips_pull_requests_and_limits_samples():
    payload = [
        make_issue(1, "Bug one", body="body"),
        make_issue(2, "PR disguised as issue", is_pr=True),
        "not a dict",
        {"title": "missing number"},
        make_issue(3, "Bug two", body="body", assignees=["alice"], comments=2),
        make_issue(4, "Bug three", body="body"),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/o/r/issues"
        assert request.url.params["state"] == "open"
        assert request.url.params["per_page"] == "20"
        return httpx.Response(200, json=payload)

    client = GitHubClient(
        "test-token", transport=httpx.MockTransport(handler)
    )
    issues = rest.get_recent_issues(client, "o/r", limit=2)
    assert [issue.number for issue in issues] == [1, 3]
    assert all(not hasattr(item, "pull_request") for item in issues)
    assert client.calls[Pool.CORE] == 1
    client.close()


def test_gate_material_does_not_include_pull_request_samples():
    issue = IssueSample.from_rest(make_issue(10, "Bug", body="hello"))
    material = material_for("gate_comment", [issue])
    assert [sample.number for sample in material.issues] == [10]
    assert "pull_request" not in build_claim_gate_input(material)
