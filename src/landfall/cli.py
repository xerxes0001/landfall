from __future__ import annotations

import logging
from pathlib import Path

import typer

from landfall.config import TOKEN_URL, Settings
from landfall.github.client import (
    AuthError,
    GitHubError,
    RateLimitExhausted,
    RepoNotFound,
)
from landfall.report import run_analysis

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Measure whether a stranger's pull request will land.",
)


@app.callback()
def _root() -> None:
    """Measure whether a stranger's pull request will land."""


@app.command()
def analyse(
    repo: str = typer.Argument(..., help="Repository as owner/name."),
    window: int = typer.Option(90, "--window", help="Window in days."),
    out: Path = typer.Option(Path("reports"), "--out", help="Output directory."),
    output_format: str = typer.Option(
        "json", "--format", help="Comma-separated output formats (phase 1: json)."
    ),
    no_llm: bool = typer.Option(
        False, "--no-llm", help="Force the heuristic path; do not call Ollama."
    ),
    model: str | None = typer.Option(
        None, "--model", help="Ollama model name (default LANDFALL_MODEL or llama3.2:3b)."
    ),
    refresh: bool = typer.Option(
        False, "--refresh", help="Ignore all caches and re-fetch everything."
    ),
    max_author_checks: int = typer.Option(
        150, "--max-author-checks", help="Cap on author history checks."
    ),
    anonymous: bool = typer.Option(
        False, "--anonymous", help="Run without a token (60 requests/hour)."
    ),
    verbose: bool = typer.Option(
        False, "--verbose", help="Log every GitHub request."
    ),
    json_stdout: bool = typer.Option(
        False, "--json-stdout", help="Print the JSON document to stdout, nothing else."
    ),
) -> None:
    formats = {
        part.strip().lower()
        for part in output_format.split(",")
        if part.strip()
    }
    if not formats:
        formats = {"json"}
    unsupported = formats - {"json"}
    if unsupported:
        typer.echo(
            "error: unsupported format(s) "
            f"{', '.join(sorted(unsupported))}; phase 1 writes json only "
            "(HTML arrives in phase 4).",
            err=True,
        )
        raise typer.Exit(code=1)

    settings = Settings.from_env()
    if not settings.github_token and not anonymous:
        typer.echo(
            f"error: GITHUB_TOKEN is not set. Create a token at {TOKEN_URL} "
            "(no scopes are needed for public repositories), or pass --anonymous.",
            err=True,
        )
        raise typer.Exit(code=1)

    if verbose:
        logging.basicConfig(
            level=logging.INFO,
            format="%(levelname)s %(name)s: %(message)s",
        )

    try:
        result = run_analysis(
            repo,
            window_days=window,
            out_dir=out,
            refresh=refresh,
            max_author_checks=max_author_checks,
            anonymous=anonymous,
            verbose=verbose,
            no_llm=no_llm,
            model=model,
            settings=settings,
        )
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1)
    except RepoNotFound:
        typer.echo(f"error: repository not found: {repo}", err=True)
        raise typer.Exit(code=1)
    except AuthError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1)
    except RateLimitExhausted as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1)
    except GitHubError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1)

    if json_stdout:
        typer.echo(result.document.model_dump_json(indent=2))
    else:
        _print_summary(result)
    if result.exit_code:
        raise typer.Exit(code=result.exit_code)


def _print_summary(result) -> None:
    doc = result.document
    stars = (
        f"{doc.repo.stars / 1000:.0f}k"
        if doc.repo.stars >= 1000
        else str(doc.repo.stars)
    )
    window_line = f"{doc.window.effective_days} days"
    if doc.window.truncated:
        window_line += (
            f" ({doc.window.requested_days} requested; this repository merges "
            f"too fast to enumerate {doc.window.requested_days})"
        )

    typer.echo(f"{doc.repo.full_name}  {stars} stars  {window_line}")

    percentage = doc.newcomers.newcomer_share * 100
    typer.echo(
        f"  newcomer landings   {doc.newcomers.newcomer_landings} of "
        f"{doc.newcomers.total_merged_prs} merged ({percentage:.1f}%)   "
        f"bot PRs excluded: {doc.newcomers.bot_prs_excluded}"
    )

    latency = doc.latency
    median = "n/a" if latency.median_days is None else f"{latency.median_days:.1f}d"
    p90 = "n/a" if latency.p90_days is None else f"{latency.p90_days:.1f}d"
    typer.echo(
        f"  newcomer latency    median {median}  p90 {p90}  "
        f"n={latency.sample_size}"
    )

    ai = doc.ai_policy
    ai_source = ai.quotes[0].path if ai.quotes else ai.source
    review = "  needs review" if ai.needs_review else ""
    typer.echo(
        f'  AI policy           {ai.stance} ({ai.confidence:.2f})  '
        f'"{ai.one_line}"  from {ai_source}{review}'
    )

    if doc.claim_gate is None:
        typer.echo("  claim gate          unavailable")
    else:
        gate = doc.claim_gate
        gate_source = gate.quotes[0].source if gate.quotes else gate.source
        review = "  needs review" if gate.needs_review else ""
        typer.echo(
            f"  claim gate          {gate.gate} ({gate.confidence:.2f})  "
            f'"{gate.how_to_claim}"  from {gate_source}{review}'
        )

    typer.echo(
        f"  score               {doc.score.total} / 100   "
        f"{doc.score.verdict}   confidence: {doc.score.confidence}"
    )
    present = [
        f"{name} ({getattr(doc.score.components, name).weight})"
        for name in ("newcomer", "latency", "gate", "ai")
        if getattr(doc.score.components, name).present
    ]
    typer.echo(
        f"  components          {', '.join(present)}; "
        f"weight denominator {doc.score.weight_denominator} of 100"
    )
    typer.echo(f"  why                 {doc.score.why}")
    typer.echo(f"  wrote {result.json_path}")

    requests = (
        doc.budget.rest_core + doc.budget.rest_search + doc.budget.graphql
    )
    typer.echo(
        f"  {requests} API requests (core {doc.budget.rest_core}, "
        f"search {doc.budget.rest_search}, graphql {doc.budget.graphql}), "
        f"{doc.budget.cache_hits} cache hits, {result.elapsed_seconds:.1f}s"
    )
