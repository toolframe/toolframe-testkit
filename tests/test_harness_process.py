"""Process-boundary tests using a fake command; no Core authority evidence."""

import json
import sys
from pathlib import Path

import psutil
import pytest

from toolframe_testkit import ApplicationHarness, HarnessError, HarnessTimeout

FAKE_COMMAND = r"""
import json, pathlib, subprocess, sys, time
home = pathlib.Path(sys.argv[sys.argv.index("--home") + 1])
command = sys.argv[sys.argv.index("--json") + 1]
details = json.dumps({"password": "sensitive pass", "api_key": 'sensitive "key"',
                      "token": "sensitive token", "status": "failed"})
diagnostic = json.dumps({
    "error": {"code": "handler_failed", "message": details +
              "; passphrase=sensitive; https://user:sensitive@host; Bearer sensitive"},
    "items": [{"client_secret": {"nested": "sensitive"}, "token_count": 2}],
    "headers": {"Authorization": "Basic sensitive", "Accept": "application/json"},
    "nested": json.dumps({"message": details}),
    "request": {"headers": [["Authorization", "Basic sensitive"]],
                "detail": json.dumps(json.dumps(details))},
})
if command == "init":
    home.mkdir(exist_ok=True)
    (home / "toolframe.toml").write_text(
        '[application]\nid="fake"\n[packages]\nfind_links=[]\n'
        '[access]\nlocal_control=true\n'
    )
    (home / ".toolframe").mkdir()
    (home / ".toolframe/management.token").write_text("private-owned-token")
    print(json.dumps({"initialized": True}))
elif command == "offline":
    import os
    print(json.dumps([os.getenv("TOOLFRAME_OFFLINE"), os.getenv("UV_OFFLINE")]))
elif command == "status":
    print(json.dumps({"token": "private-owned-token", "ready": True}))
    print("Bearer another-secret", file=sys.stderr)
elif command == "diagnostic":
    print(diagnostic)
    print("failure: " + diagnostic, file=sys.stderr)
    sys.exit(1)
elif command == "plugin":
    print(json.dumps({"source": sys.argv[sys.argv.index("add") + 1]}))
elif command == "wait":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    print("begin child=" + str(child.pid), flush=True)
    time.sleep(30)
elif command == "serve" and "--stream" in sys.argv:
    text = sys.argv[sys.argv.index("--stream") + 1]
    text = text.replace("<large>", "x" * 100_000)
    for stream in (sys.stdout, sys.stderr):
        stream.write(text)
        stream.flush()
    sys.exit(7)
elif command == "serve":
    print("startup: " + diagnostic, file=sys.stderr, flush=True)
    print('Authorization: Digest realm="[]", response="sensitive"', flush=True)
    if "--orphan" in sys.argv:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        print("early child=" + str(child.pid), flush=True)
        time.sleep(0.2)
    print("early failure", flush=True)
    sys.exit(7)
"""


def harness(tmp_path, **kwargs):
    return ApplicationHarness(
        [sys.executable, "-c", FAKE_COMMAND],
        output_directory=tmp_path / "build",
        **kwargs,
    )


def cli_diagnostic(tmp_path, text):
    program = """
import sys
sys.stdout.write(sys.argv[-1])
sys.stderr.write(sys.argv[-1])
"""
    app = ApplicationHarness(
        [sys.executable, "-c", program], output_directory=tmp_path / "build"
    )
    try:
        result = app.cli("diagnostic", text)
    finally:
        app.close()
    assert result.stderr == result.stdout
    assert result.output_file.read_bytes().decode() == (
        result.stdout + "\n[stderr]\n" + result.stderr
    )
    return result.stdout


@pytest.mark.parametrize("fragment", ["[]", "{}", "[1, 2]"])
def test_cli_masks_entire_authorization_line_across_json_fragments(tmp_path, fragment):
    header = f'AuThorization: Digest realm="{fragment}", response="sensitive"'
    message = json.dumps({"message": header, "status": 401})
    text = cli_diagnostic(tmp_path, f"{header}\r\nAccept: text/plain\n{message}")
    first, rest = text.split("\r\n")
    assert first == "AuThorization: [REDACTED]"
    assert rest.startswith("Accept: text/plain\n")
    assert json.loads(rest.split("\n", 1)[1]) == {
        "message": "AuThorization: [REDACTED]",
        "status": 401,
    }


@pytest.mark.parametrize(("layers", "prefix"), [(2, ""), (3, ""), (5, "detail: ")])
def test_cli_preserves_serialized_json_layers_while_masking_fields(
    tmp_path, layers, prefix
):
    message = {
        "Authorization": "Basic sensitive",
        "api_key": "sensitive",
        "data": [{"password": "sensitive", "token": "sensitive", "code": 42}],
    }
    for _ in range(layers):
        message = json.dumps(message)
    payload = json.dumps({"message": prefix + message, "status": "failed"})
    text = cli_diagnostic(tmp_path, "worker: " + payload + "\n")
    assert text.startswith("worker: ") and text.endswith("\n")
    parsed = json.loads(text.removeprefix("worker: "))
    assert parsed["status"] == "failed"
    assert parsed["message"].startswith(prefix)
    details = parsed["message"].removeprefix(prefix)
    for _ in range(layers):
        details = json.loads(details)
    assert details == {
        "Authorization": "[REDACTED]",
        "api_key": "[REDACTED]",
        "data": [{"password": "[REDACTED]", "token": "[REDACTED]", "code": 42}],
    }


def test_cli_keeps_serialized_header_messages_valid_json(tmp_path):
    detail = 'request: Authorization: Digest realm="[]", response="sensitive"'
    payload = json.dumps({"message": json.dumps(detail), "status": 401})
    parsed = json.loads(cli_diagnostic(tmp_path, payload))
    assert json.loads(parsed["message"]) == "request: Authorization: [REDACTED]"
    assert parsed["status"] == 401


def test_cli_sanitizes_escaped_diagnostics_before_splitting_headers(tmp_path):
    payload = {
        "headers": [["Authorization", "Basic sensitive"]],
        "message": 'Authorization: Digest realm="[]", response="sensitive"',
        "status": 401,
    }
    escaped = json.dumps(json.dumps(payload))[1:-1]
    text = cli_diagnostic(tmp_path, "start\nerror: " + escaped + "\nend\n")
    assert text.startswith("start\nerror: ") and text.endswith("\nend\n")
    decoded = json.loads('"' + text.splitlines()[1].removeprefix("error: ") + '"')
    assert json.loads(decoded) == {
        "headers": [["Authorization", "[REDACTED]"]],
        "message": "Authorization: [REDACTED]",
        "status": 401,
    }
    assert cli_diagnostic(tmp_path, text) == text


def test_cli_fails_closed_on_excessively_nested_json(tmp_path):
    nested = "[" * 2000 + '{"token":"sensitive"}' + "]" * 2000
    text = cli_diagnostic(tmp_path, nested + "\n")
    value = json.loads(text)
    while isinstance(value, list):
        (value,) = value
    assert value == "[REDACTED]"
    assert text.endswith("\n")


@pytest.mark.parametrize("layers", [0, 1, 3])
def test_cli_masks_sensitive_header_pairs_and_preserves_other_arrays(tmp_path, layers):
    headers = [
        ["aUThorization", "Basic sensitive"],
        ["X-API-Key", "sensitive"],
        ["Proxy-Authorization", ["sensitive"]],
        ["Accept", "text/plain"],
        ["Accept", "application/json"],
    ]
    for _ in range(layers):
        headers = json.dumps(headers)
    payload = {
        "request": {"HeAdErS": headers},
        "labels": [["token", "count"], ["status", 401]],
    }
    result = json.loads(cli_diagnostic(tmp_path, json.dumps(payload)))
    clean = result["request"]["HeAdErS"]
    for _ in range(layers):
        clean = json.loads(clean)
    assert clean == [
        ["aUThorization", "[REDACTED]"],
        ["X-API-Key", "[REDACTED]"],
        ["Proxy-Authorization", "[REDACTED]"],
        ["Accept", "text/plain"],
        ["Accept", "application/json"],
    ]
    assert result["labels"] == payload["labels"]


def test_cli_output_redacts_owned_token_and_teardown_keeps_logs(tmp_path):
    app = harness(tmp_path)
    home = app.home
    app.initialize()
    result = app.cli("status")
    assert result.json() == {"token": "[REDACTED]", "ready": True}
    assert "another-secret" not in result.stderr
    logs = app.output_directory
    app.close()
    assert not home.exists()
    assert logs.is_dir()
    assert all("private-owned-token" not in p.read_text() for p in logs.glob("*.log"))


def test_cli_redacts_nested_json_without_losing_diagnostics(tmp_path):
    app = harness(tmp_path)
    try:
        app.initialize()
        result = app.cli("diagnostic", check=False)
    finally:
        app.close()
    assert result.returncode == 1
    assert (
        "sensitive"
        not in result.stdout + result.stderr + result.output_file.read_text()
    )
    parsed = result.json()
    assert json.loads(result.stderr.removeprefix("failure: ")) == parsed
    assert json.loads(result.output_file.read_text().split("[stderr]")[0]) == parsed
    assert parsed["items"] == [{"client_secret": "[REDACTED]", "token_count": 2}]
    assert parsed["error"]["code"] == "handler_failed"
    assert parsed["headers"] == {
        "Authorization": "[REDACTED]",
        "Accept": "application/json",
    }
    message = parsed["error"]["message"]
    assert "https://[REDACTED]@host" in message and "Bearer [REDACTED]" in message
    expected = {
        "password": "[REDACTED]",
        "api_key": "[REDACTED]",
        "token": "[REDACTED]",
        "status": "failed",
    }
    assert json.loads(message.split(";")[0]) == expected
    assert json.loads(json.loads(parsed["nested"])["message"]) == expected


def test_cli_timeout_is_bounded_and_retains_child_output(tmp_path):
    app = harness(tmp_path)
    unrelated = psutil.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        app.initialize()
        with pytest.raises(HarnessTimeout):
            app.cli("wait", timeout=0.2)
        output = next(
            p.read_text()
            for p in app.output_directory.glob("*.log")
            if "begin child=" in p.read_text()
        )
        child_pid = int(output.split("child=")[1].split()[0])
        assert not psutil.pid_exists(child_pid)
        assert unrelated.is_running()
    finally:
        app.close()
        unrelated.terminate()
        unrelated.wait(timeout=5)


def test_failed_start_cleans_owned_home_and_reports_log_location(tmp_path):
    app = harness(tmp_path, startup_timeout=1)
    home = app.home
    with pytest.raises(HarnessError, match="output"):
        with app:
            pytest.fail("Failed command must never enter the context")
    assert not home.exists()
    (stdout,) = app.output_directory.glob("*serve-stdout.log")
    assert stdout.read_text().splitlines() == [
        "Authorization: [REDACTED]",
        "early failure",
    ]
    (log,) = app.output_directory.glob("*serve-stderr.log")
    text = log.read_text()
    assert "sensitive" not in text
    assert (
        json.loads(text.removeprefix("startup: "))["error"]["code"] == "handler_failed"
    )


def serve_logs(tmp_path, text):
    app = ApplicationHarness(
        [sys.executable, "-c", FAKE_COMMAND, "--stream", text],
        output_directory=tmp_path / "build",
        startup_timeout=2,
    )
    with pytest.raises(HarnessError), app:
        pytest.fail("The diagnostic peer should exit during startup")
    assert not app.home.exists()
    logs = list(app.output_directory.glob("*-serve-*.log"))
    assert len(logs) == 2
    return [log.read_text() for log in logs]


def test_server_masks_pretty_json_and_preserves_neighboring_logs(tmp_path):
    data = {
        "code": 401,
        "message": 'quoted "brackets" } ] and a backslash \\',
        "headers": [["Authorization", "Basic sensitive"], ["Accept", "text/plain"]],
    }
    text = "before\n[warn] request: " + json.dumps(data, indent=2) + "\nafter\n"
    for log in serve_logs(tmp_path, text):
        assert log.startswith("before\n[warn] request: ") and log.endswith("\nafter\n")
        payload = log.removeprefix("before\n[warn] request: ").removesuffix("\nafter\n")
        assert json.loads(payload) == {
            "code": 401,
            "message": data["message"],
            "headers": [["Authorization", "[REDACTED]"], ["Accept", "text/plain"]],
        }


@pytest.mark.parametrize("quoted", [True, False], ids=["quoted", "escaped"])
@pytest.mark.parametrize("authorization", [False, True], ids=["safe", "credential"])
def test_server_keeps_serialized_diagnostics_on_one_line(
    tmp_path, quoted, authorization
):
    headers = [["Accept", "text/plain"]]
    if authorization:
        headers.append(["Authorization", "Basic sensitive"])
    encoded = json.dumps(json.dumps({"headers": headers, "status": 200}))
    line = encoded if quoted else "error: " + encoded[1:-1]
    for log in serve_logs(tmp_path, f"before\n{line}\nafter\n"):
        before, message, after = log.splitlines()
        assert (before, after) == ("before", "after")
        if not authorization:
            assert message == line
        else:
            assert message == line.replace("Basic sensitive", "[REDACTED]")


@pytest.mark.parametrize(
    "record",
    [
        '{\n  "headers": [["Authorization", "Basic sensitive"]],\n}',
        '{\n  "padding": "<large>",\n  "headers": [["Authorization", "sensitive"]]\n}',
        "[" * 100 + '\n{"secret": "sensitive"}\n' + "]" * 100,
        "oversized <large> sensitive",
    ],
    ids=["malformed", "large-json", "deep-json", "large-line"],
)
def test_server_discards_unsafe_records_and_resumes(tmp_path, record):
    for log in serve_logs(tmp_path, f"before\n{record}\nafter\n"):
        assert log == "before\n[REDACTED]\nafter\n"


def test_server_masks_truncated_json_at_eof(tmp_path):
    text = 'before\n{\n  "headers": [\n    ["Authorization", "Basic sensitive"]'
    for log in serve_logs(tmp_path, text):
        assert log == "before\n[REDACTED]\n"


def test_missing_core_command_fails_before_starting_application(tmp_path):
    with pytest.raises(ValueError, match="installed"):
        ApplicationHarness(Path("/missing/core"), output_directory=tmp_path)


def test_owned_home_cannot_be_replaced_and_requests_cannot_leave_it(tmp_path):
    with pytest.raises(ValueError, match="timeout"):
        harness(tmp_path, startup_timeout=0)
    app = harness(tmp_path)
    try:
        with pytest.raises(AttributeError):
            app.home = tmp_path
        with pytest.raises(ValueError, match="relative"):
            app.request("GET", "https://example.com")
        with pytest.raises(ValueError, match="redirect"):
            app.request("GET", "/", follow_redirects=True)
        with pytest.raises(ValueError, match="positive"):
            app.cli("status", timeout=0)
        with pytest.raises(ValueError, match="home"):
            app.cli("--home", str(tmp_path), "init")
    finally:
        app.close()


def test_abrupt_core_exit_reaps_observed_owned_descendants(tmp_path):
    app = ApplicationHarness(
        [sys.executable, "-c", FAKE_COMMAND, "--orphan"],
        output_directory=tmp_path / "build",
        startup_timeout=1,
    )
    with pytest.raises(HarnessError, match="output"):
        with app:
            pytest.fail("The fake Core must fail startup")
    output = next(
        p.read_text()
        for p in app.output_directory.glob("*.log")
        if "early child=" in p.read_text()
    )
    child_pid = int(output.split("child=")[1].split()[0])
    assert not psutil.pid_exists(child_pid)


def test_install_plugin_resolves_wheel_in_callers_directory(tmp_path, monkeypatch):
    app = harness(tmp_path)
    wheel = tmp_path / "fixture.whl"
    wheel.write_text("process-boundary fixture")
    monkeypatch.chdir(tmp_path)
    try:
        app.initialize()
        result = app.install_plugin(Path("fixture.whl"), plugin_id="fixture")
        assert result.json()["source"] == str(wheel)
    finally:
        app.close()


def test_cli_interrupt_cleans_process(tmp_path, monkeypatch):
    import subprocess

    app = harness(tmp_path)
    processes = []

    def interrupt(process, *args, **kwargs):
        processes.append(process)
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupt)
    try:
        with pytest.raises(KeyboardInterrupt):
            app.cli("wait")
        assert processes[0].poll() is not None
    finally:
        app.close()


def test_python_command_preserves_venv_symlink(tmp_path):
    python = tmp_path / "venv python"
    python.symlink_to(sys.executable)
    app = ApplicationHarness(
        [str(python), "-I", "-m", "core"], output_directory=tmp_path
    )
    try:
        assert app.core_command[0] == str(python)
    finally:
        app.close()


def test_output_masks_named_credentials_and_url_authentication(tmp_path):
    app = harness(tmp_path)
    try:
        text = app._redact(
            '{"api_key": "sensitive api key", "password": "sensitive password"}\n'
            "https://user:sensitive@host?token=sensitive&next=ok\n"
            "access_token=sensitive client_secret=sensitive\n"
            "https://host?authorization=sensitive&request=keep"
        )
        assert "sensitive" not in text
        assert "next=ok" in text
        assert "request=keep" in text
        assert text.count("[REDACTED]") == 7
        assert app._redact('{"token": 123}') == '{"token": "[REDACTED]"}'
    finally:
        app.close()


@pytest.mark.parametrize("value", [None, "0", "true", "1"])
def test_only_explicit_toolframe_offline_is_forwarded(tmp_path, monkeypatch, value):
    monkeypatch.delenv("TOOLFRAME_OFFLINE", raising=False)
    if value is not None:
        monkeypatch.setenv("TOOLFRAME_OFFLINE", value)
    monkeypatch.setenv("UV_OFFLINE", "0" if value == "1" else "1")
    app = harness(tmp_path)
    try:
        expected = "1" if value == "1" else None
        assert app.cli("offline").json() == [expected, expected]
    finally:
        app.close()


def test_escaped_diagnostics_and_structured_credentials(tmp_path):
    app = harness(tmp_path)
    try:
        escaped = json.dumps(json.dumps({"apiKey": "sensitive", "code": 42}))[1:-1]
        text = app._redact("error: " + escaped + "\n")
        assert "sensitive" not in text and "42" in text and text.endswith("\n")
        assert (
            app._redact('credential={"value": "sensitive"}') == "credential=[REDACTED]"
        )
    finally:
        app.close()


@pytest.mark.parametrize(
    "field, value",
    [
        ("Authorization", "Basic cWE6c3ludGhldGlj"),
        ("AUTHORIZATION", "bEaReR sensitive"),
        ("aUtHoRiZaTiOn", "Custom sensitive"),
        ("authorization", 'Digest user="sensitive", response="sensitive"'),
    ],
)
def test_authorization_values_are_masked_regardless_of_scheme(tmp_path, field, value):
    app = harness(tmp_path)
    try:
        headers = json.dumps({field: value, "Accept": "application/json"})
        expected = {field: "[REDACTED]", "Accept": "application/json"}
        assert json.loads(app._redact(headers)) == expected
        message = json.dumps({"error": "Request failed " + headers, "status": 401})
        nested = json.dumps({"message": message})
        clean = json.loads(json.loads(app._redact(nested))["message"])
        assert clean["status"] == 401
        assert json.loads(clean["error"].removeprefix("Request failed ")) == expected
        escaped = json.dumps(headers)[1:-1]
        assert json.loads(json.loads('"' + app._redact(escaped) + '"')) == expected
        text = f"{field}: {value}\r\nAccept: application/json"
        assert app._redact(text) == f"{field}: [REDACTED]\r\nAccept: application/json"
    finally:
        app.close()
