# Installed application harness

## Run from Core

With a Core build that lists `test` in its help, run these commands in a
trusted plugin project. Use `--find-links DIR` to supply a local Testkit
0.3.0 wheel if needed.

```sh
toolframe test
toolframe test . --pytest tests/test_plugin.py::test_ready --json
```

The first command checks installation, contract preflight and readiness.
The second also runs the following test saved in `tests/test_plugin.py`.

```python
def test_ready(toolframe_application):
    assert toolframe_application.status()["ready"]
```

Core installs the default `toolframe-testkit[pytest]==0.3.0` adapter for the
run. Its `toolframe-test-adapter` entry point implements protocol v1. A single
test file, directory or node ID resolves from the caller's working directory,
including when the plugin source is a wheel. All selected tests share the
application that passed the checks. The adapter supplies the fixture, adds
the project and its `src` directory (or the selected wheel) to the test import
path, and disables automatic pytest plugin loading and project pytest options.
A selection with no test results exits with code 2. A failed assertion exits
with code 1. These outcomes still apply if a project hook resets pytest's
exit code. Skipped tests count as results. Use direct pytest for suites
needing extra test dependencies or custom options.

Each run owns a fresh home, credentials, processes and loopback port. Testkit
retains a summary and redacted Core logs in the reported directory. It omits
raw pytest output, including assertion values. The run deadline covers setup
and the selected tests. Testkit stops owned processes before removing the
temporary home on completion, interruption or timeout. Run only trusted
plugins and tests because their code has your operating system permissions.

For an offline run, use `toolframe --offline --wheelhouse DIR test`. Supply
wheels for Core, the adapter, the plugin and their dependencies, including
the build backend when testing a source tree. Testkit preserves Core's
`TOOLFRAME_OFFLINE=1` through the runner and private application and sets
`UV_OFFLINE=1`. A missing dependency fails the run. The same Toolframe setting
enables offline mode for the Python harness. Other user uv settings, including
package indexes and caches, stay isolated.

## Test an installed plugin

With uv and an installed `toolframe-core` or `toolframe` on PATH, run this
from a trusted plugin project using Testkit 0.3.0 or later. The Python API
does not require pytest.

```python
from toolframe_testkit import installed_application

with installed_application(".") as app:
    assert app.status()["ready"]
    print(app.plugin_id, app.output_directory)
```

Pass a local plugin directory or wheel as `source` (default `"."`).
Testkit starts a private Core, installs the plugin disabled, and checks Core's
preflight result for that installed candidate. When the plugin requires
`toolframe.sql`, Testkit adds `toolframe-sql-sqlite==0.4.2` in the same
application. After enabling the plugin, Testkit checks Core's live list of
missing services before waiting for readiness. A missing required provider
raises `HarnessError` and the adapter exits with code 2. Check the Core logs
for the service name and install its provider with the
[lower-level harness](#compose-an-application) or use a custom adapter.
Testkit verifies that the same candidate is active, healthy and unblocked,
with Core ready. The context manager leaves business operations to the test and
removes the application on exit, including when a test raises.

The optional `timeout` (120 seconds) covers setup through readiness.
`core_command` overrides discovery, which prefers `toolframe-core` over
`toolframe`. Use `find_links`, `uv_command` and `output_directory` as described
below. Logs default to a unique directory under `build/toolframe-testkit`.

## Compose an application

`ApplicationHarness` runs an explicitly selected installed Core command against
a fresh private home. It composes the home with the public `init` and `serve`
CLI actions, waits for the public readiness endpoint, and communicates through
public status, operation, and service HTTP endpoints. It never imports Core
internals or changes an existing user application.

```python
from pathlib import Path

from toolframe_testkit import ApplicationHarness

with ApplicationHarness(
    "/path/to/toolframe-core",
    output_directory=Path("build/installed-core"),
    find_links=[Path("build/wheelhouse")],
) as app:
    app.install_plugin("build/wheelhouse/my_plugin-0.1.0-py3-none-any.whl")
    app.wait_for_plugin("my-plugin")
    response = app.service_call(
        "my-plugin", "my.records", "list", {}, entrance="public"
    )
    assert response.status_code == 200
```

The command may be a string or `Path` naming an executable, or a sequence of
argv strings. A string is an executable path; it is not shell-parsed. `port` is
optional. Without one, the harness reserves a dynamically chosen loopback port
before starting Core. That reservation has the normal small race with another
process binding the port, so a test should use a retry or an explicitly managed
port when its environment needs that guarantee.

The harness always creates a new home and removes it on `close()`. Logs and CLI
output remain in a unique directory below the caller's `output_directory`; use
an ignored `build/` path. `find_links` accepts local paths and credentialless
`https` or `file` URLs. `wheelhouse` is a convenience local directory. An
optional `uv_command` can select the package installer used by the installed
Core. Child processes receive a scrubbed environment with private HOME,
configuration, cache, runtime, and temporary directories.

## Lifecycle and CLI

`initialize()` runs `init` and writes the selected package links and
`local_control` value to the new composition. `start()` calls `initialize()`,
starts `serve`, and polls readiness with a bounded deadline. `stop()` terminates
the owned process tree and `close()` also removes the temporary home. The context
manager calls `start()` and `close()` for deterministic cleanup.

`cli(*args, timeout=None, check=True)` passes an argv list to Core. It returns a
`CLIResult` with `returncode`, sanitized `stdout`, sanitized `stderr`, and an
`output_file`; `CLIResult.json()` parses stdout. Failed commands raise
`HarnessError` when `check=True`; a deadline raises `HarnessTimeout` while
retaining the output file.

`install_plugin(source, plugin_id=None, enable=True)` uses the public plugin-add
action. Local source paths resolve relative to the caller's directory. `cli`
rejects any `--home` override. `plugin_action` supports Core's public
`validate`, `update`, `reload`,
`enable`, `disable`, `remove`, `stop`, `status`, and `logs` actions. `status()`
reads the management status endpoint. `wait_for_plugin()` polls status until the
selected plugin has the requested health state.

## HTTP and authority checks

`request(method, path, management=False, **kwargs)` accepts only a path relative
to this application's loopback base URL. It never follows redirects, so a test
can inspect an unexpected `Location` without sending a management credential to
another host. `management=True` reads the token only from this harness-owned
home and sends it as a bearer header.

`operation(action, params=None, timeout=None)` submits a public management
operation and polls until a terminal succeeded result, returning its JSON
dictionary. Health and operation GET polling retries transport errors, HTTP 5xx,
and 429 within the configured deadline. Operation submissions are not retried
when the outcome is unknown. `service_call(owner, service, method, params, entrance=...)`
supports `visitor` and `public` entrances and returns the raw `httpx.Response`;
the caller asserts the expected status and error body. This makes denied calls
part of the test contract rather than hiding them in helper behavior.

## Pytest integration

Install the `[pytest]` extra. With Testkit 0.3.0 or later the following
command gives each test that requests `toolframe_application` its own prepared
application. Run it in the plugin directory with Core and uv on PATH.

```sh
pytest -p toolframe_testkit.pytest_plugin --toolframe-source . tests/test_plugin.py
```

The [same test](#run-from-core) works with this command.

`--toolframe-source` accepts a local directory or wheel.
`--toolframe-timeout` sets the setup deadline in seconds.

The package has no automatic `pytest11` entry point. Load the plugin explicitly
in `conftest.py` or with `pytest -p toolframe_testkit.pytest_plugin`:

```python
pytest_plugins = ["toolframe_testkit.pytest_plugin"]
```

`toolframe_definition_checker` exposes `check_definition`. The
`toolframe_harness_factory` fixture creates harnesses with keyword overrides and
closes every harness at test teardown. Without `--toolframe-source`,
`toolframe_application` starts an empty harness and skips when no Core
command is supplied. The command-line
options are `--toolframe-core-command`, repeatable `--toolframe-find-links`, and
`--toolframe-output-directory` (default `build/toolframe-testkit`).

With the default `local_control=False`, visitor requests go through Core's real
admission checks. `management=True` supplies only the harness-owned management
identity for an authority test. The harness does not simulate principals or
bypass authorization. `local_control=True` is available when a test explicitly
needs Core's local-control mode.

Teardown tracks observed descendants by PID and process creation time, then
terminates only that owned tree. It does not kill processes by global PID/name.
The harness masks its management token, bearer credentials, URL user info
and common credential fields such as `password`, `api_key` and `token` in
`CLIResult` and retained logs. It checks nested and repeatedly serialized
JSON, preserving other fields for diagnosis. It replaces excessively deep
values with `[REDACTED]`. In a `headers` object or array of name-value pairs,
credential names are matched case-insensitively. A raw `Authorization`
header is masked through the end of the line regardless of its scheme.

Server logs flush ordinary lines immediately. The harness buffers a multiline
JSON object or array in memory until it can redact the complete record.
It writes `[REDACTED]` for records over 64 KiB or 64 levels deep, and for
incomplete or malformed multiline JSON. Each output stream is handled separately.

Keep secrets out of plugin output. Custom formats and arbitrary plugin logs
can still expose sensitive values.

## MCP clients

Install the Testkit wheel with its `mcp` extra. On [Intel macOS](#intel-macos),
include the companion wheel in the same install. Use the public endpoint of
a running harness application from an async test. The client uses the supplied
MCP bearer key only. Omit the argument for a public endpoint.

~~~python
async with app.mcp_client(bearer=reader_key) as client:
    tools = (await client.list_tools()).tools
    resources = (await client.list_resources()).resources
    prompts = (await client.list_prompts()).prompts
    page = await client.read_resource("ui://reading-list/list.html")
    prompt = await client.get_prompt("explore", {"topic": "oceans"})
    result = await client.call_tool("reading-list__list", {})
~~~

For a separate installed application use `toolframe_testkit.mcp.connect_mcp`
with its complete `/mcp` URL and the same optional bearer argument. The reading
list integration test takes the provider and example wheel paths from
`TOOLFRAME_TESTKIT_MCP_WHEEL` and `TOOLFRAME_TESTKIT_READING_LIST_WHEEL`.
Run it with the same Core command and wheel directory as the other installed
tests. It checks tool discovery, the HTML resource, prompt substitution and
the separation of model and component data.

### Intel macOS

For x86_64 CPython 3.14 on macOS 12 or later, use the
[Core 0.9.1 companion wheel](https://github.com/toolframe/toolframe-core/releases/tag/v0.9.1)
when installing the MCP client. With `--find-links` alone, uv can select a
newer `cryptography` source distribution. This command selects the wheel
directly and verifies its SHA-256 in an existing Intel virtual environment.

```sh
base=https://github.com/toolframe/toolframe-core/releases/download/v0.9.1
wheel=cryptography-50.0.2-cp314-abi3-macosx_12_0_x86_64.whl
sha256=0cf1fa412b1ad05e98790bc8cb1dc1ff7a7a94a40fe71b8cc6c0810b8ffb97e2
uv pip install --python .venv/bin/python --only-binary :all: \
  'toolframe-testkit[mcp]==0.3.0' "cryptography @ $base/$wheel#sha256=$sha256"
uv pip check --python .venv/bin/python
```

Use `[mcp,pytest]` for both extras. The default `toolframe test` adapter
uses only `[pytest]` and needs no companion wheel.
