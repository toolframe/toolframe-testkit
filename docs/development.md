# Development and verification

The testkit repository is independently buildable. Runtime dependencies are
`toolframe-sdk>=0.4.0,<1`, `httpx`, `tomlkit`, `psutil`, `pydantic`, and `jsonschema`.
Use the `pytest` extra for fixtures and the `mcp` extra for the Streamable
HTTP client. Python 3.14 or newer is required. Consumer installations can
use PyPI or an explicitly built local wheelhouse.

## Local environment

Install the current checkout with its development tools and published
dependencies. For x86_64 CPython 3.14 on macOS, add the
[Intel companion requirement](harness.md#intel-macos) to the same
`uv pip install` command. Build the service plugin fixture for the
clean-install check.

```sh
mkdir -p build/wheelhouse
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python --no-sources --group dev -e '.[mcp,pytest]'
uv build --no-sources --wheel --out-dir build/wheelhouse \
  tests/assets/service-plugin
```

## Checks

Run the package checks from this repository:

```sh
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m pytest -q
uv build --no-sources
```

The normal unit suite uses a fake command for CLI and HTTP behavior.
It exercises the installed adapter script, explicit selectors, deadlines,
interruption, descendant cleanup and output redaction without starting Core.
The fixture plugin under `tests/assets/service-plugin` is a separately packaged
business plugin named
`toolframe-testkit-fixture` (fixture id `fixture-records`). It uses the public
SDK and SQLite storage contract and is a test asset, not part of the testkit
production wheel.

## Installed Core run

The [release validation command](releasing.md#validate) exercises the installed
records plugin on both published and candidate Core. It also builds and
tests the MCP provider and Reading List example on candidate Core. To run
just the records scenarios against sibling development checkouts, build
their wheels in the same directory as the fixture and install those files.

```sh
for project in toolframe-sdk fastapi-cordis toolframe-core toolframe-sql-sqlite; do
  uv build --no-sources --wheel --out-dir build/wheelhouse "../$project"
done
uv pip install --python .venv/bin/python build/wheelhouse/toolframe_core-*.whl \
  build/wheelhouse/toolframe_sdk-*.whl build/wheelhouse/fastapi_cordis-*.whl
```

```sh
set -- "$PWD"/build/wheelhouse/toolframe_sql_sqlite-*.whl
test "$#" = 1 && test -f "$1" || exit 1
export TOOLFRAME_TESTKIT_STORAGE_WHEEL="$1"
export TOOLFRAME_TESTKIT_FIXTURE_WHEEL="$PWD/build/wheelhouse/toolframe_testkit_fixture-0.1.0-py3-none-any.whl"
.venv/bin/python -m pytest tests/test_installed_core.py \
  --toolframe-core-command "$PWD/.venv/bin/toolframe-core" \
  --toolframe-find-links "$PWD/build/wheelhouse" \
  --toolframe-output-directory build/installed-core
```

The adapter scenario runs a selected pytest node against the installed
records wheel. It verifies that `toolframe_application` can append an
authenticated record in a fresh SQLite store.

The lower-level scenario checks public listing, anonymous privileged-call denial
(`401 authentication_required`), management authorization (`200`), internal-call
denial (`403 forbidden`), public write denial (`403 forbidden`), schema rejection
(`400 handler_failed` at the Core 0.6 boundary), durable append, reload, disable,
enable, and record retention. These are scenario assertions; they are not a
general support claim for every Core environment.

The same scenario can run outside pytest with
`examples/installed_application.py`, which accepts `--core-command`,
`--wheelhouse`, `--storage-wheel`, `--fixture-wheel`, and `--output`.

## Clean-install smoke

Build the current testkit wheel in a fresh directory. Run the smoke check with
that wheel and the service plugin fixture built above.

```sh
mkdir -p build
wheel_dir=$(mktemp -d build/testkit-wheel.XXXXXX)
uv build --no-sources --wheel --out-dir "$wheel_dir"
.venv/bin/python scripts/smoke_wheel.py \
  --wheel "$wheel_dir"/toolframe_testkit-*.whl \
  --fixture-wheel build/wheelhouse/toolframe_testkit_fixture-0.1.0-py3-none-any.whl \
  --find-links build/wheelhouse \
  --output "$wheel_dir/smoke"
```

It creates a fresh virtual environment, checks metadata and imports, and runs
strict contract checks without loading pytest or Core. The installed Core run
requires the separate Core and plugin wheels described above.

## Environment boundaries

Ubuntu CI exercises installed Core with SQLite and a public
[Streamable HTTP MCP endpoint](harness.md#mcp-clients). The macOS job checks
the process harness, loopback HTTP polling and pytest fixture lifecycle.
Dashboard and browser rendering, authenticated MCP clients, federated and
password-grant authentication, binary launchers, PostgreSQL and Windows
require separate checks.
