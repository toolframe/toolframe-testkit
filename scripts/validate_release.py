"""Validate publishable artifacts and their installed behavior in fresh environments."""

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

import ci_dependencies
import release_candidates

ROOT = Path(__file__).resolve().parents[1]
PYTHON = "3.14.7"

INSTALLED_CHECK = """
import importlib, importlib.metadata as m, json, pathlib, sys
name, version, artifact, expected_entries = sys.argv[1:]
assert m.version(name) == version
assert {"mcp", "pytest"} <= set(m.metadata(name).get_all("Provides-Extra", []))
distribution = m.distribution(name)
direct = json.loads(distribution.read_text('direct_url.json') or '{}')
assert pathlib.Path.from_uri(direct['url']).samefile(artifact)
module = importlib.import_module(name.replace('-', '_'))
location = pathlib.Path(module.__file__).resolve()
assert location.is_relative_to(pathlib.Path(sys.prefix).resolve())
entries = {}
for entry in distribution.entry_points:
    entries.setdefault(entry.group, {})[entry.name] = entry.value
assert entries == json.loads(expected_entries), entries
for entry in distribution.entry_points:
    entry.load()
print(json.dumps({'name': name, 'version': version, 'module': str(location),
                  'entry_points': len(distribution.entry_points)}))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--output", type=Path, help="Build and validate the release in this directory"
    )
    mode.add_argument(
        "--check-wheel",
        type=Path,
        metavar="DIST",
        help="Test the wheel from a prior build",
    )
    parser.add_argument("--wheelhouse", action="append", type=Path, default=[])
    parser.add_argument(
        "--skip-lint",
        action="store_true",
        help="Use the separate CI code-quality check",
    )
    parser.add_argument(
        "--selection-dir",
        type=Path,
        help="Save or consume the PyPI selections for this candidate",
    )
    parser.add_argument("--release-ref", default="")
    args = parser.parse_args()
    distribution_dir = (args.output or args.check_wheel).resolve()
    saved = (
        args.selection_dir
        or distribution_dir.with_name(distribution_dir.name + "-pypi")
    ).resolve()
    document = tomllib.loads((ROOT / "pyproject.toml").read_text())
    project = document["project"]
    entries = dict(project.get("entry-points", {}))
    if "scripts" in project:
        entries["console_scripts"] = project["scripts"]
    if args.release_ref and args.release_ref != f"refs/tags/v{project['version']}":
        parser.error(f"Release requires refs/tags/v{project['version']}")
    links = [
        part
        for path in args.wheelhouse
        for part in ("--find-links", str(path.resolve()))
    ]
    env = {
        key: value
        for key, value in os.environ.items()
        if key
        not in {
            "VIRTUAL_ENV",
            "PYTHONPATH",
            "PYTHONHOME",
            "UV_PROJECT_ENVIRONMENT",
            "UV_CONSTRAINT",
            "PYTEST_ADDOPTS",
            "PYTEST_PLUGINS",
            "PYTEST_CURRENT_TEST",
        }
        and not key.startswith("TOOLFRAME_")
    }
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    with tempfile.TemporaryDirectory(prefix=f"{project['name']}-release-") as temporary:
        work = Path(temporary)

        def run(*command, cwd=ROOT, extra_env=None):
            command = list(map(str, command))
            print("+ " + " ".join(command), flush=True)
            subprocess.run(command, cwd=cwd, env=env | (extra_env or {}), check=True)

        def environment(name):
            path = work / name
            run("uv", "venv", "--python", PYTHON, path)
            return path / "bin/python"

        def check_consumer(name, artifact):
            python = environment(name)
            run(
                "uv",
                "pip",
                "install",
                "--python",
                python,
                "--no-sources",
                *links,
                artifact,
            )
            run("uv", "pip", "check", "--python", python)
            run(
                python,
                "-I",
                "-c",
                INSTALLED_CHECK,
                project["name"],
                project["version"],
                artifact,
                json.dumps(entries),
                cwd=work,
            )
            return python

        if args.check_wheel is not None:
            wheels = list(args.check_wheel.resolve().glob("*.whl"))
            if len(wheels) != 1:
                parser.error(
                    "--check-wheel requires a directory containing exactly one wheel"
                )
            env["UV_CONSTRAINT"] = str(
                ci_dependencies.constraints(
                    saved / "latest", wheels[0], work / "published.txt"
                )
            )
            wheel = wheels[0]
            python = check_consumer("wheel-consumer", wheel)
            run(
                "uv",
                "pip",
                "install",
                "--python",
                python,
                "--no-sources",
                *links,
                f"{wheel}[pytest]",
            )
            (ROOT / "build/release-tests").mkdir(parents=True, exist_ok=True)
            run(
                python,
                "-I",
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--basetemp",
                ROOT / "build/release-tests/macos",
                "tests/test_adapter.py",
                "tests/test_application.py",
                "tests/test_harness_process.py",
                "tests/test_harness_http.py",
                "tests/test_pytest_plugin.py",
            )
            return

        output = args.output.resolve()
        if output.exists() and any(output.iterdir()):
            parser.error("--output must be absent or empty")
        dist = work / "dist"
        run("uv", "build", "--no-sources", "--python", PYTHON, "--out-dir", dist, ROOT)
        (wheel,) = dist.glob("*.whl")
        (sdist,) = dist.glob("*.tar.gz")
        if saved.exists() and any(saved.iterdir()):
            parser.error(
                "The directory for new PyPI selections must be absent or empty"
            )
        selections = work / "pypi"
        for mode in ("latest", "application"):
            ci_dependencies.resolve(selections / mode, wheel, mode)
        latest = ci_dependencies.constraints(
            selections / "latest", wheel, work / "published.txt"
        )
        env["UV_CONSTRAINT"] = str(latest)
        with zipfile.ZipFile(wheel) as bundle:
            names = bundle.namelist()
            metadata = BytesParser().parsebytes(
                bundle.read(next(n for n in names if n.endswith(".dist-info/METADATA")))
            )
            assert metadata["Name"] == project["name"]
            assert metadata["Version"] == project["version"]
            assert metadata["License-Expression"] == project["license"]
            assert "byfb" in metadata["Author-email"]
            assert len(metadata.get_all("Project-URL", [])) >= 3
            for name in project["license-files"]:
                assert (
                    bundle.read(
                        next(n for n in names if n.endswith("/licenses/" + name))
                    )
                    == (ROOT / name).read_bytes()
                )
        with tarfile.open(sdist) as bundle:
            source_names = bundle.getnames()
        forbidden = {".git", ".local", ".issues", ".worktrees", ".venv", "__pycache__"}
        assert not any(
            forbidden.intersection(Path(name).parts) for name in names + source_names
        )
        run(
            "uv",
            "tool",
            "run",
            "--python",
            PYTHON,
            "--from",
            "twine==7.0.0",
            "twine",
            "check",
            "--strict",
            wheel,
            sdist,
        )

        groups = document.get("dependency-groups", {})
        development = [*groups.get("dev", []), *groups.get("integration", [])]
        assert all(isinstance(item, str) for item in development)
        tests = ROOT / "build/release-tests"
        tests.mkdir(parents=True, exist_ok=True)
        run(
            "uv",
            "build",
            "--no-sources",
            "--wheel",
            "--python",
            PYTHON,
            "--out-dir",
            work / "records",
            ROOT / "tests/assets/service-plugin",
        )
        (fixture,) = (work / "records").glob("toolframe_testkit_fixture-*.whl")

        def validate_installed(selection, pinned, *, candidates=()):
            candidate = bool(candidates)
            label = selection.name
            test_constraints = pinned if candidate else latest
            env["UV_CONSTRAINT"] = str(test_constraints)
            python = environment(f"{label}-tests")
            # The full suite must work with the wheel's extras alone. Keep the
            # development tools in the published-Core environment for lint.
            dependencies = [] if candidate else development
            run(
                "uv",
                "pip",
                "install",
                "--python",
                python,
                "--no-sources",
                *links,
                f"{wheel}[mcp,pytest]",
                *dependencies,
            )
            run("uv", "pip", "check", "--python", python)
            if not candidate and not args.skip_lint:
                run(python, "-I", "-m", "ruff", "check", "src", "tests", "scripts")

            core_input, *plugins = candidates or ("toolframe-core",)
            env["UV_CONSTRAINT"] = str(pinned)
            core = environment(f"{label}-core")
            run(
                "uv",
                "pip",
                "install",
                "--python",
                core,
                "--no-sources",
                "--constraint",
                pinned,
                *links,
                core_input,
            )
            run("uv", "pip", "check", "--python", core)
            env["UV_CONSTRAINT"] = str(test_constraints)
            fixtures = work / f"{label}-wheels"
            run(
                "uv",
                "tool",
                "run",
                "--python",
                PYTHON,
                "--from",
                "pip==26.3",
                "pip",
                "download",
                "--only-binary=:all:",
                "--dest",
                fixtures,
                "--constraint",
                pinned,
                *links,
                "toolframe-sql-sqlite",
                *plugins,
            )
            release_candidates.record_workers(selection, fixtures, fixture)
            (sdk,) = fixtures.glob("toolframe_sdk-*.whl")
            (storage,) = fixtures.glob("toolframe_sql_sqlite-*.whl")
            wheels = {
                "TOOLFRAME_TESTKIT_STORAGE_WHEEL": str(storage),
                "TOOLFRAME_TESTKIT_FIXTURE_WHEEL": str(shutil.copy2(fixture, fixtures)),
            }
            if candidate:
                wheels.update(
                    TOOLFRAME_TESTKIT_MCP_WHEEL=str(fixtures / release_candidates.MCP),
                    TOOLFRAME_TESTKIT_READING_LIST_WHEEL=str(
                        fixtures / release_candidates.EXAMPLE
                    ),
                )
            report = selection / "pytest.xml"
            run(
                python,
                "-I",
                "-m",
                "pytest",
                "-q",
                "-c",
                ROOT / "pyproject.toml",
                "--basetemp",
                tests / label,
                "-p",
                "no:cacheprovider",
                "-p",
                "toolframe_testkit.pytest_plugin",
                "--toolframe-core-command",
                shlex.join(
                    (
                        "env",
                        "TOOLFRAME_OFFLINE=1",
                        f"TOOLFRAME_SDK_WHEEL={sdk}",
                        str(core.with_name("toolframe-core")),
                    )
                ),
                "--toolframe-find-links",
                fixtures,
                "--toolframe-output-directory",
                tests / label / "installed-core/build",
                f"--junitxml={report}",
                "tests" if candidate else "tests/test_installed_core.py",
                extra_env=wheels,
            )
            release_candidates.check_results(report, candidate=candidate)

        application = selections / "application"
        published = ci_dependencies.constraints(
            application, wheel, work / "application.txt", application=True
        )
        release_candidates.pin_dependencies(application, published)
        validate_installed(application, published)

        candidates, sources = release_candidates.build(work, run, PYTHON)
        candidate = selections / "candidate"
        ci_dependencies.resolve(
            candidate,
            wheel,
            "latest",
            candidates=candidates,
            extra_requirements=(release_candidates.SDK, release_candidates.STORAGE),
        )
        pinned = ci_dependencies.constraints(
            candidate,
            wheel,
            work / "candidate.txt",
            candidates=candidates,
        )
        release_candidates.pin_dependencies(candidate, pinned)
        (candidate / "sources.json").write_text(json.dumps(sources, indent=2) + "\n")
        validate_installed(candidate, pinned, candidates=candidates)
        env["UV_CONSTRAINT"] = str(latest)

        for name, artifact in (("wheel-consumer", wheel), ("sdist-consumer", sdist)):
            check_consumer(name, artifact)
        hashes = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (wheel, sdist)
        }
        (selections / "SHA256SUMS").write_text(
            "".join(f"{digest}  {filename}\n" for filename, digest in hashes.items())
        )
        shutil.copytree(selections, saved, dirs_exist_ok=True)
        output.mkdir(parents=True, exist_ok=True)
        for artifact in (wheel, sdist):
            shutil.copy2(artifact, output / artifact.name)
        print(
            json.dumps(
                {
                    "package": project["name"],
                    "version": project["version"],
                    "passed": True,
                    "sha256": hashes,
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
