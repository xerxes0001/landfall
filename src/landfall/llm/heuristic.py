from __future__ import annotations

import re

from landfall.llm.prompts import Excerpt, GateMaterial, RenderedTemplate
from landfall.llm.schemas import (
    AIResult,
    ClaimGateResult,
    GateQuote,
    Quote,
    one_line_or_default,
    validate_how_to_claim,
)

BANNED = [
    r"(?i)\b(no|not|never|don'?t|do not|won'?t|will not)\b[^.]{0,60}\b(accept|allow|permit|support)\b[^.]{0,40}\b(ai|llm|gpt|copilot|generated)\b",
    r"(?i)\b(ai|llm|copilot|chatgpt)[^.]{0,60}\b(prohibited|forbidden|banned|not allowed|disallowed)\b",
    r"(?i)\b(prohibit|forbid|ban|disallow)\b[^.]{0,40}\b(ai|llm)\b",
]
DISCLOSURE = [
    r"(?i)\b(disclose|disclosure|declare|mention|state|note)\b[^.]{0,60}\b(ai|llm|generated)\b",
    r"(?i)\b(ai|llm)[^.]{0,60}\b(disclos|declar)",
]
CONDITIONAL = [
    r"(?i)\b(ai|llm)[^.]{0,80}\b(only|except|limited|restricted|subject to)\b",
    r"(?i)\b(only|except)\b[^.]{0,40}\b(ai|llm)\b",
]
ALLOWED = [
    r"(?i)\b(ai|llm)[^.]{0,40}\b(is|are)\b[^.]{0,20}\b(allowed|permitted|welcome|acceptable|fine)\b",
    r"(?i)\b(allowed|permitted)\b[^.]{0,30}\b(ai|llm)\b",
]

_ORDERED = [
    (BANNED, "banned"),
    (DISCLOSURE, "allowed_with_disclosure"),
    (CONDITIONAL, "conditional"),
    (ALLOWED, "allowed"),
]


def _sentence_at(text: str, start: int, end: int) -> str:
    left = 0
    for index in range(start - 1, -1, -1):
        if text[index] in ".!?\n":
            left = index + 1
            break
    right = len(text)
    for index in range(end, len(text)):
        if text[index] in ".!?":
            right = index + 1
            break
        if text[index] == "\n":
            right = index
            break
    return text[left:right].strip()


def classify_ai_heuristic(excerpts: list[Excerpt]) -> AIResult:
    for patterns, stance in _ORDERED:
        for pattern in patterns:
            regex = re.compile(pattern)
            for excerpt in excerpts:
                match = regex.search(excerpt.text)
                if match is None:
                    continue
                quote = Quote(
                    path=excerpt.path,
                    text=_sentence_at(excerpt.text, match.start(), match.end()),
                )
                return AIResult(
                    stance=stance,
                    confidence=0.35,
                    source="heuristic",
                    quotes=[quote],
                    conditions=[],
                    one_line=one_line_or_default("", stance),
                    needs_review=True,
                )
    return AIResult(
        stance="unknown",
        confidence=0.2,
        source="heuristic",
        quotes=[],
        conditions=[],
        one_line=one_line_or_default("", "unknown"),
        needs_review=True,
    )


GATE_CHECKBOX_RE = re.compile(
    r"(?i)are you (going to|planning to|willing to)|"
    r"i (am going to|will) (work|fix|submit)|i intend to"
)
GATE_COMMENT_RE = re.compile(
    r"(?i)comment[^.]{0,40}(claim|assign|working on)"
)
GATE_ASSIGNMENT_RE = re.compile(r"(?i)(wait|until)[^.]{0,30}assign")
GATE_INVITE_RE = re.compile(
    r"(?i)(\binvit\w*\b[^.]{0,80}\bcontributor\w*\b|"
    r"\bcontributor\w*\b[^.]{0,80}\binvit\w*\b)"
)
MARKDOWN_CHECKBOX_RE = re.compile(r"^\s*[-*+]\s*\[([ xX])\]")
RENDERED_CHECKBOX_RE = re.compile(r"^\s*\[checkbox\]\s*(.+?)\s*$")


def _clean_quote(text: str) -> str:
    value = text.strip()
    while value[:1] in ("*", "_", "`", "#"):
        value = value[1:].lstrip()
    while value[-1:] in ("*", "_", "`"):
        value = value[:-1].rstrip()
    return value


def _rendered_checkbox_labels(template: RenderedTemplate) -> list[str]:
    labels = list(template.checkbox_labels)
    if labels:
        return labels
    for line in template.text.splitlines():
        match = RENDERED_CHECKBOX_RE.match(line)
        if match is not None:
            labels.append(match.group(1))
    return labels


def _checkbox_hit(
    material: GateMaterial,
) -> tuple[str, str, str] | None:
    for template in material.templates:
        for label in _rendered_checkbox_labels(template):
            match = GATE_CHECKBOX_RE.search(label)
            if match is None:
                continue
            quote = _clean_quote(
                _sentence_at(label, match.start(), match.end())
            )
            if quote:
                return template.path, " ".join(label.split()), quote
    for template in material.templates:
        if not template.path.lower().endswith(".md"):
            continue
        lines = template.text.splitlines()
        for index, line in enumerate(lines):
            match = GATE_CHECKBOX_RE.search(line)
            if match is None:
                continue
            nearby = lines[
                max(0, index - 4) : min(len(lines), index + 5)
            ]
            if not any(MARKDOWN_CHECKBOX_RE.match(item) for item in nearby):
                continue
            quote = _clean_quote(
                _sentence_at(line, match.start(), match.end())
            )
            if quote:
                return template.path, quote, quote
    return None


def find_checkbox_intent_label(material: GateMaterial) -> str | None:
    hit = _checkbox_hit(material)
    return hit[1] if hit is not None else None


def _guidance_hit(material: GateMaterial, regex: re.Pattern) -> GateQuote | None:
    for excerpt in material.guidance:
        match = regex.search(excerpt.text)
        if match is None:
            continue
        quote = _clean_quote(
            _sentence_at(excerpt.text, match.start(), match.end())
        )
        if quote:
            return GateQuote(source=excerpt.path, text=quote)
    return None


def _claimed_checkbox_issues(material: GateMaterial) -> list[int]:
    claimed: list[int] = []
    for issue in material.issues:
        lines = issue.body.splitlines()
        for index, line in enumerate(lines):
            match = MARKDOWN_CHECKBOX_RE.match(line)
            if match is None or match.group(1).lower() != "x":
                continue
            nearby = lines[
                max(0, index - 4) : min(len(lines), index + 5)
            ]
            if any(GATE_CHECKBOX_RE.search(item) for item in nearby):
                claimed.append(issue.number)
                break
    return claimed


def classify_claim_gate_heuristic(material: GateMaterial) -> ClaimGateResult:
    checkbox = _checkbox_hit(material)
    if checkbox is not None:
        source, label, quote_text = checkbox
        return ClaimGateResult(
            gate="checkbox_acknowledgement",
            confidence=0.35,
            source="heuristic",
            quotes=[GateQuote(source=source, text=quote_text)],
            how_to_claim=validate_how_to_claim(
                "", "checkbox_acknowledgement", checkbox_label=label
            ),
            claimed_examples=_claimed_checkbox_issues(material),
            needs_review=True,
        )

    for regex, gate in (
        (GATE_COMMENT_RE, "comment_claim"),
        (GATE_ASSIGNMENT_RE, "assignment_required"),
        (GATE_INVITE_RE, "maintainer_invite_only"),
    ):
        quote = _guidance_hit(material, regex)
        if quote is not None:
            return ClaimGateResult(
                gate=gate,
                confidence=0.35,
                source="heuristic",
                quotes=[quote],
                how_to_claim=validate_how_to_claim("", gate),
                claimed_examples=[],
                needs_review=True,
            )

    return ClaimGateResult(
        gate="none",
        confidence=0.2,
        source="heuristic",
        quotes=[],
        how_to_claim="No claim step is required; open a pull request when ready.",
        claimed_examples=[],
        needs_review=True,
    )
