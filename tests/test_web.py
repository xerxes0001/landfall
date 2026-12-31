from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from landfall.github.client import (
    AuthError,
    GitHubError,
    Pool,
    RateLimitExhausted,
    RepoNotFound,
)
from landfall.web.server import (
    ServerConfig,
    create_server,
    startup_lines,
    updated_config,
)

pytestmark = pytest.mark.enable_socket


def _report_doc(
    full_name: str = "o/r",
    *,
    total: int = 80,
    verdict: str = "landable",
    stars: int = 42,
    generated_at: str = "2026-12-25T10:00:00+00:00",
    degraded: bool = False,
) -> dict:
    return {
        "schema_version": 1,
        "tool_version": "0.2.0",
        "generated_at": generated_at,
        "repo": {
            "full_name": full_name,
            "stars": stars,
            "archived": False,
            "default_branch": "main",
        },
        "window": {
            "requested_days": 90,
            "effective_days": 90,
            "start": "2026-09-26T00:00:00+00:00",
            "end": generated_at,
            "truncated": False,
        },
        "newcomers": {
            "total_merged_prs": 20,
            "bot_prs_excluded": 1,
            "ghost_authors": 0,
            "distinct_authors": 5,
            "authors_checked": 5,
            "newcomer_landings": 2,
            "newcomer_share": 0.1,
            "is_estimate": False,
        },
        "score": {
            "total": total,
            "verdict": verdict,
            "confidence": "medium",
            "why": "because",
            "weight_denominator": 100,
        },
        "degraded": degraded,
        "degraded_reasons": ["model_unavailable"] if degraded else [],
    }


def _request(
    server,
    method: str,
    path: str,
    *,
    body=None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    port = int(server.server_address[1])
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    request_headers = dict(headers or {})
    data: bytes | None = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json")
    try:
        connection.request(method, path, body=data, headers=request_headers)
        response = connection.getresponse()
        raw = response.read()
        return (
            response.status,
            {key.lower(): value for key, value in response.getheaders()},
            raw,
        )
    finally:
        connection.close()


def _payload(raw: bytes) -> dict:
    return json.loads(raw.decode("utf-8"))


@pytest.fixture
def make_server(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.chdir(tmp_path)
    started: list[tuple] = []

    def make(
        *,
        runner=None,
        out_dir: Path | None = None,
        data_dir: Path | None = None,
    ):
        config = ServerConfig(
            host="127.0.0.1",
            port=0,
            out_dir=Path(out_dir or tmp_path / "reports"),
            data_dir=Path(data_dir or tmp_path / ".landfall"),
        )
        server = create_server(config, runner=runner)
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        thread.start()
        started.append((server, thread))
        return server

    yield make

    for server, thread in started:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def fake_runner():
    calls: list[tuple[str, dict]] = []

    def runner(repo: str, **kwargs):
        calls.append((repo, kwargs))
        return SimpleNamespace(
            document=SimpleNamespace(
                model_dump=lambda mode="json": {"repo": {"full_name": repo}, "ok": True}
            ),
            exit_code=0,
            elapsed_seconds=1.25,
            json_path=Path("reports/o__r.json"),
        )

    runner.calls = calls
    return runner


def test_health_and_state_report_version_and_token_status(make_server, monkeypatch):
    server = make_server()

    status, headers, raw = _request(server, "GET", "/api/health")
    assert status == 200
    assert headers["content-type"].startswith("application/json")
    assert headers["cache-control"] == "no-store"
    assert headers["x-content-type-options"] == "nosniff"
    assert _payload(raw) == {
        "ok": True,
        "name": "landfall",
        "version": "0.2.0",
        "mode": "live",
        "token_configured": False,
    }

    status, _, raw = _request(server, "GET", "/api/state")
    state = _payload(raw)
    assert status == 200
    assert state["mode"] == "live"
    assert state["version"] == "0.2.0"
    assert state["reports"] == []
    assert state["watchlist"] == []
    assert state["token_configured"] is False
    assert state["generated_at"]

    monkeypatch.setenv("GITHUB_TOKEN", "secret-token")
    status, _, raw = _request(server, "GET", "/api/state")
    assert _payload(raw)["token_configured"] is True
    status, _, raw = _request(server, "GET", "/api/health")
    assert _payload(raw)["token_configured"] is True
    # The token itself must never leak into any response.
    assert b"secret-token" not in raw


def test_unknown_routes_return_404(make_server):
    server = make_server()
    status, _, raw = _request(server, "GET", "/nope")
    assert status == 404
    assert raw == b"Not found\n"

    status, _, raw = _request(server, "GET", "/api/nope")
    assert status == 404
    assert _payload(raw)["error"]["code"] == "not_found"

    status, _, raw = _request(server, "PUT", "/api/watchlist")
    assert status == 405
    status, headers, raw = _request(server, "DELETE", "/api/watchlist")
    assert status == 405
    assert headers["allow"] == "GET, HEAD, POST"
    assert _payload(raw)["error"]["code"] == "method_not_allowed"


def test_index_serves_live_boot_with_security_headers(make_server, fake_runner):
    server = make_server(runner=fake_runner)

    status, headers, raw = _request(server, "GET", "/")
    assert status == 200
    assert headers["content-type"].startswith("text/html")
    assert headers["cache-control"] == "no-store"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "no-referrer"
    assert "default-src 'self'" in headers["content-security-policy"]
    assert "frame-ancestors 'none'" in headers["content-security-policy"]

    html = raw.decode("utf-8")
    assert "__LANDFALL_BOOT_JSON__" not in html
    assert 'window.__LANDFALL_BOOT__ = {"mode":"live"' in html
    assert '"version":"0.2.0"' in html
    assert '"reports":[]' in html
    assert "static/app.js?v=0.2.0" in html
    assert "static/app.css?v=0.2.0" in html
    assert 'rel="manifest"' in html
    # Static mode callout is present in the template but stays hidden via JS.
    assert 'id="static-callout"' in html

    head_status, head_headers, head_raw = _request(server, "HEAD", "/")
    assert head_status == 200
    assert head_raw == b""
    assert head_headers["content-length"] == str(len(raw))


def test_index_and_health_respond_on_index_path(make_server):
    server = make_server()
    status, _, raw = _request(server, "GET", "/index.html")
    assert status == 200
    assert b"window.__LANDFALL_BOOT__" in raw


def test_index_escapes_report_text_inside_boot_script(make_server, tmp_path):
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir()
    evil_name = "evil</script><script>alert(1)</script>/x"
    (reports_dir / "evil__x.json").write_text(
        json.dumps(_report_doc(evil_name)), encoding="utf-8"
    )
    server = make_server(out_dir=reports_dir)

    status, _, raw = _request(server, "GET", "/")
    html = raw.decode("utf-8")

    assert status == 200
    assert "<script>alert(1)</script>" not in html
    assert "\\u003c/script\\u003e" in html


def test_static_assets_manifest_and_service_worker(make_server):
    server = make_server()

    status, headers, raw = _request(server, "GET", "/static/app.js?v=0.2.0")
    assert status == 200
    assert headers["content-type"].startswith("text/javascript")
    assert b"landfall" in raw
    assert headers["cache-control"] == "public, max-age=86400"

    status, headers, raw = _request(server, "GET", "/static/app.css?v=0.2.0")
    assert status == 200
    assert headers["content-type"].startswith("text/css")
    assert b"--accent" in raw

    status, headers, raw = _request(server, "GET", "/static/icon.svg")
    assert status == 200
    assert headers["content-type"] == "image/svg+xml"
    assert b"<svg" in raw

    status, headers, raw = _request(server, "GET", "/static/icon-192.png")
    assert status == 200
    assert headers["content-type"] == "image/png"
    assert raw.startswith(b"\x89PNG\r\n\x1a\n")

    status, headers, raw = _request(server, "GET", "/manifest.webmanifest")
    assert status == 200
    assert headers["content-type"].startswith("application/manifest+json")
    assert headers["cache-control"] == "no-cache"
    manifest = json.loads(raw)
    assert manifest["short_name"] == "landfall"
    assert manifest["start_url"] == "./"
    assert manifest["display"] == "standalone"

    status, headers, raw = _request(server, "GET", "/sw.js")
    assert status == 200
    assert headers["content-type"].startswith("text/javascript")
    assert headers["service-worker-allowed"] == "/"
    assert headers["cache-control"] == "no-cache"
    assert b"landfall-" in raw


@pytest.mark.parametrize(
    "path",
    [
        "/static/",
        "/static/missing.js",
        "/static/../server.py",
        "/static/%2e%2e/server.py",
        "/static/%2e%2e%2fserver.py",
        "/static/sub/../../server.py",
    ],
)
def test_static_path_traversal_is_rejected(make_server, path):
    server = make_server()
    status, headers, raw = _request(server, "GET", path)
    assert status == 404
    assert headers["content-type"].startswith("application/json")
    assert _payload(raw)["error"]["code"] == "not_found"


def test_reports_api_lists_reads_and_hides_missing(make_server, tmp_path):
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir()
    doc = _report_doc("o/r", total=80, verdict="landable")
    (reports_dir / "o__r.json").write_text(json.dumps(doc), encoding="utf-8")
    (reports_dir / "broken.json").write_text("{bad", encoding="utf-8")
    server = make_server(out_dir=reports_dir)

    status, _, raw = _request(server, "GET", "/api/reports")
    assert status == 200
    reports = _payload(raw)["reports"]
    assert len(reports) == 1
    assert reports[0] == {
        "id": "o__r",
        "full_name": "o/r",
        "stars": 42,
        "generated_at": "2026-12-25T10:00:00+00:00",
        "tool_version": "0.2.0",
        "score": 80,
        "verdict": "landable",
        "confidence": "medium",
        "degraded": False,
        "degraded_reasons": [],
        "window_days": 90,
        "newcomer_landings": 2,
        "total_merged_prs": 20,
    }

    status, _, raw = _request(server, "GET", "/api/reports/o/r")
    assert status == 200
    assert _payload(raw) == {"document": doc}

    status, _, raw = _request(server, "GET", "/api/reports/o__r")
    assert status == 200
    assert _payload(raw) == {"document": doc}

    status, _, raw = _request(server, "GET", "/api/state")
    state = _payload(raw)
    assert [item["full_name"] for item in state["reports"]] == ["o/r"]

    status, _, raw = _request(server, "GET", "/api/reports/o/missing")
    assert status == 404
    assert _payload(raw)["error"]["code"] == "report_not_found"

    for bad_path in ("/api/reports/nope", "/api/reports/o/r/extra", "/api/reports/a%20b/c"):
        status, _, raw = _request(server, "GET", bad_path)
        assert status == 404, bad_path
        assert _payload(raw)["error"]["code"] == "not_found"


def test_analyse_requires_token_unless_anonymous(make_server, fake_runner):
    server = make_server(runner=fake_runner)

    status, _, raw = _request(server, "POST", "/api/analyse", body={"repo": "o/r"})
    assert status == 400
    error = _payload(raw)["error"]
    assert error["code"] == "token_missing"
    assert "https://github.com/settings/tokens?type=beta" in error["message"]
    assert fake_runner.calls == []

    status, _, raw = _request(
        server, "POST", "/api/analyse", body={"repo": "o/r", "anonymous": True}
    )
    assert status == 200
    payload = _payload(raw)
    assert payload["document"] == {"repo": {"full_name": "o/r"}, "ok": True}
    assert payload["exit_code"] == 0
    assert payload["elapsed_seconds"] == 1.25
    assert payload["file"] == "o__r.json"

    repo, kwargs = fake_runner.calls[0]
    assert repo == "o/r"
    assert kwargs["window_days"] == 90
    assert kwargs["anonymous"] is True
    assert kwargs["no_llm"] is False
    assert kwargs["acceptance"] is False
    assert kwargs["refresh"] is False
    assert kwargs["verbose"] is False
    assert kwargs["model"] is None
    assert kwargs["max_author_checks"] == 150
    assert kwargs["out_dir"] == server.config.out_dir


def test_analyse_with_token_passes_all_options(make_server, fake_runner, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    server = make_server(runner=fake_runner)

    status, _, raw = _request(
        server,
        "POST",
        "/api/analyse",
        body={
            "repo": " o/r ",
            "window": 30,
            "no_llm": True,
            "acceptance": True,
            "refresh": True,
            "model": " llama3.2:3b ",
        },
    )
    assert status == 200
    assert "error" not in _payload(raw)

    repo, kwargs = fake_runner.calls[0]
    assert repo == "o/r"
    assert kwargs["window_days"] == 30
    assert kwargs["anonymous"] is False
    assert kwargs["no_llm"] is True
    assert kwargs["acceptance"] is True
    assert kwargs["refresh"] is True
    assert kwargs["model"] == "llama3.2:3b"
    assert kwargs["settings"].github_token == "test-token"


def test_analyse_degraded_result_still_returns_document(make_server):
    def runner(repo, **kwargs):
        return SimpleNamespace(
            document=SimpleNamespace(
                model_dump=lambda mode="json": {"degraded": True}
            ),
            exit_code=2,
            elapsed_seconds=0.5,
            json_path=Path("reports/x.json"),
        )

    server = make_server(runner=runner)
    status, _, raw = _request(
        server, "POST", "/api/analyse", body={"repo": "o/r", "anonymous": True}
    )
    assert status == 200
    payload = _payload(raw)
    assert payload["exit_code"] == 2
    assert payload["document"] == {"degraded": True}


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"window": 30}, "invalid_repo"),
        ({"repo": None}, "invalid_repo"),
        ({"repo": 123}, "invalid_repo"),
        ({"repo": "not a repo"}, "invalid_repo"),
        ({"repo": "o/r/extra"}, "invalid_repo"),
        ({"repo": "o/r", "window": 0}, "invalid_window"),
        ({"repo": "o/r", "window": 366}, "invalid_window"),
        ({"repo": "o/r", "window": -1}, "invalid_window"),
        ({"repo": "o/r", "window": True}, "invalid_window"),
        ({"repo": "o/r", "window": 9.5}, "invalid_window"),
        ({"repo": "o/r", "window": "90"}, "invalid_window"),
        ({"repo": "o/r", "no_llm": "yes"}, "invalid_request"),
        ({"repo": "o/r", "acceptance": "yes"}, "invalid_request"),
        ({"repo": "o/r", "refresh": 1}, "invalid_request"),
        ({"repo": "o/r", "anonymous": None}, "invalid_request"),
        ({"repo": "o/r", "model": ""}, "invalid_request"),
        ({"repo": "o/r", "model": "   "}, "invalid_request"),
        ({"repo": "o/r", "model": 7}, "invalid_request"),
        ({"repo": "o/r", "model": "m" * 101}, "invalid_request"),
    ],
)
def test_analyse_validates_request_body(make_server, fake_runner, body, code):
    server = make_server(runner=fake_runner)
    status, _, raw = _request(server, "POST", "/api/analyse", body=body)
    assert status == 400
    assert _payload(raw)["error"]["code"] == code
    assert fake_runner.calls == []


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (RepoNotFound("missing"), 404, "repo_not_found"),
        (AuthError("bad token"), 401, "auth_error"),
        (RateLimitExhausted(Pool.CORE), 429, "rate_limited"),
        (GitHubError("boom"), 502, "github_error"),
        (ValueError("bad value"), 400, "invalid_request"),
    ],
)
def test_analyse_maps_runner_errors_to_http_status(make_server, error, status, code):
    def runner(repo, **kwargs):
        raise error

    server = make_server(runner=runner)
    got_status, _, raw = _request(
        server, "POST", "/api/analyse", body={"repo": "o/r", "anonymous": True}
    )
    assert got_status == status
    assert _payload(raw)["error"]["code"] == code


def test_post_rejects_wrong_content_type_invalid_json_and_non_objects(make_server):
    server = make_server()

    status, _, raw = _request(
        server,
        "POST",
        "/api/analyse",
        body=b"repo=o/r",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert status == 415
    assert _payload(raw)["error"]["code"] == "unsupported_media_type"

    status, _, raw = _request(server, "POST", "/api/analyse", body=b"{not json")
    assert status == 400
    assert _payload(raw)["error"]["code"] == "invalid_json"

    status, _, raw = _request(server, "POST", "/api/analyse", body=b"[1, 2]")
    assert status == 400
    assert _payload(raw)["error"]["code"] == "invalid_body"

    status, _, raw = _request(
        server,
        "POST",
        "/api/analyse",
        body=b"",
        headers={"Content-Type": "application/json"},
    )
    assert status == 400
    assert _payload(raw)["error"]["code"] == "invalid_body"

    # An empty JSON object is valid JSON but fails repo validation.
    status, _, raw = _request(server, "POST", "/api/analyse", body={})
    assert status == 400
    assert _payload(raw)["error"]["code"] == "invalid_repo"


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "http://127.0.0.1:1",
        "null",
        "not a url",
    ],
)
def test_cross_origin_posts_are_rejected(make_server, origin):
    server = make_server()
    status, _, raw = _request(
        server,
        "POST",
        "/api/watchlist",
        body={"repo": "o/r"},
        headers={"Origin": origin},
    )
    assert status == 403
    assert _payload(raw)["error"]["code"] == "cross_origin"


def test_watchlist_post_add_remove_and_persist(make_server, tmp_path):
    server = make_server()
    origin = f"http://127.0.0.1:{int(server.server_address[1])}"

    status, _, raw = _request(
        server,
        "POST",
        "/api/watchlist",
        body={"repo": "o/r"},
        headers={"Origin": origin},
    )
    assert status == 200
    assert _payload(raw) == {
        "watchlist": ["o/r"],
        "action": "add",
        "repo": "o/r",
        "changed": True,
    }
    saved_path = tmp_path / ".landfall" / "watchlist.json"
    assert json.loads(saved_path.read_text(encoding="utf-8")) == {"repos": ["o/r"]}

    status, _, raw = _request(
        server,
        "POST",
        "/api/watchlist",
        body={"repo": "o/r", "action": "add"},
        headers={"Origin": origin},
    )
    assert status == 200
    assert _payload(raw)["changed"] is False
    assert _payload(raw)["watchlist"] == ["o/r"]

    status, _, raw = _request(
        server,
        "POST",
        "/api/watchlist",
        body={"repo": " OWASP/legacy2mcp "},
        headers={"Origin": origin},
    )
    assert _payload(raw)["watchlist"] == ["o/r", "OWASP/legacy2mcp"]

    status, _, raw = _request(server, "GET", "/api/watchlist")
    assert status == 200
    assert _payload(raw) == {"watchlist": ["o/r", "OWASP/legacy2mcp"]}

    status, _, raw = _request(server, "GET", "/api/state")
    assert _payload(raw)["watchlist"] == ["o/r", "OWASP/legacy2mcp"]

    status, _, raw = _request(
        server,
        "POST",
        "/api/watchlist",
        body={"repo": "o/r", "action": "remove"},
        headers={"Origin": origin},
    )
    assert status == 200
    assert _payload(raw) == {
        "watchlist": ["OWASP/legacy2mcp"],
        "action": "remove",
        "repo": "o/r",
        "changed": True,
    }
    assert json.loads(saved_path.read_text(encoding="utf-8")) == {
        "repos": ["OWASP/legacy2mcp"]
    }

    status, _, raw = _request(
        server,
        "POST",
        "/api/watchlist",
        body={"repo": "o/r", "action": "remove"},
        headers={"Origin": origin},
    )
    assert status == 200
    assert _payload(raw)["changed"] is False


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"action": "add"}, "invalid_repo"),
        ({"repo": "bad repo"}, "invalid_repo"),
        ({"repo": 5}, "invalid_repo"),
        ({"repo": "o/r", "action": "toggle"}, "invalid_action"),
        ({"repo": "o/r", "action": 1}, "invalid_action"),
    ],
)
def test_watchlist_post_validates_body(make_server, body, code):
    server = make_server()
    origin = f"http://127.0.0.1:{int(server.server_address[1])}"
    status, _, raw = _request(
        server,
        "POST",
        "/api/watchlist",
        body=body,
        headers={"Origin": origin},
    )
    assert status == 400
    assert _payload(raw)["error"]["code"] == code


def test_startup_lines_for_loopback_host():
    config = ServerConfig(host="127.0.0.1", port=8000)
    lines = startup_lines(config, token_configured=True, lan_ip="192.168.1.50")
    text = "\n".join(lines)

    assert "landfall web 0.2.0 - press Ctrl+C to stop" in text
    assert "http://127.0.0.1:8000" in text
    assert "http://192.168.1.50:8000" in text
    assert "--host 0.0.0.0" in text
    assert "GitHub token  loaded; it stays on this server" in text


def test_startup_lines_for_loopback_host_without_lan_ip(monkeypatch):
    monkeypatch.setattr("landfall.web.server.local_ip", lambda: None)
    config = ServerConfig(host="127.0.0.1", port=8000)
    lines = startup_lines(config, token_configured=False)
    text = "\n".join(lines)

    assert "restart with --host 0.0.0.0" in text
    assert "GitHub token  not set" in text


def test_startup_lines_for_shared_host_warns_about_network():
    config = ServerConfig(host="0.0.0.0", port=8123)
    lines = startup_lines(config, token_configured=False, lan_ip="192.168.1.50")
    text = "\n".join(lines)

    assert "http://127.0.0.1:8123" in text
    assert "http://192.168.1.50:8123" in text
    assert "phone / LAN" in text
    assert "anyone on this network can open the page and use your GitHub token" in text
    assert "not set" in text


def test_startup_lines_for_shared_host_without_lan_ip(monkeypatch):
    monkeypatch.setattr("landfall.web.server.local_ip", lambda: None)
    config = ServerConfig(host="::", port=8123)
    text = "\n".join(startup_lines(config, token_configured=True))

    assert "http://127.0.0.1:8123" in text
    assert "across this device" not in text
    assert "this device" in text
    assert "phone / LAN" not in text


def test_updated_config_copies_bound_server_port():
    config = ServerConfig(host="127.0.0.1", port=0)
    bound = updated_config(SimpleNamespace(server_address=("127.0.0.1", 51234)), config)
    assert bound.port == 51234
    assert config.port == 0
    assert bound.host == "127.0.0.1"


def test_create_server_binds_ephemeral_port_and_defaults(tmp_path):
    config = ServerConfig(host="127.0.0.1", port=0, out_dir=tmp_path / "r", data_dir=tmp_path / "d")
    server = create_server(config)
    try:
        assert server.server_address[1] > 0
        assert server.config is config
        assert server.watchlist.path == tmp_path / "d" / "watchlist.json"
        assert server.runner.__name__ == "run_analysis"
    finally:
        server.server_close()
