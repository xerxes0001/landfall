from __future__ import annotations

import string
from dataclasses import dataclass

from landfall.llm.prompts import Excerpt
from landfall.llm.schemas import GateQuote, Quote

EDGE_PUNCTUATION = string.punctuation + "\u201c\u201d\u2018\u2019\u2014\u2013\u2026"


@dataclass(frozen=True)
class QuoteVerification:
    quotes: list[Quote]
    dropped: int


def normalize_text(value: str) -> str:
    collapsed = " ".join(value.split()).casefold()
    return collapsed.strip(EDGE_PUNCTUATION)


def _normalize_path(path: str) -> str:
    path = path.strip()
    while path.startswith("./"):
        path = path[2:]
    return path


def verify_quotes(quotes: list[Quote], excerpts: list[Excerpt]) -> QuoteVerification:
    by_path = {_normalize_path(e.path): normalize_text(e.text) for e in excerpts}
    valid: list[Quote] = []
    for quote in quotes:
        path = _normalize_path(quote.path)
        source = by_path.get(path)
        needle = normalize_text(quote.text)
        if source is not None and needle and needle in source:
            valid.append(Quote(path=path, text=quote.text))
    return QuoteVerification(quotes=valid, dropped=len(quotes) - len(valid))


@dataclass(frozen=True)
class GateQuoteVerification:
    quotes: list[GateQuote]
    dropped: int


def normalize_source(source: str) -> str:
    value = " ".join(source.strip().split())
    while value.startswith("./"):
        value = value[2:]
    lowered = value.casefold()
    if lowered.startswith("issue #"):
        return "#" + value[7:].strip()
    if lowered.startswith("issue "):
        rest = value[6:].strip()
        if rest.startswith("#"):
            return rest
        if rest.isdigit():
            return "#" + rest
    if value.isdigit():
        return "#" + value
    return value


def verify_gate_quotes(
    quotes: list[GateQuote], sources: dict[str, str]
) -> GateQuoteVerification:
    normalized_sources = {
        normalize_source(source): normalize_text(text)
        for source, text in sources.items()
    }
    valid: list[GateQuote] = []
    for quote in quotes:
        source = normalize_source(quote.source)
        target = normalized_sources.get(source)
        needle = normalize_text(quote.text)
        if target is not None and needle and needle in target:
            valid.append(GateQuote(source=source, text=quote.text))
    return GateQuoteVerification(
        quotes=valid, dropped=len(quotes) - len(valid)
    )
