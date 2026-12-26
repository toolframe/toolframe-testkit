"""Fixture lifecycle tests without installed Core.

Run nested pytest sessions in subprocesses so pytester's module cleanup cannot
leave HTTPX caching stale httpcore exception classes in the outer session.
"""


def test_unconfigured_application_is_a_clear_skip(pytester):
    pytester.makeconftest('pytest_plugins = ["toolframe_testkit.pytest_plugin"]')
    pytester.makepyfile(
        "def test_application(toolframe_application):\n"
        '    raise AssertionError("must skip before starting Core")\n'
    )
    result = pytester.runpytest_subprocess("-q", "-rs")
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*Supply --toolframe-core-command*"])


def test_factory_keyword_override_cleans_home_between_tests(pytester):
    pytester.makeconftest('pytest_plugins = ["toolframe_testkit.pytest_plugin"]')
    pytester.makepyfile("""
import sys
from pathlib import Path

def test_create(toolframe_harness_factory, tmp_path):
    app = toolframe_harness_factory(
        core_command=sys.executable, output_directory=tmp_path / "build")
    Path("owned-home.txt").write_text(str(app.home))
    assert app.home.is_dir()

def test_cleaned():
    assert not Path(Path("owned-home.txt").read_text()).exists()
""")
    result = pytester.runpytest_subprocess("-q")
    result.assert_outcomes(passed=2)


def test_source_prepares_fixture_and_finds_core_on_path(pytester, monkeypatch):
    import sys
    from pathlib import Path

    peer = Path(__file__).parent / "assets/fake_core.py"
    command = pytester.path / "toolframe-core"
    command.write_text(
        f"#!{sys.executable}\nimport os, sys\n"
        f"os.execv(sys.executable, [sys.executable, {str(peer)!r}, "
        "'basic', *sys.argv[1:]])\n"
    )
    command.chmod(0o700)
    monkeypatch.setenv("PATH", str(pytester.path))
    pytester.makepyfile("""
def test_example(toolframe_application):
    assert toolframe_application.plugin_id == "example"
    assert toolframe_application.status()["ready"]
""")
    result = pytester.runpytest_subprocess(
        "-p", "toolframe_testkit.pytest_plugin", "--toolframe-source", "."
    )
    result.assert_outcomes(passed=1)
