# Development and verification

The testkit repository is independently buildable. Runtime dependencies are
`toolframe-sdk>=0.4.0,<1`, `httpx`, `tomlkit`, `psutil`, `pydantic`, and `jsonschema`;
pytest is available
through the `[pytest]` extra. Python 3.14 or newer is required. Consumer-style installation can use PyPI or an explicitly built local wheelhouse.

## Local environment

Build the SDK and sibling wheels first, then create a local environment and
install the package with the development tools. The install must use the
wheelhouse so uv does not select an unrelated source checkout:

```sh
mkdir -p build/wheelhouse
```

When testing sibling development checkouts, build their wheels into a local,
ignored wheelhouse. These commands are for a sibling checkout layout and are
deliberately explicit about `--no-sources`:

```sh
uv build --no-sources --wheel --out-dir build/wheelhouse \
  ../toolframe-sdk/.worktrees/plugin-services
uv build --no-sources --wheel --out-dir build/wheelhouse \
  ../fastapi-cordis
uv build --no-sources --wheel --out-dir build/wheelhouse \
  ../toolframe-core
uv build --no-sources --wheel --out-dir build/wheelhouse \
  ../toolframe-sql-sqlite
uv build --no-sources --wheel --out-dir build/wheelhouse \
  tests/assets/service-plugin
```

The sibling paths above are local development commands. They are not package
metadata and should not be copied into consumer projects. After building the
SDK wheel, install the development environment:

```sh
uv venv .venv
uv pip install --python .venv/bin/python --find-links build/wheelhouse \
  -e '.[pytest]' pytest ruff build hatchling
```

## Checks

Run the package checks from this repository:

```sh
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m pytest -q
uv build --no-sources
```

The normal unit suite uses a fake command for process-boundary behavior and does
not start Core. The fixture plugin under
`tests/assets/service-plugin` is a separately packaged business plugin named
`toolframe-testkit-fixture` (fixture id `fixture-records`). It uses the public
SDK and SQLite storage contract and is a test asset, not part of the testkit
production wheel.

## Installed Core run

The [release validation command](releasing.md#validate) exercises the installed
Core scenario using the published Core and SQLite provider and builds the
records fixture. To test a specific set of local wheels, set their paths and
pass the installed Core command and wheel directory:

Install the matching Core command into the same environment after its Core,
Cordis, and SDK wheels are in the wheelhouse:

```sh
uv pip install --python .venv/bin/python --find-links build/wheelhouse \
  'toolframe-core>=0.7,<1'
```

```sh
set -- "$PWD"/build/wheelhouse/toolframe_sql_sqlite-*.whl
test "$#" = 1 && test -f "$1"
export TOOLFRAME_TESTKIT_STORAGE_WHEEL="$1"
export TOOLFRAME_TESTKIT_FIXTURE_WHEEL="$PWD/build/wheelhouse/toolframe_testkit_fixture-0.1.0-py3-none-any.whl"
.venv/bin/python -m pytest tests/test_installed_core.py \
  --toolframe-core-command "$PWD/.venv/bin/toolframe-core" \
  --toolframe-find-links "$PWD/build/wheelhouse" \
  --toolframe-output-directory build/installed-core
```

The scenario checks public listing, anonymous privileged-call denial
(`401 authentication_required`), management authorization (`200`), internal-call
denial (`403 forbidden`), public write denial (`403 forbidden`), schema rejection
(`400 handler_failed` at the Core 0.6 boundary), durable append, reload, disable,
enable, and record retention. These are scenario assertions; they are not a
general support claim for every Core environment.

The same scenario can run outside pytest with
`examples/installed_application.py`, which accepts `--core-command`,
`--wheelhouse`, `--storage-wheel`, `--fixture-wheel`, and `--output`.

## Clean-install smoke

Build a wheel with `uv build --no-sources`. The repository's
`scripts/smoke_wheel.py` command accepts the built testkit wheel, fixture wheel,
find-links directory, and output directory:

```sh
.venv/bin/python scripts/smoke_wheel.py \
  --wheel dist/toolframe_testkit-0.1.2-py3-none-any.whl \
  --fixture-wheel build/wheelhouse/toolframe_testkit_fixture-0.1.0-py3-none-any.whl \
  --find-links build/wheelhouse \
  --output build/wheel-smoke
```

It creates a fresh virtual environment, checks metadata and imports, and runs
strict contract checks without loading pytest or Core. The installed Core run
requires the separate Core and plugin wheels described above.

## Environment boundaries

Ubuntu CI exercises the installed Python Core command with SQLite. The macOS
job exercises the process harness, loopback HTTP polling and pytest fixture
lifecycle. Dashboard and MCP provider flows, federated and password-grant
authentication, binary launchers, PostgreSQL and Windows require their own
environments.
