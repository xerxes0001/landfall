from __future__ import annotations

import json
from pathlib import Path

import pytest

from landfall import __version__
from landfall.report_store import report_path
from landfall.site import (
    BOOT_PLACEHOLDER,
    STATIC_DIR,
    TEMPLATES_DIR,
    build_site,
    json_for_script,
    render_index,
    static_boot,
)
from tests.test_report_store import _document

BOOT_PREFIX = "window.__LANDFALL_BOOT__ = "


def _boot_from_html(html: str) -> dict:
    assert BOOT_PLACEHOLDER not in html
    start = html.index(BOOT_PREFIX) + len(BOOT_PREFIX)
    end = html.index(";</script>", start)
    return json.loads(html[start:end])


def _write_report(directory: Path, full_name: str, **kwargs) -> dict:
    document = _document(full_name, **kwargs)
    path = report_path(directory, full_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return document


def test_package_assets_live_next_to_the_python_package():
    assert (TEMPLATES_DIR / "index.html").is_file()
    template = (TEMPLATES_DIR / "index.html").read_text(encoding="utf-8")
    assert BOOT_PLACEHOLDER in template
    assert "static/app.js?v=0.2.0" in template
    assert 'rel="manifest"' in template
    for name in (
        "app.css",
        "app.js",
        "manifest.webmanifest",
        "sw.js",
        "icon.svg",
        "icon-192.png",
        "icon-512.png",
    ):
        assert (STATIC_DIR / name).is_file(), name


def test_json_for_script_escapes_markup_and_round_trips():
    payload = {
        "name": "</script><script>alert('x')</script> & \u2028\u2029",
        "n": 1,
    }
    encoded = json_for_script(payload)

    assert "<" not in encoded
    assert ">" not in encoded
    assert "&" not in encoded
    assert "\\u003c/script\\u003e" in encoded
    assert "\\u0026" in encoded
    assert "\u2028" not in encoded
    assert "\u2029" not in encoded
    assert json.loads(encoded) == payload
    assert json_for_script({"n": 1, "m": [2, 3]}) == '{"n":1,"m":[2,3]}'


def test_render_index_inserts_boot_payload_instead_of_placeholder():
    html = render_index({"mode": "live", "reports": []})
    assert BOOT_PLACEHOLDER not in html
    assert '"mode":"live"' in html
    assert BOOT_PREFIX.strip() in html


def test_render_index_requires_placeholder(tmp_path, monkeypatch):
    template_dir = tmp_path / "templates"
    template_dir.mkdir()
    (template_dir / "index.html").write_text("<html>no boot</html>", encoding="utf-8")
    monkeypatch.setattr("landfall.site.TEMPLATES_DIR", template_dir)

    with pytest.raises(RuntimeError):
        render_index({"mode": "live"})


def test_static_boot_shape():
    reports = [{"id": "o__r", "full_name": "o/r"}]
    boot = static_boot(reports, generated_at="2026-12-25T12:00:00+00:00")
    assert boot == {
        "mode": "static",
        "version": __version__,
        "reports": reports,
        "watchlist": [],
        "token_configured": False,
        "generated_at": "2026-12-25T12:00:00+00:00",
    }

    generated = static_boot([])
    assert generated["mode"] == "static"
    assert generated["version"] == __version__
    assert generated["reports"] == []
    assert generated["watchlist"] == []
    assert generated["token_configured"] is False
    assert generated["generated_at"]


def test_build_site_writes_self_contained_pwa(tmp_path):
    reports_dir = tmp_path / "reports"
    old_doc = _write_report(
        reports_dir,
        "o/old",
        generated_at="2026-12-01T00:00:00+00:00",
        total=40,
        verdict="long_shot",
    )
    new_doc = _write_report(
        reports_dir,
        "o/new",
        generated_at="2026-12-25T00:00:00+00:00",
        total=80,
        verdict="landable",
    )
    (reports_dir / "broken.json").write_text("{not json", encoding="utf-8")
    (reports_dir / "notes.txt").write_text("ignored", encoding="utf-8")

    out = tmp_path / "_site"
    stale = out / "static" / "stale.txt"
    stale.parent.mkdir(parents=True)
    stale.write_text("old", encoding="utf-8")

    built = build_site(out, reports_dir)

    assert built == out
    assert (out / ".nojekyll").is_file()
    for root_file in ("index.html", "manifest.webmanifest", "sw.js"):
        assert (out / root_file).is_file(), root_file
    for static_name in (
        "app.css",
        "app.js",
        "manifest.webmanifest",
        "sw.js",
        "icon.svg",
        "icon-192.png",
        "icon-512.png",
    ):
        assert (out / "static" / static_name).is_file(), static_name
    assert not stale.exists()  # the static directory is rebuilt, not merged

    manifest = json.loads((out / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["short_name"] == "landfall"
    assert {icon["sizes"] for icon in manifest["icons"]} >= {"192x192", "512x512"}
    assert (out / "static" / "icon-192.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    data = json.loads((out / "data" / "reports.json").read_text(encoding="utf-8"))
    assert data["version"] == __version__
    assert data["generated_at"]
    assert set(data["reports"]) == {"o__old", "o__new"}
    assert data["reports"]["o__old"] == old_doc
    assert data["reports"]["o__new"] == new_doc

    html = (out / "index.html").read_text(encoding="utf-8")
    boot = _boot_from_html(html)
    assert boot["mode"] == "static"
    assert boot["version"] == __version__
    assert boot["watchlist"] == []
    assert boot["token_configured"] is False
    assert [item["full_name"] for item in boot["reports"]] == ["o/new", "o/old"]
    assert boot["reports"][0]["score"] == 80
    assert boot["reports"][1]["verdict"] == "long_shot"
    assert boot["reports"][0]["id"] == "o__new"


def test_build_site_with_no_reports(tmp_path):
    out = build_site(tmp_path / "_site", tmp_path / "missing-reports")

    data = json.loads((out / "data" / "reports.json").read_text(encoding="utf-8"))
    assert data["reports"] == {}
    boot = _boot_from_html((out / "index.html").read_text(encoding="utf-8"))
    assert boot["mode"] == "static"
    assert boot["reports"] == []


def test_build_site_escapes_report_content_inside_boot_script(tmp_path):
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir()
    evil_name = "evil</script><script>alert(1)</script>/x"
    (reports_dir / "evil__x.json").write_text(
        json.dumps(_document(evil_name)), encoding="utf-8"
    )

    out = build_site(tmp_path / "_site", reports_dir)
    html = (out / "index.html").read_text(encoding="utf-8")

    assert "<script>alert(1)</script>" not in html
    assert "\\u003c/script\\u003e" in html
    boot = _boot_from_html(html)
    assert boot["reports"][0]["full_name"] == evil_name


def test_build_site_requires_placeholder(tmp_path):
    template_dir = tmp_path / "templates"
    template_dir.mkdir()
    (template_dir / "index.html").write_text("<html>no boot</html>", encoding="utf-8")
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "manifest.webmanifest").write_text("{}", encoding="utf-8")
    (static_dir / "sw.js").write_text("// noop\n", encoding="utf-8")

    with pytest.raises(RuntimeError):
        build_site(
            tmp_path / "out",
            tmp_path / "reports",
            static_dir=static_dir,
            templates_dir=template_dir,
        )


def test_build_site_requires_manifest_and_service_worker(tmp_path):
    template_dir = tmp_path / "templates"
    template_dir.mkdir()
    (template_dir / "index.html").write_text(
        f"<html>{BOOT_PLACEHOLDER}</html>", encoding="utf-8"
    )
    static_dir = tmp_path / "static"
    static_dir.mkdir()

    with pytest.raises(FileNotFoundError):
        build_site(
            tmp_path / "out",
            tmp_path / "reports",
            static_dir=static_dir,
            templates_dir=template_dir,
        )
