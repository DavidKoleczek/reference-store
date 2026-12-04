"""Finding processors, the global ones and each store's, reading their `processor.json`, and the default processor
and the defaults saved for them on this machine."""

from dataclasses import dataclass
import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from reference_store.capabilities.run_processors import parameters
from reference_store.capabilities.run_processors.parameters import ParameterSpec, Value
from reference_store.core import config, disk, names, stores
from reference_store.core.config import Config
from reference_store.models import Processor, ReferenceStoreError, Store

GLOBAL_FOLDER = "processors"
STORE_FOLDER = ".processors"
PROCESSOR_FILE = "processor.json"
DEFAULT_TIMEOUT_SECONDS = 600


class ProcessorSpec(BaseModel):
    """What `processor.json` holds."""

    model_config = ConfigDict(extra="forbid")

    description: str = ""
    command: list[str] = Field(min_length=1)
    timeout_seconds: int = Field(default=DEFAULT_TIMEOUT_SECONDS, ge=1)
    store: bool = False  # it is given a store to save to, as its last parameter
    parameters: list[ParameterSpec] = []


@dataclass(frozen=True)
class Found:
    """A processor's folder, and what its `processor.json` says, or what is wrong with it."""

    name: str
    store: Store | None
    folder: Path
    spec: ProcessorSpec | None
    error: str | None


def list_processors() -> list[Processor]:
    """Returns each processor once: the global ones by name, then each store's in priority order, with a store's in
    place of a global one of the same name."""
    current = config.read()
    found = found_processors()
    default = _default_of(found, current)
    listed = stores.list_stores()
    usual = stores.usual_store()
    return [_processor_of(each, current, each is default, listed, usual) for each in found]


def find_processor(name: str) -> Processor:
    """Returns the processor with that name, as `list_processors` has it.

    Raises:
        ReferenceStoreError: There is no processor with that name.
    """
    listed = list_processors()
    processor = next((each for each in listed if names.key(each.name) == names.key(name)), None)
    if processor is None:
        known = ", ".join(each.name for each in listed) or "none"
        raise ReferenceStoreError(f"There is no processor named {name}. The processors are: {known}.")
    return processor


def runnable(name: str) -> Processor:
    """Returns the processor with that name, refusing one that can't be run.

    Raises:
        ReferenceStoreError: There is no processor with that name, or its `processor.json` has a mistake.
    """
    processor = find_processor(name)
    if processor.error is not None:
        raise ReferenceStoreError(f"{processor.name} can't be run, since {processor.error}")
    return processor


def set_default_processor(name: str) -> Processor:
    """Makes a processor the default on this machine."""
    processor = runnable(name)
    with config.changing() as current:
        current.default_processor = processor.name
    return find_processor(processor.name)


def set_processor_defaults(name: str, defaults: dict[str, Value | None]) -> Processor:
    """Saves defaults for a processor's parameters on this machine, and puts those given None back to its own."""
    processor = runnable(name)
    checked = parameters.to_save(processor, defaults)
    with config.changing() as current:
        saved = dict(_saved(current, processor.name))
        for parameter, value in checked.items():
            if value is None:
                saved.pop(parameter, None)
            else:
                saved[parameter] = value
        current.processors = {
            key: kept for key, kept in current.processors.items() if names.key(key) != names.key(processor.name)
        }
        if saved:
            current.processors[processor.name] = saved
    return find_processor(processor.name)


def found_processors() -> list[Found]:
    """Returns each processor's folder once, in the order `list_processors` gives."""
    listed = [_read(folder, None) for folder in _folders_in(config.home() / GLOBAL_FOLDER)]
    for store in stores.list_stores():
        # One that can only be read is a clone of someone else's repository, and a processor runs as whoever runs it.
        if not store.available or store.read_only:
            continue
        for folder in _folders_in(store.path / STORE_FOLDER):
            found = _read(folder, store)
            place = next(
                (index for index, each in enumerate(listed) if names.key(each.name) == names.key(found.name)), None
            )
            if place is None:
                listed.append(found)
            elif listed[place].store is None:
                listed[place] = found
    return listed


def _folders_in(folder: Path) -> list[Path]:
    """Returns the folders in `folder` that are processors, which are those with a `processor.json`, by name."""
    try:
        with os.scandir(folder) as found:
            folders = [Path(item.path) for item in found if item.is_dir() and not item.name.startswith(".")]
    except OSError:
        return []
    return sorted(
        (each for each in folders if (each / PROCESSOR_FILE).is_file()), key=lambda path: names.key(path.name)
    )


def _read(folder: Path, store: Store | None) -> Found:
    path = folder / PROCESSOR_FILE
    try:
        text = disk.read_text(path)
    except OSError as error:
        return Found(folder.name, store, folder, None, f"{path} can't be read: {error.strerror or error}.")
    if text is None:
        return Found(folder.name, store, folder, None, f"{path} is gone.")
    try:
        spec = ProcessorSpec.model_validate_json(text)
    except ValidationError as error:
        return Found(folder.name, store, folder, None, f"{path} has a mistake. {_mistakes(error)}")
    found = parameters.problems(spec.parameters)
    if found:
        return Found(folder.name, store, folder, None, f"{path} has a mistake. {' '.join(found)}")
    return Found(folder.name, store, folder, spec, None)


def _mistakes(error: ValidationError) -> str:
    return " ".join(
        f"{'.'.join(str(part) for part in problem['loc']) or 'The file'}: {problem['msg']}."
        for problem in error.errors()
    )


def _default_of(found: list[Found], current: Config) -> Found | None:
    """Returns the default processor: the one set on this machine, or the first that can be run."""
    usable = [each for each in found if each.spec is not None]
    chosen = current.default_processor
    picked = next((each for each in usable if chosen and names.key(each.name) == names.key(chosen)), None)
    return picked or next(iter(usable), None)


def _processor_of(found: Found, current: Config, default: bool, listed: list[Store], usual: Store | None) -> Processor:
    spec = found.spec
    saved = _saved(current, found.name)
    described = parameters.described(spec.parameters, saved) if spec is not None else []
    if spec is not None and spec.store:
        described.append(parameters.store_parameter(found.store, usual, listed, saved))
    return Processor(
        name=found.name,
        store=found.store.name if found.store is not None else None,
        folder=found.folder,
        default=default,
        description=spec.description if spec is not None else "",
        command=spec.command if spec is not None else [],
        timeout_seconds=spec.timeout_seconds if spec is not None else DEFAULT_TIMEOUT_SECONDS,
        parameters=described,
        error=found.error,
    )


def _saved(current: Config, name: str) -> dict[str, Value]:
    return next((kept for key, kept in current.processors.items() if names.key(key) == names.key(name)), {})
