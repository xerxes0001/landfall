from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from typer.testing import CliRunner

from landfall.batch import BatchItem, BatchResult
from landfall.cli import app
from tests.test_report_store import _document

runner = CliRunner()


def _combined(result) -> str:
    output = result.output
    stderr = getattr(result, "stderr", "")
    if stderr:
        output += stderr
    return output


def test_analyse_rejects_unknown_format_before_token_check(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    result = runner.invoke(app, ["analyse", "o/r", "--format", "html"])

    assert result.exit_code == 1
    output = _combined(result)
    assert "unsupported format(s) html" in output
    assert "landfall site" in output


def test_serve_rejects_port_out_of_range():
    result = runner.invoke(app, ["serve", "--port", "70000"])

    assert result.exit_code == 1
    assert "port must be between 0 and 65535" in _combined(result)


def test_serve_maps_bind_errors_to_exit_1(monkeypatch):
    def boom(config):
        raise OSError("address already in use")

    monkeypatch.setattr("landfall.cli.create_server", boom)

    result = runner.invoke(
        app, ["serve", "--host", "127.0.0.1", "--port", "8123"]
    )

    assert result.exit_code == 1
    output = _combined(result)
    assert "cannot listen on 127.0.0.1:8123" in output
    assert "address already in use" in output


def test_serve_runs_until_interrupted(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    captured: dict[str, object] = {}

    class FakeServer:
        server_address = ("127.0.0.1", 8123)

        def __init__(self) -> None:
            self.served = False
            self.closed = False

        def serve_forever(self) -> None:
            self.served = True
            raise KeyboardInterrupt

        def server_close(self) -> None:
            self.closed = True

    fake = FakeServer()

    def fake_create(config):
        captured["config"] = config
        return fake

    def fake_lines(config, *, token_configured, lan_ip=None):
        captured["bound"] = config
        captured["token_configured"] = token_configured
        return ["landfall web test", "  local         http://127.0.0.1:8123"]

    monkeypatch.setattr("landfall.cli.create_server", fake_create)
    monkeypatch.setattr("landfall.cli.startup_lines", fake_lines)

    result = runner.invoke(
        app,
        [
            "serve",
            "--port",
            "8123",
            "--out",
            "custom-reports",
            "--data-dir",
            "state",
            "--verbose",
        ],
    )

    assert result.exit_code == 0
    output = _combined(result)
    assert "landfall web test" in output
    assert "local         http://127.0.0.1:8123" in output
    assert "landfall web stopped" in output
    config = captured["config"]
    assert config.port == 8123
    assert config.host == "127.0.0.1"
    assert config.out_dir == Path("custom-reports")
    assert config.data_dir == Path("state")
    assert config.verbose is True
    assert captured["bound"].port == 8123  # updated_config picked up the bound port
    assert captured["token_configured"] is False
    assert fake.served is True
    assert fake.closed is True


def test_watchlist_commands_round_trip(tmp_path):
    data_dir = tmp_path / "state"

    result = runner.invoke(app, ["watchlist", "list", "--data-dir", str(data_dir)])
    assert result.exit_code == 0
    assert "watchlist is empty" in result.output

    result = runner.invoke(
        app, ["watchlist", "add", "o/r", "--data-dir", str(data_dir)]
    )
    assert result.exit_code == 0
    assert "added o/r" in result.output

    result = runner.invoke(
        app, ["watchlist", "add", "o/r", "--data-dir", str(data_dir)]
    )
    assert result.exit_code == 0
    assert "already watching o/r" in result.output

    result = runner.invoke(
        app, ["watchlist", "add", "OWASP/legacy2mcp", "--data-dir", str(data_dir)]
    )
    assert result.exit_code == 0
    assert "added OWASP/legacy2mcp" in result.output

    result = runner.invoke(app, ["watchlist", "list", "--data-dir", str(data_dir)])
    assert result.exit_code == 0
    assert "o/r" in result.output
    assert "OWASP/legacy2mcp" in result.output

    result = runner.invoke(
        app, ["watchlist", "add", "bad repo", "--data-dir", str(data_dir)]
    )
    assert result.exit_code == 1
    assert "invalid repository name" in _combined(result)

    result = runner.invoke(
        app, ["watchlist", "remove", "o/r", "--data-dir", str(data_dir)]
    )
    assert result.exit_code == 0
    assert "removed o/r" in result.output

    result = runner.invoke(
        app, ["watchlist", "remove", "o/r", "--data-dir", str(data_dir)]
    )
    assert result.exit_code == 1
    assert "not on the watchlist" in _combined(result)

    result = runner.invoke(
        app, ["watchlist", "remove", "bad repo", "--data-dir", str(data_dir)]
    )
    assert result.exit_code == 1
    assert "invalid repository name" in _combined(result)

    assert json.loads((data_dir / "watchlist.json").read_text(encoding="utf-8")) == {
        "repos": ["OWASP/legacy2mcp"]
    }


def test_batch_without_repositories_fails():
    result = runner.invoke(app, ["batch"])

    assert result.exit_code == 1
    assert "no repositories given" in _combined(result)


def test_batch_missing_file_fails(tmp_path):
    result = runner.invoke(app, ["batch", "--file", str(tmp_path / "nope.txt")])

    assert result.exit_code == 1
    assert "cannot read" in _combined(result)


def test_batch_requires_a_token_or_anonymous(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    result = runner.invoke(app, ["batch", "o/r"])

    assert result.exit_code == 1
    output = _combined(result)
    assert "GITHUB_TOKEN is not set" in output
    assert "https://github.com/settings/tokens?type=beta" in output


def test_batch_reads_files_and_watchlist_and_reports_progress(
    monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")

    repos_file = tmp_path / "repos.txt"
    repos_file.write_text(
        "# comment\no/a\nx/y\no/a  # duplicate\n", encoding="utf-8"
    )
    data_dir = tmp_path / "state"
    data_dir.mkdir()
    (data_dir / "watchlist.json").write_text(
        json.dumps({"repos": ["o/a"]}), encoding="utf-8"
    )
    captured: dict[str, object] = {}

    def fake_run_batch(repos, **kwargs):
        captured["repos"] = list(repos)
        captured.update(
            {
                key: value
                for key, value in kwargs.items()
                if key not in ("on_start", "on_done")
            }
        )
        items = [
            BatchItem(
                repo="o/a",
                result=SimpleNamespace(
                    document=SimpleNamespace(
                        score=SimpleNamespace(verdict="worth_a_try", total=61)
                    ),
                    json_path=Path("reports/o__a.json"),
                    exit_code=0,
                ),
                elapsed_seconds=2.0,
            ),
            BatchItem(repo="x/y", error="boom", elapsed_seconds=0.1),
        ]
        for index, repo in enumerate(list(repos), start=1):
            kwargs["on_start"](index, len(list(repos)), repo)
        for index, item in enumerate(items, start=1):
            kwargs["on_done"](index, len(items), item)
        return BatchResult(items=items)

    monkeypatch.setattr("landfall.cli.run_batch", fake_run_batch)

    result = runner.invoke(
        app,
        [
            "batch",
            "--file",
            str(repos_file),
            "--watchlist",
            "--data-dir",
            str(data_dir),
            "--out",
            "custom-out",
            "--window",
            "30",
            "--no-llm",
            "--acceptance",
            "--model",
            "custom-model",
            "--refresh",
            "--max-author-checks",
            "9",
            "--verbose",
        ],
    )

    assert result.exit_code == 1  # one failed item
    assert captured["repos"] == ["o/a", "x/y"]
    assert captured["window_days"] == 30
    assert captured["out_dir"] == Path("custom-out")
    assert captured["no_llm"] is True
    assert captured["acceptance"] is True
    assert captured["model"] == "custom-model"
    assert captured["refresh"] is True
    assert captured["max_author_checks"] == 9
    assert captured["anonymous"] is False
    assert captured["verbose"] is True
    assert captured["settings"].github_token == "test-token"

    output = _combined(result)
    assert "[1/2] o/a ..." in output
    assert "[2/2] x/y ..." in output
    assert "worth_a_try 61/100" in output
    assert "-> reports" in output and "o__a.json" in output
    assert "[2/2] x/y  failed: boom" in output
    assert "2 repositories: 1 complete, 0 degraded, 1 failed" in output


def test_batch_anonymous_and_clean_summary_exit_0(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    captured: dict[str, object] = {}

    def fake_run_batch(repos, **kwargs):
        captured["repos"] = list(repos)
        captured["anonymous"] = kwargs["anonymous"]
        return BatchResult(
            items=[
                BatchItem(
                    repo="o/a",
                    result=SimpleNamespace(
                        document=SimpleNamespace(
                            score=SimpleNamespace(verdict="landable", total=81)
                        ),
                        json_path=Path("reports/o__a.json"),
                        exit_code=0,
                    ),
                    elapsed_seconds=1.2,
                )
            ]
        )

    monkeypatch.setattr("landfall.cli.run_batch", fake_run_batch)

    result = runner.invoke(
        app, ["batch", "o/a", "o/a", "--anonymous", "--no-llm"]
    )

    assert result.exit_code == 0
    assert captured["repos"] == ["o/a"]
    assert captured["anonymous"] is True
    assert "1 repositories: 1 complete, 0 degraded, 0 failed" in result.output


def test_batch_degrades_to_exit_2(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")

    def fake_run_batch(repos, **kwargs):
        kwargs["on_done"](
            1,
            1,
            BatchItem(
                repo="o/r",
                result=SimpleNamespace(
                    document=SimpleNamespace(
                        score=SimpleNamespace(verdict="long_shot", total=42)
                    ),
                    json_path=Path("r.json"),
                    exit_code=2,
                ),
                elapsed_seconds=1.0,
            ),
        )
        return BatchResult(
            items=[
                BatchItem(
                    repo="o/r",
                    result=SimpleNamespace(
                        document=SimpleNamespace(
                            score=SimpleNamespace(verdict="long_shot", total=42)
                        ),
                        json_path=Path("r.json"),
                        exit_code=2,
                    ),
                    elapsed_seconds=1.0,
                )
            ]
        )

    monkeypatch.setattr("landfall.cli.run_batch", fake_run_batch)

    result = runner.invoke(app, ["batch", "o/r"])

    assert result.exit_code == 2
    output = _combined(result)
    assert "long_shot 42/100  degraded" in output
    assert "1 repositories: 0 complete, 1 degraded, 0 failed" in output


def test_site_command_builds_static_page(tmp_path):
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir()
    (reports_dir / "o__r.json").write_text(
        json.dumps(_document("o/r")), encoding="utf-8"
    )
    out_dir = tmp_path / "_site"

    result = runner.invoke(
        app,
        ["site", "--reports", str(reports_dir), "--out", str(out_dir)],
    )

    assert result.exit_code == 0
    assert "wrote" in result.output
    assert "1 report)" in result.output
    assert (out_dir / "index.html").is_file()
    data = json.loads((out_dir / "data" / "reports.json").read_text(encoding="utf-8"))
    assert list(data["reports"]) == ["o__r"]


def test_site_command_with_no_reports_uses_plural(tmp_path):
    out_dir = tmp_path / "_site"

    result = runner.invoke(
        app,
        ["site", "--reports", str(tmp_path / "missing"), "--out", str(out_dir)],
    )

    assert result.exit_code == 0
    assert "0 reports" in result.output
