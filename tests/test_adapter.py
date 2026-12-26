"""The installed console script is a one-request/one-response boundary."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from toolframe_testkit.adapter import _Request

SCRIPT = Path(sys.executable).with_name("toolframe-test-adapter")
PEER = Path(__file__).parent / "assets/fake_core.py"


@pytest.fixture
def payload(tmp_path):
    source = tmp_path / "source with spaces"
    source.mkdir()
    return {
        "schema_version": 1,
        "cwd": str(tmp_path),
        "source": str(source),
        "core_command": [sys.executable, str(PEER), "basic"],
        "output_directory": str(tmp_path / "test logs"),
        "find_links": [str(source)],
        "timeout": 20,
        "pytest": None,
        "uv": None,
    }


def invoke(payload, code=0):
    result = subprocess.run(
        [SCRIPT], input=json.dumps(payload), text=True, capture_output=True, timeout=40
    )
    return report(result.returncode, result.stdout, result.stderr, code)


def report(returncode, stdout, stderr, code):
    parsed = json.loads(stdout)
    assert parsed["schema_version"] == 1
    assert returncode == parsed["exit_code"] == code, parsed
    assert (
        parsed["status"]
        == {0: "passed", 1: "failed", 2: "error", 124: "timeout", 130: "interrupted"}[
            code
        ]
    )
    assert parsed["summary"]
    assert not stderr
    if parsed["log_directory"]:
        logs = Path(parsed["log_directory"])
        assert logs.is_absolute()
        assert (logs / "summary.log").read_text().strip() == parsed["summary"]
        assert "private-test-value" not in stdout
        for log in logs.rglob("*.log"):
            assert "private-test-value" not in log.read_text()
        for init in logs.rglob("001-cli.log"):
            home = json.loads(init.read_text().split("[stderr]")[0])["home"]
            assert not Path(home).exists()
    return parsed


@pytest.mark.parametrize(
    "invalid",
    [
        {"schema_version": True},
        {"schema_version": 2},
        {"timeout": False},
        {"timeout": float("nan")},
        {"timeout": float("inf")},
        {"timeout": 0},
        {"cwd": "."},
        {"source": "relative"},
        {"find_links": ["."]},
        {"output_directory": "logs"},
        {"uv": "uv"},
        {"core_command": []},
        {"core_command": ["toolframe-core"]},
        {"pytest": "--help"},
        {"pytest": "@args"},
        {"pytest": ""},
        {"pytest": "::case"},
        {"pytest": ".::"},
    ],
)
def test_invalid_requests_are_rejected(payload, invalid):
    with pytest.raises(ValueError):
        _Request.model_validate_json(json.dumps(payload | invalid))


def test_missing_nullable_key_does_not_start_application(payload):
    del payload["uv"]
    assert invoke(payload, 2)["log_directory"] is None
    assert not Path(payload["output_directory"]).exists()


def test_smoke_runs_no_user_tests_or_business_calls(payload, tmp_path, monkeypatch):
    monkeypatch.setenv("TOOLFRAME_HOME", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "private-test-value")
    (tmp_path / "test_do_not_run.py").write_text(
        "from pathlib import Path\nPath('unexpected').touch()\n"
    )
    result = invoke(payload)
    assert result["plugin_id"] == "example"
    assert result["checks"] == ["installation", "contract", "readiness"]
    assert not (tmp_path / "unexpected").exists()


def test_explicit_node_reuses_app_and_ignores_ambient_pytest_config(
    payload, tmp_path, monkeypatch
):
    for key in ("DATABASE_URL", "TOOLFRAME_HOME", "PYTEST_ADDOPTS", "PYTEST_PLUGINS"):
        monkeypatch.setenv(key, "private-test-value")
    (tmp_path / ".env").write_text("DATABASE_URL=private-test-value\n")
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts=--collect-only\n")
    (tmp_path / "conftest.py").write_text(
        'pytest_plugins = ["toolframe_testkit.pytest_plugin"]\n'
    )
    src = Path(payload["source"]) / "src"
    src.mkdir()
    (src / "demo.py").write_text("VALUE = 1\n")
    (tmp_path / "test demo.py").write_text("""
import os
from pathlib import Path
import demo

def test_ignored():
    assert False

def test_selected(toolframe_application):
    app = toolframe_application
    assert demo.VALUE == 1
    assert app.plugin_id == "example"
    assert app.status()["plugins"][0]["healthy"]
    assert os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    assert "private-test-value" not in os.environ.values()
    token = (app.home / ".toolframe/management.token").read_text()
    os.write(1, b"private-test-value")
    print(token)
    Path("ran").write_text(str(app.home))
""")
    payload["pytest"] = "test demo.py::test_selected"
    result = invoke(payload)
    assert "pytest" in result["checks"]
    logs = Path(result["log_directory"])
    (init,) = logs.rglob("001-cli.log")
    assert (tmp_path / "ran").read_text() in init.read_text()
    assert not (tmp_path / ".pytest_cache").exists()


@pytest.mark.parametrize(
    "body, exit_code, expected",
    [
        ("def test_bad(): assert False, 'private-test-value'", 1, "1 failed"),
        ("def test_bad(missing_fixture): pass", 2, "setup"),
        ("raise ValueError('private-test-value')", 2, "collection"),
        ("", 2, "No tests"),
        ("def test_ctrl_c(): raise KeyboardInterrupt", 130, "interrupted"),
    ],
)
def test_pytest_result_mapping(payload, tmp_path, body, exit_code, expected):
    (tmp_path / "test_case.py").write_text(body)
    payload["pytest"] = "."
    assert expected in invoke(payload, exit_code)["summary"]


@pytest.mark.parametrize(
    "body, exit_code, expected",
    [
        ("", 2, "No tests"),
        ("def test_bad(): assert False", 1, "1 failed"),
        ("import pytest\n@pytest.mark.skip\ndef test_skip(): pass", 0, "1 skipped"),
    ],
)
def test_session_hook_cannot_turn_missing_or_failed_tests_into_success(
    payload, tmp_path, body, exit_code, expected
):
    (tmp_path / "conftest.py").write_text(
        "def pytest_sessionfinish(session, exitstatus):\n"
        "    if exitstatus in (1, 5):\n"
        "        session.exitstatus = 0\n"
    )
    (tmp_path / "test_selected.py").write_text(body)
    payload["pytest"] = "test_selected.py"
    result = invoke(payload, exit_code)
    assert expected in result["summary"]
    assert ("pytest" in result["checks"]) == (exit_code == 0)


def test_startup_failure_retains_only_redacted_logs(payload):
    payload["core_command"][-1] = "startup-error"
    result = invoke(payload, 2)
    (log,) = Path(result["log_directory"]).rglob("*serve-stderr.log")
    assert "Bearer [REDACTED]" in log.read_text()
    assert "startup-secret" not in log.read_text()


@pytest.mark.parametrize("interrupt", [False, True])
def test_supervisor_cleans_app_and_pytest_descendants(payload, tmp_path, interrupt):
    (tmp_path / "test_wait.py").write_text("""
import os, subprocess, sys, time
from pathlib import Path

def test_wait(toolframe_application):
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True
    )
    Path("child").write_text(str(child.pid))
    time.sleep(60)
""")
    payload.update(pytest="test_wait.py", timeout=20 if interrupt else 4)
    with subprocess.Popen(
        [SCRIPT],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "TMPDIR": str(tmp_path)},
    ) as process:
        process.stdin.write(json.dumps(payload))
        process.stdin.close()
        process.stdin = None
        marker = tmp_path / "child"
        deadline = time.monotonic() + 15
        while not marker.is_file() and process.poll() is None:
            assert time.monotonic() < deadline
            time.sleep(0.05)
        if interrupt:
            process.send_signal(signal.SIGINT)
        stdout, stderr = process.communicate(timeout=15)
    report(process.returncode, stdout, stderr, 130 if interrupt else 124)
    assert not psutil.pid_exists(int(marker.read_text()))
    assert not list(tmp_path.glob("toolframe-test-run-*"))


def test_offline_mode_reaches_runner_and_core(payload, tmp_path, monkeypatch):
    monkeypatch.setenv("TOOLFRAME_OFFLINE", "1")
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setenv("UV_INDEX_URL", "https://private-test-value.invalid")
    monkeypatch.setenv("UV_CONSTRAINT", "private-test-value")
    payload["core_command"][-1] = "offline"
    (tmp_path / "test_offline.py").write_text("""
import os

def test_offline(toolframe_application):
    assert toolframe_application.status()["ready"]
    assert os.environ["TOOLFRAME_OFFLINE"] == os.environ["UV_OFFLINE"] == "1"
    assert "UV_INDEX_URL" not in os.environ
    assert "UV_CONSTRAINT" not in os.environ
""")
    payload["pytest"] = "test_offline.py"
    invoke(payload)


def test_missing_required_provider_is_a_setup_error(payload):
    payload["core_command"][-1] = "missing"
    payload["timeout"] = 4
    result = invoke(payload, 2)
    assert "provider" in result["summary"] and "adapter" in result["summary"]
