"""Build immutable Core and MCP inputs for installed Testkit validation."""

import hashlib
import json
import re
import shutil
import tarfile
import tomllib
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from urllib.request import urlopen

PINS = Path(__file__).with_name("release-candidates.toml")
CORE = "toolframe_core-0.10.0-py3-none-any.whl"
MCP = "toolframe_mcp-0.1.0-py3-none-any.whl"
EXAMPLE = "toolframe_example_reading_list-0.1.0-py3-none-any.whl"
SDK = "toolframe-sdk==0.4.4"
# The adapter installs this provider by its exact public requirement.
STORAGE = "toolframe-sql-sqlite==0.4.2"


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_pins(pins):
    if set(pins) != {"core", "mcp"} or not all(
        isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value)
        for value in pins.values()
    ):
        raise ValueError("Supply a full commit SHA for both core and mcp")


def download_source(work, name, commit):
    project = f"toolframe-{name}"
    url = f"https://codeload.github.com/toolframe/{project}/tar.gz/{commit}"
    archive = work / f"{project}.tar.gz"
    with urlopen(url, timeout=60) as response, archive.open("wb") as output:
        shutil.copyfileobj(response, output)
    unpacked = work / name
    source = unpacked / f"{project}-{commit}"
    with tarfile.open(archive) as bundle:
        if bundle.pax_headers.get("comment") != commit:
            raise ValueError(f"Unexpected archive commit for {project}")
        bundle.extractall(unpacked, filter="data")
    return source, {"url": url, "commit": commit, "sha256": sha256(archive)}


def sources(work):
    pins = tomllib.loads(PINS.read_text()) if PINS.is_file() else {}
    check_pins(pins)
    core, core_source = download_source(work, "core", pins["core"])
    mcp, mcp_source = download_source(work, "mcp", pins["mcp"])
    return core, mcp, {"core": core_source, "mcp": mcp_source}


def build(work, run, python):
    core, mcp, provenance = sources(work)
    example = mcp / "examples/reading-list"
    output = work / "built-candidates"

    def wheel(project, expected):
        run(
            "uv",
            "build",
            "--no-sources",
            "--wheel",
            "--python",
            python,
            "--out-dir",
            output,
            project,
        )
        path = output / expected
        if not path.is_file():
            raise ValueError(f"Expected {expected} from {project.name}")
        return path

    core_wheel = wheel(core, CORE)
    provider = wheel(mcp, MCP)
    run("pnpm", "install", "--frozen-lockfile", cwd=example)
    run("pnpm", "build", cwd=example)
    reading_list = wheel(example, EXAMPLE)
    html = example / "build/list.html"
    with zipfile.ZipFile(reading_list) as bundle:
        if bundle.read("reading_list/list.html") != html.read_bytes():
            raise ValueError("Reading List wheel differs from the built app")
    provenance["reading_list"] = {
        "path": "examples/reading-list",
        "pnpm_lock_sha256": sha256(example / "pnpm-lock.yaml"),
        "html_sha256": sha256(html),
    }
    return (core_wheel, provider, reading_list), provenance


def pin_dependencies(selection, constraints):
    """Use the same third-party versions for the client, Core and worker downloads."""
    packages = tomllib.loads((selection / "pylock.toml").read_text())["packages"]
    with constraints.open("a") as output:
        for package in packages:
            if "wheels" in package:
                output.write(f"{package['name']}=={package['version']}\n")


def record_workers(selection, wheelhouse, fixture):
    """Match each offline wheel to a hash in the verified selection."""
    packages = tomllib.loads((selection / "pylock.toml").read_text())["packages"]
    allowed = set()
    for package in packages:
        for item in package.get("wheels", []):
            allowed.add(item["hashes"]["sha256"])
        if "archive" in package:
            allowed.add(package["archive"]["hashes"]["sha256"])
    hashes = {path.name: sha256(path) for path in sorted(wheelhouse.glob("*.whl"))}
    for name, digest in hashes.items():
        if digest not in allowed:
            raise ValueError(f"Worker wheel differs from the selection: {name}")
    hashes[fixture.name] = sha256(fixture)
    (selection / "worker-wheels.json").write_text(json.dumps(hashes, indent=2) + "\n")


def check_results(report, *, candidate):
    required = {
        "tests.test_installed_core.test_real_core_authorizes_services_and_retains_fixture_data",
        "tests.test_installed_core.test_adapter_runs_selected_record_operation",
    }
    if candidate:
        required.add("tests.test_installed_mcp.test_reading_list_on_installed_core")
    for case in ET.parse(report).iter("testcase"):
        if any(case.find(tag) is not None for tag in ("skipped", "failure", "error")):
            raise ValueError("Package validation requires every test to pass")
        required.discard(f"{case.get('classname')}.{case.get('name')}")
    if required:
        raise ValueError(f"Missing installed tests: {', '.join(sorted(required))}")
