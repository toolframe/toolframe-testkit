<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme-banner-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/readme-banner-light.png">
  <img src="docs/assets/readme-banner-light.png" alt="Toolframe Testkit — Check plugin contracts and test installed Toolframe applications through public CLI and HTTP APIs." width="720">
</picture>
</p>

# Toolframe Testkit

[![CI on main](https://github.com/toolframe/toolframe-testkit/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/toolframe/toolframe-testkit/actions/workflows/ci.yml?query=branch%3Amain)

Check plugin contracts and test installed Toolframe applications through public CLI and HTTP APIs.
Use it as a development dependency in your plugin test suite.

[Toolframe Docs](https://toolframe.github.io/toolframe-docs/) · [Define service contracts](https://toolframe.github.io/toolframe-docs/sdk/contracts/)

## Quick start

Use Python 3.14+ in your plugin's test environment:

```sh
python -m pip install 'toolframe-testkit[pytest]'
```

Import your plugin's exported definition and validate it:

```python
from toolframe_testkit import check_definition
from my_plugin.definition import plugin


def test_plugin_contract():
    check_definition(plugin).assert_valid()
```

Replace `my_plugin.definition` with your package's module, then run `pytest`.
The SDK is installed as a dependency.

## Test a local plugin

Testkit 0.3.0 provides the default adapter for Core builds with `toolframe test`.
Run this in a trusted plugin directory with uv available. If the adapter version
is unavailable on PyPI, supply its wheel with `--find-links DIR`.

```sh
toolframe test --json
```

The default checks cover installation, contract preflight and readiness. Add
`--pytest tests/test_plugin.py::test_ready` to run a specific test. See the
[harness guide](docs/harness.md) for the fixture and Python examples.

Testkit uses a separately installed Core. The Python API works without pytest.
Browser flows, provider protocols and external services need their own tests.

## Guides

| I want to… | Start here |
| --- | --- |
| Validate definitions and examples | [Contract checks](docs/contracts.md) |
| Exercise a running application | [Application harness](docs/harness.md) |
| See a complete scenario | [Installed-application example](examples/installed_application.py) |
| Contribute or run checks | [Contributing](CONTRIBUTING.md) · [Verification](docs/development.md) |
| Publish a package | [Releasing](docs/releasing.md) |

[Releases](https://github.com/toolframe/toolframe-testkit/releases)

## License

[Apache 2.0](LICENSE).
