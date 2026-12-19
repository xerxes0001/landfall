from __future__ import annotations

import json

from landfall.analysis.policy import (
    CANDIDATE_PATHS,
    SourceFile,
    classify_ai_policy,
    discover_candidate_paths,
    llm_input_sha,
    select_excerpts,
)
from landfall.github.models import RepoTree
from landfall.llm.ollama import ModelUnavailable
from landfall.llm.prompts import (
    AI_POLICY_SYSTEM,
    PROMPT_VERSION,
    QUOTE_RETRY_INSTRUCTION,
    REPAIR_INSTRUCTION,
    TASK,
    Excerpt,
    build_ai_policy_input,
)
from landfall.llm.schemas import AI_POLICY_SCHEMA, DEFAULT_ONE_LINE
from landfall.store.db import Database
from tests.helpers import (
    FakeChatModel,
    load_fixture_files,
    load_tree,
    make_ai_response,
)

VITE_QUOTE = (
    "**Never let an LLM think for you** - only submit contributions "
    "you fully understand and can explain."
)
SECOND_FABRICATED = "All AI pull requests will be closed automatically."


def vite_excerpts() -> list[Excerpt]:
    files = load_fixture_files("vite")
    return select_excerpts(
        [SourceFile(path, content) for path, content in files.items()]
    )


def vite_valid_response() -> str:
    return make_ai_response(
        stance="conditional",
        confidence=0.8,
        quotes=[{"path": "CONTRIBUTING.md", "text": VITE_QUOTE}],
        conditions=["A human must understand every submitted line."],
        one_line="AI tools are welcome only when the contributor understands every line.",
    )


def test_discover_candidate_paths_from_recorded_vite_tree():
    tree = RepoTree.model_validate(load_tree("vite"))
    paths = discover_candidate_paths(tree)
    assert paths == [
        "CONTRIBUTING.md",
        ".github/PULL_REQUEST_TEMPLATE.md",
        ".github/ISSUE_TEMPLATE/bug_report.yml",
        ".github/ISSUE_TEMPLATE/config.yml",
        ".github/ISSUE_TEMPLATE/docs.yml",
        ".github/ISSUE_TEMPLATE/feature_request.yml",
    ]


def test_discover_candidate_paths_from_recorded_werkzeug_tree():
    tree = RepoTree.model_validate(load_tree("werkzeug"))
    paths = discover_candidate_paths(tree)
    assert set(paths) == {
        ".github/ISSUE_TEMPLATE/bug-report.md",
        ".github/ISSUE_TEMPLATE/config.yml",
        ".github/ISSUE_TEMPLATE/feature-request.md",
        ".github/pull_request_template.md",
    }
    assert ".github/ISSUE_TEMPLATE/feature_request.yml" not in paths


def test_discover_candidate_paths_includes_policy_basenames_anywhere():
    tree = RepoTree.model_validate(
        {
            "sha": "root",
            "tree": [
                {"path": ".github/AI_POLICY.md", "type": "blob", "sha": "1"},
                {"path": "docs/llm-usage-policy.md", "type": "blob", "sha": "2"},
                {"path": "docs/genai_policy.txt", "type": "blob", "sha": "3"},
                {"path": "sub/CONTRIBUTING.md", "type": "blob", "sha": "4"},
                {"path": "docs/code_policy.md", "type": "blob", "sha": "5"},
                {"path": "AGENTS.md", "type": "blob", "sha": "6"},
                {"path": ".github/ISSUE_TEMPLATE/nested/deep.yml", "type": "blob", "sha": "7"},
            ],
        }
    )
    paths = discover_candidate_paths(tree)
    assert "AGENTS.md" in paths
    assert ".github/AI_POLICY.md" in paths
    assert "docs/llm-usage-policy.md" in paths
    assert "docs/genai_policy.txt" in paths
    assert "sub/CONTRIBUTING.md" not in paths
    assert "docs/code_policy.md" not in paths
    assert ".github/ISSUE_TEMPLATE/nested/deep.yml" not in paths
    assert "CONTRIBUTING.md" in CANDIDATE_PATHS


def test_vite_excerpt_selection_focuses_on_ai_clause_and_caps_length():
    files = load_fixture_files("vite")
    excerpts = select_excerpts(
        [SourceFile(path, text) for path, text in files.items()]
    )
    by_path = {excerpt.path: excerpt.text for excerpt in excerpts}
    assert set(by_path) == {"CONTRIBUTING.md", ".github/PULL_REQUEST_TEMPLATE.md"}
    assert sum(len(excerpt.text) for excerpt in excerpts) <= 6000

    contributing = by_path["CONTRIBUTING.md"]
    assert "## AI Policy" in contributing
    assert VITE_QUOTE in contributing
    assert "Maintenance Guidelines" not in contributing

    pr_template = by_path[".github/PULL_REQUEST_TEMPLATE.md"]
    assert "If you have used AI" in pr_template
    assert "Disclose and describe how you have reviewed its code" in pr_template


def test_large_file_keeps_hit_paragraph_two_neighbours_either_side():
    paragraphs = [f"Far paragraph {index}." for index in range(20)]
    paragraphs.insert(10, "AI-generated pull requests are banned here.")
    filler = "\n\n".join(
        paragraph + " " + ("x" * 400) for paragraph in paragraphs
    )
    excerpts = select_excerpts([SourceFile("CONTRIBUTING.md", filler)])
    assert len(excerpts) == 1
    text = excerpts[0].text
    assert "AI-generated pull requests are banned here." in text
    assert "Far paragraph 8." in text
    assert "Far paragraph 11." in text
    assert "Far paragraph 7." not in text
    assert "Far paragraph 12." not in text
    assert len(text) <= 6000


def test_global_excerpt_cap_drops_least_relevant_paragraphs_first():
    first_half = "\n\n".join(
        f"Context paragraph {index} " + ("a" * 500) for index in range(8)
    )
    second_half = "\n\n".join(
        f"Other paragraph {index} " + ("b" * 500) for index in range(4)
    )
    files = [
        SourceFile("CONTRIBUTING.md", first_half + "\n\nAI use is allowed here."),
        SourceFile("AGENTS.md", "AI review is required.\n\n" + second_half),
    ]
    excerpts = select_excerpts(files)
    assert 0 < sum(len(excerpt.text) for excerpt in excerpts) <= 6000
    joined = "\n".join(excerpt.text for excerpt in excerpts)
    assert "AI use is allowed here." in joined
    assert "AI review is required." in joined


def test_single_huge_hit_paragraph_is_hard_capped():
    content = "AI use is allowed here. " + ("x" * 7000)
    excerpts = select_excerpts([SourceFile("CONTRIBUTING.md", content)])
    assert len(excerpts) == 1
    assert excerpts[0].text.startswith("AI use is allowed here.")
    assert len(excerpts[0].text) <= 6000


def test_werkzeug_prefilter_makes_zero_model_calls():
    files = load_fixture_files("werkzeug")
    excerpts = select_excerpts(
        [SourceFile(path, text) for path, text in files.items()]
    )
    assert excerpts == []

    fake = FakeChatModel([vite_valid_response()])
    result = classify_ai_policy(excerpts, llm=fake)
    assert result.stance == "unknown"
    assert result.source == "prefilter"
    assert result.confidence == 0.9
    assert result.quotes == []
    assert result.needs_review is False
    assert fake.calls == []


def test_prefilter_also_ignores_excerpts_without_any_ai_term():
    fake = FakeChatModel([vite_valid_response()])
    result = classify_ai_policy(
        [Excerpt("CONTRIBUTING.md", "Open an issue before a large refactor.")],
        llm=fake,
    )
    assert result.source == "prefilter"
    assert result.stance == "unknown"
    assert fake.calls == []


def test_valid_model_response_is_accepted_with_verified_quote():
    excerpts = vite_excerpts()
    fake = FakeChatModel([vite_valid_response()])
    result = classify_ai_policy(excerpts, llm=fake)

    assert result.stance == "conditional"
    assert result.source == "model"
    assert result.confidence == 0.8
    assert [quote.text for quote in result.quotes] == [VITE_QUOTE]
    assert result.needs_review is False
    assert result.degraded is False
    assert len(fake.calls) == 1

    call = fake.calls[0]
    assert call["schema"] == AI_POLICY_SCHEMA
    assert call["messages"][0] == {
        "role": "system",
        "content": AI_POLICY_SYSTEM,
    }
    assert call["messages"][1]["role"] == "user"
    assert "=== FILE: CONTRIBUTING.md ===" in call["messages"][1]["content"]
    assert call["messages"][1]["content"].endswith("Classify.")


def test_fabricated_quote_is_dropped_retried_and_second_fabrication_forces_heuristic():
    excerpts = vite_excerpts()
    fake = FakeChatModel(
        [
            make_ai_response(
                stance="conditional",
                confidence=0.9,
                quotes=[
                    {
                        "path": "CONTRIBUTING.md",
                        "text": "AI-generated code must be approved by two maintainers.",
                    }
                ],
            ),
            make_ai_response(
                stance="conditional",
                confidence=0.9,
                quotes=[
                    {"path": "CONTRIBUTING.md", "text": SECOND_FABRICATED}
                ],
            ),
            vite_valid_response(),
        ]
    )
    result = classify_ai_policy(excerpts, llm=fake)

    assert result.source == "heuristic"
    assert result.needs_review is True
    assert len(fake.calls) == 2
    retry_messages = fake.calls[1]["messages"]
    assert retry_messages[-2]["role"] == "assistant"
    assert "two maintainers" in retry_messages[-2]["content"]
    assert retry_messages[-1] == {
        "role": "user",
        "content": QUOTE_RETRY_INSTRUCTION,
    }


def test_retry_with_verified_quote_is_accepted():
    excerpts = vite_excerpts()
    fake = FakeChatModel(
        [
            make_ai_response(
                stance="conditional",
                confidence=0.9,
                quotes=[{"path": "CONTRIBUTING.md", "text": SECOND_FABRICATED}],
            ),
            vite_valid_response(),
        ]
    )
    result = classify_ai_policy(excerpts, llm=fake)
    assert result.source == "model"
    assert result.stance == "conditional"
    assert len(fake.calls) == 2


def test_partly_fabricated_quotes_accept_valid_quote_and_downgrade_confidence():
    excerpts = vite_excerpts()
    fake = FakeChatModel(
        [
            make_ai_response(
                stance="conditional",
                confidence=0.8,
                quotes=[
                    {"path": "CONTRIBUTING.md", "text": SECOND_FABRICATED},
                    {"path": "CONTRIBUTING.md", "text": VITE_QUOTE},
                ],
            )
        ]
    )
    result = classify_ai_policy(excerpts, llm=fake)
    assert result.source == "model"
    assert result.confidence == 0.6
    assert [quote.text for quote in result.quotes] == [VITE_QUOTE]


def test_confidence_floor_after_quote_drop_is_zero():
    excerpts = vite_excerpts()
    fake = FakeChatModel(
        [
            make_ai_response(
                stance="conditional",
                confidence=0.1,
                quotes=[
                    {"path": "CONTRIBUTING.md", "text": SECOND_FABRICATED},
                    {"path": "CONTRIBUTING.md", "text": VITE_QUOTE},
                ],
            )
        ]
    )
    result = classify_ai_policy(excerpts, llm=fake)
    assert result.confidence == 0.0


def test_malformed_json_twice_repairs_once_then_uses_heuristic():
    excerpts = vite_excerpts()
    fake = FakeChatModel(
        ["Here is my classification: conditional.", "Still not JSON."]
    )
    result = classify_ai_policy(excerpts, llm=fake)

    assert result.source == "heuristic"
    assert result.needs_review is True
    assert len(fake.calls) == 2
    assert fake.calls[1]["messages"][-2] == {
        "role": "assistant",
        "content": "Here is my classification: conditional.",
    }
    assert fake.calls[1]["messages"][-1] == {
        "role": "user",
        "content": REPAIR_INSTRUCTION,
    }


def test_invalid_schema_enum_gets_one_repair_then_heuristic():
    excerpts = vite_excerpts()
    invalid = json.dumps(
        {
            "stance": "maybe",
            "confidence": 0.7,
            "quotes": [],
            "conditions": [],
            "one_line": "",
        }
    )
    fake = FakeChatModel([invalid, invalid])
    result = classify_ai_policy(excerpts, llm=fake)
    assert result.source == "heuristic"
    assert len(fake.calls) == 2
    assert fake.calls[1]["messages"][-1]["content"] == REPAIR_INSTRUCTION


def test_quote_retry_that_answers_unknown_is_accepted():
    excerpts = vite_excerpts()
    fake = FakeChatModel(
        [
            make_ai_response(
                stance="conditional",
                confidence=0.9,
                quotes=[{"path": "CONTRIBUTING.md", "text": SECOND_FABRICATED}],
            ),
            make_ai_response(
                stance="unknown",
                confidence=0.4,
                quotes=[],
                one_line="No clear AI policy was found.",
            ),
        ]
    )
    result = classify_ai_policy(excerpts, llm=fake)
    assert result.source == "model"
    assert result.stance == "unknown"
    assert result.confidence == 0.4
    assert result.quotes == []


def test_unknown_stance_does_not_require_quotes():
    excerpts = vite_excerpts()
    fake = FakeChatModel(
        [
            make_ai_response(
                stance="unknown",
                confidence=0.7,
                quotes=[],
                one_line="Nothing explicit here.",
            )
        ]
    )
    result = classify_ai_policy(excerpts, llm=fake)
    assert result.source == "model"
    assert result.stance == "unknown"
    assert result.quotes == []
    assert len(fake.calls) == 1


def test_long_one_line_falls_back_to_stance_default():
    excerpts = vite_excerpts()
    long_line = " ".join(["word"] * 21)
    fake = FakeChatModel(
        [
            make_ai_response(
                stance="conditional",
                confidence=0.8,
                quotes=[{"path": "CONTRIBUTING.md", "text": VITE_QUOTE}],
                one_line=long_line,
            )
        ]
    )
    result = classify_ai_policy(excerpts, llm=fake)
    assert result.one_line == DEFAULT_ONE_LINE["conditional"]


def test_model_unavailable_returns_degraded_heuristic():
    excerpts = vite_excerpts()
    fake = FakeChatModel(
        error=ModelUnavailable("model_unavailable", "connection refused")
    )
    result = classify_ai_policy(excerpts, llm=fake)
    assert result.source == "heuristic"
    assert result.needs_review is True
    assert result.degraded is True
    assert result.degraded_reason == "model_unavailable"
    assert len(fake.calls) == 1


def test_no_llm_uses_heuristic_without_degraded_flag():
    excerpts = [Excerpt("CONTRIBUTING.md", "We do not accept AI-generated code.")]
    result = classify_ai_policy(excerpts, llm=None)
    assert result.source == "heuristic"
    assert result.stance == "banned"
    assert result.confidence == 0.35
    assert result.needs_review is True
    assert result.degraded is False
    assert result.quotes[0].text == "We do not accept AI-generated code."


def test_llm_cache_avoids_second_model_call(tmp_path):
    excerpts = vite_excerpts()
    db = Database(tmp_path / "cache.db")
    fake = FakeChatModel([vite_valid_response()])

    first = classify_ai_policy(excerpts, llm=fake, cache=db)
    second = classify_ai_policy(excerpts, llm=fake, cache=db)

    assert len(fake.calls) == 1
    assert second == first
    assert db.hits == 1
    db.close()


def test_input_sha_changes_for_ai_clause_edit_and_not_for_unrelated_file():
    files = load_fixture_files("vite")
    excerpts = select_excerpts(
        [SourceFile(path, content) for path, content in files.items()]
    )
    baseline = llm_input_sha(
        TASK, PROMPT_VERSION, "fake-model", build_ai_policy_input(excerpts)
    )

    edited_files = dict(files)
    edited_files["CONTRIBUTING.md"] = files["CONTRIBUTING.md"].replace(
        "We welcome the thoughtful use of AI tools",
        "We welcome the careful use of AI tools",
        1,
    )
    edited_excerpts = select_excerpts(
        [SourceFile(path, content) for path, content in edited_files.items()]
    )
    edited = llm_input_sha(
        TASK, PROMPT_VERSION, "fake-model", build_ai_policy_input(edited_excerpts)
    )
    assert edited != baseline

    unrelated_files = dict(files)
    unrelated_files[".github/ISSUE_TEMPLATE/bug_report.yml"] += "\n# unrelated touched\n"
    unrelated_files["README.md"] = "A new README."
    unrelated_excerpts = select_excerpts(
        [SourceFile(path, content) for path, content in unrelated_files.items()]
    )
    unrelated = llm_input_sha(
        TASK,
        PROMPT_VERSION,
        "fake-model",
        build_ai_policy_input(unrelated_excerpts),
    )
    assert unrelated == baseline


def test_edited_ai_clause_reclassifies_through_cache(tmp_path):
    files = load_fixture_files("vite")
    excerpts = select_excerpts(
        [SourceFile(path, content) for path, content in files.items()]
    )
    db = Database(tmp_path / "cache.db")
    first_fake = FakeChatModel([vite_valid_response()])
    first = classify_ai_policy(excerpts, llm=first_fake, cache=db)

    edited_files = dict(files)
    edited_files["CONTRIBUTING.md"] = files["CONTRIBUTING.md"].replace(
        "We welcome the thoughtful use of AI tools",
        "We ban the use of AI tools",
        1,
    )
    edited_excerpts = select_excerpts(
        [SourceFile(path, content) for path, content in edited_files.items()]
    )
    second_fake = FakeChatModel(
        [
            make_ai_response(
                stance="banned",
                confidence=0.85,
                quotes=[
                    {
                        "path": "CONTRIBUTING.md",
                        "text": "We ban the use of AI tools when contributing to Vite",
                    }
                ],
            )
        ]
    )
    second = classify_ai_policy(edited_excerpts, llm=second_fake, cache=db)

    assert first.stance == "conditional"
    assert second.stance == "banned"
    assert len(first_fake.calls) == 1
    assert len(second_fake.calls) == 1
    db.close()
