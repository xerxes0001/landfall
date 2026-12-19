from __future__ import annotations

from landfall.analysis.policy import SourceFile, select_excerpts
from landfall.llm.prompts import Excerpt
from landfall.llm.schemas import Quote
from landfall.llm.verify import verify_quotes
from tests.helpers import FIXTURES, load_fixture_files

VITE_QUOTE = (
    "**Never let an LLM think for you** - only submit contributions "
    "you fully understand and can explain."
)


def q(path: str, text: str) -> Quote:
    return Quote(path=path, text=text)


def test_exact_quote_matches():
    excerpts = [Excerpt("CONTRIBUTING.md", "We do not accept AI-generated code.")]
    quotes = [q("CONTRIBUTING.md", "We do not accept AI-generated code.")]
    result = verify_quotes(quotes, excerpts)
    assert result.quotes == quotes
    assert result.dropped == 0


def test_quote_matches_after_whitespace_collapse_and_casefold():
    excerpts = [
        Excerpt("CONTRIBUTING.md", "AI  tools are\npermitted for tests.")
    ]
    quotes = [q("CONTRIBUTING.md", "ai tools are permitted for tests")]
    result = verify_quotes(quotes, excerpts)
    assert len(result.quotes) == 1
    assert result.dropped == 0


def test_quote_matches_after_stripping_edge_punctuation():
    excerpts = [Excerpt("CONTRIBUTING.md", '"AI use is allowed."')]
    quotes = [q("CONTRIBUTING.md", "'AI use is allowed'")]
    result = verify_quotes(quotes, excerpts)
    assert len(result.quotes) == 1


def test_quote_that_differs_by_one_word_is_rejected():
    excerpts = [
        Excerpt("CONTRIBUTING.md", "We do not accept AI-generated code.")
    ]
    quotes = [q("CONTRIBUTING.md", "We do not accept AI-written code.")]
    result = verify_quotes(quotes, excerpts)
    assert result.quotes == []
    assert result.dropped == 1


def test_quote_spanning_two_sentences_with_ellipsis_is_rejected():
    excerpts = [
        Excerpt(
            "CONTRIBUTING.md",
            "AI is allowed for documentation. AI is banned in core code.",
        )
    ]
    quotes = [
        q(
            "CONTRIBUTING.md",
            "AI is allowed for documentation... AI is banned in core code.",
        )
    ]
    result = verify_quotes(quotes, excerpts)
    assert result.quotes == []
    assert result.dropped == 1


def test_quote_found_in_a_different_file_than_cited_is_rejected():
    excerpts = [
        Excerpt("CONTRIBUTING.md", "Nothing about tools here."),
        Excerpt(".github/PULL_REQUEST_TEMPLATE.md", "AI use must be disclosed."),
    ]
    wrong = [q("CONTRIBUTING.md", "AI use must be disclosed.")]
    result = verify_quotes(wrong, excerpts)
    assert result.quotes == []
    assert result.dropped == 1

    right = [q(".github/PULL_REQUEST_TEMPLATE.md", "AI use must be disclosed.")]
    result = verify_quotes(right, excerpts)
    assert result.quotes == right


def test_mixed_quotes_keep_valid_and_count_dropped():
    excerpts = [
        Excerpt("CONTRIBUTING.md", "AI use must be disclosed in the PR."),
        Excerpt("AGENTS.md", "Something else."),
    ]
    quotes = [
        q("CONTRIBUTING.md", "AI use must be disclosed in the PR."),
        q("CONTRIBUTING.md", "AI is banned completely."),
        q("AGENTS.md", "Something else."),
    ]
    result = verify_quotes(quotes, excerpts)
    assert result.quotes == [quotes[0], quotes[2]]
    assert result.dropped == 1


def test_real_vite_quote_is_in_excerpt_and_in_the_fixture_file():
    files = load_fixture_files("vite")
    excerpts = select_excerpts(
        [SourceFile(path, text) for path, text in files.items()]
    )
    assert any(excerpt.path == "CONTRIBUTING.md" for excerpt in excerpts)

    result = verify_quotes(
        [q("CONTRIBUTING.md", VITE_QUOTE)], excerpts
    )
    assert result.quotes == [q("CONTRIBUTING.md", VITE_QUOTE)]
    assert result.dropped == 0

    raw = (
        FIXTURES / "vite" / "files" / "CONTRIBUTING.md"
    ).read_text(encoding="utf-8")
    assert VITE_QUOTE in raw
