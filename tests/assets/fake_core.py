"""Small CLI/HTTP peer for installed-workflow boundary tests."""

import json
import os
import secrets
import socketserver
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

home = Path(sys.argv[sys.argv.index("--home") + 1])
args = sys.argv[sys.argv.index("--json") + 1 :]
mode = sys.argv[1]
state = home / "state.json"
token = home / ".toolframe" / "management.token"
assert Path.cwd() == home
if mode == "offline":
    assert os.environ["TOOLFRAME_OFFLINE"] == os.environ["UV_OFFLINE"] == "1"
    assert not {"UV_INDEX_URL", "UV_CONSTRAINT"} & os.environ.keys()
assert not {"TOOLFRAME_HOME", "DATABASE_URL", "PYTEST_ADDOPTS"} & os.environ.keys()


class LoopbackServer(HTTPServer):
    def server_bind(self):
        # Avoid HTTPServer's reverse DNS lookup during the readiness deadline.
        socketserver.TCPServer.server_bind(self)
        self.server_name = "localhost"
        self.server_port = self.server_address[1]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        assert self.headers["Authorization"] == "Bearer " + token.read_text()
        report = {"core": "ready", "ready": True}
        if self.path.endswith("/status"):
            report["plugins"] = list(json.loads(state.read_text()).values())
            report["ready"] = mode != "not-ready"
            if mode == "warming" and (home / "warming").exists():
                report["plugins"][0]["healthy"] = False
                report["ready"] = False
                (home / "warming").unlink()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(report).encode())


if args[0] == "init":
    port = int(args[args.index("--port") + 1])
    (home / "toolframe.toml").write_text(f"[application]\nport={port}\n")
    (home / "port").write_text(str(port))
    state.write_text("{}")
    token.parent.mkdir()
    token.write_text(secrets.token_hex())
    print(json.dumps({"home": str(home), "port": port}))
elif args[0] == "serve":
    if mode == "startup-error":
        sys.exit("Bearer startup-secret")
    server = LoopbackServer(("127.0.0.1", int((home / "port").read_text())), Handler)
    server.serve_forever()
else:
    if mode == "slow":
        time.sleep(60)
    rows = json.loads(state.read_text())
    if args[1] == "add":
        storage = args[2] == "pypi:toolframe-sql-sqlite==0.4.2"
        assert storage or Path(args[2]).is_absolute()
        plugin = "sql-sqlite" if storage else "example"
        enabled = "--enable" in args
        blockers = {}
        if mode in {"sql", "sql-and-missing"} and not storage:
            blockers = {plugin: ["toolframe.sql", "live_sql_history"]}
        if mode in {"missing", "sql-and-missing"} and not storage:
            blockers.setdefault(plugin, []).append("other.records")
        rows[plugin] = {
            "id": plugin,
            "healthy": enabled,
            "active": "v1" if enabled else None,
            "installed": "v1",
            "candidate_status": {
                "validation": {
                    "preflight": "failed" if mode == "invalid" else "passed",
                    "blockers": blockers,
                }
            },
        }
    else:
        assert args[1:] == ["enable", "example"]
        if mode in {"sql", "sql-and-missing"}:
            assert rows["sql-sqlite"]["healthy"]
        plugin = "example"
        if mode == "warming":
            (home / "warming").touch()
        blocked = mode in {"missing", "sql-and-missing"}
        rows[plugin].update(
            healthy=not blocked,
            blocked_by=["other.records"] if blocked else [],
            active=None if blocked else ("v2" if mode == "stale" else "v1"),
        )
    state.write_text(json.dumps(rows))
    print(
        json.dumps(
            {
                "status": "failed" if mode == "failed" else "succeeded",
                "result": {"plugin_id": plugin, "candidate": "v1"},
            }
        )
    )
