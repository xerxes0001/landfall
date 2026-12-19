from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, replace
from pathlib import PurePosixPath

from pydantic import ValidationError

from landfall.github.models import RepoTree
from landfall.github.raw import RawClient, RawFileNotFound
from landfall.llm.heuristic import classify_ai_heuristic
from landfall.llm.ollama import ChatModel, ModelOutputError, ModelUnavailable
from landfall.llm.prompts import (
    PROMPT_VERSION,
    QUOTE_RETRY_INSTRUCTION,
    REPAIR_INSTRUCTION,
    TASK,
    Excerpt,
    build_ai_policy_input,
    initial_messages,
)
from landfall.llm.schemas import (
    AI_POLICY_SCHEMA,
    DEFAULT_ONE_LINE,
    AIPolicyOutput,
    AIResult,
    Quote,
    one_line_or_default,
)
from landfall.llm.verify import verify_quotes
from landfall.store.db import Database

logger = logging.getLogger("landfall.policy")

MAX_EXCERPT_CHARS = 6000

AI_TERM_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(?:"
    r"A\.I\.|AI|LLMs?|GPT|Copilot|Claude|Gemini|Cursor|ChatGPT|"
    r"generative|machine-generated|language models?|assistants?"
    r")(?![A-Za-z0-9])"
)

EXACT_CANDIDATE_PATHS = [
    "CONTRIBUTING.md",
    ".github/CONTRIBUTING.md",
    "CONTRIBUTING.rst",
    "docs/CONTRIBUTING.md",
    "docs/contributing.md",
    "AGENTS.md",
    ".github/AGENTS.md",
    "CLAUDE.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/pull_request_template.md",
]

CANDIDATE_PATHS = EXACT_CANDIDATE_PATHS + [
    ".github/ISSUE_TEMPLATE/*.yml",
    ".github/ISSUE_TEMPLATE/*.yaml",
    ".github/ISSUE_TEMPLATE/*.md",
]

ISSUE_TEMPLATE_RE = re.compile(
    r"^\.github/ISSUE_TEMPLATE/[^/]+\.(?:yml|yaml|md)$", re.IGNORECASE
)
POLICY_BASENAME_RE = re.compile(
    r"(?i)(ai|llm|genai|ai[-_]?usage|ai[-_]?contribut).*policy.*"
)


@dataclass(frozen=True)
class SourceFile:
    path: str
    content: str


@dataclass
class _ParagraphUnit:
    path: str
    index: int
    text: str
    hits: int


def discover_candidate_paths(tree: RepoTree) -> list[str]:
    blobs = {entry.path: entry for entry in tree.tree if entry.type == "blob"}
    found: list[str] = []
    seen: set[str] = set()
    for path in EXACT_CANDIDATE_PATHS:
        if path in blobs:
            found.append(path)
            seen.add(path)
    for entry in tree.tree:
        if entry.type != "blob" or entry.path in seen:
            continue
        basename = PurePosixPath(entry.path).name
        if ISSUE_TEMPLATE_RE.fullmatch(entry.path) or POLICY_BASENAME_RE.search(
            basename
        ):
            found.append(entry.path)
            seen.add(entry.path)
    return found


def _split_paragraphs(content: str) -> list[str]:
    paragraphs = [
        part.strip() for part in re.split(r"\r?\n\s*\r?\n", content) if part.strip()
    ]
    if not paragraphs and content.strip():
        return [content.strip()]
    return paragraphs


def select_excerpts(
    files: list[SourceFile], *, max_chars: int = MAX_EXCERPT_CHARS
) -> list[Excerpt]:
    file_order: list[str] = []
    units: list[_ParagraphUnit] = []
    for source in files:
        if not AI_TERM_RE.search(source.content):
            continue
        file_order.append(source.path)
        paragraphs = _split_paragraphs(source.content)
        if len(source.content) <= max_chars:
            selected = list(range(len(paragraphs)))
        else:
            hit_indices = {
                index
                for index, paragraph in enumerate(paragraphs)
                if AI_TERM_RE.search(paragraph)
            }
            chosen: set[int] = set()
            for index in hit_indices:
                chosen.update(
                    range(max(0, index - 2), min(len(paragraphs), index + 3))
                )
            selected = sorted(chosen)
        for index in selected:
            text = paragraphs[index]
            units.append(
                _ParagraphUnit(
                    path=source.path,
                    index=index,
                    text=text,
                    hits=len(AI_TERM_RE.findall(text)),
                )
            )

    if not units:
        return []

    def assemble(current: list[_ParagraphUnit]) -> list[Excerpt]:
        grouped: dict[str, list[_ParagraphUnit]] = {}
        for unit in current:
            grouped.setdefault(unit.path, []).append(unit)
        result: list[Excerpt] = []
        for path in file_order:
            group = grouped.get(path)
            if not group:
                continue
            group.sort(key=lambda unit: unit.index)
            result.append(
                Excerpt(path=path, text="\n\n".join(unit.text for unit in group))
            )
        return result

    excerpts = assemble(units)
    while sum(len(excerpt.text) for excerpt in excerpts) > max_chars:
        hit_units = sum(1 for unit in units if unit.hits > 0)
        ranked = sorted(
            units,
            key=lambda unit: (unit.hits, -len(unit.text), unit.path, -unit.index),
        )
        removed = False
        for candidate in ranked:
            if candidate.hits > 0 and hit_units <= 1:
                continue
            units.remove(candidate)
            removed = True
            break
        if not removed:
            break
        excerpts = assemble(units)
    if sum(len(excerpt.text) for excerpt in excerpts) > max_chars:
        capped: list[Excerpt] = []
        remaining = max_chars
        for excerpt in excerpts:
            if remaining <= 0:
                break
            if len(excerpt.text) <= remaining:
                capped.append(excerpt)
                remaining -= len(excerpt.text)
            else:
                capped.append(
                    Excerpt(path=excerpt.path, text=excerpt.text[:remaining])
                )
                remaining = 0
        excerpts = capped
    return excerpts


def gather_policy_files(
    *,
    tree: RepoTree,
    repo: str,
    raw: RawClient,
    cache: Database | None = None,
) -> list[SourceFile]:
    entries = {entry.path: entry for entry in tree.tree if entry.type == "blob"}
    files: list[SourceFile] = []
    for path in discover_candidate_paths(tree):
        entry = entries[path]
        content: str | None = None
        if cache is not None:
            content = cache.get_file_blob(repo, path, entry.sha)
        if content is None:
            try:
                content = raw.get_file(repo, entry.sha, path)
            except RawFileNotFound:
                logger.info("candidate file disappeared: %s", path)
                continue
            if cache is not None:
                cache.put_file_blob(repo, path, entry.sha, content)
        files.append(SourceFile(path=path, content=content))
    return files


def llm_input_sha(
    task: str, prompt_version: str, model: str, exact_input_text: str
) -> str:
    payload = task + prompt_version + model + exact_input_text
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _heuristic(excerpts: list[Excerpt], *, degraded: bool = False) -> AIResult:
    result = classify_ai_heuristic(excerpts)
    if degraded:
        return replace(
            result, degraded=True, degraded_reason="model_unavailable"
        )
    return result


def _cache_hit(cached: str) -> AIResult | None:
    try:
        data = json.loads(cached)
        quotes = [Quote.model_validate(item) for item in data.get("quotes", [])]
        stance = str(data["stance"])
        confidence = float(data["confidence"])
        conditions = [str(item) for item in data.get("conditions", [])]
        one_line = str(data.get("one_line", ""))
    except (ValueError, KeyError, TypeError, ValidationError):
        return None
    if stance not in DEFAULT_ONE_LINE:
        return None
    return AIResult(
        stance=stance,
        confidence=confidence,
        source="model",
        quotes=quotes,
        conditions=conditions,
        one_line=one_line_or_default(one_line, stance),
        needs_review=False,
    )


def _attempt(
    llm: ChatModel, conversation: list[dict[str, str]]
) -> tuple[AIPolicyOutput | None, str, str | None]:
    try:
        raw = llm.chat(messages=conversation, schema=AI_POLICY_SCHEMA)
    except ModelOutputError as exc:
        return None, exc.raw or "", exc.detail or "invalid output envelope"
    if not isinstance(raw, str):
        raw = str(raw)
    try:
        payload = json.loads(raw)
        output = AIPolicyOutput.model_validate(payload)
    except (ValueError, ValidationError) as exc:
        return None, raw, str(exc)
    return output, raw, None


def _followup(
    conversation: list[dict[str, str]], raw: str, instruction: str
) -> list[dict[str, str]]:
    return conversation + [
        {"role": "assistant", "content": raw if raw else " "},
        {"role": "user", "content": instruction},
    ]


def classify_ai_policy(
    excerpts: list[Excerpt],
    *,
    llm: ChatModel | None,
    cache: Database | None = None,
) -> AIResult:
    if not excerpts or not any(AI_TERM_RE.search(e.text) for e in excerpts):
        return AIResult(
            stance="unknown",
            confidence=0.9,
            source="prefilter",
            quotes=[],
            conditions=[],
            one_line=one_line_or_default("", "unknown"),
            needs_review=False,
        )

    if llm is None:
        return _heuristic(excerpts)

    input_text = build_ai_policy_input(excerpts)
    input_sha = llm_input_sha(TASK, PROMPT_VERSION, llm.model, input_text)

    if cache is not None:
        cached = cache.get_llm_run(input_sha, TASK, PROMPT_VERSION, llm.model)
        if cached is not None:
            hit = _cache_hit(cached)
            if hit is not None:
                logger.info("llm cache hit task=%s model=%s", TASK, llm.model)
                return hit

    conversation = initial_messages(excerpts)
    try:
        output, raw, error = _attempt(llm, conversation)
        if output is None:
            logger.info("model output invalid; sending repair turn: %s", error)
            conversation = _followup(conversation, raw, REPAIR_INSTRUCTION)
            output, raw, error = _attempt(llm, conversation)
            if output is None:
                logger.info("model repair failed; using heuristic")
                return _heuristic(excerpts)

        verification = verify_quotes(output.quotes, excerpts)
        if output.stance != "unknown" and not verification.quotes:
            logger.info("no verified quotes remain; sending quote retry")
            retry_messages = _followup(
                conversation, raw, QUOTE_RETRY_INSTRUCTION
            )
            output, raw, error = _attempt(llm, retry_messages)
            if output is None:
                logger.info("quote retry output invalid; using heuristic")
                return _heuristic(excerpts)
            verification = verify_quotes(output.quotes, excerpts)
            if output.stance != "unknown" and not verification.quotes:
                logger.info("quote retry still unverified; using heuristic")
                return _heuristic(excerpts)
    except ModelUnavailable as exc:
        logger.info("model unavailable (%s); using heuristic", exc)
        return _heuristic(excerpts, degraded=True)

    confidence = output.confidence
    if output.stance != "unknown" and verification.dropped > 0:
        confidence -= 0.2
    confidence = round(max(0.0, min(1.0, confidence)), 4)
    result = AIResult(
        stance=output.stance,
        confidence=confidence,
        source="model",
        quotes=verification.quotes,
        conditions=[condition for condition in output.conditions if condition.strip()],
        one_line=one_line_or_default(output.one_line, output.stance),
        needs_review=False,
    )

    if cache is not None:
        cache.put_llm_run(
            input_sha,
            TASK,
            PROMPT_VERSION,
            llm.model,
            {
                "stance": result.stance,
                "confidence": result.confidence,
                "quotes": [quote.model_dump() for quote in result.quotes],
                "conditions": result.conditions,
                "one_line": result.one_line,
            },
            valid=True,
        )
    return result
