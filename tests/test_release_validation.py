"""Release gates must identify their inputs and the installed scenarios."""

import io
import tarfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest


@pytest.fixture
def release(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    import release_candidates

    return release_candidates


@pytest.mark.parametrize("revision", ["main", "v0.10.0", "a" * 39, "z" * 40, None])
def test_unpinned_revisions_are_rejected_before_download(release, revision):
    with pytest.raises(ValueError, match="full commit"):
        release.check_pins({"core": revision, "mcp": "b" * 40})


def test_both_candidate_repositories_are_required(release):
    with pytest.raises(ValueError, match="full commit"):
        release.check_pins({"mcp": "b" * 40})


def test_archive_must_match_the_requested_commit(release, tmp_path, monkeypatch):
    commit = "b" * 40

    def download(url, *, timeout):
        assert (
            url
            == f"https://codeload.github.com/toolframe/toolframe-mcp/tar.gz/{commit}"
        )
        data = io.BytesIO()
        with tarfile.open(
            fileobj=data, mode="w:gz", pax_headers={"comment": "c" * 40}
        ) as bundle:
            bundle.addfile(tarfile.TarInfo("pyproject.toml"))
        data.seek(0)
        return data

    monkeypatch.setattr(release, "urlopen", download)
    with pytest.raises(ValueError, match="commit"):
        release.download_source(tmp_path, "mcp", commit)


def _report(tmp_path, *, mcp=True, outcome=None):
    suite = ET.Element("testsuite")
    for name in (
        "test_real_core_authorizes_services_and_retains_fixture_data",
        "test_adapter_runs_selected_record_operation",
    ):
        ET.SubElement(
            suite, "testcase", classname="tests.test_installed_core", name=name
        )
    if mcp:
        case = ET.SubElement(
            suite,
            "testcase",
            classname="tests.test_installed_mcp",
            name="test_reading_list_on_installed_core",
        )
        if outcome:
            ET.SubElement(case, outcome)
    report = tmp_path / "pytest.xml"
    ET.ElementTree(suite).write(report)
    return report


def test_candidate_requires_mcp_in_addition_to_both_core_scenarios(release, tmp_path):
    report = _report(tmp_path, mcp=False)
    release.check_results(report, candidate=False)
    with pytest.raises(ValueError, match="test_reading_list_on_installed_core"):
        release.check_results(report, candidate=True)
    release.check_results(_report(tmp_path), candidate=True)


@pytest.mark.parametrize("outcome", ["failure", "skipped", "error"])
def test_no_unsuccessful_test_is_accepted(release, tmp_path, outcome):
    with pytest.raises(ValueError, match="every test"):
        release.check_results(_report(tmp_path, outcome=outcome), candidate=True)


def test_worker_downloads_must_match_the_verified_lock(release, tmp_path):
    import json

    workers = tmp_path / "workers"
    workers.mkdir()
    sdk = workers / "sdk.whl"
    provider = workers / "provider.whl"
    fixture = tmp_path / "records.whl"
    sdk.write_bytes(b"published")
    provider.write_bytes(b"built")
    fixture.write_bytes(b"local fixture")
    (tmp_path / "pylock.toml").write_text(f"""
[[packages]]
name = "sdk"
version = "1"
wheels = [{{ hashes = {{ sha256 = "{release.sha256(sdk)}" }} }}]
[[packages]]
name = "provider"
version = "2"
archive.hashes.sha256 = "{release.sha256(provider)}"
""")
    constraints = tmp_path / "constraints.txt"
    release.pin_dependencies(tmp_path, constraints)
    assert constraints.read_text() == "sdk==1\n"
    release.record_workers(tmp_path, workers, fixture)
    assert json.loads((tmp_path / "worker-wheels.json").read_text()) == {
        path.name: release.sha256(path) for path in (sdk, provider, fixture)
    }
    provider.write_bytes(b"replacement")
    with pytest.raises(ValueError, match="provider.whl"):
        release.record_workers(tmp_path, workers, fixture)
