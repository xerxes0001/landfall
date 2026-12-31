/* landfall web app — no build step, no external requests. */
(() => {
  "use strict";

  const BOOT = window.__LANDFALL_BOOT__ || {
    mode: "static",
    version: "0.2.0",
    reports: [],
    watchlist: [],
    token_configured: false,
  };
  const LIVE = BOOT.mode === "live";
  const REPO_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
  const RING_C = 2 * Math.PI * 52;

  const VERDICTS = {
    landable: {
      label: "Landable",
      short: "Landable",
      desc: "Newcomers land here often and quickly. A well-scoped pull request has a real chance.",
    },
    worth_a_try: {
      label: "Worth a try",
      short: "Worth a try",
      desc: "Some first-timers get through, but expect a claim step or a wait before a merge.",
    },
    long_shot: {
      label: "Long shot",
      short: "Long shot",
      desc: "Few newcomers land here, or the process makes it slow. Read the claim gate before you write code.",
    },
    dont: {
      label: "Not likely",
      short: "Not likely",
      desc: "The last window gives a newcomer very little to work with as things stand.",
    },
  };

  const STANCES = {
    allowed: { label: "Allowed", tone: "good" },
    allowed_with_disclosure: { label: "Allowed with disclosure", tone: "teal" },
    conditional: { label: "Conditional", tone: "amber" },
    banned: { label: "Banned", tone: "coral" },
    unknown: { label: "Unknown", tone: "muted" },
  };

  const GATES = {
    none: { label: "No claim needed", tone: "good" },
    comment_claim: { label: "Comment to claim", tone: "teal" },
    checkbox_acknowledgement: { label: "Intent checkbox", tone: "amber" },
    assignment_required: { label: "Assignment required", tone: "amber" },
    maintainer_invite_only: { label: "Invite only", tone: "coral" },
    unclear: { label: "Unclear", tone: "muted" },
  };

  const DEGRADED_LABELS = {
    model_unavailable: "model unavailable, heuristic fallback",
    issues_unavailable: "recent issues unavailable, claim gate dropped",
    window_truncated: "window truncated",
  };

  const ERROR_HINTS = {
    token_missing:
      "Add GITHUB_TOKEN to .env on the server, or run anonymously (slower, lower confidence).",
    rate_limited:
      "GitHub's rate limit is exhausted for now. Wait a little, or use a token for a higher limit.",
    repo_not_found:
      "Check the spelling: GitHub needs owner/name exactly as it appears in the URL.",
    auth_error:
      "The GitHub token was rejected. Create a fresh fine-grained token with public-repository read access.",
    github_error:
      "GitHub did not answer as expected. Try again, or check the server log.",
    invalid_repo: "Use the owner/name form, like excalidraw/excalidraw.",
    network:
      "The landfall server is not reachable. Is `landfall serve` still running on the other device?",
  };

  const ICONS = {
    users:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8" r="3.2" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M3.5 19.5c.4-3.1 2.6-4.9 5.5-4.9s5.1 1.8 5.5 4.9M16 7.2a3 3 0 0 1 0 5.7m1.5 1.9c1.7.5 2.8 2 3 4.2" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
    clock:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M12 7.5V12l3.2 2" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    gate:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 20V5.5l7 2.3 7-2.3V20l-7-2.3L5 20Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M12 7.8V17.7" fill="none" stroke="currentColor" stroke-width="1.7"/></svg>',
    spark:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.5 13.9 9l5.6 1.9-5.6 1.9L12 18.4l-1.9-5.6L4.5 10.9 10.1 9 12 3.5Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M18.5 16.5v3m-1.5-1.5h3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>',
    star:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3.8 2.5 5.1 5.6.8-4 4 .9 5.6-5-2.7-5 2.7.9-5.6-4-4 5.6-.8L12 3.8Z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>',
    external:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M13.5 5H19v5.5M19 5l-8 8M10 6.5H6.5A1.5 1.5 0 0 0 5 8v9.5A1.5 1.5 0 0 0 6.5 19H16a1.5 1.5 0 0 0 1.5-1.5V14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    bookmark:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4.5h10a1 1 0 0 1 1 1V20l-6-3.6L6 20V5.5a1 1 0 0 1 1-1Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg>',
    bookmarkOn:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4.5h10a1 1 0 0 1 1 1V20l-6-3.6L6 20V5.5a1 1 0 0 1 1-1Z" fill="currentColor" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg>',
    copy:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8.5" y="8.5" width="10" height="11" rx="2" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M15.5 8.5V6.5a2 2 0 0 0-2-2h-6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h1" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
    download:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v11m0 0 4-4m-4 4-4-4M5 19h14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    link:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10.2 13.8a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1.4 1.4M13.8 10.2a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1.4-1.4" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
    retry:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19 12a7 7 0 1 1-2.1-5M19 4.5V9h-4.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    alert:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4 3.5 19h17L12 4Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M12 9.5v4.2m0 2.3v.2" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
    x:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6.5 6.5 11 11m0-11-11 11" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
    inbox:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4.5 13.5 6.8 6h10.4l2.3 7.5v4a1.5 1.5 0 0 1-1.5 1.5h-12a1.5 1.5 0 0 1-1.5-1.5v-4Z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><path d="M4.5 13.5h4.2l1 2.3h4.6l1-2.3h4.2" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>',
  };

  const state = {
    reports: Array.isArray(BOOT.reports) ? BOOT.reports.slice() : [],
    watchlist: Array.isArray(BOOT.watchlist) ? BOOT.watchlist.slice() : [],
    tokenConfigured: Boolean(BOOT.token_configured),
    docs: new Map(),
    currentId: null,
    loadingRepo: null,
    loadingReport: null,
    loadingStarted: 0,
    loadingTimer: null,
    lastRun: null,
    error: null,
    staticBundle: null,
    staticLoading: null,
    installPrompt: null,
    routeReady: false,
  };

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const reduceMotion = () =>
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function esc(value) {
    return String(value === null || value === undefined ? "" : value).replace(
      /[&<>"']/g,
      (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]),
    );
  }

  function safeRepo(fullName) {
    const text = String(fullName || "");
    return REPO_RE.test(text) ? text : null;
  }

  function repoParts(fullName) {
    const text = String(fullName || "");
    const index = text.indexOf("/");
    if (index < 0) return { owner: text, repo: "" };
    return { owner: text.slice(0, index), repo: text.slice(index + 1) };
  }

  function githubRepoUrl(fullName) {
    const safe = safeRepo(fullName);
    return safe ? `https://github.com/${safe}` : "https://github.com";
  }

  function fmtNumber(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "0";
    return new Intl.NumberFormat("en-US").format(n);
  }

  function fmtScore(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return 0;
    return Math.max(0, Math.min(100, Math.round(n)));
  }

  function pct(value, digits = 0) {
    const n = Number(value);
    if (!Number.isFinite(n)) return (0).toFixed(digits) + "%";
    return (n * 100).toFixed(digits) + "%";
  }

  function fmtDays(value) {
    if (value === null || value === undefined) return "—";
    const n = Number(value);
    if (!Number.isFinite(n)) return "—";
    const rounded = n >= 10 ? Math.round(n) : Math.round(n * 10) / 10;
    return `${rounded}d`;
  }

  function fmtStars(value) {
    const n = Number(value) || 0;
    if (n >= 1000000) return `${(n / 1000000).toFixed(1).replace(/\.0$/, "")}m`;
    if (n >= 1000) return `${(n / 1000).toFixed(n >= 10000 ? 0 : 1).replace(/\.0$/, "")}k`;
    return String(n);
  }

  function fmtDate(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value || "");
    return date.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  }

  function fmtShortDate(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value || "");
    return date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  }

  function timeAgo(value) {
    const date = new Date(value);
    const ms = date.getTime();
    if (Number.isNaN(ms)) return "";
    const seconds = Math.max(0, Math.round((Date.now() - ms) / 1000));
    if (seconds < 45) return "just now";
    const minutes = Math.round(seconds / 60);
    if (minutes < 60) return `${minutes}m ago`;
    const hours = Math.round(minutes / 60);
    if (hours < 24) return `${hours}h ago`;
    const days = Math.round(hours / 24);
    if (days < 14) return `${days}d ago`;
    return fmtDate(value);
  }

  function hashForReport(fullName) {
    const { owner, repo } = repoParts(fullName);
    return `#/report/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}`;
  }

  function parseRoute() {
    const hash = location.hash || "";
    const match = hash.match(/^#\/report\/([^/]+)\/([^/]+)$/);
    if (!match) return { view: "home" };
    try {
      const fullName = `${decodeURIComponent(match[1])}/${decodeURIComponent(match[2])}`;
      if (!safeRepo(fullName)) return { view: "home" };
      return { view: "report", fullName };
    } catch (error) {
      return { view: "home" };
    }
  }

  async function api(path, options = {}) {
    const init = { method: options.method || "GET", headers: {} };
    if (options.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(options.body);
    }
    let response;
    try {
      response = await fetch(path, init);
    } catch (error) {
      const wrapped = new Error("The server did not answer.");
      wrapped.code = "network";
      throw wrapped;
    }
    let payload = null;
    try {
      payload = await response.json();
    } catch (error) {
      payload = null;
    }
    if (!response.ok) {
      const detail = (payload && payload.error) || {};
      const wrapped = new Error(detail.message || `Request failed (${response.status})`);
      wrapped.code = detail.code || `http_${response.status}`;
      wrapped.status = response.status;
      throw wrapped;
    }
    return payload;
  }

  /* ---------------- theme, connection, toast ---------------- */
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    const meta = $("#theme-color");
    if (meta) meta.setAttribute("content", theme === "light" ? "#f4f2ec" : "#080a0b");
    const btn = $("#theme-btn");
    if (btn) {
      btn.setAttribute("aria-label", theme === "light" ? "Switch to dark theme" : "Switch to light theme");
      btn.setAttribute("title", theme === "light" ? "Switch to dark theme" : "Switch to light theme");
    }
  }

  function initTheme() {
    let saved = null;
    try {
      saved = localStorage.getItem("landfall-theme");
    } catch (error) {
      saved = null;
    }
    applyTheme(saved === "light" || saved === "dark" ? saved : "dark");
    const btn = $("#theme-btn");
    if (!btn) return;
    btn.addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
      applyTheme(next);
      try {
        localStorage.setItem("landfall-theme", next);
      } catch (error) {
        /* private mode: the toggle still works for this visit */
      }
    });
  }

  function initConnection() {
    const update = () => {
      const pill = $("#conn-pill");
      if (!pill) return;
      const online = navigator.onLine !== false;
      pill.dataset.state = online ? "online" : "offline";
      const label = $(".conn-label", pill);
      if (label) label.textContent = online ? "Online" : "Offline";
      pill.title = online ? "Connected" : "Offline — saved reports still open on this device";
    };
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    update();
  }

  let toastTimer = null;
  function toast(message) {
    const el = $("#toast");
    if (!el) return;
    el.textContent = message;
    el.classList.add("show");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => el.classList.remove("show"), 2600);
  }

  async function copyText(text, okMessage) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        toast(okMessage);
        return;
      }
    } catch (error) {
      /* fall through to the legacy path */
    }
    try {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      const ok = document.execCommand("copy");
      area.remove();
      toast(ok ? okMessage : "Copy failed — select the text manually");
    } catch (error) {
      toast("Copy failed");
    }
  }

  function downloadJSON(doc) {
    const fullName = (doc.repo && doc.repo.full_name) || "report";
    const blob = new Blob([JSON.stringify(doc, null, 2) + "\n"], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `landfall-${fullName.replace(/\//g, "__")}.json`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast("JSON downloaded");
  }

  /* ---------------- boot payload helpers ---------------- */
  function updateHint() {
    const hint = $("#form-hint");
    if (!hint || !LIVE) return;
    if (!state.tokenConfigured) {
      hint.classList.add("warn");
      hint.innerHTML =
        "No <code>GITHUB_TOKEN</code> on the server yet. Add it to <code>.env</code>, or tick <strong>Anonymous</strong> (slower, lower confidence).";
    } else {
      hint.classList.remove("warn");
      hint.textContent =
        "GitHub requests and local model calls run on this server; your token is never sent to the browser.";
    }
  }

  function applyMode() {
    if (LIVE) {
      updateHint();
      return;
    }
    $$(".live-only").forEach((el) => el.classList.add("is-static"));
    const form = $("#analyse-form");
    if (form) form.hidden = true;
    const callout = $("#static-callout");
    if (callout) callout.hidden = false;
    const hint = $("#form-hint");
    if (hint) hint.hidden = true;
    const examples = $("#examples");
    if (examples) examples.hidden = true;
    const savedSub = $("#saved-sub");
    if (savedSub) savedSub.textContent = "Reports captured in this read-only snapshot.";
  }

  /* ---------------- saved + watchlist lists ---------------- */
  function sortedReports() {
    return state.reports.slice().sort((a, b) => {
      const left = String((a && a.generated_at) || "");
      const right = String((b && b.generated_at) || "");
      if (left === right) return String(a.full_name || "").localeCompare(String(b.full_name || ""));
      return left < right ? 1 : -1;
    });
  }

  function verdictFor(key) {
    return VERDICTS[key] || VERDICTS.dont;
  }

  function renderSaved() {
    const list = $("#saved-list");
    const count = $("#saved-count");
    if (!list) return;
    if (count) count.textContent = String(state.reports.length);
    if (!state.reports.length) {
      list.innerHTML = `<div class="empty">${ICONS.inbox}<span>No reports yet. Run an analysis and it lands here for later.</span></div>`;
      return;
    }
    list.innerHTML = sortedReports()
      .map((report) => {
        const fullName = safeRepo(report.full_name) || "";
        if (!fullName) return "";
        const verdict = verdictFor(report.verdict);
        const active = state.currentId === fullName ? " is-active" : "";
        const sub = [
          timeAgo(report.generated_at),
          `${Number(report.window_days) || 0}d window`,
          `${Number(report.newcomer_landings) || 0} of ${Number(report.total_merged_prs) || 0} newcomers`,
        ]
          .filter(Boolean)
          .join(" · ");
        const degraded = report.degraded ? " · degraded" : "";
        return `<a class="report-item${active}" href="${esc(hashForReport(fullName))}">
          <span class="ri-main">
            <span class="ri-name">${esc(fullName)}</span>
            <span class="ri-sub">${esc(sub + degraded)}</span>
          </span>
          <span class="score-pill" data-verdict="${esc(verdictKey(report.verdict))}" title="${esc(verdict.label)} — ${fmtScore(report.score)} of 100">
            <b>${fmtScore(report.score)}</b><small>${esc(verdict.short)}</small>
          </span>
        </a>`;
      })
      .join("");
  }

  function verdictKey(key) {
    return VERDICTS[key] ? key : "dont";
  }

  function renderWatchlist() {
    const list = $("#watchlist-list");
    const count = $("#watchlist-count");
    if (!list || !LIVE) return;
    if (count) count.textContent = String(state.watchlist.length);
    if (!state.watchlist.length) {
      list.innerHTML = `<div class="empty">${ICONS.bookmark}<span>Nothing pinned yet. Add owner/repo above, or tap Watch on a report.</span></div>`;
      return;
    }
    list.innerHTML = state.watchlist
      .map((repo) => {
        const busy = state.loadingRepo === repo;
        return `<div class="watch-item">
          <span class="watch-name" title="${esc(repo)}">${esc(repo)}</span>
          <button type="button" class="btn-mini" data-run-repo="${esc(repo)}" ${busy ? "disabled" : ""}>${busy ? "Running…" : "Analyse"}</button>
          <button type="button" class="btn-mini icon-only" data-remove-repo="${esc(repo)}" aria-label="Remove ${esc(repo)} from the watchlist" title="Remove">${ICONS.x}</button>
        </div>`;
      })
      .join("");
  }

  function renderLists() {
    renderSaved();
    renderWatchlist();
  }

  function updateWatchButtons() {
    const fullName = state.currentId;
    if (!fullName) return;
    const watching = state.watchlist.includes(fullName);
    $$('#report-root [data-action="watch"]').forEach((btn) => {
      btn.classList.toggle("is-on", watching);
      btn.setAttribute("aria-pressed", watching ? "true" : "false");
      btn.innerHTML = `${watching ? ICONS.bookmarkOn : ICONS.bookmark}<span>${watching ? "Watching" : "Watch"}</span>`;
    });
  }

  /* ---------------- loading + error cards ---------------- */
  function loadingHTML(repo, analysing) {
    const sub = analysing
      ? "Reading merged PRs, first-time authors and contribution files. Usually 10–60 seconds; cached runs are instant."
      : "Opening the saved report…";
    return `<div class="card analysing">
      <div class="analysing-top">
        <div class="spinner" aria-hidden="true"></div>
        <div>
          <h3>${analysing ? "Analysing" : "Opening"} ${esc(repo)}</h3>
          <p class="sub">${sub}</p>
        </div>
        ${analysing ? '<span class="timer" id="loading-elapsed" aria-hidden="true">0s</span>' : ""}
      </div>
      <div class="skeleton-grid" aria-hidden="true"><div class="sk"></div><div class="sk"></div><div class="sk"></div><div class="sk"></div></div>
    </div>`;
  }

  function errorHTML(error) {
    const code = error.code || "request_failed";
    const hint =
      ERROR_HINTS[code] ||
      "Something went wrong while running the analysis. The details above come straight from the server.";
    const retry = state.lastRun ? `<button type="button" class="btn btn-ghost" data-action="retry">${ICONS.retry}<span>Try again</span></button>` : "";
    const anon =
      code === "token_missing"
        ? '<button type="button" class="btn btn-primary" data-action="retry-anon"><span>Run anonymously</span></button>'
        : "";
    return `<div class="card error-card error-state">
      <div class="signal-head">
        <span class="signal-icon">${ICONS.alert}</span>
        <div>
          <span class="error-code">${esc(code)}</span>
          <h3>Couldn't analyse ${esc(error.repo || "that repository")}</h3>
        </div>
      </div>
      <p>${esc(error.message || "The request failed.")}</p>
      <p class="signal-detail">${esc(hint)}</p>
      <div class="error-actions">${anon}${retry}</div>
    </div>`;
  }

  /* ---------------- report rendering ---------------- */
  function quoteListHTML(quotes, sourceKey) {
    if (!Array.isArray(quotes) || !quotes.length) return "";
    const items = quotes
      .map((quote) => {
        const source = quote && quote[sourceKey] ? quote[sourceKey] : "";
        const text = quote && quote.text ? quote.text : "";
        if (!text) return "";
        return `<li class="quote"><span class="q-src">${esc(source)}</span><blockquote>${esc(text)}</blockquote></li>`;
      })
      .filter(Boolean);
    return items.length ? `<ul class="quotes">${items.join("")}</ul>` : "";
  }

  function reportHeadHTML(doc, fullName) {
    const repo = doc.repo || {};
    const windowInfo = doc.window || {};
    const score = doc.score || {};
    const degraded = Boolean(doc.degraded);
    const reasons = Array.isArray(doc.degraded_reasons) ? doc.degraded_reasons : [];
    const chips = [];
    chips.push(`<span class="chip">${ICONS.star}${esc(fmtStars(repo.stars))} stars</span>`);
    const start = fmtShortDate(windowInfo.start);
    const end = fmtShortDate(windowInfo.end);
    const windowText = start && end ? `${Number(windowInfo.effective_days) || 0} days · ${start} → ${end}` : `${Number(windowInfo.effective_days) || 0} days`;
    chips.push(`<span class="chip">${esc(windowText)}</span>`);
    chips.push(`<span class="chip" title="Analysed ${esc(doc.generated_at || "")}">${esc(timeAgo(doc.generated_at))}</span>`);
    chips.push(`<span class="chip mono">v${esc(doc.tool_version || "?")}</span>`);
    chips.push(`<span class="chip">${esc(confidenceLabel(score.confidence))}</span>`);
    if (degraded) {
      const labels = reasons.length
        ? reasons.map((reason) => DEGRADED_LABELS[reason] || reason)
        : ["heuristic fallback"];
      chips.push(`<span class="chip warn" title="${esc(labels.join("; "))}">${ICONS.alert}Degraded: ${esc(labels.join(", "))}</span>`);
    }
    const watching = state.watchlist.includes(fullName);
    const watchButton = LIVE
      ? `<button type="button" class="btn btn-ghost${watching ? " is-on" : ""}" data-action="watch" aria-pressed="${watching ? "true" : "false"}">${watching ? ICONS.bookmarkOn : ICONS.bookmark}<span>${watching ? "Watching" : "Watch"}</span></button>`
      : "";
    return `<div class="card">
      <div class="report-head">
        <div class="report-title">
          <h2 class="repo">
            <a href="${esc(githubRepoUrl(fullName))}" target="_blank" rel="noopener noreferrer">${esc(fullName)}</a>
            ${ICONS.external}
          </h2>
          <div class="chips">${chips.join("")}</div>
        </div>
        <div class="report-actions">
          ${watchButton}
          <button type="button" class="btn btn-ghost" data-action="copy-link">${ICONS.link}<span>Share</span></button>
          <button type="button" class="btn btn-ghost" data-action="copy-json">${ICONS.copy}<span>Copy JSON</span></button>
          <button type="button" class="btn btn-ghost" data-action="download">${ICONS.download}<span>Download</span></button>
        </div>
      </div>
    </div>`;
  }

  function confidenceLabel(confidence) {
    const text = String(confidence || "low");
    return `${text.charAt(0).toUpperCase()}${text.slice(1)} confidence`;
  }

  function verdictHTML(doc) {
    const score = doc.score || {};
    const key = verdictKey(score.verdict);
    const verdict = VERDICTS[key];
    const total = fmtScore(score.total);
    const offset = RING_C * (1 - total / 100);
    const confidence = String(score.confidence || "low");
    const caps = Array.isArray(score.caps_applied) ? score.caps_applied : [];
    const capChip = caps.includes("banned")
      ? '<span class="chip warn">capped at 30 · AI help banned</span>'
      : "";
    return `<div class="card verdict-card" data-verdict="${esc(key)}">
      <div class="verdict-top">
        <div class="ring" role="img" aria-label="Score ${total} out of 100">
          <svg viewBox="0 0 120 120" aria-hidden="true">
            <circle class="ring-track" cx="60" cy="60" r="52"></circle>
            <circle class="ring-value" cx="60" cy="60" r="52" stroke-dasharray="${RING_C.toFixed(2)}" stroke-dashoffset="${offset.toFixed(2)}"></circle>
          </svg>
          <div class="ring-center"><span class="ring-score">${total}</span><span class="ring-total">/ 100</span></div>
        </div>
        <div class="verdict-copy">
          <div class="verdict-label">
            <h2>${esc(verdict.label)}</h2>
            <span class="chip">${esc(confidenceLabel(confidence))}</span>
            ${capChip}
          </div>
          <p>${esc(verdict.desc)}</p>
        </div>
      </div>
      <p class="why"><strong>Why:</strong> ${esc(score.why || "No explanation was recorded.")}</p>
    </div>`;
  }

  function acceptanceHTML(doc) {
    const a = doc.newcomer_acceptance;
    if (!a) {
      return (doc.degraded_reasons || []).includes("acceptance_unavailable")
        ? '<p class="signal-note">Newcomer acceptance unavailable: GitHub request failed.</p>'
        : "";
    }
    const label = a.is_estimate ? " (estimate)" : "";
    const rate = Number.isFinite(a.rate) ? pct(a.rate, 1) : "No eligible closed PRs found";
    return `<p class="signal-note"><strong>Newcomer acceptance: ${rate}${label}</strong><br>
      ${fmtNumber(a.merged)} merged · ${fmtNumber(a.closed_unmerged)} closed without merging</p>
      <p class="signal-detail">PRs closed in this window by authors with no earlier merge at its start. Open PRs excluded. Does not affect the score.</p>`;
  }

  function newcomerSignalHTML(doc) {
    const n = doc.newcomers || {};
    const total = Number(n.total_merged_prs) || 0;
    const landings = Number(n.newcomer_landings) || 0;
    const share = Number(n.newcomer_share) || 0;
    const distinct = Number(n.distinct_authors) || 0;
    const checked = Number(n.authors_checked) || 0;
    const bots = Number(n.bot_prs_excluded) || 0;
    const ghosts = Number(n.ghost_authors) || 0;
    const shareWidth = Math.max(0, Math.min(100, share * 100));
    const note = n.is_estimate
      ? "<strong>Estimate:</strong> PR search results or author histories were incomplete."
      : total > 0
        ? `<strong>${pct(share, 1)}</strong> of merged human PRs were first landings by new contributors.`
        : "No merged human pull requests in this window, so there is no landing rate to measure.";
    const detail = [
      `${fmtNumber(distinct)} distinct authors`,
      `${fmtNumber(checked)} author histories checked`,
      `${fmtNumber(bots)} bot PRs excluded`,
      ghosts ? `${fmtNumber(ghosts)} deleted accounts kept in the denominator` : "",
    ]
      .filter(Boolean)
      .join(" · ");
    return `<article class="card signal">
      <div class="signal-head">
        <span class="signal-icon">${ICONS.users}</span>
        <h3>Newcomer landings</h3>
        <span class="signal-tag">45%</span>
      </div>
      <div class="signal-main"><span class="signal-big">${fmtNumber(landings)}<small>of ${fmtNumber(total)} merged</small></span></div>
      <div class="bar" role="img" aria-label="${pct(share, 1)} newcomer share"><span style="width:${shareWidth.toFixed(1)}%"></span></div>
      <p class="signal-note">${note}</p>
      <p class="signal-detail">${esc(detail)}</p>
      ${acceptanceHTML(doc)}
    </article>`;
  }

  function latencySignalHTML(doc) {
    const latency = doc.latency || {};
    const sample = Number(latency.sample_size) || 0;
    const hasRange = latency.min_days !== null && latency.min_days !== undefined && latency.max_days !== null && latency.max_days !== undefined;
    const range = hasRange ? `Fastest ${fmtDays(latency.min_days)} · slowest ${fmtDays(latency.max_days)}` : "";
    return `<article class="card signal">
      <div class="signal-head">
        <span class="signal-icon">${ICONS.clock}</span>
        <h3>Newcomer latency</h3>
        <span class="signal-tag">25%</span>
      </div>
      ${
        sample > 0
          ? `<div class="stat-pair">
              <div class="stat"><div class="stat-v">${esc(fmtDays(latency.median_days))}</div><div class="stat-k">Median open → merge</div></div>
              <div class="stat"><div class="stat-v">${esc(fmtDays(latency.p90_days))}</div><div class="stat-k">90th percentile</div></div>
            </div>
            <p class="signal-detail">Measured on <strong>${fmtNumber(sample)}</strong> newcomer PR${sample === 1 ? "" : "s"}${range ? ` · ${esc(range)}` : ""}.${sample < 5 ? " Fewer than five PRs, so confidence is capped." : ""}</p>`
          : `<p class="signal-note">No confirmed newcomer merges to time in this window.</p>`
      }
    </article>`;
  }

  function gateSignalHTML(doc, fullName) {
    const gate = doc.claim_gate;
    if (!gate) {
      return `<article class="card signal">
        <div class="signal-head">
          <span class="signal-icon">${ICONS.gate}</span>
          <h3>Claim gate</h3>
          <span class="signal-tag">15%</span>
        </div>
        <div class="signal-main"><span class="stance-pill" data-tone="muted">Not measured</span></div>
        <p class="signal-note">The recent-issues fetch failed, so the gate signal was dropped and the score renormalised over the other three signals.</p>
      </article>`;
    }
    const meta = GATES[gate.gate] || GATES.unclear;
    const quotes = quoteListHTML(gate.quotes, "source");
    const examples = Array.isArray(gate.claimed_examples) ? gate.claimed_examples : [];
    const { owner, repo } = repoParts(fullName);
    const exampleLinks = examples.length
      ? `<div class="issue-links"><span>Examples in the open-issue sample:</span>${examples
          .map((num) => {
            const n = Number(num);
            if (!Number.isInteger(n) || n <= 0) return "";
            return `<a href="https://github.com/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/issues/${n}" target="_blank" rel="noopener noreferrer">#${n}</a>`;
          })
          .join("")}</div>`
      : "";
    const review = gate.needs_review ? '<span class="chip warn">needs review</span>' : "";
    return `<article class="card signal">
      <div class="signal-head">
        <span class="signal-icon">${ICONS.gate}</span>
        <h3>Claim gate</h3>
        <span class="signal-tag">15%</span>
      </div>
      <div class="signal-main">
        <span class="stance-pill" data-tone="${esc(meta.tone)}">${esc(meta.label)}</span>
        <span class="signal-detail">${esc(`confidence ${(Number(gate.confidence) || 0).toFixed(2)}`)} · ${esc(gate.source || "unknown")}</span>
      </div>
      <p class="signal-note">${esc(gate.how_to_claim || "No instructions were extracted.")}</p>
      ${exampleLinks}
      ${quotes}
      <div class="signal-foot">${review}</div>
    </article>`;
  }

  function aiSignalHTML(doc) {
    const ai = doc.ai_policy || {};
    const meta = STANCES[ai.stance] || STANCES.unknown;
    const sourceLabels = {
      model: "read by the local model",
      heuristic: "heuristic reading",
      prefilter: "prefilter: no AI terms in the candidate files",
    };
    const sourceLabel = sourceLabels[ai.source] || ai.source || "unknown source";
    const quotes = quoteListHTML(ai.quotes, "path");
    const conditions = Array.isArray(ai.conditions) ? ai.conditions.filter(Boolean) : [];
    const conditionChips = conditions.length
      ? `<div class="issue-links"><span>Conditions:</span>${conditions.map((item) => `<span class="chip mono">${esc(item)}</span>`).join("")}</div>`
      : "";
    const review = ai.needs_review ? '<span class="chip warn">needs review</span>' : "";
    const emptyQuote = !quotes
      ? `<p class="signal-detail">${ai.source === "prefilter" ? "No candidate contribution file mentions AI tools, so the model was not asked." : "No verbatim quote survived verification."}</p>`
      : "";
    return `<article class="card signal">
      <div class="signal-head">
        <span class="signal-icon">${ICONS.spark}</span>
        <h3>AI-assisted contributions</h3>
        <span class="signal-tag">15%</span>
      </div>
      <div class="signal-main">
        <span class="stance-pill" data-tone="${esc(meta.tone)}">${esc(meta.label)}</span>
        <span class="signal-detail">${esc(`confidence ${(Number(ai.confidence) || 0).toFixed(2)}`)} · ${esc(sourceLabel)}</span>
      </div>
      <p class="signal-note">${esc(ai.one_line || "No stated position was found.")}</p>
      ${conditionChips}
      ${quotes}
      ${emptyQuote}
      <div class="signal-foot">${review}</div>
    </article>`;
  }

  function anatomyHTML(doc) {
    const score = doc.score || {};
    const components = score.components || {};
    const rows = [
      ["newcomer", "Newcomer landings"],
      ["latency", "Newcomer latency"],
      ["gate", "Claim gate"],
      ["ai", "AI policy"],
    ];
    const html = rows
      .map(([key, label]) => {
        const comp = components[key] || {};
        const weight = Number(comp.weight) || 0;
        const present = Boolean(comp.present);
        const value = comp.value === null || comp.value === undefined ? null : Number(comp.value);
        const width = present && value !== null ? Math.max(0, Math.min(100, value * 100)) : 0;
        const shown = present && value !== null ? pct(value, 0) : "—";
        return `<div class="comp-row${present ? "" : " is-off"}">
          <span class="comp-name"><span class="w">${weight} pts</span><span>${esc(label)}</span></span>
          <div class="bar" role="img" aria-label="${esc(label)}: ${present ? shown : "not measured"}"><span style="width:${width.toFixed(1)}%"></span></div>
          <span class="comp-val">${esc(shown)}</span>
        </div>`;
      })
      .join("");
    const caps = [];
    if (Array.isArray(score.caps_applied) && score.caps_applied.includes("banned")) caps.push("AI ban caps the total at 30");
    const denom = Number(score.weight_denominator);
    const foot = [
      `Weight denominator ${Number.isFinite(denom) ? denom : 0} of 100`,
      `confidence ${score.confidence || "low"}`,
      ...caps,
    ];
    return `<div class="card anatomy">
      <div class="anatomy-head">
        <h3>Score anatomy</h3>
        <span class="meta">weighted average over the signals that had data</span>
      </div>
      ${html}
      <div class="anatomy-foot">${foot.map((item) => `<span class="chip">${esc(item)}</span>`).join("")}</div>
    </div>`;
  }

  function reportHTML(doc) {
    const fullName = safeRepo(doc.repo && doc.repo.full_name);
    if (!fullName) {
      return errorHTML({ repo: "this report", code: "invalid_report", message: "The saved document has no valid repository name." });
    }
    const schema = doc.schema_version || 1;
    return `<div class="report">
      ${reportHeadHTML(doc, fullName)}
      ${verdictHTML(doc)}
      <div class="signals">
        ${newcomerSignalHTML(doc)}
        ${latencySignalHTML(doc)}
        ${gateSignalHTML(doc, fullName)}
        ${aiSignalHTML(doc)}
      </div>
      ${anatomyHTML(doc)}
      <details class="raw">
        <summary>Raw JSON document · schema v${esc(schema)}</summary>
        <pre>${esc(JSON.stringify(doc, null, 2))}</pre>
      </details>
    </div>`;
  }

  /* ---------------- result zone ---------------- */
  function stopLoadingTimer() {
    if (state.loadingTimer !== null) {
      window.clearInterval(state.loadingTimer);
      state.loadingTimer = null;
    }
  }

  function startLoadingTimer() {
    stopLoadingTimer();
    state.loadingTimer = window.setInterval(() => {
      const el = $("#loading-elapsed");
      if (!el || !state.loadingRepo) return;
      el.textContent = `${Math.floor((Date.now() - state.loadingStarted) / 1000)}s`;
    }, 250);
  }

  function renderResult() {
    const zone = $("#result-zone");
    const root = $("#report-root");
    if (!zone || !root) return;

    if (state.loadingRepo) {
      zone.hidden = false;
      root.innerHTML = loadingHTML(state.loadingRepo, true);
      const elapsed = $("#loading-elapsed");
      if (elapsed) elapsed.textContent = `${Math.floor((Date.now() - state.loadingStarted) / 1000)}s`;
      return;
    }
    stopLoadingTimer();
    if (state.error) {
      zone.hidden = false;
      root.innerHTML = errorHTML(state.error);
      return;
    }
    if (state.loadingReport) {
      zone.hidden = false;
      root.innerHTML = loadingHTML(state.loadingReport, false);
      return;
    }
    const doc = state.currentId ? state.docs.get(state.currentId) : null;
    if (doc) {
      zone.hidden = false;
      root.innerHTML = reportHTML(doc);
      return;
    }
    zone.hidden = true;
    root.innerHTML = "";
  }

  function render() {
    renderResult();
    renderLists();
  }

  function scrollToResult(smooth = true) {
    const zone = $("#result-zone");
    if (!zone || zone.hidden) return;
    const top = zone.getBoundingClientRect().top + window.scrollY - 76;
    window.scrollTo({ top: Math.max(0, top), behavior: smooth && !reduceMotion() ? "smooth" : "auto" });
  }

  /* ---------------- live actions ---------------- */
  async function refreshState({ silent = false } = {}) {
    if (!LIVE) return;
    try {
      const payload = await api("api/state");
      state.reports = Array.isArray(payload.reports) ? payload.reports : [];
      state.watchlist = Array.isArray(payload.watchlist) ? payload.watchlist : [];
      if (typeof payload.token_configured === "boolean") state.tokenConfigured = payload.token_configured;
      updateHint();
      renderLists();
    } catch (error) {
      if (!silent) toast("Could not refresh from the server");
    }
  }

  function defaultOptions() {
    return { windowDays: 90, noLlm: false, acceptance: false, refresh: false, anonymous: false };
  }

  function readOptions() {
    const checked = $('input[name="window"]:checked');
    const windowDays = Number(checked ? checked.value : 90) || 90;
    return {
      windowDays,
      noLlm: Boolean($("#opt-no-llm") && $("#opt-no-llm").checked),
      acceptance: Boolean($("#opt-acceptance") && $("#opt-acceptance").checked),
      refresh: Boolean($("#opt-refresh") && $("#opt-refresh").checked),
      anonymous: Boolean($("#opt-anonymous") && $("#opt-anonymous").checked),
    };
  }

  function setBusy(busy) {
    const form = $("#analyse-form");
    if (form) form.classList.toggle("is-busy", busy);
    const button = $("#analyse-btn");
    if (button) {
      button.disabled = busy;
      const label = $(".btn-label", button);
      if (label) label.textContent = busy ? "Analysing…" : "Analyse";
    }
    const input = $("#repo-input");
    if (input) input.disabled = busy;
    renderWatchlist();
  }

  async function runAnalysis(repo, options) {
    if (!LIVE) return;
    const clean = String(repo || "").trim();
    const input = $("#repo-input");
    if (!safeRepo(clean)) {
      const hint = $("#form-hint");
      if (hint) {
        hint.classList.add("warn");
        hint.textContent = "Use owner/repo, like excalidraw/excalidraw.";
      }
      if (input) {
        input.focus();
        input.select();
      }
      return;
    }
    if (state.loadingRepo) return;

    state.lastRun = { repo: clean, options: { ...options } };
    state.loadingRepo = clean;
    state.loadingReport = null;
    state.loadingStarted = Date.now();
    state.error = null;
    if (input) input.value = clean;
    setBusy(true);
    render();
    scrollToResult(true);
    startLoadingTimer();

    try {
      const payload = await api("api/analyse", {
        method: "POST",
        body: {
          repo: clean,
          window: options.windowDays,
          no_llm: options.noLlm,
          acceptance: options.acceptance,
          refresh: options.refresh,
          anonymous: options.anonymous,
        },
      });
      const doc = payload.document;
      const fullName = safeRepo(doc && doc.repo && doc.repo.full_name) || clean;
      state.docs.set(fullName, doc);
      state.currentId = fullName;
      state.loadingRepo = null;
      setBusy(false);
      render();
      await refreshState({ silent: true });
      navigate(hashForReport(fullName));
      if (payload.exit_code === 2 || doc.degraded) {
        toast("Done — degraded report, heuristic fallback in use");
      } else {
        toast("Analysis complete");
      }
    } catch (error) {
      state.loadingRepo = null;
      state.loadingReport = null;
      state.error = {
        repo: clean,
        code: error.code || "request_failed",
        message: error.message || "The request failed.",
      };
      setBusy(false);
      render();
    }
  }

  async function updateWatchlist(repo, action) {
    if (!LIVE) return;
    try {
      const payload = await api("api/watchlist", { method: "POST", body: { repo, action } });
      state.watchlist = Array.isArray(payload.watchlist) ? payload.watchlist : state.watchlist;
      renderWatchlist();
      updateWatchButtons();
      renderSaved();
      if (action === "add") toast(payload.changed ? `Watching ${repo}` : `Already watching ${repo}`);
      else toast(payload.changed ? `Removed ${repo}` : `${repo} was not on the watchlist`);
    } catch (error) {
      toast(error.message || "Could not update the watchlist");
    }
  }

  function navigate(hash) {
    if (location.hash === hash) {
      handleRoute(true);
    } else {
      location.hash = hash;
    }
  }

  /* ---------------- routing ---------------- */
  function loadStaticBundle() {
    if (state.staticBundle) return Promise.resolve(state.staticBundle);
    if (!state.staticLoading) {
      state.staticLoading = fetch("data/reports.json", { cache: "no-cache" })
        .then((response) => {
          if (!response.ok) throw new Error("The snapshot data file is missing.");
          return response.json();
        })
        .then((payload) => {
          state.staticBundle = (payload && payload.reports) || {};
          return state.staticBundle;
        })
        .finally(() => {
          state.staticLoading = null;
        });
    }
    return state.staticLoading;
  }

  async function openReport(fullName) {
    if (!safeRepo(fullName)) return;
    const scrollAfter = state.routeReady;
    state.error = null;
    state.currentId = fullName;

    if (state.docs.has(fullName)) {
      state.loadingReport = null;
      render();
      if (scrollAfter) scrollToResult(true);
      return;
    }

    state.loadingReport = fullName;
    render();
    try {
      let document_ = null;
      if (LIVE) {
        const { owner, repo } = repoParts(fullName);
        const payload = await api(
          `api/reports/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}`,
        );
        document_ = payload.document;
      } else {
        const bundle = await loadStaticBundle();
        document_ = bundle[fullName] || null;
        if (!document_) {
          const error = new Error("This report is not part of the snapshot.");
          error.code = "report_not_found";
          throw error;
        }
      }
      if (state.currentId !== fullName) return;
      state.docs.set(fullName, document_);
      state.loadingReport = null;
      render();
    } catch (error) {
      if (state.currentId !== fullName) return;
      state.loadingReport = null;
      state.currentId = null;
      state.error = {
        repo: fullName,
        code: error.code || "report_not_found",
        message: error.message || "The report could not be opened.",
      };
      render();
    }
  }

  function handleRoute(fromNavigate = false) {
    const route = parseRoute();
    if (route.view === "report") {
      openReport(route.fullName);
    } else {
      state.currentId = null;
      state.loadingReport = null;
      state.error = null;
      render();
    }
    state.routeReady = true;
  }

  /* ---------------- events ---------------- */
  function initEvents() {
    const form = $("#analyse-form");
    if (form) {
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        const input = $("#repo-input");
        const repo = input ? input.value.trim() : "";
        if (!repo) {
          const hint = $("#form-hint");
          if (hint) {
            hint.classList.add("warn");
            hint.textContent = "Enter a repository as owner/repo.";
          }
          if (input) input.focus();
          return;
        }
        runAnalysis(repo, readOptions());
      });
    }

    const input = $("#repo-input");
    if (input) {
      input.addEventListener("input", updateHint);
    }

    const examples = $("#examples");
    if (examples && LIVE) {
      examples.addEventListener("click", (event) => {
        const button = event.target.closest("[data-example]");
        if (!button) return;
        runAnalysis(button.dataset.example, readOptions());
      });
    }

    const watchForm = $("#watchlist-form");
    if (watchForm) {
      watchForm.addEventListener("submit", (event) => {
        event.preventDefault();
        const field = $("#watch-input");
        const repo = field ? field.value.trim() : "";
        if (!safeRepo(repo)) {
          toast("Use owner/repo, like excalidraw/excalidraw");
          if (field) field.focus();
          return;
        }
        updateWatchlist(repo, "add").then(() => {
          if (field) field.value = "";
        });
      });
    }

    const watchList = $("#watchlist-list");
    if (watchList) {
      watchList.addEventListener("click", (event) => {
        const remove = event.target.closest("[data-remove-repo]");
        if (remove) {
          updateWatchlist(remove.dataset.removeRepo, "remove");
          return;
        }
        const run = event.target.closest("[data-run-repo]");
        if (run && !run.disabled) {
          runAnalysis(run.dataset.runRepo, readOptions());
        }
      });
    }

    const reportRoot = $("#report-root");
    if (reportRoot) {
      reportRoot.addEventListener("click", (event) => {
        const button = event.target.closest("[data-action]");
        if (!button) return;
        const action = button.dataset.action;
        const doc = state.currentId ? state.docs.get(state.currentId) : null;
        if (action === "watch" && doc) {
          const fullName = doc.repo.full_name;
          updateWatchlist(fullName, state.watchlist.includes(fullName) ? "remove" : "add");
        } else if (action === "copy-json" && doc) {
          copyText(JSON.stringify(doc, null, 2), "JSON copied");
        } else if (action === "copy-link" && doc) {
          copyText(`${location.origin}${location.pathname}${hashForReport(doc.repo.full_name)}`, "Link copied");
        } else if (action === "download" && doc) {
          downloadJSON(doc);
        } else if (action === "retry" && state.lastRun) {
          runAnalysis(state.lastRun.repo, state.lastRun.options);
        } else if (action === "retry-anon" && state.lastRun) {
          const anonymous = $("#opt-anonymous");
          if (anonymous) anonymous.checked = true;
          runAnalysis(state.lastRun.repo, { ...state.lastRun.options, anonymous: true });
        }
      });
    }

    document.addEventListener("keydown", (event) => {
      if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target;
      const tag = target && target.tagName ? target.tagName.toLowerCase() : "";
      if (tag === "input" || tag === "textarea" || tag === "select" || (target && target.isContentEditable)) return;
      if (!LIVE) return;
      const field = $("#repo-input");
      if (field && !field.disabled) {
        event.preventDefault();
        field.focus();
        field.select();
      }
    });

    window.addEventListener("hashchange", () => handleRoute(true));
  }

  function initInstallPrompt() {
    window.addEventListener("beforeinstallprompt", (event) => {
      event.preventDefault();
      state.installPrompt = event;
      const button = $("#install-btn");
      if (button) button.hidden = false;
    });
    const button = $("#install-btn");
    if (button) {
      button.addEventListener("click", async () => {
        if (!state.installPrompt) return;
        state.installPrompt.prompt();
        try {
          await state.installPrompt.userChoice;
        } catch (error) {
          /* dismissed */
        }
        state.installPrompt = null;
        button.hidden = true;
      });
    }
    window.addEventListener("appinstalled", () => {
      state.installPrompt = null;
      const install = $("#install-btn");
      if (install) install.hidden = true;
      toast("landfall installed");
    });
  }

  function initServiceWorker() {
    if (!("serviceWorker" in navigator)) return;
    const local = location.hostname === "localhost" || location.hostname === "127.0.0.1";
    if (location.protocol !== "https:" && !local) return;
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("sw.js").catch(() => {
        /* offline shell is a progressive enhancement */
      });
    });
  }

  function init() {
    initTheme();
    initConnection();
    applyMode();
    initEvents();
    initInstallPrompt();
    initServiceWorker();
    const versionEl = $("#brand-version");
    if (versionEl && BOOT.version) versionEl.textContent = `v${BOOT.version}`;
    const footerVersion = $("#footer-version");
    if (footerVersion && BOOT.version) footerVersion.textContent = `v${BOOT.version}`;
    render();
    handleRoute(false);
    if (LIVE) refreshState({ silent: true });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
