"""The process a run of a processor goes on in: `python -m reference_store.capabilities.run_processors.job <run>`.

It runs the processor's command, ends it when the run is stopped or runs over its timeout, and records how it went.
"""

import contextlib
import os
from pathlib import Path
import shutil
import sys
import time

from filelock import FileLock, Timeout

from reference_store.capabilities.run_processors import processes
from reference_store.capabilities.run_processors.runs import (
    INPUT_FILE,
    LIVING_LOCK,
    LOG_FILE,
    POLL_SECONDS,
    STOP_FILE,
    WORK_FOLDER,
    RunRecord,
    begin,
    settle,
    tail_line,
    tool_folder,
)
from reference_store.core import runs
from reference_store.models import RunStatus

WAIT_SECONDS = 0.25


def main() -> None:
    """Runs the run named, unless another process is running it or it has ended already."""
    run = sys.argv[1]
    folder = runs.folder_of(run)
    living = FileLock(folder / LIVING_LOCK)
    try:
        living.acquire(timeout=0)
    except Timeout:
        return
    try:
        record = begin(run)
        if record.status != "running":
            return
        try:
            status, error = _outcome(record, folder)
        except Exception as problem:  # the record says what broke rather than saying it is still going
            status, error = "failed", f"The run broke: {type(problem).__name__}: {problem}"
        _delete(folder / WORK_FOLDER)
        settle(run, status, error)
    finally:
        living.release()


def _outcome(record: RunRecord, folder: Path) -> tuple[RunStatus, str | None]:
    """Runs the command, and returns how it ended."""
    if (folder / STOP_FILE).exists():
        return "stopped", None
    log = folder / LOG_FILE
    with (folder / INPUT_FILE).open("rb") as given, log.open("ab") as printed:
        try:
            started = processes.start(record.command, record.folder, _environment(record), given, printed)
        except OSError as error:
            return "failed", f"{record.command[0]} couldn't be started: {error.strerror or error}."
        deadline = time.monotonic() + record.timeout_seconds
        try:
            while (code := started.wait(WAIT_SECONDS)) is None:
                if (folder / STOP_FILE).exists():
                    return "stopped", None
                if time.monotonic() > deadline:
                    return "failed", f"It ran over its timeout of {record.timeout_seconds} seconds, so it was stopped."
        finally:
            # What it started and left going goes too, since the run is over.
            started.end()
    if code == 0:
        return "done", None
    last = tail_line(log)
    return "failed", f"It exited with {code}: {last}" if last else f"It exited with {code}."


def _environment(record: RunRecord) -> dict[str, str]:
    """The environment of this process, with the run named, UTF-8 for Python, and this tool first on `PATH`, so the
    `reference-store` a processor runs is this one, with the same configuration."""
    environment = {
        **os.environ,
        runs.RUN_VARIABLE: record.id,
        "PYTHONUTF8": "1",
        # So a Python processor's lines reach the log as it prints them.
        "PYTHONUNBUFFERED": "1",
        "PATH": os.pathsep.join(filter(None, [str(tool_folder()), os.environ.get("PATH")])),
    }
    # The environment the run was asked from may have been uv's, which uv would otherwise warn about in every
    # processor started with `uv run`.
    environment.pop("VIRTUAL_ENV", None)
    return environment


def _delete(folder: Path) -> None:
    # Files can stay held for a moment after the processes that had them open are gone.
    for _ in range(20):
        if not folder.exists():
            return
        with contextlib.suppress(OSError):
            shutil.rmtree(folder, onexc=_writable_and_again)
        time.sleep(POLL_SECONDS)


def _writable_and_again(action: object, path: str, error: BaseException) -> None:
    if not isinstance(error, PermissionError) or not callable(action):
        raise error
    Path(path).chmod(0o700)
    action(path)


if __name__ == "__main__":
    main()
