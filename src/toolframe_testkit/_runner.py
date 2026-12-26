"""Run trusted code in the adapter's disposable Python process."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .application import _MissingProvider, installed_application
from .harness import ApplicationHarness, HarnessTimeout


class _Session:
    """Supply the already prepared application and retain only safe pytest data."""

    def __init__(self, app: ApplicationHarness):
        self.app = app
        self.passed = self.failed = self.skipped = 0
        self.collection_error = self.setup_error = False

    def pytest_configure(self, config):
        from .pytest_plugin import _APPLICATION

        config.stash[_APPLICATION] = self.app

    def pytest_collectreport(self, report):
        if report.failed:
            self.collection_error = True

    def pytest_runtest_logreport(self, report):
        if report.failed:
            if report.when != "call":
                self.setup_error = True
            self.failed += 1
            with (self.app.output_directory / "pytest.log").open(
                "a", encoding="utf-8"
            ) as log:
                # Node IDs and assertion messages can contain credentials.
                line = report.location[1]
                location = f" at line {line + 1}" if line is not None else ""
                print(f"Test {report.when} failed{location}.", file=log)
        elif report.skipped:
            self.skipped += 1
        elif report.when == "call":
            self.passed += 1

    def outcome(self, code: int) -> tuple[str, str]:
        if self.collection_error:
            return "error", "pytest collection failed. Check test imports."
        if self.setup_error:
            return "error", "pytest setup or teardown failed. Check test fixtures."
        if code == 2:
            return "interrupted", "pytest interrupted."
        # A project's sessionfinish hook can reset pytest's exit code.
        if code == 5 or (
            code in (0, 1) and not (self.passed or self.failed or self.skipped)
        ):
            return "error", "No tests collected. Check the pytest selector."
        if code not in (0, 1):
            return "error", "pytest could not run. Check the selector and dependencies."
        summary = (
            f"pytest completed with {self.passed} passed, "
            f"{self.failed} failed and {self.skipped} skipped."
        )
        return ("failed" if code or self.failed else "passed"), summary


def _pytest(request: dict, app: ApplicationHarness) -> tuple[str, str]:
    try:
        import pytest
    except ImportError:
        return "error", "Install toolframe-testkit[pytest] to run selected tests."

    # Ignore inherited project addopts, cache writes and ancestor conftests.
    config = Path.cwd() / "pytest.ini"
    config.write_text("[pytest]\n", encoding="utf-8")
    cwd = Path(request["cwd"])
    target = Path(request["pytest"].partition("::")[0])
    boundary = (
        cwd
        if target.is_relative_to(cwd)
        else (target if target.is_dir() else target.parent)
    )
    os.chdir(cwd)
    source = Path(request["source"])
    if (source / "src").is_dir():
        sys.path.append(str(source / "src"))
    sys.path.append(str(source))
    session = _Session(app)
    code = pytest.main(
        [
            "-c",
            str(config),
            "--rootdir",
            str(boundary),
            "--confcutdir",
            str(boundary),
            "-p",
            "no:cacheprovider",
            "-p",
            "toolframe_testkit.pytest_plugin",
            "-s",
            "--",
            request["pytest"],
        ],
        plugins=[session],
    )
    return session.outcome(code)


def _run(request: dict) -> dict:
    with installed_application(
        request["source"],
        core_command=request["core_command"],
        find_links=request["find_links"],
        output_directory=request["output_directory"],
        timeout=request["timeout"],
        uv_command=request["uv"],
    ) as app:
        plugin_id = app.plugin_id
        checks = ["installation", "contract", "readiness"]
        status, summary = (
            "passed",
            "Installation, contract and readiness checks passed.",
        )
        if request["pytest"] is not None:
            status, summary = _pytest(request, app)
            if status == "passed":
                checks.append("pytest")
        return {
            "status": status,
            "summary": summary,
            "checks": checks,
            "plugin_id": plugin_id,
        }


def main():
    output = Path.cwd() / "outcome.json"
    try:
        result = _run(json.load(sys.stdin.buffer))
    except _MissingProvider:
        result = {"status": "error", "summary": _MissingProvider.summary}
    except HarnessTimeout:
        result = {"status": "timeout", "summary": "Application setup timed out."}
    except KeyboardInterrupt:
        result = {"status": "interrupted", "summary": "Test interrupted."}
    except Exception:
        # Core and plugin errors may carry arbitrary data. Only the harness's
        # redacted CLI and server output may be retained for diagnosis.
        result = {
            "status": "error",
            "summary": "Test setup failed. Check Core, plugin and dependency logs.",
        }
    output.write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
