# landfall

[![tests](https://github.com/xerxes0001/landfall/actions/workflows/tests.yml/badge.svg)](https://github.com/xerxes0001/landfall/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)

A stranger's pull request is a lottery ticket. Landfall measures how often a repository actually merges work from people it has never seen: first-time contributor landings and merge latency, whether contributors must claim an issue first, and the project's stated position on AI-assisted contributions, from the last 90 days of real PR history. One command, one JSON record.

## What it answers

For one repository over a configurable window (default 90 days):

1. How many distinct authors got their first-ever merged pull request in this repository during the window, and what share of merged human PRs did they represent?
2. For those newcomer PRs, what were the median and p90 open-to-merge times?
3. Does the project require contributors to claim an open issue before working on it (comment claim, assignment, intent checkbox, invite-only, none, or unclear), and what exactly should a newcomer do?
4. What does the project say about contributors using AI tools (code assistants, LLMs, chat models), backed by a verbatim quote verified against the contributing files?

## Install

Requires Python 3.11+.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Token

Copy `.env.example` to `.env`, then create a fine-grained token with no extra scopes (public repositories only):

<https://github.com/settings/tokens?type=beta>

Put it in `.env` as `GITHUB_TOKEN=...`, or set it in the environment. Never commit `.env`.

## Local model (optional)

The AI policy and claim-gate classifiers call Ollama at `http://localhost:11434` with `llama3.2:3b` by default. Override with `LANDFALL_OLLAMA_URL` and `LANDFALL_MODEL` (or `--model`).

If Ollama is not running, the analysis still completes using the deterministic heuristic fallbacks, marks `degraded: true`, and exits with code 2. Pass `--no-llm` to skip the model on purpose and use both heuristics.

## Use

```powershell
landfall analyse excalidraw/excalidraw
landfall analyse excalidraw/excalidraw --window 60 --out reports
landfall analyse excalidraw/excalidraw --no-llm
landfall analyse excalidraw/excalidraw --model llama3.2:3b
landfall analyse excalidraw/excalidraw --json-stdout
landfall analyse some/repo --anonymous   # warns and forces confidence low
```

If the generated `landfall.exe` launcher is blocked on Windows, run the same commands through `python -m landfall`.

The JSON document is written to `reports/{owner}__{repo}.json`.

`--anonymous` can fetch repository metadata and merged PRs, but GitHub's GraphQL API requires authentication, so author-history checks fall back to one REST search per author and run at the anonymous search rate limit.

Exit codes: `0` complete, `1` error, `2` degraded (for example the model was unavailable or the recent-issues fetch failed) with a usable report still written. A truncated window is marked `degraded: true` in the document without changing the exit code.

## Local model classification

Both classifiers use schema-constrained JSON. Every quote is normalised and checked as a substring of the cited source; unverified quotes are dropped. Invalid JSON gets one repair turn, and an answer that requires a quote but has no surviving quote gets one quote retry; after that the deterministic heuristic fallback runs. Validated model outputs and fetched file blobs are cached immutably in `.landfall/cache.db` (`file_blob`, `llm_run`). Heuristic and malformed-terminal results are not cached.

### AI policy

Candidate files are discovered from the recursive repository tree: `CONTRIBUTING.md`, `.github/CONTRIBUTING.md`, `CONTRIBUTING.rst`, `docs/CONTRIBUTING.md`, `docs/contributing.md`, `AGENTS.md`, `.github/AGENTS.md`, `CLAUDE.md`, pull-request templates, issue-template files, and any file whose basename matches an AI/LLM policy pattern. File bodies come from `raw.githubusercontent.com`, never the API budget.

Excerpt selection keeps paragraphs mentioning AI terms and their two neighbours, plus the whole file when it is under 6000 characters, capped at 6000 characters total. If no candidate file mentions an AI term, the answer is `unknown` with `source: "prefilter"` and the AI classifier makes no model call.

### Claim gate

Gate material combines issue-relevant paragraphs from contributing guides (anything mentioning issue/claim/assign/pick up/work on/start), every issue template rendered to plain text, and up to ten recent open issues from `GET /repos/{owner}/{repo}/issues?state=open&per_page=20` (pull requests filtered out; each issue line has number, title, assignees, comment count, and the first 400 characters of its body). The material is capped at 5000 characters.

YAML issue forms are walked and rendered as `[checkbox] label` and `[textarea] label` lines; markdown issue templates stay as text. GitHub issue-form checkboxes are a claim gate when their labels ask whether the filer intends to fix the issue. A gate is one of `none`, `comment_claim`, `assignment_required`, `checkbox_acknowledgement`, `maintainer_invite_only`, or `unclear`.

Every gate except `none` and `unclear` requires at least one verified quote. `how_to_claim` is limited to 25 words and gets a per-gate default when empty; for a checkbox gate the default names the matching checkbox. `claimed_examples` is filtered to issue numbers actually present in the recent-issues sample. If the recent-issues fetch fails, the gate signal is dropped, the score renormalises over the remaining components, and the report is marked degraded with exit code 2.

## Definition used

A **newcomer landing** is a distinct author whose *first ever merged pull request* into this repository was merged inside the window. For each non-bot, non-member author seen in the window, the tool asks one dated question: did this author merge any PR in this repository strictly before the window start? If not, they count once, no matter how many PRs they merged in the window.

Bot-authored PRs are excluded from both the numerator and the denominator and reported as `bot_prs_excluded`. Deleted accounts (`user: null`) stay in the denominator but cannot be newcomers and are reported as `ghost_authors`.

## Development

Install the dev extras and run the suite:

```powershell
pip install -e ".[dev]"
pytest -q
```

Sockets are disabled for the whole suite. HTTP is exercised against `httpx.MockTransport`, and the recorded `vite` and `werkzeug` fixtures cover an explicit conditional AI clause, issue templates, and the no-AI-terms prefilter. The `gate_checkbox` and `gate_comment` fixtures cover a YAML intent-checkbox claim gate and contributing-guide comment-claim instructions.

## Scope

Phase 3 ships JSON with all four scored signals: newcomer landings, latency, claim gate, and AI policy. The full score refinements, HTML page, batch command, and watchlist arrive in later phases.

## License

MIT © Indraneel Rananaware. See [LICENSE](LICENSE).
