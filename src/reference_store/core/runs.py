"""Where the runs of processors keep their records, and noting what a run changes, from whichever process changes it."""

import contextlib
import json
import os
from pathlib import Path
import re

from reference_store.core import config
from reference_store.models import ReferenceStoreError, Store

RUN_VARIABLE = "REFERENCE_STORE_RUN"
RUNS = "runs"
CHANGES_FILE = "changes.jsonl"
ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")


def runs_folder() -> Path:
    """Returns the folder the runs' records are in."""
    return config.home() / RUNS


def folder_of(run: str) -> Path:
    """Returns the folder of the run with that id, which is there only if the run is.

    Raises:
        ReferenceStoreError: It isn't the id of a run.
    """
    if ID.fullmatch(run) is None:
        raise ReferenceStoreError(f"{run!r} isn't the id of a run, which is like 20261203-091455-3f2a.")
    return runs_folder() / run


def note_change(store: Store, name: str, added: bool) -> None:
    """Adds an entry that was just added, changed, or removed to the run this process is part of, if it is in one.

    A run's command and every process it starts, however deep, have the run in `RUN_VARIABLE`, so a run's changes are
    told apart from what other processes change at the same time.
    """
    run = os.environ.get(RUN_VARIABLE)
    if not run or ID.fullmatch(run) is None:
        return
    folder = runs_folder() / run
    if not folder.is_dir():
        return
    line = json.dumps({"store": store.name, "path": str(store.path), "name": name, "added": added})
    # The change is made by now, so not noting it can't fail the call that made it.
    with (
        contextlib.suppress(ReferenceStoreError, OSError),
        config.locked("run-changes"),
        (folder / CHANGES_FILE).open("a", encoding="utf-8", newline="\n") as file,
    ):
        file.write(line + "\n")
