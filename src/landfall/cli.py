from __future__ import annotations

import logging
import webbrowser
from pathlib import Path

import typer

from landfall.batch import BatchItem, run_batch
from landfall.config import TOKEN_URL, Settings
from landfall.github.client import (
    AuthError,
    GitHubError,
    RateLimitExhausted,
    RepoNotFound,
)
from landfall.report import run_analysis
from landfall.report_store import list_reports
from landfall.site import build_site
from landfall.watchlist import Watchlist, merge_repos, read_repo_lines
from landfall.web.server import (
    ServerConfig,
    create_server,
    startup_lines,
    updated_config,
)

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Measure whether a stranger's pull request will land.",
)

watchlist_app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Manage the repositories landfall keeps an eye on.",
)
app.add_typer(watchlist_app, name="watchlist")

DEFAULT_DATA_DIR = Path(".landfall")


@app.callback()
def _root() -> None:
    """Measure whether a stranger's pull request will land."""


@app.command()
def analyse(
    repo: str = typer.Argument(..., help="Repository as owner/name."),
    window: int = typer.Option(90, "--window", help="Window in days."),
    out: Path = typer.Option(Path("reports"), "--out", help="Output directory."),
    output_format: str = typer.Option(
        "json", "--format", help="Comma-separated output formats (json)."
    ),
    acceptance: bool = typer.Option(
        False, "--acceptance", help="Measure the merge rate of closed newcomer PRs (extra GitHub calls)."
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
            f"{', '.join(sorted(unsupported))}; landfall writes JSON reports "
            "(build the HTML page from them with `landfall site`).",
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
            acceptance=acceptance,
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


@app.command()
def serve(
    host: str = typer.Option(
        "127.0.0.1",
        "--host",
        help="Interface to bind; 0.0.0.0 opens the page to your phone on the same Wi-Fi.",
    ),
    port: int = typer.Option(8000, "--port", help="Port to listen on (0 picks a free one)."),
    out: Path = typer.Option(Path("reports"), "--out", help="Report directory."),
    data_dir: Path = typer.Option(
        DEFAULT_DATA_DIR, "--data-dir", help="Directory for the watchlist and caches."
    ),
    open_browser: bool = typer.Option(
        False, "--open", help="Open the page in this device's browser."
    ),
    verbose: bool = typer.Option(
        False, "--verbose", help="Log every GitHub request."
    ),
) -> None:
    """Serve the landfall web app on this laptop or phone."""
    if not 0 <= port <= 65535:
        typer.echo(f"error: port must be between 0 and 65535, got {port}", err=True)
        raise typer.Exit(code=1)

    if verbose:
        logging.basicConfig(
            level=logging.INFO,
            format="%(levelname)s %(name)s: %(message)s",
        )
    else:
        logging.basicConfig(level=logging.WARNING, format="%(message)s")
    logging.getLogger("landfall.web").setLevel(logging.INFO)

    config = ServerConfig(
        host=host,
        port=port,
        out_dir=out,
        data_dir=data_dir,
        verbose=verbose,
    )
    try:
        server = create_server(config)
    except (OSError, OverflowError, ValueError) as exc:
        typer.echo(f"error: cannot listen on {host}:{port}: {exc}", err=True)
        raise typer.Exit(code=1)

    bound = updated_config(server, config)
    lines = startup_lines(
        bound,
        token_configured=bool(Settings.from_env().github_token),
    )
    for line in lines:
        typer.echo(line)

    if open_browser:
        browser_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        webbrowser.open(f"http://{browser_host}:{bound.port}/")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        typer.echo("\nlandfall web stopped")
    finally:
        server.server_close()


@app.command()
def batch(
    repos: list[str] | None = typer.Argument(
        None, help="Repositories as owner/name."
    ),
    file: Path | None = typer.Option(
        None,
        "--file",
        help="Read repositories from a file, one owner/name per line.",
    ),
    watchlist: bool = typer.Option(
        False, "--watchlist", help="Include repositories saved in the watchlist."
    ),
    window: int = typer.Option(90, "--window", help="Window in days."),
    out: Path = typer.Option(Path("reports"), "--out", help="Output directory."),
    acceptance: bool = typer.Option(
        False, "--acceptance", help="Measure the merge rate of closed newcomer PRs (extra GitHub calls)."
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
        False, "--anonymous", help="Run without a token."
    ),
    verbose: bool = typer.Option(
        False, "--verbose", help="Log every GitHub request."
    ),
    data_dir: Path = typer.Option(
        DEFAULT_DATA_DIR, "--data-dir", help="Directory holding the watchlist."
    ),
) -> None:
    """Analyse several repositories in one run, continuing past failures."""
    groups: list[list[str]] = [list(repos or [])]
    if file is not None:
        try:
            groups.append(read_repo_lines(file))
        except OSError as exc:
            typer.echo(f"error: cannot read {file}: {exc}", err=True)
            raise typer.Exit(code=1)
    if watchlist:
        groups.append(Watchlist(data_dir / "watchlist.json").list())
    selected = [item for item in merge_repos(*groups) if item]
    if not selected:
        typer.echo(
            "error: no repositories given; pass owner/name, --file or --watchlist",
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

    def on_start(index: int, total: int, repo: str) -> None:
        typer.echo(f"[{index}/{total}] {repo} ...")

    def on_done(index: int, total: int, item: BatchItem) -> None:
        if item.status == "error":
            typer.echo(f"[{index}/{total}] {item.repo}  failed: {item.error}")
            return
        document = item.document
        score = getattr(document, "score", None)
        verdict = getattr(score, "verdict", "?")
        total_score = getattr(score, "total", "?")
        degraded = "  degraded" if item.status == "degraded" else ""
        target = f"  -> {item.json_path}" if item.json_path else ""
        typer.echo(
            f"[{index}/{total}] {item.repo}  {verdict} {total_score}/100"
            f"{degraded}  {item.elapsed_seconds:.1f}s{target}"
        )

    result = run_batch(
        selected,
        window_days=window,
        out_dir=out,
        refresh=refresh,
        no_llm=no_llm,
        acceptance=acceptance,
        model=model,
        anonymous=anonymous,
        max_author_checks=max_author_checks,
        verbose=verbose,
        settings=settings,
        on_start=on_start,
        on_done=on_done,
    )
    typer.echo(
        f"{len(result.items)} repositories: {result.complete} complete, "
        f"{result.degraded} degraded, {result.failed} failed"
    )
    if result.exit_code:
        raise typer.Exit(code=result.exit_code)


@app.command()
def site(
    reports: Path = typer.Option(
        Path("reports"), "--reports", help="Directory of saved JSON reports."
    ),
    out: Path = typer.Option(
        Path("_site"), "--out", help="Directory for the generated static site."
    ),
) -> None:
    """Build a static, installable web page from saved reports for hosting."""
    built = build_site(out, reports)
    count = len(list_reports(reports))
    typer.echo(f"wrote {built} ({count} report{'s' if count != 1 else ''})")


@watchlist_app.command("list")
def watchlist_list(
    data_dir: Path = typer.Option(
        DEFAULT_DATA_DIR, "--data-dir", help="Directory holding the watchlist."
    ),
) -> None:
    """Print the watched repositories."""
    repos = Watchlist(data_dir / "watchlist.json").list()
    if not repos:
        typer.echo("watchlist is empty")
        return
    for repo in repos:
        typer.echo(repo)


@watchlist_app.command("add")
def watchlist_add(
    repo: str = typer.Argument(..., help="Repository as owner/name."),
    data_dir: Path = typer.Option(
        DEFAULT_DATA_DIR, "--data-dir", help="Directory holding the watchlist."
    ),
) -> None:
    """Add a repository to the watchlist."""
    try:
        added = Watchlist(data_dir / "watchlist.json").add(repo)
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"added {repo.strip()}" if added else f"already watching {repo.strip()}")


@watchlist_app.command("remove")
def watchlist_remove(
    repo: str = typer.Argument(..., help="Repository as owner/name."),
    data_dir: Path = typer.Option(
        DEFAULT_DATA_DIR, "--data-dir", help="Directory holding the watchlist."
    ),
) -> None:
    """Remove a repository from the watchlist."""
    try:
        removed = Watchlist(data_dir / "watchlist.json").remove(repo)
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1)
    if not removed:
        typer.echo(f"error: {repo.strip()} is not on the watchlist", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"removed {repo.strip()}")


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
    estimate = " (estimate)" if doc.newcomers.is_estimate else ""
    typer.echo(
        f"  newcomer landings   {doc.newcomers.newcomer_landings} of "
        f"{doc.newcomers.total_merged_prs} merged ({percentage:.1f}%){estimate}   "
        f"bot PRs excluded: {doc.newcomers.bot_prs_excluded}"
    )

    outcomes = doc.newcomer_acceptance
    if outcomes is not None:
        rate = "n/a" if outcomes.rate is None else f"{outcomes.rate:.1%}"
        label = " (estimate)" if outcomes.is_estimate else ""
        typer.echo(
            f"  newcomer acceptance {rate}{label}   {outcomes.merged} merged, "
            f"{outcomes.closed_unmerged} closed without merging (open PRs excluded)"
        )
    elif "acceptance_unavailable" in doc.degraded_reasons:
        typer.echo("  newcomer acceptance unavailable (GitHub request failed)")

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
