"""Running processors, each run in a process of its own, and following, listing, and stopping runs by their records.

A run's record is a folder in `runs/` in the configuration folder, so a run outlives whatever started it, and any
process can follow it. Its process holds the run's lock for as long as it lives, which is how a run whose process is
gone, such as after a restart, is told from one that is going.
"""

import codecs
import contextlib
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
import time

from filelock import FileLock, Timeout
from pydantic import BaseModel, ValidationError

from reference_store.capabilities.run_processors import parameters, processors
from reference_store.capabilities.run_processors.parameters import Value
from reference_store.core import config, detached, disk, entries, names, runs, stores
from reference_store.core.entries import ENTRY_FILE
from reference_store.models import Processor, ProcessorRun, ProcessorRunLog, ReferenceStoreError, RunEntry, RunStatus

JOB_MODULE = "reference_store.capabilities.run_processors.job"
RUN_FILE = "run.json"
LOG_FILE = "log.txt"
INPUT_FILE = "input.json"
WORK_FOLDER = "work"
STOP_FILE = "stop"
LIVING_LOCK = "running.lock"
KEPT_RUNS = 50
LOG_END_BYTES = 64 * 1024
LOG_PAGE_BYTES = 1024 * 1024
# How long a run's process has to take its lock, which is about the time Python takes to load the library.
BEGIN_SECONDS = 30
STOP_SECONDS = 15
POLL_SECONDS = 0.05


class RunStore(BaseModel):
    """A store as a run's command is told of it."""

    name: str
    path: Path
    default: bool


class RunRecord(BaseModel):
    """What `run.json` holds."""

    id: str
    processor: str
    folder: Path
    command: list[str]
    parameters: dict[str, Value]
    timeout_seconds: int
    status: RunStatus = "running"
    error: str | None = None
    started: datetime
    ended: datetime | None = None
    began: bool = False  # its process holds the run's lock


def run_processor(name: str, given: dict[str, Value] | None, timeout_seconds: int | None) -> ProcessorRun:
    """Checks what a run is given, starts it in a process of its own, and returns it once that process has begun."""
    processor = processors.runnable(name)
    values = parameters.checked(processor, given or {})
    timeout = processor.timeout_seconds if timeout_seconds is None else timeout_seconds
    if timeout < 1:
        raise ReferenceStoreError(f"A run's timeout is at least 1 second, not {timeout}.")
    command = [_program(processor), *processor.command[1:]]
    started = entries.in_utc(datetime.now(UTC))
    folder = _new_folder(started)
    record = RunRecord(
        id=folder.name,
        processor=processor.name,
        folder=processor.folder,
        command=command,
        parameters=values,
        timeout_seconds=timeout,
        started=started,
    )
    stores_now = [
        RunStore(name=each.name, path=each.path, default=each.default)
        for each in stores.list_stores()
        if each.available
    ]
    given_json = {
        "run": record.id,
        "processor": processor.name,
        "folder": str(processor.folder),
        "work_folder": str(folder / WORK_FOLDER),
        "parameters": values,
        "stores": [each.model_dump(mode="json") for each in stores_now],
    }
    disk.write_text(folder / INPUT_FILE, json.dumps(given_json, indent=2, ensure_ascii=False) + "\n")
    _write(record)
    _clear_old()
    try:
        process = detached.spawn(JOB_MODULE, [record.id], folder / LOG_FILE)
    except OSError as error:
        return _run_of(settle(record.id, "failed", f"The run's process couldn't be started: {error}."))
    deadline = time.monotonic() + BEGIN_SECONDS
    while True:
        record = _read(record.id)
        if record.began or record.status != "running":
            return _run_of(record)
        if process.poll() is not None or time.monotonic() > deadline:
            return _run_of(settle(record.id, "failed", f"The run's process ended before it began. {_tail_of(record)}"))
        time.sleep(POLL_SECONDS)


def list_processor_runs(limit: int) -> list[ProcessorRun]:
    """Returns the newest runs, newest first."""
    if limit < 1:
        raise ReferenceStoreError(f"limit is how many runs to list, so it is at least 1, not {limit}.")
    listed: list[ProcessorRun] = []
    for folder in _run_folders():
        if len(listed) == limit:
            break
        with contextlib.suppress(ReferenceStoreError):
            listed.append(_run_of(_read(folder.name)))
    return listed


def get_processor_run(run: str) -> ProcessorRun:
    """Returns a run as it is now."""
    return _run_of(_read(run))


def read_processor_run_log(run: str, after: int | None) -> ProcessorRunLog:
    """Returns what a run printed after `after`, or the end of it, as text."""
    record = _read(run)
    if after is not None and after < 0:
        raise ReferenceStoreError(f"after is a place in the log, so it is at least 0, not {after}.")
    path = runs.folder_of(record.id) / LOG_FILE
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        size = 0
    start = max(0, size - LOG_END_BYTES) if after is None else min(after, size)
    data = b""
    if size > start:
        with path.open("rb") as log:
            log.seek(start)
            data = log.read(min(size - start, LOG_PAGE_BYTES))
    if after is None and start > 0:
        # It starts at a line, not partway through one.
        line = data.find(b"\n")
        cut = line + 1 if line != -1 else next((index for index, byte in enumerate(data) if byte & 0xC0 != 0x80), 0)
        data, start = data[cut:], start + cut
    # A line ending the log has only half of yet is left for the next read, as is a character it has part of.
    if data.endswith(b"\r"):
        data = data[:-1]
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    text = decoder.decode(data).replace("\r\n", "\n")
    held = len(decoder.getstate()[0])
    return ProcessorRunLog(text=text, after=start + len(data) - held)


def stop_processor_run(run: str) -> ProcessorRun:
    """Asks a run's process to end its command, and returns the run once it has, or after `STOP_SECONDS`."""
    record = _alive(_read(run))
    if record.status != "running":
        return _run_of(record)
    (runs.folder_of(record.id) / STOP_FILE).touch()
    deadline = time.monotonic() + STOP_SECONDS
    while record.status == "running" and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
        record = _alive(_read(run))
    return _run_of(record)


def begin(run: str) -> RunRecord:
    """Marks a run as begun by its process, which holds its lock by now, unless it has ended already."""
    with config.locked("runs"):
        record = _read(run)
        if record.status == "running":
            record.began = True
            _write(record)
        return record


def tool_folder() -> Path:
    """Returns the folder of the tool this process is, which has its `reference-store` command."""
    return Path(sys.executable).parent


def tail_line(path: Path) -> str | None:
    """Returns the last line of a log that has something on it, cut short when it is long."""
    try:
        with path.open("rb") as log:
            log.seek(max(0, log.seek(0, os.SEEK_END) - 4096))
            lines = log.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    last = next((line.strip() for line in reversed(lines) if line.strip()), None)
    return last if last is None or len(last) <= 300 else f"{last[:297]}..."


def _program(processor: Processor) -> str:
    """Returns where the program the processor's command starts with is, as a terminal would find it.

    Raises:
        ReferenceStoreError: It isn't on `PATH`, or in the processor's folder when the command names a path.
    """
    program = processor.command[0]
    if "/" in program or "\\" in program:
        found = shutil.which(str(processor.folder / program))
    else:
        found = shutil.which(program, path=os.pathsep.join([str(tool_folder()), os.environ.get("PATH", "")]))
    if found is None:
        raise ReferenceStoreError(
            f"{processor.name} starts with {program}, which isn't found on PATH or in {processor.folder}. Install it, "
            "or fix the command in processor.json."
        )
    return found


def _new_folder(started: datetime) -> Path:
    while True:
        folder = runs.folder_of(f"{started.astimezone():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}")
        try:
            (folder / WORK_FOLDER).mkdir(parents=True)
        except FileExistsError:
            continue
        (folder / LOG_FILE).touch()
        return folder


def _run_folders() -> list[Path]:
    """Returns the folders of the runs, newest first."""
    try:
        with os.scandir(runs.runs_folder()) as found:
            folders = [Path(item.path) for item in found if item.is_dir() and runs.ID.fullmatch(item.name)]
    except OSError:
        return []
    return sorted(folders, key=lambda folder: folder.name, reverse=True)


def _clear_old() -> None:
    """Deletes the records of all but the newest runs, except one that is still going."""
    for folder in _run_folders()[KEPT_RUNS:]:
        with contextlib.suppress(ReferenceStoreError):
            if _alive(_read(folder.name)).status == "running":
                continue
        with contextlib.suppress(OSError, ReferenceStoreError):
            disk.delete_folder(folder)


def _read(run: str) -> RunRecord:
    path = runs.folder_of(run) / RUN_FILE
    text = disk.read_text(path)
    if text is None:
        raise ReferenceStoreError(f"There is no run {run}. list-processor-runs lists the runs there are.")
    try:
        return RunRecord.model_validate_json(text)
    except ValidationError as error:
        raise ReferenceStoreError(f"{path} can't be read as a run.\n{error}") from None


def _write(record: RunRecord) -> None:
    disk.write_text(runs.folder_of(record.id) / RUN_FILE, record.model_dump_json(indent=2) + "\n")


def settle(run: str, status: RunStatus, error: str | None) -> RunRecord:
    """Records how a run ended, unless it ended already."""
    with config.locked("runs"):
        record = _read(run)
        if record.status == "running":
            record.status = status
            record.error = error
            record.ended = entries.in_utc(datetime.now(UTC))
            _write(record)
        return record


def _alive(record: RunRecord) -> RunRecord:
    """Returns the record, marked failed when it says the run is going and its process is gone."""
    if record.status != "running":
        return record
    if not record.began:
        if (datetime.now(UTC) - record.started).total_seconds() < BEGIN_SECONDS:
            return record
        return settle(record.id, "failed", "The run's process never began.")
    living = FileLock(runs.folder_of(record.id) / LIVING_LOCK)
    try:
        living.acquire(timeout=0)
    except Timeout:
        return record
    try:
        return settle(
            record.id,
            "failed",
            "The run's process ended without saying how the run went, such as when the computer restarted.",
        )
    finally:
        living.release()


def _run_of(record: RunRecord) -> ProcessorRun:
    record = _alive(record)
    return ProcessorRun(
        id=record.id,
        processor=record.processor,
        parameters=record.parameters,
        status=record.status,
        error=record.error,
        started=record.started,
        ended=record.ended,
        entries=_entries_of(record),
        log=runs.folder_of(record.id) / LOG_FILE,
    )


def _entries_of(record: RunRecord) -> list[RunEntry]:
    """Returns the entries the run's changes were to that are still there, in the order it first changed them."""
    text = disk.read_text(runs.folder_of(record.id) / runs.CHANGES_FILE) or ""
    changed: dict[tuple[str, str], tuple[str, Path]] = {}
    added: set[tuple[str, str]] = set()
    for line in text.splitlines():
        try:
            change = json.loads(line)
            store, folder = str(change["store"]), Path(change["path"]) / str(change["name"])
        except (ValueError, KeyError, TypeError):
            continue
        key = (os.path.normcase(folder.parent), names.key(folder.name))
        changed.setdefault(key, (store, folder))
        if change.get("added") is True:
            added.add(key)
    found: list[RunEntry] = []
    for key, (store, folder) in changed.items():
        if not (folder / ENTRY_FILE).is_file():
            continue
        try:
            created = entries.read(folder).created
        except (ReferenceStoreError, OSError):
            continue
        # One the run added under another name and then renamed or moved was still made after the run began. Times
        # are kept to the second, so one made in the second the run began only counts when the run added it.
        found.append(RunEntry(store=store, name=folder.name, added=key in added or created > record.started))
    return found


def _tail_of(record: RunRecord) -> str:
    last = tail_line(runs.folder_of(record.id) / LOG_FILE)
    return f"Its log ends: {last}" if last else ""
