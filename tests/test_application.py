"""Installed plugin workflow against a disposable CLI and HTTP peer."""

import sys
from pathlib import Path

import pytest

from toolframe_testkit import HarnessError, HarnessTimeout, installed_application

PEER = Path(__file__).parent / "assets/fake_core.py"


def application(tmp_path, mode, **kwargs):
    return installed_application(
        tmp_path,
        core_command=[sys.executable, str(PEER), mode],
        output_directory=tmp_path / "output",
        **kwargs,
    )


@pytest.mark.parametrize("mode", ["basic", "sql"])
def test_prepares_only_required_providers(tmp_path, mode, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "do-not-inherit")
    monkeypatch.setenv("TOOLFRAME_HOME", str(tmp_path))
    with application(tmp_path, mode) as app:
        assert app.plugin_id == "example"
        expected = ["example"] + (["sql-sqlite"] if mode == "sql" else [])
        assert [row["id"] for row in app.status()["plugins"]] == expected
    assert not app.home.exists()
    assert app.output_directory.is_dir()


@pytest.mark.parametrize("mode", ["failed", "invalid", "stale", "not-ready"])
def test_successful_cli_exit_does_not_prove_installation(tmp_path, mode):
    with pytest.raises(HarnessError), application(tmp_path, mode):
        pytest.fail("Failed installation must not enter the test body")


def test_setup_deadline_covers_installation(tmp_path):
    with pytest.raises(HarnessTimeout), application(tmp_path, "slow", timeout=1):
        pytest.fail("Installation did not time out")


def test_autodiscovery_requires_an_installed_core(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    with (
        pytest.raises(ValueError, match="core_command"),
        installed_application(tmp_path),
    ):
        pytest.fail("Missing Core")
