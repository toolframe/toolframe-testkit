# Releasing toolframe-testkit

The distribution name is `toolframe-testkit`. The version is defined in `pyproject.toml`.
Release tags must exactly match `v<project.version>`. Ordinary CI never uploads
packages. The manual `publish.yml` workflow reruns validation and publishes only
artifacts produced by that successful run.

## Validate

Run from the repository with Python 3.14.7, uv 0.12.8, Node.js 24.22.1
and pnpm 11.18.0. The full check downloads public sources and dependencies.

```sh
python3.14 scripts/validate_release.py --output build/release-dist
```

Use a new or empty directory for both `build/release-dist` and its
`-pypi` sibling. Only the Testkit wheel and source distribution go into
the release directory. Ubuntu checks their package metadata and installs
each in a clean consumer environment.

The same validation runs on pull requests, pushes to main and manual
publication from a matching tag. Two installed checks use separate Core
environments and fresh application homes.

- **Published Core** runs the records and adapter scenarios against compatible
  stable PyPI releases. These check HTTP authorization, schema validation,
  reload, data retention and an explicit pytest selector.
- **Candidate Core** runs the entire suite with the installed
  `toolframe-testkit[mcp,pytest]` wheel and the published SDK 0.4.4. The
  release script builds Core 0.10.0 and MCP 0.1.0 from their public GitHub
  archives. It builds Reading List from `examples/reading-list` at the same
  commit as MCP, using the frozen pnpm lockfile. Reading List is not
  published on PyPI. The [MCP scenario](harness.md#mcp-clients) compares the
  HTML returned over Streamable HTTP with the file in the example wheel.
  It also exercises prompts and a tool call.

Both checks supply the SDK and plugin dependencies to offline workers.
Validation requires both records scenarios and the candidate MCP case in
the JUnit reports. A missing required case, a skip or a failure blocks the
release.

To update the inputs, put the full public commit SHAs in the `core` and
`mcp` keys of `scripts/release-candidates.toml`. Check the expected wheel
versions in [the build script](../scripts/release_candidates.py) and
publish any required SDK first. Run the validation command above before
creating a release tag.

The `pypi-selection` CI artifact contains the same evidence as the local
`-pypi` directory. Review `candidate/sources.json` for source commits,
archive hashes, the pnpm lockfile hash and the bundled HTML hash.
`application/` and `candidate/` each contain `selection.json`,
`pylock.toml`, `worker-wheels.json` and `pytest.xml`. The publish job compares
the upload wheel with the candidate selection and verifies both distributions
against `SHA256SUMS`. Candidate dependencies stay outside the upload directory.

macOS installs the same Testkit wheel with the `pytest` extra and checks
process management, loopback HTTP polling and pytest fixture lifecycle.
The SDK compatibility jobs check the declared minimum and the latest
supported SDK. The latest job and macOS reuse the verified PyPI selection.
PRs and pushes to main run Ruff in `quality.yml`. Manual validation and
releases run Ruff in the validation script.

To repeat the macOS check, keep both output directories together and run

```sh
python3.14 scripts/validate_release.py --check-wheel build/release-dist
```

Compatible Core or SDK updates alone do not require a Testkit release.
See [Toolframe's release guide](https://github.com/toolframe/toolframe-core/blob/main/docs/releasing.md)
for coordinated release order and native CLI channels.

## Trusted Publishers

Create a GitHub environment named `pypi`. On PyPI, configure a normal or
pending Trusted Publisher with these values:

| Field | Value |
| --- | --- |
| Project | `toolframe-testkit` |
| GitHub owner | `toolframe` |
| GitHub repository | `toolframe-testkit` |
| Workflow filename | `publish.yml` |
| Environment | `pypi` |

If publishing from another owner, use that actual owner in the publisher binding.
Follow [PyPI's Trusted Publishing guide](https://docs.pypi.org/trusted-publishers/using-a-publisher/).
Only the publishing job receives `id-token: write`; no PyPI API-token secret is
needed. Configure environment reviewers and release-tag protections as appropriate.

## Publish and verify

After the release commit and matching tag are available remotely, manually run
`publish.yml` at the matching `v<project.version>` tag to publish to PyPI.
A branch or mismatched tag is rejected. Downloaded files are the artifacts from
that run; the publishing job does not rebuild them. Published files cannot be
replaced under the same version.

After PyPI publication, verify a clean installation:

```sh
uv venv --python 3.14.7 build/consumer
uv pip install --python build/consumer/bin/python 'toolframe-testkit==0.3.0'
uv pip check --python build/consumer/bin/python
```

Test the specific artifact with dependencies from PyPI. Local artifact checks
alone do not demonstrate that the published package resolves correctly from
PyPI. Keep logs, hashes and exact revisions in CI artifacts or ignored local
evidence directories.
