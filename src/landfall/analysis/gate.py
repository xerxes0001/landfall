from __future__ import annotations

import json
import logging
import re
from dataclasses import replace
from pathlib import PurePosixPath

import yaml
from pydantic import ValidationError

from landfall.analysis.policy import SourceFile, llm_input_sha
from landfall.github.models import IssueSample, RepoTree
from landfall.llm.heuristic import (
    classify_claim_gate_heuristic,
    find_checkbox_intent_label,
)
from landfall.llm.ollama import ChatModel, ModelOutputError, ModelUnavailable
from landfall.llm.prompts import (
    CLAIM_GATE_PROMPT_VERSION,
    CLAIM_GATE_TASK,
    QUOTE_RETRY_INSTRUCTION,
    REPAIR_INSTRUCTION,
    Excerpt,
    GateMaterial,
    RenderedTemplate,
    build_claim_gate_input,
    claim_gate_initial_messages,
    format_issue_sample,
)
from landfall.llm.schemas import (
    CLAIM_GATE_SCHEMA,
    ClaimGateOutput,
    ClaimGateResult,
    GateQuote,
    validate_how_to_claim,
)
from landfall.llm.verify import verify_gate_quotes
from landfall.store.db import Database

logger = logging.getLogger("landfall.gate")

TEMPLATE_PATH_RE = re.compile(
    r"^\.github/ISSUE_TEMPLATE/[^/]+\.(?:yml|yaml|md)$", re.IGNORECASE
)
CONTRIBUTING_GUIDE_RE = re.compile(
    r"(?i)^(?:contributing\.(?:md|rst|txt)|agents\.md|claude\.md)$"
)
ISSUE_GUIDANCE_RE = re.compile(
    r"(?i)\b(?:issues?|assign\w*|claim\w*|pick\s+up|work\s+on|start\w*)\b"
)


def discover_issue_template_paths(tree: RepoTree) -> list[str]:
    return [
        entry.path
        for entry in tree.tree
        if entry.type == "blob" and TEMPLATE_PATH_RE.fullmatch(entry.path)
    ]


def _split_paragraphs(content: str) -> list[str]:
    return [
        part.strip()
        for part in re.split(r"\r?\n\s*\r?\n", content)
        if part.strip()
    ]


def is_guidance_path(path: str) -> bool:
    return bool(CONTRIBUTING_GUIDE_RE.fullmatch(PurePosixPath(path).name))


def extract_issue_guidance(files: list[SourceFile]) -> list[Excerpt]:
    guidance: list[Excerpt] = []
    for source in files:
        if not is_guidance_path(source.path):
            continue
        for paragraph in _split_paragraphs(source.content):
            if ISSUE_GUIDANCE_RE.search(paragraph):
                guidance.append(Excerpt(path=source.path, text=paragraph))
    return guidance


def render_issue_template(path: str, content: str) -> RenderedTemplate | None:
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".md":
        text = content.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            return None
        return RenderedTemplate(path=path, text=text)
    if suffix not in (".yml", ".yaml"):
        return None

    try:
        data = yaml.safe_load(content)
    except yaml.YAMLError as exc:
        logger.info("could not parse issue template %s: %s", path, exc)
        return None
    if not isinstance(data, dict):
        return None
    body = data.get("body")
    if not isinstance(body, list):
        return None

    lines: list[str] = []
    checkbox_labels: list[str] = []
    for item in body:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        attributes = item.get("attributes")
        if not isinstance(attributes, dict):
            attributes = {}

        if kind == "checkboxes":
            raw_label = attributes.get("label")
            group_label = (
                " ".join(str(raw_label).split())
                if isinstance(raw_label, str)
                else ""
            )
            if group_label:
                lines.append(f"[checkbox] {group_label}")
                checkbox_labels.append(group_label)
            options = attributes.get("options")
            if isinstance(options, list):
                for option in options:
                    raw_option = (
                        option.get("label") if isinstance(option, dict) else option
                    )
                    if not isinstance(raw_option, str):
                        continue
                    label = " ".join(raw_option.split())
                    if not label or label == group_label:
                        continue
                    lines.append(f"[checkbox] {label}")
                    checkbox_labels.append(label)
        elif kind == "textarea":
            raw_label = attributes.get("label")
            if isinstance(raw_label, str):
                label = " ".join(raw_label.split())
                if label:
                    lines.append(f"[textarea] {label}")
    if not lines:
        return None
    return RenderedTemplate(
        path=path,
        text="\n".join(lines),
        checkbox_labels=tuple(checkbox_labels),
    )


def gather_gate_material(
    files: list[SourceFile], issues: list[IssueSample]
) -> GateMaterial:
    guidance = extract_issue_guidance(files)
    templates: list[RenderedTemplate] = []
    for source in files:
        if not TEMPLATE_PATH_RE.fullmatch(source.path):
            continue
        rendered = render_issue_template(source.path, source.content)
        if rendered is not None:
            templates.append(rendered)
    return GateMaterial(
        guidance=guidance,
        templates=templates,
        issues=list(issues),
    )


def gate_source_texts(material: GateMaterial) -> dict[str, str]:
    sources: dict[str, str] = {}
    for excerpt in material.guidance:
        if excerpt.path in sources:
            sources[excerpt.path] = f"{sources[excerpt.path]}\n\n{excerpt.text}"
        else:
            sources[excerpt.path] = excerpt.text
    for template in material.templates:
        sources[template.path] = template.text
    for issue in material.issues:
        sources[f"#{issue.number}"] = format_issue_sample(issue)
    return sources


def _followup(
    conversation: list[dict[str, str]], raw: str, instruction: str
) -> list[dict[str, str]]:
    return conversation + [
        {"role": "assistant", "content": raw if raw else " "},
        {"role": "user", "content": instruction},
    ]


def _attempt(
    llm: ChatModel, conversation: list[dict[str, str]]
) -> tuple[ClaimGateOutput | None, str, str | None]:
    try:
        raw = llm.chat(messages=conversation, schema=CLAIM_GATE_SCHEMA)
    except ModelOutputError as exc:
        return None, exc.raw or "", exc.detail or "invalid output envelope"
    if not isinstance(raw, str):
        raw = str(raw)
    try:
        payload = json.loads(raw)
        output = ClaimGateOutput.model_validate(payload)
    except (ValueError, ValidationError) as exc:
        return None, raw, str(exc)
    return output, raw, None


def _finalize(
    output: ClaimGateOutput,
    *,
    quotes: list[GateQuote],
    material: GateMaterial,
    dropped: int,
) -> ClaimGateResult:
    confidence = output.confidence
    if output.gate not in ("none", "unclear") and dropped > 0:
        confidence -= 0.2
    confidence = round(max(0.0, min(1.0, confidence)), 4)

    checkbox_label = (
        find_checkbox_intent_label(material)
        if output.gate == "checkbox_acknowledgement"
        else None
    )
    how_to_claim = validate_how_to_claim(
        output.how_to_claim,
        output.gate,
        checkbox_label=checkbox_label,
    )
    sample_numbers = {issue.number for issue in material.issues}
    claimed_examples: list[int] = []
    seen: set[int] = set()
    for number in output.claimed_examples:
        if number in sample_numbers and number not in seen:
            seen.add(number)
            claimed_examples.append(number)
    return ClaimGateResult(
        gate=output.gate,
        confidence=confidence,
        source="model",
        quotes=list(quotes),
        how_to_claim=how_to_claim,
        claimed_examples=claimed_examples,
        needs_review=False,
    )


def _cache_hit(cached: str, material: GateMaterial) -> ClaimGateResult | None:
    try:
        data = json.loads(cached)
        output = ClaimGateOutput.model_validate(data)
    except (ValueError, TypeError, ValidationError):
        return None
    return _finalize(
        output,
        quotes=list(output.quotes),
        material=material,
        dropped=0,
    )


def classify_claim_gate(
    material: GateMaterial,
    *,
    llm: ChatModel | None,
    cache: Database | None = None,
) -> ClaimGateResult:
    if llm is None:
        return classify_claim_gate_heuristic(material)

    input_text = build_claim_gate_input(material)
    input_sha = llm_input_sha(
        CLAIM_GATE_TASK, CLAIM_GATE_PROMPT_VERSION, llm.model, input_text
    )
    if cache is not None:
        cached = cache.get_llm_run(
            input_sha,
            CLAIM_GATE_TASK,
            CLAIM_GATE_PROMPT_VERSION,
            llm.model,
        )
        if cached is not None:
            hit = _cache_hit(cached, material)
            if hit is not None:
                logger.info(
                    "llm cache hit task=%s model=%s", CLAIM_GATE_TASK, llm.model
                )
                return hit

    conversation = claim_gate_initial_messages(material)
    sources = gate_source_texts(material)
    try:
        output, raw, error = _attempt(llm, conversation)
        if output is None:
            logger.info("gate output invalid; sending repair turn: %s", error)
            conversation = _followup(conversation, raw, REPAIR_INSTRUCTION)
            output, raw, error = _attempt(llm, conversation)
            if output is None:
                logger.info("gate repair failed; using heuristic")
                return classify_claim_gate_heuristic(material)

        verification = verify_gate_quotes(output.quotes, sources)
        requires_quote = output.gate not in ("none", "unclear")
        if requires_quote and not verification.quotes:
            logger.info("gate has no verified quotes; sending quote retry")
            retry_messages = _followup(
                conversation, raw, QUOTE_RETRY_INSTRUCTION
            )
            output, raw, error = _attempt(llm, retry_messages)
            if output is None:
                logger.info("gate quote retry output invalid; using heuristic")
                return classify_claim_gate_heuristic(material)
            verification = verify_gate_quotes(output.quotes, sources)
            if output.gate not in ("none", "unclear") and not verification.quotes:
                logger.info("gate quote retry still unverified; using heuristic")
                return classify_claim_gate_heuristic(material)
    except ModelUnavailable as exc:
        logger.info("model unavailable for gate (%s); using heuristic", exc)
        result = classify_claim_gate_heuristic(material)
        return replace(
            result, degraded=True, degraded_reason="model_unavailable"
        )

    result = _finalize(
        output,
        quotes=verification.quotes,
        material=material,
        dropped=verification.dropped,
    )
    if cache is not None:
        cache.put_llm_run(
            input_sha,
            CLAIM_GATE_TASK,
            CLAIM_GATE_PROMPT_VERSION,
            llm.model,
            {
                "gate": result.gate,
                "confidence": result.confidence,
                "quotes": [quote.model_dump() for quote in result.quotes],
                "how_to_claim": result.how_to_claim,
                "claimed_examples": result.claimed_examples,
            },
            valid=True,
        )
    return result
