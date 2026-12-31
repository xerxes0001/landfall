from __future__ import annotations

import json
import logging
import socket
import threading
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlsplit

from landfall import __version__
from landfall.config import TOKEN_URL, Settings
from landfall.github.client import (
    AuthError,
    GitHubError,
    RateLimitExhausted,
    RepoNotFound,
)
from landfall.report import run_analysis
from landfall.report_store import list_reports, read_report, split_report_id
from landfall.site import STATIC_DIR, TEMPLATES_DIR, json_for_script
from landfall.watchlist import Watchlist, validate_repo

logger = logging.getLogger("landfall.web")

MAX_BODY_BYTES = 64 * 1024
MAX_WINDOW_DAYS = 365
MAX_AUTHOR_CHECKS = 150

STATIC_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".woff2": "font/woff2",
}

CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "manifest-src 'self'; "
    "worker-src 'self'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


@dataclass(frozen=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    out_dir: Path = Path("reports")
    data_dir: Path = Path(".landfall")
    verbose: bool = False


def live_boot(config: ServerConfig, watchlist: Watchlist) -> dict[str, Any]:
    settings = Settings.from_env()
    return {
        "mode": "live",
        "version": __version__,
        "reports": list_reports(config.out_dir),
        "watchlist": watchlist.list(),
        "token_configured": bool(settings.github_token),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


class LandfallServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        config: ServerConfig,
        *,
        runner: Callable[..., Any] | None = None,
        watchlist: Watchlist | None = None,
        static_dir: Path | str = STATIC_DIR,
        templates_dir: Path | str = TEMPLATES_DIR,
    ) -> None:
        self.config = config
        self.runner = runner or run_analysis
        self.static_dir = Path(static_dir).resolve()
        self.templates_dir = Path(templates_dir).resolve()
        self.watchlist = watchlist or Watchlist(
            Path(config.data_dir) / "watchlist.json"
        )
        self.analysis_lock = threading.Lock()
        super().__init__((config.host, config.port), LandfallHandler)


def create_server(
    config: ServerConfig,
    *,
    runner: Callable[..., Any] | None = None,
    watchlist: Watchlist | None = None,
) -> LandfallServer:
    return LandfallServer(config, runner=runner, watchlist=watchlist)


def local_ip() -> str | None:
    """Best-effort LAN address of this machine, without sending any packet."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 9))
        address = sock.getsockname()[0]
        return address if address and not address.startswith("0.") else None
    except OSError:
        return None
    finally:
        sock.close()


def startup_lines(
    config: ServerConfig,
    *,
    token_configured: bool,
    lan_ip: str | None = None,
) -> list[str]:
    port = config.port
    host = config.host
    lines = [f"landfall web {__version__} - press Ctrl+C to stop"]
    shared = host in ("0.0.0.0", "::", "")
    ip = lan_ip if lan_ip is not None else local_ip()
    if shared:
        lines.append(f"  this device   http://127.0.0.1:{port}")
        if ip:
            lines.append(f"  phone / LAN   http://{ip}:{port}")
        lines.append(
            "  sharing       anyone on this network can open the page and "
            "use your GitHub token"
        )
    else:
        lines.append(f"  local         http://{host}:{port}")
        if host in ("127.0.0.1", "localhost", "::1"):
            if ip:
                lines.append(
                    f"  from phone    http://{ip}:{port} "
                    "(after restarting with --host 0.0.0.0)"
                )
            else:
                lines.append(
                    "  from phone    restart with --host 0.0.0.0 "
                    "and open http://<this-ip>:<port>"
                )
    if token_configured:
        lines.append("  GitHub token  loaded; it stays on this server")
    else:
        lines.append(
            "  GitHub token  not set - tick Anonymous in the web form, or "
            "put GITHUB_TOKEN in .env"
        )
    return lines


class LandfallHandler(BaseHTTPRequestHandler):
    server: LandfallServer  # type: ignore[assignment]
    server_version = f"landfall/{__version__}"

    # -- plumbing ---------------------------------------------------------
    def version_string(self) -> str:
        return self.server_version

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        logger.info("%s %s", self.address_string(), format % args)

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        headers: dict[str, str] | None = None,
        cache: str = "no-store",
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD" and body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(
        self,
        status: int,
        payload: Any,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(
            status,
            body,
            "application/json; charset=utf-8",
            headers=headers,
        )

    def _error(
        self,
        status: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._json(
            status,
            {"error": {"code": code, "message": message}},
            headers=headers,
        )

    def _current_origin(self) -> str:
        host = (self.headers.get("Host") or "").strip().lower()
        return host

    def _content_length(self) -> int:
        raw_length = self.headers.get("Content-Length")
        try:
            return int(raw_length) if raw_length is not None else -1
        except ValueError:
            return -1

    def _drain_body(self) -> None:
        """Consume a small unread request body so closing does not send RST."""
        length = self._content_length()
        if 0 < length <= MAX_BODY_BYTES:
            try:
                self.rfile.read(length)
            except OSError:
                pass

    # -- GET / HEAD -------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        self._guarded(self._route_get)

    def do_HEAD(self) -> None:  # noqa: N802
        self._guarded(self._route_get)

    def _guarded(self, handler: Callable[[], None]) -> None:
        try:
            handler()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:  # noqa: BLE001 - last resort for a local server
            logger.exception("unhandled error for %s %s", self.command, self.path)
            try:
                self._error(500, "internal_error", "internal server error")
            except Exception:  # noqa: BLE001
                pass

    def _route_get(self) -> None:
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            self._serve_index()
            return
        if path == "/sw.js":
            self._serve_static("sw.js", sw=True)
            return
        if path == "/manifest.webmanifest":
            self._serve_static("manifest.webmanifest")
            return
        if path.startswith("/static/"):
            self._serve_static(unquote(path[len("/static/") :]))
            return
        if path == "/api/health":
            settings = Settings.from_env()
            self._json(
                200,
                {
                    "ok": True,
                    "name": "landfall",
                    "version": __version__,
                    "mode": "live",
                    "token_configured": bool(settings.github_token),
                },
            )
            return
        if path == "/api/state":
            self._json(
                200,
                live_boot(self.server.config, self.server.watchlist),
            )
            return
        if path == "/api/reports":
            self._json(
                200,
                {"reports": list_reports(self.server.config.out_dir)},
            )
            return
        if path.startswith("/api/reports/"):
            self._serve_report_json(path[len("/api/reports/") :])
            return
        if path == "/api/watchlist":
            self._json(200, {"watchlist": self.server.watchlist.list()})
            return
        if path.startswith("/api/"):
            self._error(404, "not_found", f"unknown endpoint: {path}")
            return
        self._send(404, b"Not found\n", "text/plain; charset=utf-8")

    def _serve_index(self) -> None:
        boot = live_boot(self.server.config, self.server.watchlist)
        template = (self.server.templates_dir / "index.html").read_text(
            encoding="utf-8"
        )
        html = template.replace("__LANDFALL_BOOT_JSON__", json_for_script(boot))
        self._send(
            200,
            html.encode("utf-8"),
            "text/html; charset=utf-8",
            headers={
                "Content-Security-Policy": CSP,
                "X-Frame-Options": "DENY",
            },
        )

    def _serve_static(self, relative: str, *, sw: bool = False) -> None:
        if (
            not relative
            or "\\" in relative
            or relative.startswith("/")
            or any(part in ("", ".", "..") for part in relative.split("/"))
        ):
            self._error(404, "not_found", "file not found")
            return
        root = self.server.static_dir
        target = (root / relative).resolve()
        if root not in target.parents or not target.is_file():
            self._error(404, "not_found", "file not found")
            return
        content_type = STATIC_TYPES.get(
            target.suffix.lower(), "application/octet-stream"
        )
        headers: dict[str, str] = {}
        cache = "public, max-age=86400"
        if sw or relative == "manifest.webmanifest":
            cache = "no-cache"
        if sw:
            headers["Service-Worker-Allowed"] = "/"
        self._send(
            200,
            target.read_bytes(),
            content_type,
            headers=headers,
            cache=cache,
        )

    def _serve_report_json(self, remainder: str) -> None:
        parts = [unquote(part) for part in remainder.split("/") if part]
        if len(parts) == 2:
            repo = f"{parts[0]}/{parts[1]}"
        elif len(parts) == 1:
            split = split_report_id(parts[0])
            if split is None:
                self._error(404, "not_found", "report not found")
                return
            repo = f"{split[0]}/{split[1]}"
        else:
            self._error(404, "not_found", "report not found")
            return
        try:
            validate_repo(repo)
        except ValueError:
            self._error(404, "not_found", "report not found")
            return
        document = read_report(self.server.config.out_dir, repo)
        if document is None:
            self._error(404, "report_not_found", f"no saved report for {repo}")
            return
        self._json(200, {"document": document})

    # -- POST -------------------------------------------------------------
    def do_POST(self) -> None:  # noqa: N802
        self._guarded(self._route_post)

    def _method_not_allowed(self) -> None:
        self._drain_body()
        self._error(
            405,
            "method_not_allowed",
            f"{self.command} is not allowed here",
            headers={"Allow": "GET, HEAD, POST"},
        )

    do_PUT = _method_not_allowed  # noqa: N815
    do_PATCH = _method_not_allowed  # noqa: N815
    do_DELETE = _method_not_allowed  # noqa: N815
    do_OPTIONS = _method_not_allowed  # noqa: N815

    def _route_post(self) -> None:
        path = urlsplit(self.path).path
        if not path.startswith("/api/"):
            self._drain_body()
            self._error(404, "not_found", "unknown endpoint")
            return
        if not self._same_origin():
            self._drain_body()
            self._error(
                403,
                "cross_origin",
                "cross-origin requests are not accepted",
            )
            return
        body, problem = self._read_json_body()
        if problem is not None:
            return
        if path == "/api/analyse":
            self._handle_analyse(body)
            return
        if path == "/api/watchlist":
            self._handle_watchlist(body)
            return
        self._error(404, "not_found", f"unknown endpoint: {path}")

    def _same_origin(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        try:
            origin_netloc = urlsplit(origin).netloc.lower()
        except ValueError:
            return False
        return origin_netloc == self._current_origin()

    def _read_json_body(self) -> tuple[dict[str, Any] | None, str | None]:
        content_type = (self.headers.get("Content-Type") or "").split(";")[0]
        if content_type.strip().lower() != "application/json":
            self._drain_body()
            self._error(
                415,
                "unsupported_media_type",
                "send the request body as application/json",
            )
            return None, "content_type"
        length = self._content_length()
        if length < 0:
            self._error(400, "bad_request", "missing Content-Length")
            return None, "length"
        if length > MAX_BODY_BYTES:
            self._error(
                413,
                "payload_too_large",
                f"request body is limited to {MAX_BODY_BYTES} bytes",
            )
            return None, "size"
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._error(400, "invalid_json", "request body is not valid JSON")
            return None, "json"
        if not isinstance(payload, dict):
            self._error(400, "invalid_body", "request body must be a JSON object")
            return None, "body"
        return payload, None

    def _handle_analyse(self, body: dict[str, Any]) -> None:
        repo_value = body.get("repo")
        if not isinstance(repo_value, str):
            self._error(400, "invalid_repo", "provide repo as owner/name")
            return
        try:
            repo = validate_repo(repo_value)
        except ValueError as exc:
            self._error(400, "invalid_repo", str(exc))
            return

        window_value = body.get("window", 90)
        if (
            isinstance(window_value, bool)
            or not isinstance(window_value, int)
            or not 1 <= window_value <= MAX_WINDOW_DAYS
        ):
            self._error(
                400,
                "invalid_window",
                f"window must be a whole number of days between 1 and {MAX_WINDOW_DAYS}",
            )
            return

        flags: dict[str, bool] = {}
        for name, default in (
            ("no_llm", False),
            ("acceptance", False),
            ("refresh", False),
            ("anonymous", False),
        ):
            value = body.get(name, default)
            if not isinstance(value, bool):
                self._error(400, "invalid_request", f"{name} must be true or false")
                return
            flags[name] = value

        model_value = body.get("model")
        if model_value is not None:
            if (
                not isinstance(model_value, str)
                or not model_value.strip()
                or len(model_value) > 100
            ):
                self._error(
                    400,
                    "invalid_request",
                    "model must be a short non-empty string",
                )
                return
            model_value = model_value.strip()

        settings = Settings.from_env()
        if not settings.github_token and not flags["anonymous"]:
            self._error(
                400,
                "token_missing",
                "GITHUB_TOKEN is not set on the server. Add it to .env, or "
                f"tick Anonymous in the form. Token page: {TOKEN_URL}",
            )
            return

        config = self.server.config
        try:
            with self.server.analysis_lock:
                run_result = self.server.runner(
                    repo,
                    window_days=window_value,
                    out_dir=Path(config.out_dir),
                    refresh=flags["refresh"],
                    max_author_checks=MAX_AUTHOR_CHECKS,
                    anonymous=flags["anonymous"],
                    verbose=config.verbose,
                    no_llm=flags["no_llm"],
                    acceptance=flags["acceptance"],
                    model=model_value,
                    settings=settings,
                )
        except RepoNotFound:
            self._error(404, "repo_not_found", f"repository not found: {repo}")
            return
        except AuthError as exc:
            self._error(401, "auth_error", str(exc))
            return
        except RateLimitExhausted as exc:
            self._error(429, "rate_limited", str(exc))
            return
        except GitHubError as exc:
            self._error(502, "github_error", str(exc))
            return
        except ValueError as exc:
            self._error(400, "invalid_request", str(exc))
            return

        document = run_result.document
        if hasattr(document, "model_dump"):
            document_payload = document.model_dump(mode="json")
        else:  # pragma: no cover - defensive for custom runners
            document_payload = document
        self._json(
            200,
            {
                "document": document_payload,
                "exit_code": int(getattr(run_result, "exit_code", 0) or 0),
                "elapsed_seconds": round(
                    float(getattr(run_result, "elapsed_seconds", 0.0) or 0.0), 3
                ),
                "file": Path(getattr(run_result, "json_path", "")).name,
            },
        )

    def _handle_watchlist(self, body: dict[str, Any]) -> None:
        repo_value = body.get("repo")
        if not isinstance(repo_value, str):
            self._error(400, "invalid_repo", "provide repo as owner/name")
            return
        try:
            repo = validate_repo(repo_value)
        except ValueError as exc:
            self._error(400, "invalid_repo", str(exc))
            return
        action = body.get("action", "add")
        if action not in ("add", "remove"):
            self._error(400, "invalid_action", "action must be add or remove")
            return
        if action == "add":
            changed = self.server.watchlist.add(repo)
        else:
            changed = self.server.watchlist.remove(repo)
        self._json(
            200,
            {
                "watchlist": self.server.watchlist.list(),
                "action": action,
                "repo": repo,
                "changed": changed,
            },
        )


def serve_http(
    config: ServerConfig,
    *,
    runner: Callable[..., Any] | None = None,
) -> LandfallServer:
    """Create a bound server (not yet serving). Handy for tests and embeds."""
    return create_server(config, runner=runner)


def updated_config(server: LandfallServer, config: ServerConfig) -> ServerConfig:
    return replace(config, port=int(server.server_address[1]))
