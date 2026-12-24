from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from landfall import __version__
from landfall.report_store import load_all_reports, summarise

WEB_DIR = Path(__file__).parent / "web"
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"
BOOT_PLACEHOLDER = "__LANDFALL_BOOT_JSON__"


def json_for_script(payload: Any) -> str:
    """Serialise JSON so it can sit safely inside an inline <script> tag."""
    text = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    for char, escaped in (
        ("<", "\\u003c"),
        (">", "\\u003e"),
        ("&", "\\u0026"),
        ("\u2028", "\\u2028"),
        ("\u2029", "\\u2029"),
    ):
        text = text.replace(char, escaped)
    return text


def render_index(payload: dict[str, Any]) -> str:
    template = (TEMPLATES_DIR / "index.html").read_text(encoding="utf-8")
    if BOOT_PLACEHOLDER not in template:
        raise RuntimeError("index template is missing the boot placeholder")
    return template.replace(BOOT_PLACEHOLDER, json_for_script(payload))


def static_boot(
    reports: list[dict[str, Any]],
    *,
    generated_at: str | None = None,
) -> dict[str, Any]:
    return {
        "mode": "static",
        "version": __version__,
        "reports": reports,
        "watchlist": [],
        "token_configured": False,
        "generated_at": generated_at
        or datetime.now(timezone.utc).isoformat(),
    }


def build_site(
    out_dir: Path | str,
    reports_dir: Path | str,
    *,
    static_dir: Path | str = STATIC_DIR,
    templates_dir: Path | str = TEMPLATES_DIR,
) -> Path:
    """Write a self-contained read-only PWA with every saved report."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    documents = load_all_reports(reports_dir)
    summaries = [summarise(document) for document in documents]

    target_static = out / "static"
    if target_static.exists():
        shutil.rmtree(target_static)
    shutil.copytree(Path(static_dir), target_static)

    for root_name in ("manifest.webmanifest", "sw.js"):
        shutil.copyfile(Path(static_dir) / root_name, out / root_name)

    data_dir = out / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    by_id = {summarise(document)["id"]: document for document in documents}
    (data_dir / "reports.json").write_text(
        json.dumps(
            {
                "version": __version__,
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "reports": by_id,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )

    boot = static_boot(summaries)
    template = (Path(templates_dir) / "index.html").read_text(encoding="utf-8")
    if BOOT_PLACEHOLDER not in template:
        raise RuntimeError("index template is missing the boot placeholder")
    (out / "index.html").write_text(
        template.replace(BOOT_PLACEHOLDER, json_for_script(boot)),
        encoding="utf-8",
    )
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return out
