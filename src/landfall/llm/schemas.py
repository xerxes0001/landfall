from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

AIStance = Literal[
    "banned",
    "conditional",
    "allowed_with_disclosure",
    "allowed",
    "unknown",
]


class Quote(BaseModel):
    path: str
    text: str


class AIPolicyOutput(BaseModel):
    stance: AIStance
    confidence: float = Field(ge=0.0, le=1.0)
    quotes: list[Quote]
    conditions: list[str]
    one_line: str


AI_POLICY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "stance": {
            "type": "string",
            "enum": [
                "banned",
                "conditional",
                "allowed_with_disclosure",
                "allowed",
                "unknown",
            ],
        },
        "confidence": {"type": "number"},
        "quotes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "text": {"type": "string"},
                },
                "required": ["path", "text"],
            },
        },
        "conditions": {"type": "array", "items": {"type": "string"}},
        "one_line": {"type": "string"},
    },
    "required": ["stance", "confidence", "quotes", "conditions", "one_line"],
}

DEFAULT_ONE_LINE = {
    "banned": "AI-assisted contributions are not accepted by this project.",
    "conditional": "AI use is permitted only under the stated conditions.",
    "allowed_with_disclosure": "AI use is allowed when it is disclosed.",
    "allowed": "AI-assisted contributions are allowed.",
    "unknown": "No stated AI contribution policy was found.",
}


@dataclass(frozen=True)
class AIResult:
    stance: str
    confidence: float
    source: str
    quotes: list[Quote] = field(default_factory=list)
    conditions: list[str] = field(default_factory=list)
    one_line: str = ""
    needs_review: bool = False
    degraded: bool = False
    degraded_reason: str | None = None


def one_line_or_default(value: str, stance: str) -> str:
    text = " ".join((value or "").split())
    if not text or len(text.split()) > 20:
        return DEFAULT_ONE_LINE[stance]
    return text


GateLabel = Literal[
    "none",
    "comment_claim",
    "assignment_required",
    "checkbox_acknowledgement",
    "maintainer_invite_only",
    "unclear",
]


class GateQuote(BaseModel):
    source: str
    text: str


class ClaimGateOutput(BaseModel):
    gate: GateLabel
    confidence: float = Field(ge=0.0, le=1.0)
    quotes: list[GateQuote]
    how_to_claim: str
    claimed_examples: list[int]


CLAIM_GATE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "gate": {
            "type": "string",
            "enum": [
                "none",
                "comment_claim",
                "assignment_required",
                "checkbox_acknowledgement",
                "maintainer_invite_only",
                "unclear",
            ],
        },
        "confidence": {"type": "number"},
        "quotes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "source": {"type": "string"},
                    "text": {"type": "string"},
                },
                "required": ["source", "text"],
            },
        },
        "how_to_claim": {"type": "string"},
        "claimed_examples": {"type": "array", "items": {"type": "integer"}},
    },
    "required": [
        "gate",
        "confidence",
        "quotes",
        "how_to_claim",
        "claimed_examples",
    ],
}

MAX_HOW_TO_CLAIM_WORDS = 25

DEFAULT_HOW_TO_CLAIM = {
    "none": "No claim step is required; open a pull request when ready.",
    "comment_claim": "Comment on the issue to claim it before opening a pull request.",
    "assignment_required": (
        "Wait for a maintainer to assign the issue to you before starting work."
    ),
    "checkbox_acknowledgement": (
        "Tick the intent checkbox in the issue form before starting work."
    ),
    "maintainer_invite_only": (
        "Wait for a maintainer to invite you before opening a pull request."
    ),
    "unclear": "Ask a maintainer how to claim an issue before starting work.",
}


@dataclass(frozen=True)
class ClaimGateResult:
    gate: str
    confidence: float
    source: str
    quotes: list[GateQuote] = field(default_factory=list)
    how_to_claim: str = ""
    claimed_examples: list[int] = field(default_factory=list)
    needs_review: bool = False
    degraded: bool = False
    degraded_reason: str | None = None


ClaimGate = ClaimGateResult


def truncate_how_to_claim(
    value: str, max_words: int = MAX_HOW_TO_CLAIM_WORDS
) -> str:
    text = " ".join((value or "").split())
    if not text:
        return ""
    if len(text.split()) <= max_words:
        return text
    last = ""
    for match in re.finditer(r"[.!?](?=\s|$)", text):
        prefix = text[: match.end()].strip()
        if prefix and len(prefix.split()) <= max_words:
            last = prefix
    if last:
        return last
    return " ".join(text.split()[:max_words])


def default_how_to_claim(
    gate: str, *, checkbox_label: str | None = None
) -> str:
    if gate == "checkbox_acknowledgement" and checkbox_label:
        label = " ".join(checkbox_label.split())
        candidate = (
            f'Tick the "{label}" checkbox in the issue form before starting work.'
        )
        if len(candidate.split()) <= MAX_HOW_TO_CLAIM_WORDS:
            return candidate
    return DEFAULT_HOW_TO_CLAIM[gate]


def validate_how_to_claim(
    value: str, gate: str, *, checkbox_label: str | None = None
) -> str:
    text = " ".join((value or "").split())
    if text:
        return truncate_how_to_claim(text)
    if gate == "none":
        return ""
    return default_how_to_claim(gate, checkbox_label=checkbox_label)
