"""The v1 toolframe-test-adapter console protocol."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, DirectoryPath, Field, model_validator

from .harness import HarnessError, _private_environment, _ProcessWatch

_CODES = {"passed": 0, "failed": 1, "error": 2, "timeout": 124, "interrupted": 130}


class _Request(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)

    schema_version: int = Field(ge=1, le=1)
    source: Path
    cwd: DirectoryPath
    core_command: list[str] = Field(min_length=1)
    find_links: list[DirectoryPath]
    output_directory: Path
    timeout: float = Field(gt=0)
    pytest: str | None
    uv: Path | None

    @model_validator(mode="after")
    def check_paths(self) -> Self:
        paths = [self.source, self.cwd, self.output_directory, *self.find_links]
        paths.append(Path(self.core_command[0]))
        if self.uv is not None:
            paths.append(self.uv)
        if not all(path.is_absolute() for path in paths):
            raise ValueError("Expected absolute paths")
        if not self.source.is_dir() and not (
            self.source.suffix == ".whl" and self.source.is_file()
        ):
            raise ValueError("Expected a local plugin directory or wheel")
        if self.pytest is not None:
            path, separator, node = self.pytest.partition("::")
            target = self.cwd / path
            if (
                not path.strip()
                or not self.pytest.isprintable()
                or self.pytest.lstrip().startswith(("-", "@"))
                or self.pytest.endswith("::")
                or not (target.is_file() or target.is_dir())
            ):
                raise ValueError("Expected one pytest file, directory or node ID")
            self.pytest = str(target.resolve()) + separator + node
        return self


def _run(request: _Request, root: Path, logs: Path) -> dict:
    # Only the supervisor writes to protocol stdout. Even native writes from
    # test code and pytest's own diagnostics stay out of the response and logs.
    env = _private_environment(root)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    process = subprocess.Popen(
        [sys.executable, "-I", "-B", "-m", "toolframe_testkit._runner"],
        cwd=root,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    watch = _ProcessWatch(process)
    try:
        request.output_directory = logs
        process.communicate(
            request.model_dump_json().encode("utf-8"), timeout=request.timeout
        )
    finally:
        watch.close(timeout=4, interrupt=True)
    if process.returncode:
        return {"status": "error", "summary": "Test runner exited unexpectedly."}
    return json.loads((root / "outcome.json").read_text(encoding="utf-8"))


def _interrupt(*_):
    raise KeyboardInterrupt


def main() -> int:
    """Read one UTF-8 object, supervise one test run and print one safe report."""
    logs = None
    signal.signal(signal.SIGINT, _interrupt)
    signal.signal(signal.SIGTERM, _interrupt)
    try:
        if len(sys.argv) != 1:
            raise ValueError("This adapter takes no arguments")
        request = _Request.model_validate_json(sys.stdin.buffer.read())
        request.output_directory.mkdir(parents=True, exist_ok=True)
        logs = Path(tempfile.mkdtemp(prefix="run-", dir=request.output_directory))
        with tempfile.TemporaryDirectory(prefix="toolframe-test-run-") as root:
            result = _run(request, Path(root), logs)
    except subprocess.TimeoutExpired:
        result = {"status": "timeout", "summary": "Test deadline expired."}
    except KeyboardInterrupt:
        result = {"status": "interrupted", "summary": "Test interrupted."}
    except ValueError, RecursionError:
        result = {
            "status": "error",
            "summary": "Invalid v1 request. Check paths, timeout and pytest selector.",
        }
    except OSError, HarnessError:
        result = {
            "status": "error",
            "summary": "Check test environment, permissions and process cleanup.",
        }
    result.update(
        schema_version=1,
        exit_code=_CODES[result["status"]],
        log_directory=str(logs) if logs else None,
    )
    if logs:
        try:
            (logs / "summary.log").write_text(
                result["summary"] + "\n", encoding="utf-8"
            )
        except OSError:
            pass
    print(json.dumps(result))
    return result["exit_code"]
