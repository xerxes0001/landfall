# landfall

[![tests](https://github.com/xerxes0001/landfall/actions/workflows/tests.yml/badge.svg)](https://github.com/xerxes0001/landfall/actions/workflows/tests.yml)
[![pages](https://github.com/xerxes0001/landfall/actions/workflows/pages.yml/badge.svg)](https://github.com/xerxes0001/landfall/actions/workflows/pages.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)

**Live snapshot:** <https://xerxes0001.github.io/landfall/> — an installable, read-only PWA built from `snapshots/`.

A stranger's pull request is a lottery ticket. Landfall measures how often a repository actually merges work from people it has never seen: first-time contributor landings and merge latency, whether contributors must claim an issue first, and the project's stated position on AI-assisted contributions, from the last 90 days of real PR history.

It runs as a CLI, as a local web app for a laptop, and on a phone under Termux. `landfall site` exports a static PWA that deploys to GitHub Pages from a laptop or straight from GitHub Mobile.

## What it answers

For one repository over a configurable window (default 90 days):

1. How many distinct authors got their first-ever merged pull request in this repository during the window, and what share of merged human PRs did they represent?
2. For those newcomer PRs, what were the median and p90 open-to-merge times?
3. Does the project require contributors to claim an open issue before working on it (comment claim, assignment, intent checkbox, invite-only, none, or unclear), and what exactly should a newcomer do?
4. What does the project say about contributors using AI tools (code assistants, LLMs, chat models), backed by a verbatim quote verified against the contributing files?

## Quick start

Requires Python 3.11+ (tested on 3.11, 3.12 and 3.13).

```powershell
git clone https://github.com/xerxes0001/landfall.git
cd landfall
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

On macOS or Linux use `python3 -m venv .venv && . .venv/bin/activate` instead.

### Token

Copy `.env.example` to `.env` and set `GITHUB_TOKEN=...`, or export `GITHUB_TOKEN` in the environment. Create a fine-grained token with read-only access to public repositories (no extra scopes are needed):

<https://github.com/settings/tokens?type=beta>

Never commit `.env`; it is gitignored. For the local web app, put the token in `.env` on the machine running `landfall serve`. The token is read server-side and never sent to the browser. The static PWA has no token and never calls GitHub.

`--anonymous` still works for the CLI, but it hits GitHub's unauthenticated limits: metadata and merged PRs load, while author-history checks fall back to one REST search per author.

### Local model (optional)

The AI policy and claim-gate classifiers call Ollama at `http://localhost:11434` with `llama3.2:3b` by default. Override with `LANDFALL_OLLAMA_URL` and `LANDFALL_MODEL` (or `--model`).

If Ollama is not running, the analysis still completes using the deterministic heuristic fallbacks, marks `degraded: true`, and exits with code 2. Pass `--no-llm` (or tick **Skip local model** in the web form) to skip the model on purpose and use both heuristics.

## Use

### CLI

```powershell
landfall analyse excalidraw/excalidraw
landfall analyse excalidraw/excalidraw --window 60 --out reports
landfall analyse excalidraw/excalidraw --no-llm
landfall analyse pallets/flask --acceptance --no-llm
landfall analyse excalidraw/excalidraw --model llama3.2:3b
landfall analyse excalidraw/excalidraw --json-stdout
landfall analyse some/repo --anonymous   # warns and forces confidence low

landfall serve                            # local web app at http://127.0.0.1:8000
landfall serve --open                     # also open the default browser
landfall serve --host 0.0.0.0             # reachable from a phone on the same Wi-Fi
landfall serve --port 0                   # pick a free port and print it

landfall batch pallets/werkzeug excalidraw/excalidraw --no-llm
landfall batch --file watchlist.txt --out snapshots --no-llm
landfall batch --watchlist --no-llm       # repositories saved in the watchlist

landfall watchlist add OWASP/legacy2mcp
landfall watchlist list
landfall watchlist remove OWASP/legacy2mcp

landfall site --reports reports --out _site
```

If the generated `landfall.exe` launcher is blocked on Windows, run the same commands through `python -m landfall`.

Each `analyse` writes its JSON document to `reports/{owner}__{repo}.json` (override with `--out`). Exit codes: `0` complete, `1` error, `2` degraded (for example the model was unavailable or the recent-issues fetch failed) with a usable report still written. A truncated window is marked `degraded: true` in the document without changing the exit code.

`batch` analyses each repository in turn, continues past a failure, and prints one progress line per repository plus a summary. Deduplicated repositories come from arguments, `--file` (one `owner/repo` per line, `#` comments allowed) and/or `--watchlist`, in that order. Exit codes: `0` every repository complete, `2` at least one degraded and none failed, `1` any repository failed or the command could not start. Watchlist entries live in `.landfall/watchlist.json` (override with `--data-dir`).

`site` builds a self-contained static PWA from saved reports; see [Static PWA and GitHub Pages](#static-pwa-and-github-pages).

### Web app on a laptop

```powershell
landfall serve --open
```

`landfall serve` starts a small local server (standard library `ThreadingHTTPServer`, no build step, no external requests) and serves a responsive UI at `http://127.0.0.1:8000`:

- **Analyse** any `owner/repo` with a 30/60/90/180-day window, **Skip local model** (`no_llm`), **Refresh caches** and **Anonymous** toggles. The form posts to the server, which runs the same `run_analysis` pipeline as the CLI.
- **Saved reports** are stored in `reports/` and listed for every device that opens the server; each report shows the verdict ring, score anatomy, newcomer, latency, claim-gate and AI-policy signals, quotes, and the raw JSON document.
- **Share** copies a deep link to the report; **Copy JSON** and **Download** work client-side.
- **Watchlist**: add or remove `owner/repo`, then analyse any entry in one tap. It is the same `.landfall/watchlist.json` used by `landfall batch --watchlist`.
- **Dark/light theme**, keyboard `/` to focus the repository field, and responsive layouts for phone screens.
- **Installable PWA** when opened at `http://127.0.0.1:8000` (localhost is a secure context) or over HTTPS. `manifest.webmanifest`, `sw.js` and the icons are served by the same server; the service worker caches the app shell, while `/api/` calls always go to the network.

Only live requests run on this machine: the browser receives a `token_configured` boolean, never the token itself. `POST /api/analyse` and `POST /api/watchlist` require `application/json` with the same `Origin` as the page; cross-origin requests are rejected. The UI is rendered from a Content-Security-Policy restricted to same-origin scripts, styles, images and connections.

#### From your phone on the same Wi-Fi

```powershell
landfall serve --host 0.0.0.0
# or, on Windows:
.\scripts\serve.ps1 -BindHost 0.0.0.0
```

The startup banner prints a `phone / LAN` URL such as `http://192.168.1.50:8000`. Open that in the phone's browser. The page is fully usable at phone sizes, and reports you analyse from either device land in the shared `reports/` list.

Notes:

- `0.0.0.0` opens the server to your local network. Anyone on that network can open the page and use your GitHub token (through the server) while it is running; stop it with Ctrl+C when finished. There is no login. Do not expose this server directly to the public internet; use a private VPN or authenticated tunnel if you need remote access.
- Plain `http://` on a LAN IP is not a browser secure context, so service-worker installation/offline support is unavailable there. The HTTPS GitHub Pages PWA below is installable on the phone; `http://127.0.0.1` on the device itself is also a secure context.
- `--host 127.0.0.1` (the default) accepts connections from this device only.

### Phone with Termux

The live analyser can also run on an Android phone itself, no laptop required:

1. Install [Termux from F-Droid](https://f-droid.org/packages/com.termux/) and open it.
2. Run:

   ```sh
   pkg install -y git
   git clone https://github.com/xerxes0001/landfall.git
   cd landfall
   sh scripts/serve-termux.sh
   ```

3. Open `http://127.0.0.1:8000` in the phone's browser.

The script installs `python`, `rust`, `clang`, `make`, `openssl` and `libffi`, runs `pip install -e .`, copies `.env.example` to `.env` if needed, then starts `landfall serve` bound to `127.0.0.1`. `pydantic-core` is compiled from source on Termux, so the Rust toolchain is required and the first install takes a few minutes. Add your `GITHUB_TOKEN` to `.env` (or tick **Anonymous** in the form) and tick **Skip local model** unless Ollama is running on the phone. Because localhost is a secure context, the phone browser can install the live page to its home screen. Pass `--host 0.0.0.0` to `landfall serve` if a laptop on the same Wi-Fi should reach the phone's server; the network warning above applies.

Laptop launch scripts:

| Platform | Command |
| --- | --- |
| Windows | `.\scripts\serve.ps1` (`-Port 8123 -Open`, `-BindHost 0.0.0.0` for phone access) |
| macOS / Linux | `./scripts/serve.sh` (creates `.venv` on first run; arguments pass to `landfall serve`) |
| Android (Termux) | `sh scripts/serve-termux.sh` (arguments pass to `landfall serve`) |

### Static PWA and GitHub Pages

```powershell
landfall site --reports reports --out _site
python -m http.server 8000 -d _site     # preview at http://localhost:8000/
```

`landfall site` writes a self-contained static app:

- `index.html` with the list of report summaries embedded for first paint;
- `data/reports.json` with every full report document keyed by `owner__name`;
- `static/` (CSS, JS, SVG/PNG icons), `manifest.webmanifest`, `sw.js` and `.nojekyll`.

The static build is a **read-only snapshot**: the live analyse form is replaced by a note explaining how to run `landfall serve`, and there is no server-side code or GitHub token in the export. Saved reports open from the snapshot, the installed PWA caches the app shell and `data/reports.json`, so previously viewed snapshots reopen offline. It is installable from an HTTPS origin such as GitHub Pages.

Deployment is handled by [`.github/workflows/pages.yml`](.github/workflows/pages.yml):

- **Push to `main`** touching the workflow, `src/landfall/**`, `pyproject.toml`, `watchlist.txt` or `snapshots/**` rebuilds and deploys the site.
- **Manual `workflow_dispatch`** can be started from GitHub Mobile: open the repository in the app, go to **Actions → pages → Run workflow**. (The GitHub mobile web "Run workflow" button and editing `watchlist.txt` in the browser also work.)
- **Weekly schedule** rebuilds the snapshot.
- **Committed snapshots** in [`snapshots/`](snapshots) are the default source. Refresh them locally with `landfall batch --file watchlist.txt --out snapshots --no-llm`, then commit and push.
- **Optional live refresh:** add a repository secret named `LANDFALL_GITHUB_TOKEN` containing a fine-grained token with read-only access to public repositories. The workflow then runs `landfall batch --file watchlist.txt --out snapshots --no-llm --refresh` on the runner before building (dispatched and scheduled runs included). The refreshed reports are deployed from the run; they are not committed back. If the refresh fails, the workflow warns and deploys the committed snapshots. Without the secret, analysis never runs in CI.
- **One-time setup:** in the repository, **Settings → Pages → Build and deployment → Source: GitHub Actions** (or enable Pages with `build_type: workflow`). After the first deploy the site lives at <https://xerxes0001.github.io/landfall/>.

The Pages site is a static PWA: it can open the shipped reports from any phone or laptop and be added to a home screen, but it cannot analyse new repositories. For arbitrary live analyses, run `landfall serve` on the laptop or in Termux, or dispatch the workflow after editing `watchlist.txt` (with the optional token secret).

## Newcomer acceptance

Pass `--acceptance` to `landfall analyse` or `landfall batch`, or tick **Newcomer acceptance** in the local web form. This uses extra GitHub requests, so it is off by default. To include it in a static site, generate reports with `landfall batch --file watchlist.txt --out snapshots --acceptance --no-llm` before exporting.

**Of the newcomer PRs closed during this window, how many merged?** For example, 12 merged and 8 closed without merging gives **60%** (12 out of 20). Open PRs are excluded. A closure without a merge can also mean the author withdrew the PR or replaced it with another one.

Landfall uses the report's effective start and end dates, including both dates. It counts every closed PR from external authors who had no merge in this repository before the window started, including authors who never landed a PR. An author can contribute several outcomes but only one newcomer landing. Bots, deleted accounts, owners, members, collaborators and unresolved histories are excluded from this rate.

The JSON field `newcomer_acceptance` contains `merged`, `closed_unmerged`, `rate` (0–1, or `null` if no eligible PRs were found) and `is_estimate`. Partial results, the 1,000-result search limit, or incomplete author checks can make the rate an estimate. A failed GitHub request leaves the rate unavailable and marks the report degraded (`acceptance_unavailable`, exit 2). This historical rate does not change the score or predict an individual PR's outcome.

### When newcomer counts are estimates

Landfall marks `newcomers.is_estimate` when GitHub returns incomplete results, fewer unique PRs than reported, or more than 1,000 matches even after narrowing the window. The same applies when author checks are capped or unresolved. An incomplete author search with no matches does not establish that someone is a newcomer. Landfall retries those checks and explicitly incomplete search pages on the next run.

The CLI and web report label estimates. Estimated counts lower confidence by one level (at most medium), without changing the scoring weights. A zero in a partial report means no confirmed newcomers in the available data.

## Local model classification

Both classifiers use schema-constrained JSON. Every quote is normalised and checked as a substring of the cited source; unverified quotes are dropped. Invalid JSON gets one repair turn, and an answer that requires a quote but has no surviving quote gets one quote retry; after that the deterministic heuristic fallback runs. Validated model outputs and fetched file blobs are cached immutably in `.landfall/cache.db` (`file_blob`, `llm_run`). Heuristic and malformed-terminal results are not cached.

### AI policy

Candidate files are discovered from the recursive repository tree: `CONTRIBUTING.md`, `.github/CONTRIBUTING.md`, `CONTRIBUTING.rst`, `docs/CONTRIBUTING.md`, `docs/contributing.md`, `AGENTS.md`, `.github/AGENTS.md`, `CLAUDE.md`, pull-request templates, issue-template files, and any file whose basename matches an AI/LLM policy pattern. File bodies come from `raw.githubusercontent.com`, never the API budget.

Excerpt selection keeps paragraphs mentioning AI terms and their two neighbours, plus the whole file when it is under 6000 characters, capped at 6000 characters total. If no candidate file mentions an AI term, the answer is `unknown` with `source: "prefilter"` and the AI classifier makes no model call.

### Claim gate

Gate material combines issue-relevant paragraphs from contributing guides (anything mentioning issue/claim/assign/pick up/work on/start), every issue template rendered to plain text, and up to ten recent open issues from `GET /repos/{owner}/{repo}/issues?state=open&per_page=20` (pull requests filtered out; each issue line has number, title, assignees, comment count, and the first 400 characters of its body). The material is capped at 5000 characters.

YAML issue forms are walked and rendered as `[checkbox] label` and `[textarea] label` lines; markdown issue templates stay as text. GitHub issue-form checkboxes are a claim gate when their labels ask whether the filer intends to fix the issue. A gate is one of `none`, `comment_claim`, `assignment_required`, `checkbox_acknowledgement`, `maintainer_invite_only`, or `unclear`.

Every gate except `none` and `unclear` requires at least one verified quote. `how_to_claim` is limited to 25 words and gets a per-gate default when empty; for a checkbox gate the default names the matching checkbox. `claimed_examples` is filtered to issue numbers actually present in the recent-issues sample. If the recent-issues fetch fails, the gate signal is dropped, the score renormalises over the remaining components, and the report is marked degraded with exit code 2.

## How the score is built

Weights: newcomer landings 45, newcomer latency 25, claim gate 15, AI policy 15. A signal with no data drops out and the remaining weights renormalise. A project that bans AI-assisted contributions is capped at 30 points. Verdicts: `landable` (≥75), `worth_a_try` (≥55), `long_shot` (≥35), `dont` (below 35). Heuristic fallbacks, small samples and recent-issue outages lower confidence and mark the report `degraded` instead of hiding the gap.

## Definition used

A **newcomer landing** is a distinct author whose *first ever merged pull request* into this repository was merged inside the window. For each non-bot, non-member author seen in the window, the tool asks one dated question: did this author merge any PR in this repository strictly before the window start? If not, they count once, no matter how many PRs they merged in the window.

Bot-authored PRs are excluded from both the numerator and the denominator and reported as `bot_prs_excluded`. Deleted accounts (`user: null`) stay in the denominator but cannot be newcomers and are reported as `ghost_authors`.

## Development

Install the dev extras and run the suite:

```powershell
pip install -e ".[dev]"
pytest -q
```

Sockets are disabled for the whole suite. HTTP is exercised against `httpx.MockTransport`, and the recorded `vite` and `werkzeug` fixtures cover an explicit conditional AI clause, issue templates, and the no-AI-terms prefilter. The `gate_checkbox` and `gate_comment` fixtures cover a YAML intent-checkbox claim gate and contributing-guide comment-claim instructions. `tests/test_web.py` binds the real server to `127.0.0.1:0` under pytest-socket's `enable_socket` marker with an injected fake runner, and `tests/test_site.py` builds the static export in a temp directory.

## Security notes

- `landfall serve` binds `127.0.0.1` by default. Binding `0.0.0.0` exposes the page and the server's GitHub token usage to your local network while the process runs; stop the server when done and do not port-forward it to the public internet.
- The GitHub token stays in `.env` on the server. Boot data and `/api/health` expose only a `token_configured` boolean, and the token is never embedded in HTML, JSON endpoints or the static export.
- POST API calls require `Content-Type: application/json` and a same-origin `Origin` header; bodies are limited to 64 KiB. Static file requests are confined to the package's web directory and path traversal is rejected.
- The static export contains no credentials or server code. The Pages workflow runs with `contents: read`, `pages: write`, `id-token: write`; the optional `LANDFALL_GITHUB_TOKEN` secret should be a read-only public-repository fine-grained token.
- `.env`, `.landfall/` (cache, database and local watchlist), `reports/` and `_site/` are gitignored.

## Scope

Version 0.2.0 ships the CLI (`analyse`, `batch`, `site`, `watchlist`), the local web app (`serve`) with a responsive, installable PWA shell, a static export for GitHub Pages, and the Pages workflow. Ollama remains optional: pass `--no-llm` or tick **Skip local model** to use the deterministic heuristics.

## License

MIT © Indraneel Rananaware. See [LICENSE](LICENSE).
