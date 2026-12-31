from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
from pydantic import BaseModel, Field

from landfall import __version__
from landfall.analysis.acceptance import Acceptance, analyse_acceptance
from landfall.analysis.gate import classify_claim_gate, gather_gate_material
from landfall.analysis.latency import LatencyStats
from landfall.analysis.newcomers import NewcomerResult, analyse_newcomers
from landfall.analysis.policy import (
    classify_ai_policy,
    gather_policy_files,
    select_excerpts,
)
from landfall.analysis.score import compute_score
from landfall.analysis.window import Window, resolve_window
from landfall.config import Settings
from landfall.github import graphql, rest
from landfall.github.client import GitHubClient, GitHubError, Pool
from landfall.github.raw import RawClient
from landfall.llm.ollama import ChatModel, OllamaClient
from landfall.llm.prompts import Excerpt
from landfall.llm.schemas import AIResult, ClaimGateResult, one_line_or_default
from landfall.render.json_out import write_json
from landfall.store.cache import Cache
from landfall.store.db import Database

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

logger = logging.getLogger("landfall.report")


class RepoBlock(BaseModel):
    full_name: str
    stars: int
    archived: bool
    default_branch: str


class WindowBlock(BaseModel):
    requested_days: int
    effective_days: int
    start: str
    end: str
    truncated: bool


class NewcomersBlock(BaseModel):
    total_merged_prs: int
    bot_prs_excluded: int
    ghost_authors: int
    distinct_authors: int
    authors_checked: int
    newcomer_landings: int
    newcomer_share: float
    is_estimate: bool


class LatencyBlock(BaseModel):
    sample_size: int
    median_days: float | None = None
    p90_days: float | None = None
    min_days: float | None = None
    max_days: float | None = None


class AIQuoteBlock(BaseModel):
    path: str
    text: str


class AIPolicyBlock(BaseModel):
    stance: str
    confidence: float
    source: str
    quotes: list[AIQuoteBlock] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    one_line: str
    needs_review: bool = False


class GateQuoteBlock(BaseModel):
    source: str
    text: str


class ClaimGateBlock(BaseModel):
    gate: str
    confidence: float
    source: str
    quotes: list[GateQuoteBlock] = Field(default_factory=list)
    how_to_claim: str
    claimed_examples: list[int] = Field(default_factory=list)
    needs_review: bool = False


class ComponentBlock(BaseModel):
    weight: int
    value: float | None = None
    present: bool


class ComponentsBlock(BaseModel):
    newcomer: ComponentBlock
    latency: ComponentBlock
    gate: ComponentBlock
    ai: ComponentBlock


class ScoreBlock(BaseModel):
    total: int
    verdict: str
    confidence: str
    components: ComponentsBlock
    weight_denominator: int
    caps_applied: list[str] = Field(default_factory=list)
    why: str


class BudgetBlock(BaseModel):
    rest_core: int
    rest_search: int
    graphql: int
    cache_hits: int


class ReportDocument(BaseModel):
    schema_version: int = 1
    tool_version: str
    generated_at: datetime
    repo: RepoBlock
    window: WindowBlock
    newcomers: NewcomersBlock
    newcomer_acceptance: Acceptance | None = None
    latency: LatencyBlock
    ai_policy: AIPolicyBlock
    claim_gate: ClaimGateBlock | None = None
    score: ScoreBlock
    budget: BudgetBlock
    degraded: bool
    degraded_reasons: list[str] = Field(default_factory=list)


@dataclass
class RunResult:
    document: ReportDocument
    json_path: Path
    elapsed_seconds: float
    exit_code: int = 0


def run_analysis(
    repo: str,
    *,
    window_days: int = 90,
    out_dir: Path = Path("reports"),
    refresh: bool = False,
    max_author_checks: int = 150,
    anonymous: bool = False,
    verbose: bool = False,
    no_llm: bool = False,
    acceptance: bool = False,
    model: str | None = None,
    settings: Settings | None = None,
    client: GitHubClient | None = None,
    cache: Cache | None = None,
    db: Database | None = None,
    raw_client: RawClient | None = None,
    llm: ChatModel | None = None,
    transport: httpx.BaseTransport | None = None,
    end_date: date | None = None,
) -> RunResult:
    started = time.monotonic()
    _validate_repo(repo)

    settings = settings or Settings.from_env()
    cache = cache or Cache(Path(".landfall/cache.json"))
    owned_db = db is None
    db = db or Database(Path(".landfall/cache.db"))
    if refresh:
        cache.clear()
        db.clear()

    owned_client = client is None
    owned_raw = raw_client is None
    owned_llm = False
    classifier: ChatModel | None = None

    try:
        if client is None:
            client = GitHubClient(
                settings.github_token,
                anonymous=anonymous,
                transport=transport,
                cache=cache,
                verbose=verbose,
            )
        if raw_client is None:
            raw_client = RawClient(transport=transport)

        if no_llm:
            classifier = None
        elif llm is not None:
            classifier = llm
        else:
            classifier = OllamaClient(
                settings.ollama_url,
                model or settings.model,
            )
            owned_llm = True

        meta = rest.get_repo(client, repo)
        window = resolve_window(window_days, end_date)

        archived = meta.archived or meta.disabled
        if archived:
            ai_result = AIResult(
                stance="unknown",
                confidence=0.9,
                source="prefilter",
                quotes=[],
                conditions=[],
                one_line=one_line_or_default("", "unknown"),
                needs_review=False,
            )
            newcomer_result = NewcomerResult(
                window=window,
                total_merged_prs=0,
                bot_prs_excluded=0,
                ghost_authors=0,
                distinct_authors=0,
                authors_checked=0,
                newcomer_landings=0,
                newcomer_share=0.0,
                is_estimate=False,
                latency=LatencyStats(0, None, None, None, None),
                newcomer_prs=[],
            )
            score_result = compute_score(
                newcomer_landings=0,
                total_merged_prs=0,
                latency=newcomer_result.latency,
                effective_days=window.effective_days,
                anonymous=anonymous,
            )
            reason = "disabled" if meta.disabled else "archived"
            score_result = replace(
                score_result,
                why=f"Repository is {reason}; no new pull requests are merged.",
            )
            gate_result: ClaimGateResult | None = None
            gate_error_reason: str | None = None
        else:
            newcomer_result = analyse_newcomers(
                repo=repo,
                end_date=window.end,
                requested_days=window.requested_days,
                search=lambda start, page: rest.search_merged_prs_page(
                    client, repo, start, page, cache=cache
                ),
                history=lambda logins, before: graphql.author_has_merge_before(
                    client, repo, logins, before, cache=cache
                ),
                max_author_checks=max_author_checks,
            )
            tree = rest.get_tree(client, repo, meta.default_branch)
            files = gather_policy_files(
                tree=tree,
                repo=repo,
                raw=raw_client,
                cache=db,
            )
            excerpts: list[Excerpt] = select_excerpts(files)
            ai_result = classify_ai_policy(
                excerpts,
                llm=classifier,
                cache=db,
            )
            gate_error_reason = None
            try:
                recent_issues = rest.get_recent_issues(client, repo)
            except GitHubError as exc:
                logger.info("recent issues fetch failed; dropping gate: %s", exc)
                gate_result = None
                gate_error_reason = "issues_unavailable"
            else:
                material = gather_gate_material(files, recent_issues)
                gate_result = classify_claim_gate(
                    material,
                    llm=classifier,
                    cache=db,
                )
            score_result = compute_score(
                newcomer_landings=newcomer_result.newcomer_landings,
                newcomer_estimate=newcomer_result.is_estimate,
                total_merged_prs=newcomer_result.total_merged_prs,
                latency=newcomer_result.latency,
                effective_days=newcomer_result.window.effective_days,
                ai_stance=ai_result.stance,
                ai_source=ai_result.source,
                gate=gate_result.gate if gate_result is not None else None,
                gate_source=gate_result.source if gate_result is not None else None,
                anonymous=anonymous,
            )

        degraded_reasons: list[str] = []

        def add_degraded(reason: str) -> None:
            if reason not in degraded_reasons:
                degraded_reasons.append(reason)

        if newcomer_result.window.truncated:
            add_degraded("window_truncated")
        if ai_result.degraded:
            add_degraded(ai_result.degraded_reason or "model_unavailable")
        if gate_result is not None and gate_result.degraded:
            add_degraded(gate_result.degraded_reason or "model_unavailable")
        if gate_error_reason is not None:
            add_degraded(gate_error_reason)

        outcomes = None
        if acceptance and not archived:
            try:
                outcomes = analyse_acceptance(
                    client=client,
                    repo=repo,
                    window=newcomer_result.window,
                    cache=cache,
                    max_author_checks=max_author_checks,
                )
            except GitHubError as exc:
                logger.info("closed PR search failed; skipping acceptance: %s", exc)
                add_degraded("acceptance_unavailable")

        components = {
            name: ComponentBlock(
                weight=component.weight,
                value=(
                    round(component.value, 4)
                    if component.value is not None
                    else None
                ),
                present=component.present,
            )
            for name, component in score_result.components.items()
        }

        document = ReportDocument(
            tool_version=__version__,
            generated_at=datetime.now(timezone.utc),
            repo=RepoBlock(
                full_name=meta.full_name,
                stars=meta.stars,
                archived=meta.archived,
                default_branch=meta.default_branch,
            ),
            window=_window_block(newcomer_result.window),
            newcomer_acceptance=outcomes,
            newcomers=NewcomersBlock(
                total_merged_prs=newcomer_result.total_merged_prs,
                bot_prs_excluded=newcomer_result.bot_prs_excluded,
                ghost_authors=newcomer_result.ghost_authors,
                distinct_authors=newcomer_result.distinct_authors,
                authors_checked=newcomer_result.authors_checked,
                newcomer_landings=newcomer_result.newcomer_landings,
                newcomer_share=round(newcomer_result.newcomer_share, 3),
                is_estimate=newcomer_result.is_estimate,
            ),
            latency=LatencyBlock(
                sample_size=newcomer_result.latency.sample_size,
                median_days=_round_days(newcomer_result.latency.median_days),
                p90_days=_round_days(newcomer_result.latency.p90_days),
                min_days=_round_days(newcomer_result.latency.min_days),
                max_days=_round_days(newcomer_result.latency.max_days),
            ),
            ai_policy=AIPolicyBlock(
                stance=ai_result.stance,
                confidence=round(ai_result.confidence, 4),
                source=ai_result.source,
                quotes=[
                    AIQuoteBlock(path=quote.path, text=quote.text)
                    for quote in ai_result.quotes
                ],
                conditions=list(ai_result.conditions),
                one_line=ai_result.one_line,
                needs_review=ai_result.needs_review,
            ),
            claim_gate=(
                ClaimGateBlock(
                    gate=gate_result.gate,
                    confidence=round(gate_result.confidence, 4),
                    source=gate_result.source,
                    quotes=[
                        GateQuoteBlock(source=quote.source, text=quote.text)
                        for quote in gate_result.quotes
                    ],
                    how_to_claim=gate_result.how_to_claim,
                    claimed_examples=list(gate_result.claimed_examples),
                    needs_review=gate_result.needs_review,
                )
                if gate_result is not None
                else None
            ),
            score=ScoreBlock(
                total=score_result.total,
                verdict=score_result.verdict,
                confidence=score_result.confidence,
                components=ComponentsBlock(**components),
                weight_denominator=score_result.weight_denominator,
                caps_applied=list(score_result.caps_applied),
                why=score_result.why,
            ),
            budget=BudgetBlock(
                rest_core=client.calls[Pool.CORE],
                rest_search=client.calls[Pool.SEARCH],
                graphql=client.calls[Pool.GRAPHQL],
                cache_hits=cache.hits + db.hits,
            ),
            degraded=bool(degraded_reasons),
            degraded_reasons=degraded_reasons,
        )

        json_path = write_json(document, out_dir, meta.full_name)
        elapsed = time.monotonic() - started
        degraded_exit = any(
            reason != "window_truncated" for reason in degraded_reasons
        )
        exit_code = 2 if degraded_exit else 0
        return RunResult(
            document=document,
            json_path=json_path,
            elapsed_seconds=elapsed,
            exit_code=exit_code,
        )
    finally:
        cache.flush()
        if owned_llm and isinstance(classifier, OllamaClient):
            classifier.close()
        if owned_raw and raw_client is not None:
            raw_client.close()
        if owned_client and client is not None:
            client.close()
        if owned_db:
            db.close()


def _window_block(window: Window) -> WindowBlock:
    return WindowBlock(
        requested_days=window.requested_days,
        effective_days=window.effective_days,
        start=window.start.isoformat(),
        end=window.end.isoformat(),
        truncated=window.truncated,
    )


def _round_days(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


def _validate_repo(repo: str) -> None:
    if not REPO_RE.fullmatch(repo):
        raise ValueError(f"invalid repository name: {repo!r}; expected owner/repo")
