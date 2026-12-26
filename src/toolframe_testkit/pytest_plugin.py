"""Opt-in pytest integration: load with pytest_plugins or pytest -p.

There is intentionally no automatic pytest11 entry point, and importing the
runtime package does not import pytest or start an application.
"""

from __future__ import annotations

import shlex
from contextlib import ExitStack
from pathlib import Path

import pytest

from .application import installed_application
from .contracts import check_definition
from .harness import ApplicationHarness

_APPLICATION = pytest.StashKey[ApplicationHarness]()


def pytest_addoption(parser):
    group = parser.getgroup("toolframe")
    group.addoption(
        "--toolframe-source",
        help="Install a local plugin directory or wheel in toolframe_application",
    )
    group.addoption(
        "--toolframe-timeout",
        type=float,
        default=120,
        help="Setup deadline in seconds for --toolframe-source",
    )
    group.addoption(
        "--toolframe-core-command",
        help="Explicit installed Core argv (shell-style quoting; no shell executes it)",
    )
    group.addoption(
        "--toolframe-find-links",
        action="append",
        default=[],
        help="Wheel directory or https/file URL (repeatable)",
    )
    group.addoption(
        "--toolframe-output-directory",
        default="build/toolframe-testkit",
        help="Ignored directory retaining sanitized child output",
    )


@pytest.fixture
def toolframe_definition_checker():
    """The public definition checker, convenient for parametrized plugin tests."""
    return check_definition


@pytest.fixture
def toolframe_harness_factory(request):
    """Create owned harnesses and close all of them when the test ends.

    A supplied command option is required only when this factory is called.
    Explicit keyword arguments override CLI configuration.
    """
    cleanup = ExitStack()

    def factory(**kwargs):
        command = kwargs.pop("core_command", None)
        if command is None:
            configured = request.config.getoption("--toolframe-core-command")
            if not configured:
                pytest.skip("Supply --toolframe-core-command for installed Core tests")
            command = _command(configured)
        kwargs.setdefault(
            "output_directory",
            Path(request.config.getoption("--toolframe-output-directory")),
        )
        kwargs.setdefault(
            "find_links", request.config.getoption("--toolframe-find-links")
        )
        app = ApplicationHarness(command, **kwargs)
        cleanup.callback(app.close)
        return app

    with cleanup:
        yield factory


def _command(value):
    # Quoted argv remains supported. A single existing path may contain spaces.
    if Path(value).is_file():
        return value
    return shlex.split(value)


@pytest.fixture
def toolframe_application(request, toolframe_harness_factory):
    """Start a private app, optionally with the requested plugin ready to test."""
    running = request.config.stash.get(_APPLICATION, None)
    if running is not None:
        yield running
        return

    option = request.config.getoption
    source = option("--toolframe-source")
    if source is None:
        with toolframe_harness_factory() as app:
            yield app
        return

    command = option("--toolframe-core-command")
    with installed_application(
        source,
        core_command=_command(command) if command else None,
        find_links=option("--toolframe-find-links"),
        output_directory=option("--toolframe-output-directory"),
        timeout=option("--toolframe-timeout"),
    ) as app:
        yield app
