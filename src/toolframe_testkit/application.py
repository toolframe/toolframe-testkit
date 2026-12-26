"""Prepare an installed plugin using only Core's public CLI and status report."""

from __future__ import annotations

import re
import shutil
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

import httpx

from .harness import (
    ApplicationHarness,
    CLIResult,
    HarnessError,
    HarnessTimeout,
    _positive,
)

_SQLITE = "pypi:toolframe-sql-sqlite==0.4.2"


class _MissingProvider(HarnessError):
    summary = (
        "A required service is missing. Check Core logs and supply its provider "
        "with ApplicationHarness or a custom adapter."
    )


def _operation(result: CLIResult) -> dict:
    payload = result.json()
    if payload.get("status") != "succeeded" or not isinstance(
        payload.get("result"), dict
    ):
        raise HarnessError(
            f"Core operation did not succeed; output: {result.output_file}"
        )
    return payload["result"]


def _candidate(report: dict, plugin_id: str, candidate: str) -> dict:
    for row in report["plugins"]:
        if row["id"] == plugin_id and candidate and row.get("installed") == candidate:
            validation = row["candidate_status"]["validation"]
            if validation.get("preflight") == "passed":
                return row
    raise HarnessError("Core did not confirm preflight for the installed candidate")


def _install(app: ApplicationHarness, source: Path) -> str:
    # Stage first so that a provider-free plugin needs no extra distribution.
    added = _operation(app.install_plugin(source, enable=False))
    plugin_id, candidate = added["plugin_id"], added["candidate"]
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", plugin_id):
        raise HarnessError("Core returned an invalid plugin ID")
    row = _candidate(app.status(), plugin_id, candidate)
    blockers = row["candidate_status"]["validation"].get("blockers", {})
    if "toolframe.sql" in blockers.get(plugin_id, ()):
        storage = _operation(app.install_plugin(_SQLITE, plugin_id="sql-sqlite"))
        if storage.get("plugin_id") != "sql-sqlite":
            raise HarnessError("Core did not install the SQLite provider")
        app.wait_for_plugin("sql-sqlite")
    enabled = _operation(app.plugin_action("enable", plugin_id))
    if enabled.get("plugin_id") != plugin_id:
        raise HarnessError("Core did not enable the selected plugin")
    # Preflight records the graph before SQLite is installed. After enable,
    # the live graph identifies any requirements this application cannot meet.
    report = app.status()
    row = _candidate(report, plugin_id, candidate)
    if row.get("blocked_by"):
        raise _MissingProvider(
            f"{_MissingProvider.summary} Output: {app.output_directory}"
        )
    if row.get("healthy") is not True:
        app.wait_for_plugin(plugin_id)
        report = app.status()
        row = _candidate(report, plugin_id, candidate)
    if (
        report.get("core") != "ready"
        or report.get("ready") is not True
        or row.get("active") != candidate
        or row.get("healthy") is not True
        or row.get("blocked_by")
    ):
        raise HarnessError("The installed plugin is not active and ready")
    return plugin_id


@contextmanager
def installed_application(
    source: str | Path = ".",
    *,
    core_command: str | Path | Sequence[str] | None = None,
    find_links: Sequence[str | Path] = (),
    output_directory: str | Path = "build/toolframe-testkit",
    timeout: float = 120,
    uv_command: str | Path | None = None,
) -> Iterator[ApplicationHarness]:
    """Yield a ready, isolated application for a trusted plugin directory or wheel.

    The setup deadline covers startup, installation and readiness. The caller
    controls the duration of the test body. The selected plugin's ID is available
    as app.plugin_id. No pytest installation or business calls are required.
    """
    path = Path(source).expanduser().resolve()
    if not (path.is_dir() or (path.suffix == ".whl" and path.is_file())):
        raise ValueError("Supply a local plugin directory or wheel")
    if core_command is None:
        core_command = shutil.which("toolframe-core") or shutil.which("toolframe")
        if not core_command:
            raise ValueError("Install Toolframe Core on PATH or supply core_command")
    deadline = time.monotonic() + _positive(timeout, "timeout")
    app = ApplicationHarness(
        core_command,
        output_directory=Path(output_directory),
        find_links=find_links,
        uv_command=uv_command,
        command_timeout=timeout,
        startup_timeout=timeout,
        shutdown_timeout=3,
    )
    app._setup_deadline = deadline
    with app:
        try:
            app.plugin_id = _install(app, path)
        except (httpx.TimeoutException, HarnessTimeout) as exc:
            raise HarnessTimeout(
                f"Plugin setup timed out; output: {app.output_directory}"
            ) from exc
        except (
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
            httpx.HTTPError,
        ) as exc:
            raise HarnessError(
                f"Invalid Core installation report; output: {app.output_directory}"
            ) from exc
        app._setup_deadline = None
        yield app
