"""The command line. Each command parses its arguments, calls the library, and prints the result."""

from collections.abc import Generator
import contextlib
from datetime import datetime
from enum import StrEnum
import io
from pathlib import Path
import sys
import time
from typing import Annotated

from pydantic import TypeAdapter
import typer

from reference_store import lib
from reference_store.models import (
    NOT_GIVEN,
    Entry,
    EntrySort,
    EntrySummary,
    FileMatch,
    FileSort,
    GrepMatch,
    GrepResult,
    NewFile,
    NewPreview,
    Processor,
    ProcessorParameter,
    ProcessorRun,
    ReferenceStoreError,
    SiteCount,
    Store,
    StoreSync,
    TagCount,
)
from reference_store.skill.skill import DISTRIBUTION

JSON_HELP = "Print the result as JSON."
PUBLISHED_HELP = (
    "When the reference itself was first published, as far as is known, such as 2026-01-05 or 2026-01-05T18:30:00Z."
)
RUN_HELP = "The run's id, which run-processor and list-processor-runs print."
STORES = TypeAdapter(list[Store])
SYNCS = TypeAdapter(list[StoreSync])
TAGS = TypeAdapter(list[TagCount])
SITES = TypeAdapter(list[SiteCount])
PROCESSORS = TypeAdapter(list[Processor])
RUNS = TypeAdapter(list[ProcessorRun])
SIZE_UNITS = ("bytes", "KB", "MB", "GB", "TB")
# How often a run that is followed is read again.
FOLLOW_SECONDS = 0.5


class Clearable(StrEnum):
    """The fields `update-entry --clear` empties."""

    TITLE = "title"
    DESCRIPTION = "description"
    URL = "url"
    NOTES = "notes"
    RATING = "rating"
    PREVIEW = "preview"
    SOURCE_PUBLISHED_AT = "source_published_at"


class Field(StrEnum):
    """The fields `grep-entries --field` looks in."""

    NAME = "name"
    TITLE = "title"
    DESCRIPTION = "description"
    URL = "url"
    TAGS = "tags"
    NOTES = "notes"
    FILE_DESCRIPTIONS = "file_descriptions"
    FILE_NOTES = "file_notes"
    FILE_TAGS = "file_tags"
    FILE_CONTENTS = "file_contents"


class FileClearable(StrEnum):
    """The fields `update-file --clear` empties."""

    DESCRIPTION = "description"
    NOTES = "notes"


app = typer.Typer(
    name=DISTRIBUTION,
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)


@contextlib.contextmanager
def _reported() -> Generator[None]:
    """Prints the message of a failure the caller can act on, in place of a traceback, and exits with 1."""
    try:
        yield
    except ReferenceStoreError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from None


def _describe_store(store: Store) -> str:
    marks = [
        mark
        for mark, shown in (
            ("project", store.priority_order == 0),
            ("default", store.default),
            ("pushed", store.push),
            ("read only", store.read_only),
            ("not available", not store.available),
        )
        if shown
    ]
    flags = f" ({', '.join(marks)})" if marks else ""
    lines = [f"{store.priority_order}. {store.name}{flags}: {store.path}"]
    if store.kind == "github":
        lines.append(f"   from {store.location}")
    if store.synced is not None:
        lines.append(f"   synced {store.synced.astimezone():%Y-%m-%d %H:%M}")
    if store.sync_error is not None:
        lines.append(f"   the last sync failed: {store.sync_error}")
    return "\n".join(lines)


def _describe_sync(sync: StoreSync) -> str:
    if sync.error is not None:
        return f"{sync.store}: couldn't sync. {sync.error}"
    lines = [f"{sync.store}: pulled {_counted(sync.pulled, 'commit', 'commits')}, pushed {sync.pushed}."]
    lines += [f"   can't be pushed: {path}" for path in sync.left_out]
    return "\n".join(lines)


def _print_stores(stores: list[Store], json: bool) -> None:
    if json:
        typer.echo(STORES.dump_json(stores, indent=2).decode())
    elif stores:
        for store in stores:
            typer.echo(_describe_store(store))
    else:
        typer.echo("No stores are registered. Add one with add-store.")


def _moment(text: str | None, option: str) -> datetime | None:
    if text is None:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        raise typer.BadParameter(
            f"{text!r} isn't a date or a time, such as 2026-01-05 or 2026-01-05T18:30:00Z.", param_hint=option
        ) from None


def _size(count: int) -> str:
    value, unit = float(count), 0
    while value >= 1024 and unit < len(SIZE_UNITS) - 1:
        value /= 1024
        unit += 1
    if unit == 0:
        return f"{count} byte" if count == 1 else f"{count} bytes"
    return f"{value:.1f} {SIZE_UNITS[unit]}" if value < 10 else f"{value:.0f} {SIZE_UNITS[unit]}"


def _describe_entry(entry: Entry) -> str:
    """The entry as a line for each field that has something in it, then a line for each file."""
    published = entry.source_published_at
    fields = [
        ("name", entry.name),
        ("title", entry.title),
        ("store", entry.store),
        ("folder", str(entry.folder)),
        ("description", entry.description),
        ("url", entry.url),
        ("tags", ", ".join(entry.tags)),
        ("notes", entry.notes),
        ("rating", None if entry.rating is None else str(entry.rating)),
        ("preview", str(entry.preview.path) if entry.preview else None),
        ("published", f"{published.astimezone():%Y-%m-%d %H:%M}" if published else None),
        ("created", f"{entry.created.astimezone():%Y-%m-%d %H:%M}"),
        ("updated", f"{entry.updated.astimezone():%Y-%m-%d %H:%M}"),
        ("files", f"{entry.file_count}, {_size(entry.size)}" if entry.files else "none"),
    ]
    # Lines after the first of a value are indented, so a field written over several lines still reads as one.
    lines = [f"{field}: {value.replace('\n', '\n  ')}" for field, value in fields if value]
    for file in entry.files:
        tags = f"  [{', '.join(file.tags)}]" if file.tags else ""
        description = f"  {file.description}" if file.description else ""
        lines.append(f"  {file.path}  {_size(file.size)}{tags}{description}")
    return "\n".join(lines)


def _counted(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _describe_summary(entry: EntrySummary, sort: EntrySort) -> str:
    """The entry as one line: its name and title, then its store, a date, its files, its rating, and its tags."""
    moment = {"updated": entry.updated, "published": entry.source_published_at}.get(sort, entry.created)
    files = _counted(entry.file_count, "file", "files")
    facts = [
        entry.store,
        f"{moment.astimezone():%Y-%m-%d}" if moment else "date unknown",
        f"{files}, {_size(entry.size)}" if entry.file_count else files,
    ]
    if entry.rating is not None:
        facts.append(f"rated {entry.rating}")
    if entry.tags:
        facts.append(f"[{', '.join(entry.tags)}]")
    title = f" ({entry.title})" if entry.title else ""
    return "  ".join([f"{entry.name}{title}", *facts])


def _describe_file(file: FileMatch, sort: FileSort) -> str:
    """The file as one line: its path starting with its entry's name, its store, its size, its tags, and what it is.

    Sorted by when the files last changed, the line has that day too.
    """
    changed = f"  {file.modified.astimezone():%Y-%m-%d}" if sort == "modified" else ""
    tags = f"  [{', '.join(file.tags)}]" if file.tags else ""
    description = f"  {file.description}" if file.description else ""
    return f"{file.entry}/{file.path}  {file.store}{changed}  {_size(file.size)}{tags}{description}"


def _describe_result(result: GrepResult) -> list[str]:
    """The entry as a line, as list-entries has it but shorter, then a line for each match it holds."""
    entry = result.entry
    title = f" ({entry.title})" if entry.title else ""
    lines = [f"{entry.name}{title}  {entry.store}  {_counted(result.match_count, 'match', 'matches')}"]
    lines.extend(f"  {_describe_match(match)}" for match in result.matches)
    if result.match_count > len(result.matches):
        lines.append(f"  and {result.match_count - len(result.matches)} more")
    return lines


def _describe_match(match: GrepMatch) -> str:
    """The match as grep would show it: where it is, then the line or the value."""
    if match.line is not None:
        return f"{match.path}:{match.line}: {match.text}"
    if match.path is not None:
        return f"{match.path} {match.field}: {match.text}"
    return f"{match.field}: {match.text}"


def _plain(value: str | bool) -> str:
    return str(value).lower() if isinstance(value, bool) else value


def _describe_processor(processor: Processor) -> str:
    """The processor as a line with its name and description, then a line for each parameter."""
    marks = ["default"] if processor.default else []
    marks.append(f"from {processor.store}" if processor.store else "global")
    first = f"{processor.name} ({', '.join(marks)})"
    lines = [f"{first}: {processor.description}" if processor.description else first]
    if processor.error is not None:
        lines.append(f"  can't be run: {processor.error}")
    lines.extend(f"  {_describe_parameter(parameter)}" for parameter in processor.parameters)
    return "\n".join(lines)


def _describe_parameter(parameter: ProcessorParameter) -> str:
    """The parameter as one line: its name, what it takes, its default, and when it counts."""
    kinds = {"text": "text", "string": "one line", "boolean": "true or false"}
    facts = [kinds.get(parameter.type) or " or ".join(choice.value for choice in parameter.choices)]
    if parameter.type == "store" and not parameter.choices:
        facts = ["a store, and there is none that can be changed"]
    if parameter.required:
        facts.append("required")
    elif parameter.default is not None and parameter.default != "":
        saved = ", saved on this machine" if parameter.default != parameter.own_default else ""
        facts.append(f"{_plain(parameter.default)} unless given{saved}")
    if parameter.when:
        conditions = [
            f"{name} is {' or '.join(map(_plain, expected if isinstance(expected, list) else [expected]))}"
            for name, expected in parameter.when.items()
        ]
        facts.append(f"only when {' and '.join(conditions)}")
    label = f" ({parameter.label})" if parameter.label != parameter.name else ""
    about = f". {parameter.help}" if parameter.help else ""
    return f"{parameter.name}{label}: {', '.join(facts)}{about}"


def _changed(run: ProcessorRun) -> str:
    added = sum(entry.added for entry in run.entries)
    return f"{added} added, {len(run.entries) - added} changed"


def _describe_run_line(run: ProcessorRun) -> str:
    """The run as one line: its id, its processor, how it is going, when it started, and what it changed."""
    status = f"failed: {run.error}" if run.status == "failed" and run.error else run.status
    return f"{run.id}  {run.processor}  {run.started.astimezone():%Y-%m-%d %H:%M}  {_changed(run)}  {status}"


def _describe_run(run: ProcessorRun) -> str:
    """The run as a line for each field, then a line for each parameter and each entry."""
    ended = run.ended
    fields = [
        ("run", run.id),
        ("processor", run.processor),
        ("status", run.status),
        ("error", run.error),
        ("started", f"{run.started.astimezone():%Y-%m-%d %H:%M:%S}"),
        ("ended", f"{ended.astimezone():%Y-%m-%d %H:%M:%S}" if ended else None),
        ("log", str(run.log)),
        ("entries", _changed(run)),
    ]
    lines = [f"{field}: {value}" for field, value in fields if value]
    lines.extend(f"  {entry.name}  {entry.store}  {'added' if entry.added else 'changed'}" for entry in run.entries)
    if run.parameters:
        lines.append("parameters:")
    lines.extend(
        f"  {name}: {_plain(value).rstrip().replace('\n', '\n    ')}" for name, value in run.parameters.items()
    )
    return "\n".join(lines)


def _describe_outcome(run: ProcessorRun) -> str:
    if run.status == "done":
        return f"{run.processor} is done: {_changed(run)}."
    if run.status == "stopped":
        return f"{run.processor} was stopped: {_changed(run)}."
    if run.status == "failed":
        return f"{run.processor} failed: {run.error}"
    return f"{run.processor} is still running."


def _given(pairs: list[str] | None, option: str) -> dict[str, str]:
    """The parameters given as `name=value`, with a value of `@file` read from the file and `-` from stdin."""
    given: dict[str, str] = {}
    for pair in pairs or []:
        name, equals, value = pair.partition("=")
        if not equals or not name:
            raise typer.BadParameter(f"{pair!r} isn't <parameter>=<value>.", param_hint=option)
        if value == "-":
            value = sys.stdin.buffer.read().decode("utf-8-sig", "replace")
        elif value.startswith("@@"):
            value = value[1:]
        elif value.startswith("@"):
            try:
                value = Path(value[1:]).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError) as error:
                raise typer.BadParameter(
                    f"{value[1:]} can't be read as UTF-8 text: {error}", param_hint=option
                ) from None
        given[name] = value
    return given


def _follow(run: ProcessorRun, show_log: bool) -> ProcessorRun:
    """Prints what a run prints as it prints it, and returns the run once it has ended."""
    after = 0
    ended_line = True
    while True:
        run = lib.get_processor_run(run.id)
        while True:
            log = lib.read_processor_run_log(run.id, after)
            if log.text and show_log:
                typer.echo(log.text, nl=False)
                ended_line = log.text.endswith("\n")
            if log.after == after:
                break
            after = log.after
        if run.status != "running":
            if not ended_line:
                typer.echo()
            return run
        time.sleep(FOLLOW_SECONDS)


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"{DISTRIBUTION} {lib.version()}")
        raise typer.Exit()


@app.callback()
def cli(
    version: Annotated[
        bool,
        typer.Option("--version", "-V", is_eager=True, callback=_print_version, help="Print the version and exit."),
    ] = False,
) -> None:
    """A place to store various references and useful content.

    A store is a folder of entries, and an entry is one reference: what is said about it, and any files. The commands that list and search cover every store.

    The skill command prints how to use the tool.
    """


@app.command()
def add_store(
    name: Annotated[str, typer.Argument(help="What to call the store, such as main.")],
    location: Annotated[
        str,
        typer.Argument(
            help="The store's folder, or the URL of a repository on GitHub. A folder that doesn't exist yet is made."
        ),
    ],
    default: Annotated[
        bool, typer.Option("--default", help="Make it the default store, where new entries go.")
    ] = False,
    push: Annotated[
        bool,
        typer.Option(
            "--push",
            help="Commit every change to the store and push it to GitHub, in the background. For a repository that is "
            "nothing but a store, and a small one: not for big files or rapid changes.",
        ),
    ] = False,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Register a store on this machine.

    An empty or missing folder becomes a new store, and one that already holds a store is connected as it is. A folder with other things in it becomes a store too, and they are left alone.

    A project's folder, one with a .reference-store store in it, registers that store. The first store added is the default.

    A repository on GitHub is cloned with git, which has to be installed and signed in. With --push it is a store every device shares. Without it, the repository is only read, and has to hold a store already.
    """
    with _reported():
        store = lib.add_store(name, location, default, push)
    typer.echo(store.model_dump_json(indent=2) if json else _describe_store(store))


@app.command()
def list_stores(json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False) -> None:
    """List the stores in priority order, where 1 is the highest.

    Inside a project that has its own store, that store comes first, with priority 0.
    """
    with _reported():
        stores = lib.list_stores()
    _print_stores(stores, json)


@app.command()
def set_default_store(
    name: Annotated[str, typer.Argument(help="The store's name.")],
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Make a store the default, which is where entries are added when no store is given."""
    with _reported():
        store = lib.set_default_store(name)
    typer.echo(store.model_dump_json(indent=2) if json else _describe_store(store))


@app.command()
def set_store_priority(
    name: Annotated[str, typer.Argument(help="The store's name.")],
    priority_order: Annotated[int, typer.Argument(help="Its place in the order, where 1 is the highest.")],
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Give a store a place in the order, and list the stores. The others shift to make room."""
    with _reported():
        stores = lib.set_store_priority(name, priority_order)
    _print_stores(stores, json)


@app.command()
def remove_store(name: Annotated[str, typer.Argument(help="The store's name.")]) -> None:
    """Unregister a store. The files of a store in a folder are left as they are.

    The clone of a store added by its GitHub URL is deleted, once everything in it is on GitHub. When the store was the default, the store with the highest priority left becomes the default.
    """
    with _reported():
        kind = next((store.kind for store in lib.list_stores() if store.name.casefold() == name.casefold()), None)
        lib.remove_store(name)
    left = (
        "Its clone is deleted, and GitHub has what was in it."
        if kind == "github"
        else "Its files are left as they are."
    )
    typer.echo(f"Removed the store {name}. {left}")


@app.command()
def sync_store(
    store: Annotated[
        str | None, typer.Option(help="Sync only this store. Without it, every store kept on GitHub.")
    ] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Sync stores with GitHub now.

    This happens in the background after every change, and when a store is read that hasn't synced in a few hours. Run it to not wait, or to see why a sync failed. It exits with 1 when a store couldn't be synced.
    """
    with _reported():
        syncs = lib.sync_store(store)
    if json:
        typer.echo(SYNCS.dump_json(syncs, indent=2).decode())
    elif syncs:
        for sync in syncs:
            typer.echo(_describe_sync(sync))
    else:
        typer.echo("No store is kept on GitHub.")
    if any(sync.error for sync in syncs):
        raise typer.Exit(1)


@app.command()
def add_entry(
    name: Annotated[str, typer.Argument(help="The entry's name, which is also its folder's name.")],
    title: Annotated[str | None, typer.Option(help="A title the name can't be, such as one with a colon.")] = None,
    description: Annotated[str, typer.Option(help="What the reference is.")] = "",
    url: Annotated[str | None, typer.Option(help="The reference's link.")] = None,
    tag: Annotated[
        list[str] | None, typer.Option(help="A tag. Repeat it for each one. list-tags has the ones in use.")
    ] = None,
    notes: Annotated[str, typer.Option(help="Anything else, such as why it was saved.")] = "",
    rating: Annotated[int | None, typer.Option(help="From 1 to 5, where 5 is the best.")] = None,
    preview: Annotated[Path | None, typer.Option(help="An image to copy in as the entry's preview.")] = None,
    preview_file: Annotated[
        str | None, typer.Option(help="One of the files added to make its preview, such as screenshots/menu.png.")
    ] = None,
    preview_url: Annotated[str | None, typer.Option(help="Where the preview image came from.")] = None,
    file: Annotated[
        list[Path] | None,
        typer.Option(help="A file or folder to copy in at the top of the entry. Repeat it for each one."),
    ] = None,
    created: Annotated[
        str | None, typer.Option(help="When it was first saved, such as 2026-01-05 or 2026-01-05T18:30:00Z.")
    ] = None,
    source_published_at: Annotated[str | None, typer.Option(help=PUBLISHED_HELP)] = None,
    store: Annotated[
        str | None, typer.Option(help="The store to add it to. Without it, the project's store or the default.")
    ] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Add an entry: one reference, such as a repo, a website, or a game with its screenshots.

    It only saves what it is given, and never fetches anything. add-files puts files in other folders of the entry, and says what they are.
    """
    previewed = preview is not None or preview_file is not None or preview_url is not None
    new_preview = NewPreview(source=preview, file=preview_file, url=preview_url) if previewed else None
    files = [NewFile(source=source) for source in file or []]
    with _reported():
        entry = lib.add_entry(
            name,
            title,
            description,
            url,
            tag,
            notes,
            rating,
            new_preview,
            files,
            _moment(created, "--created"),
            _moment(source_published_at, "--source-published-at"),
            store,
        )
    typer.echo(entry.model_dump_json(indent=2) if json else _describe_entry(entry))


@app.command()
def get_entry(
    name: Annotated[str, typer.Argument(help="The entry's name.")],
    store: Annotated[
        str | None,
        typer.Option(help="The store it is in. Without it, the store with the highest priority that has it."),
    ] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Show an entry and its files, including files put in its folder by hand."""
    with _reported():
        entry = lib.get_entry(name, store)
    typer.echo(entry.model_dump_json(indent=2) if json else _describe_entry(entry))


@app.command()
def update_entry(
    name: Annotated[str, typer.Argument(help="The entry's name.")],
    title: Annotated[str | None, typer.Option(help="A title the name can't be, such as one with a colon.")] = None,
    description: Annotated[str | None, typer.Option(help="What the reference is.")] = None,
    url: Annotated[str | None, typer.Option(help="The reference's link.")] = None,
    notes: Annotated[str | None, typer.Option(help="Anything else, such as why it was saved.")] = None,
    rating: Annotated[int | None, typer.Option(help="From 1 to 5, where 5 is the best.")] = None,
    preview: Annotated[Path | None, typer.Option(help="An image to copy in as the entry's preview.")] = None,
    preview_file: Annotated[
        str | None, typer.Option(help="One of the entry's images to make its preview, such as screenshots/menu.png.")
    ] = None,
    preview_url: Annotated[
        str | None, typer.Option(help="Where the preview image came from. On its own, it keeps the image.")
    ] = None,
    source_published_at: Annotated[str | None, typer.Option(help=PUBLISHED_HELP)] = None,
    add_tag: Annotated[list[str] | None, typer.Option(help="A tag to add. Repeat it for each one.")] = None,
    remove_tag: Annotated[list[str] | None, typer.Option(help="A tag to remove. Repeat it for each one.")] = None,
    clear: Annotated[
        list[Clearable] | None,
        typer.Option(
            metavar="<list[field]>",
            help="A field to clear: title, description, url, notes, rating, preview, or source_published_at. Repeat "
            "it for each one.",
            show_default=False,
        ),
    ] = None,
    store: Annotated[
        str | None,
        typer.Option(help="The store it is in. Without it, the store with the highest priority that has it."),
    ] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Change an entry. Whatever is left out stays as it is.

    Tags are added and removed rather than replaced, so two callers tagging the same entry don't undo each other.
    """
    cleared = set(clear or [])
    for field, value in (
        ("title", title),
        ("description", description),
        ("url", url),
        ("notes", notes),
        ("rating", rating),
        ("source_published_at", source_published_at),
    ):
        if field in cleared and value is not None:
            raise typer.BadParameter(
                f"--{field.replace('_', '-')} and --clear {field} can't both be given.", param_hint="--clear"
            )
    previewed = preview is not None or preview_file is not None or preview_url is not None
    if "preview" in cleared and previewed:
        raise typer.BadParameter(
            "--clear preview can't go with --preview, --preview-file, or --preview-url.", param_hint="--clear"
        )
    with _reported():
        entry = lib.update_entry(
            name,
            title=None if "title" in cleared else NOT_GIVEN if title is None else title,
            description="" if "description" in cleared else NOT_GIVEN if description is None else description,
            url=None if "url" in cleared else NOT_GIVEN if url is None else url,
            notes="" if "notes" in cleared else NOT_GIVEN if notes is None else notes,
            rating=None if "rating" in cleared else NOT_GIVEN if rating is None else rating,
            preview=None
            if "preview" in cleared
            else NewPreview(source=preview, file=preview_file, url=preview_url)
            if previewed
            else NOT_GIVEN,
            source_published_at=None
            if "source_published_at" in cleared
            else NOT_GIVEN
            if source_published_at is None
            else _moment(source_published_at, "--source-published-at"),
            add_tags=add_tag,
            remove_tags=remove_tag,
            store=store,
        )
    typer.echo(entry.model_dump_json(indent=2) if json else _describe_entry(entry))


@app.command()
def rename_entry(
    name: Annotated[str, typer.Argument(help="The entry's name.")],
    new_name: Annotated[str, typer.Argument(help="Its new name, which is also its folder's.")],
    store: Annotated[
        str | None,
        typer.Option(help="The store it is in. Without it, the store with the highest priority that has it."),
    ] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Rename an entry, and its folder with it. It keeps its id."""
    with _reported():
        entry = lib.rename_entry(name, new_name, store)
    typer.echo(entry.model_dump_json(indent=2) if json else _describe_entry(entry))


@app.command()
def move_entry(
    name: Annotated[str, typer.Argument(help="The entry's name.")],
    to_store: Annotated[str, typer.Argument(help="The store to move it to.")],
    store: Annotated[
        str | None,
        typer.Option(help="The store it is in. Without it, the store with the highest priority that has it."),
    ] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Move an entry and its files to another store. It keeps its name and its id."""
    with _reported():
        entry = lib.move_entry(name, to_store, store)
    typer.echo(entry.model_dump_json(indent=2) if json else _describe_entry(entry))


@app.command()
def delete_entry(
    name: Annotated[str, typer.Argument(help="The entry's name.")],
    store: Annotated[
        str | None,
        typer.Option(help="The store it is in. Without it, the store with the highest priority that has it."),
    ] = None,
) -> None:
    """Delete an entry and its files.

    When a file in it is open in a program that keeps it from being deleted, nothing is.
    """
    with _reported():
        lib.delete_entry(name, store)
    typer.echo(f"Deleted the entry {name} and its files.")


@app.command()
def list_entries(
    tag: Annotated[
        list[str] | None, typer.Option(help="Keep entries with this tag. Repeat it for each one, and they need all.")
    ] = None,
    file_tag: Annotated[
        list[str] | None,
        typer.Option(
            help="Keep entries with a file that has this tag. Repeat it for each one, and the file needs all."
        ),
    ] = None,
    any_: Annotated[
        bool, typer.Option("--any", help="One of the tags is enough, and one of the file tags on a file.")
    ] = False,
    min_rating: Annotated[int | None, typer.Option(help="Keep entries rated this or better, from 1 to 5.")] = None,
    site: Annotated[
        list[str] | None,
        typer.Option(
            help="Keep entries that link to a site, such as github.com, or to a group on it, such as "
            "github.com/octocat. Repeat it for each one, and one of them is enough."
        ),
    ] = None,
    without_tags: Annotated[bool, typer.Option("--without-tags", help="Keep entries with no tags.")] = False,
    without_site: Annotated[bool, typer.Option("--without-site", help="Keep entries that link to no site.")] = False,
    store: Annotated[str | None, typer.Option(help="List only this store. Without it, every store.")] = None,
    sort: Annotated[
        EntrySort,
        typer.Option(
            metavar="<sort>",
            help="What to order them by: name, created, updated, published, rating, size, files, tags, or store. "
            "Names, tags, and stores go from A. The rest start with the newest, the best, or the largest.",
        ),
    ] = "created",
    descending: Annotated[
        bool | None,
        typer.Option(
            "--descending/--ascending",
            help="Which way to order them. Without either, the way the sort starts.",
            show_default=False,
        ),
    ] = None,
    limit: Annotated[int, typer.Option(help="How many to list at once.")] = 100,
    after: Annotated[str | None, typer.Option(help="Carry on from the page that printed this.")] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """List the entries a page at a time, newest first unless sorted otherwise.

    The title shows in brackets after the name, and the date is when the entry was added, last changed with --sort updated, or published with --sort published.
    """
    with _reported():
        listing = lib.list_entries(
            tag,
            file_tag,
            "any" if any_ else "all",
            min_rating,
            site,
            without_tags,
            without_site,
            store,
            sort,
            descending,
            limit,
            after,
        )
    if json:
        typer.echo(listing.model_dump_json(indent=2))
        return
    if not listing.total:
        filtered = tag or file_tag or min_rating or site or without_tags or without_site
        typer.echo("No entries match." if filtered else "There are no entries.")
        return
    for entry in listing.entries:
        typer.echo(_describe_summary(entry, sort))
    shown = f"{len(listing.entries)} of {_counted(listing.total, 'entry', 'entries')}."
    typer.echo(f"{shown} For the next page: --after {listing.after}" if listing.after else shown)


@app.command()
def list_tags(
    store: Annotated[str | None, typer.Option(help="Count only this store. Without it, every store.")] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """List each tag with how many entries and files have it, the most used first. Check it before making up a tag."""
    with _reported():
        tags = lib.list_tags(store)
    if json:
        typer.echo(TAGS.dump_json(tags, indent=2).decode())
        return
    if not tags:
        typer.echo("No entry or file has a tag yet.")
    for count in tags:
        counts = [
            _counted(number, one, many)
            for number, one, many in ((count.entries, "entry", "entries"), (count.files, "file", "files"))
            if number
        ]
        typer.echo(f"{count.tag}: {', '.join(counts)}")


@app.command()
def list_sites(
    store: Annotated[str | None, typer.Option(help="Count only this store. Without it, every store.")] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """List each site the entries link to with how many do, the most first, and under it how many each group has.

    A group is a part of a site, such as an owner on GitHub, a user on X, or a subreddit. The sites with groups, and how to tell them, can be changed in config.json.
    """
    with _reported():
        sites = lib.list_sites(store)
    if json:
        typer.echo(SITES.dump_json(sites, indent=2).decode())
        return
    if not sites:
        typer.echo("No entry links to a site yet.")
    for site in sites:
        typer.echo(f"{site.site}: {_counted(site.entries, 'entry', 'entries')}")
        for group in site.groups:
            typer.echo(f"  {group.group}: {_counted(group.entries, 'entry', 'entries')}")


@app.command()
def add_files(
    name: Annotated[str, typer.Argument(help="The entry's name.")],
    source: Annotated[Path, typer.Argument(help="A file, or a folder to add with everything in it.")],
    path: Annotated[
        str | None,
        typer.Option(
            help="Where it goes in the entry, such as screenshots/menu.png. Ending in / puts it in that folder, and . "
            "puts what is in a folder at the top. Without it, the top, under its own name."
        ),
    ] = None,
    description: Annotated[str, typer.Option(help="What the file is. Not for a folder.")] = "",
    notes: Annotated[str, typer.Option(help="Anything else, such as what it is useful for. Not for a folder.")] = "",
    tag: Annotated[
        list[str] | None, typer.Option(help="A tag, which on a folder goes on every file. Repeat it for each one.")
    ] = None,
    move: Annotated[bool, typer.Option("--move", help="Move it in instead of copying it.")] = False,
    store: Annotated[
        str | None,
        typer.Option(help="The store it is in. Without it, the store with the highest priority that has it."),
    ] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Copy a file or a folder into an entry, or move it in with --move.

    A file that is already there is refused, and then nothing is added.
    """
    new = NewFile(source=source, path=path, description=description, notes=notes, tags=tag, move=move)
    with _reported():
        entry = lib.add_files(name, [new], store)
    typer.echo(entry.model_dump_json(indent=2) if json else _describe_entry(entry))


@app.command()
def update_file(
    name: Annotated[str, typer.Argument(help="The entry's name.")],
    path: Annotated[str, typer.Argument(help="The file in the entry, such as screenshots/menu.png, or a folder.")],
    description: Annotated[str | None, typer.Option(help="What the file is.")] = None,
    notes: Annotated[str | None, typer.Option(help="Anything else, such as what it is useful for.")] = None,
    add_tag: Annotated[list[str] | None, typer.Option(help="A tag to add. Repeat it for each one.")] = None,
    remove_tag: Annotated[list[str] | None, typer.Option(help="A tag to remove. Repeat it for each one.")] = None,
    clear: Annotated[
        list[FileClearable] | None,
        typer.Option(help="A field to clear. Repeat it for each one.", show_default=False),
    ] = None,
    store: Annotated[
        str | None,
        typer.Option(help="The store it is in. Without it, the store with the highest priority that has it."),
    ] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Change what is said about a file. Whatever is left out stays as it is.

    A folder only takes tags, and changes them on every file in it.
    """
    cleared = set(clear or [])
    for field, value in (("description", description), ("notes", notes)):
        if field in cleared and value is not None:
            raise typer.BadParameter(f"--{field} and --clear {field} can't both be given.", param_hint="--clear")
    with _reported():
        entry = lib.update_file(
            name,
            path,
            description="" if "description" in cleared else NOT_GIVEN if description is None else description,
            notes="" if "notes" in cleared else NOT_GIVEN if notes is None else notes,
            add_tags=add_tag,
            remove_tags=remove_tag,
            store=store,
        )
    typer.echo(entry.model_dump_json(indent=2) if json else _describe_entry(entry))


@app.command()
def rename_file(
    name: Annotated[str, typer.Argument(help="The entry's name.")],
    path: Annotated[str, typer.Argument(help="The file or folder in the entry.")],
    new_path: Annotated[str, typer.Argument(help="Its new path in the entry. Ending in /, a folder to move it into.")],
    store: Annotated[
        str | None,
        typer.Option(help="The store it is in. Without it, the store with the highest priority that has it."),
    ] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Rename a file or a folder in an entry, or move it to another folder there.

    What was said about it, and the preview, go with it.
    """
    with _reported():
        entry = lib.rename_file(name, path, new_path, store)
    typer.echo(entry.model_dump_json(indent=2) if json else _describe_entry(entry))


@app.command()
def delete_file(
    name: Annotated[str, typer.Argument(help="The entry's name.")],
    path: Annotated[str, typer.Argument(help="The file or folder in the entry.")],
    store: Annotated[
        str | None,
        typer.Option(help="The store it is in. Without it, the store with the highest priority that has it."),
    ] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Delete a file from an entry, or a folder and everything in it."""
    with _reported():
        entry = lib.delete_file(name, path, store)
    typer.echo(entry.model_dump_json(indent=2) if json else _describe_entry(entry))


@app.command()
def grep_entries(
    pattern: Annotated[str, typer.Argument(help="A regular expression, such as 'assist mode' or 'level-[0-9]+'.")],
    field: Annotated[
        list[Field] | None,
        typer.Option(
            metavar="<list[field]>",
            help="A field to look in: name, title, description, url, tags, notes, file_descriptions, file_notes, "
            "file_tags, or file_contents. Repeat it for each one. Without it, every field.",
            show_default=False,
        ),
    ] = None,
    glob: Annotated[
        str | None,
        typer.Option(help="Look only in the files whose paths match this, as in glob-files, such as **/*.md."),
    ] = None,
    ignore_case: Annotated[bool, typer.Option("--ignore-case", help="Match whatever the case.")] = False,
    tag: Annotated[
        list[str] | None, typer.Option(help="Keep entries with this tag. Repeat it for each one, and they need all.")
    ] = None,
    file_tag: Annotated[
        list[str] | None,
        typer.Option(
            help="Keep entries with a file that has this tag, and look only in those files. Repeat it for each one."
        ),
    ] = None,
    any_: Annotated[
        bool, typer.Option("--any", help="One of the tags is enough, and one of the file tags on a file.")
    ] = False,
    min_rating: Annotated[int | None, typer.Option(help="Keep entries rated this or better, from 1 to 5.")] = None,
    site: Annotated[
        list[str] | None,
        typer.Option(
            help="Keep entries that link to a site, such as github.com, or to a group on it. Repeat it for each one."
        ),
    ] = None,
    without_tags: Annotated[bool, typer.Option("--without-tags", help="Keep entries with no tags.")] = False,
    without_site: Annotated[bool, typer.Option("--without-site", help="Keep entries that link to no site.")] = False,
    store: Annotated[str | None, typer.Option(help="Look only in this store. Without it, every store.")] = None,
    matches_per_entry: Annotated[int, typer.Option(help="How many matches to show for each entry.")] = 5,
    limit: Annotated[int, typer.Option(help="How many entries to list at once.")] = 100,
    after: Annotated[str | None, typer.Option(help="Carry on from the page that printed this.")] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Find the entries with a line or a value that matches a regular expression, sorted by name.

    file_contents reads the files that are UTF-8 text, and shows the line number of each match.
    """
    with _reported():
        listing = lib.grep_entries(
            pattern,
            [each.value for each in field] if field else None,
            glob,
            ignore_case,
            tag,
            file_tag,
            "any" if any_ else "all",
            min_rating,
            site,
            without_tags,
            without_site,
            store,
            matches_per_entry,
            limit,
            after,
        )
    if json:
        typer.echo(listing.model_dump_json(indent=2))
        return
    if not listing.total:
        typer.echo("No entry matches.")
        return
    for result in listing.results:
        typer.echo("\n".join(_describe_result(result)))
    shown = f"{len(listing.results)} of {_counted(listing.total, 'entry', 'entries')}."
    typer.echo(f"{shown} For the next page: --after {listing.after}" if listing.after else shown)


@app.command()
def glob_files(
    pattern: Annotated[
        str,
        typer.Argument(help="A glob pattern for a file's path starting with its entry's name, such as **/*.md."),
    ],
    file_tag: Annotated[
        list[str] | None,
        typer.Option(help="Keep files with this tag. Repeat it for each one, and they need all."),
    ] = None,
    tag: Annotated[
        list[str] | None,
        typer.Option(help="Keep files whose entry has this tag. Repeat it for each one, and they need all."),
    ] = None,
    any_: Annotated[
        bool, typer.Option("--any", help="One of the tags is enough, and one of the file tags on a file.")
    ] = False,
    min_rating: Annotated[
        int | None, typer.Option(help="Keep files whose entry is rated this or better, from 1 to 5.")
    ] = None,
    site: Annotated[
        list[str] | None,
        typer.Option(
            help="Keep files whose entry links to a site, such as github.com, or to a group on it. Repeat it for "
            "each one."
        ),
    ] = None,
    without_tags: Annotated[bool, typer.Option("--without-tags", help="Keep files whose entry has no tags.")] = False,
    without_site: Annotated[
        bool, typer.Option("--without-site", help="Keep files whose entry links to no site.")
    ] = False,
    store: Annotated[str | None, typer.Option(help="Look only in this store. Without it, every store.")] = None,
    sort: Annotated[
        FileSort,
        typer.Option(
            metavar="<sort>",
            help="What to order them by: path, name, modified, size, or type. Paths, names, and types go from A. "
            "The rest start with the newest or the largest.",
        ),
    ] = "path",
    descending: Annotated[
        bool | None,
        typer.Option(
            "--descending/--ascending",
            help="Which way to order them. Without either, the way the sort starts.",
            show_default=False,
        ),
    ] = None,
    limit: Annotated[int, typer.Option(help="How many to list at once.")] = 100,
    after: Annotated[str | None, typer.Option(help="Carry on from the page that printed this.")] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """List the files whose path matches a glob pattern, in the order of their paths unless sorted otherwise.

    * matches within a name, ** any number of folders, and the case doesn't matter. Quote the pattern, so the shell leaves it alone.
    """
    with _reported():
        listing = lib.glob_files(
            pattern,
            file_tag,
            tag,
            "any" if any_ else "all",
            min_rating,
            site,
            without_tags,
            without_site,
            store,
            sort,
            descending,
            limit,
            after,
        )
    if json:
        typer.echo(listing.model_dump_json(indent=2))
        return
    if not listing.total:
        typer.echo("No file matches.")
        return
    for file in listing.files:
        typer.echo(_describe_file(file, sort))
    shown = f"{len(listing.files)} of {_counted(listing.total, 'file', 'files')}."
    typer.echo(f"{shown} For the next page: --after {listing.after}" if listing.after else shown)


@app.command()
def rebuild_index(
    store: Annotated[
        str | None, typer.Option(help="Read only this store again. Without it, every store that is available.")
    ] = None,
) -> None:
    """Read the stores into the index again from their files.

    The index keeps up with what the commands change. Run this after changing files in an entry by hand, to list and glob them right away.
    """
    with _reported():
        lib.rebuild_index(store)
    typer.echo("Rebuilt the index.")


@app.command()
def list_processors(json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False) -> None:
    """List the processors: scripts that add or fill in references, given a few things to go on.

    A processor is a folder with a processor.json, in processors in the configuration folder, or in .processors in a store, which makes it that store's. Each is listed with its parameters, what they take, and their defaults.
    """
    with _reported():
        processors = lib.list_processors()
    if json:
        typer.echo(PROCESSORS.dump_json(processors, indent=2).decode())
    elif processors:
        for processor in processors:
            typer.echo(_describe_processor(processor))
    else:
        typer.echo("There are no processors.")


@app.command()
def set_default_processor(
    name: Annotated[str, typer.Argument(help="The processor's name.")],
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Make a processor the default on this machine, which is the one the app offers first."""
    with _reported():
        processor = lib.set_default_processor(name)
    typer.echo(processor.model_dump_json(indent=2) if json else _describe_processor(processor))


@app.command()
def set_processor_defaults(
    name: Annotated[str, typer.Argument(help="The processor's name.")],
    set_: Annotated[
        list[str] | None,
        typer.Option(
            "--set",
            metavar="<parameter>=<value>",
            help="A default to save, such as tag=game. Repeat it for each one.",
            show_default=False,
        ),
    ] = None,
    clear: Annotated[
        list[str] | None,
        typer.Option(
            metavar="<parameter>",
            help="A parameter to put back to the processor's own default. Repeat it for each one.",
            show_default=False,
        ),
    ] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Save defaults for a processor's parameters on this machine, which a run uses for those it isn't given."""
    defaults: dict[str, str | bool | None] = dict(_given(set_, "--set"))
    for parameter in clear or []:
        if parameter in defaults:
            raise typer.BadParameter(f"{parameter} can't be both set and cleared.", param_hint="--clear")
        defaults[parameter] = None
    if not defaults:
        raise typer.BadParameter("Give a default to save, or one to clear.", param_hint="--set")
    with _reported():
        processor = lib.set_processor_defaults(name, defaults)
    typer.echo(processor.model_dump_json(indent=2) if json else _describe_processor(processor))


@app.command()
def run_processor(
    name: Annotated[str, typer.Argument(help="The processor's name.")],
    param: Annotated[
        list[str] | None,
        typer.Option(
            metavar="<parameter>=<value>",
            help="A parameter, such as tag=game. @ and a file's path reads the value from the file, and - from stdin. "
            "Repeat it for each one.",
            show_default=False,
        ),
    ] = None,
    timeout_seconds: Annotated[
        int | None, typer.Option(help="How long it may run before it is stopped. Without it, the processor's own.")
    ] = None,
    wait: Annotated[
        bool,
        typer.Option(
            "--wait/--no-wait", help="Print what it prints and wait for it to end, or print the run and return."
        ),
    ] = True,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Run a processor. The run goes on in a process of its own, even after this command ends.

    It prints what the processor prints as it goes, and exits with 0 once it is done, or 1 when it failed or was stopped. Ctrl+C stops following it and leaves it going. With --json, it prints the run once it ends instead.
    """
    given: dict[str, str | bool] = dict(_given(param, "--param"))
    with _reported():
        run = lib.run_processor(name, given, timeout_seconds)
        if wait and run.status == "running":
            if not json:
                typer.echo(f"Started run {run.id}. Ctrl+C stops following it, and leaves it going.")
            try:
                run = _follow(run, not json)
            except KeyboardInterrupt:
                typer.echo(
                    f"\nStopped following run {run.id}, which goes on. stop-processor-run {run.id} stops it.", err=True
                )
                raise typer.Exit(1) from None
    if json:
        typer.echo(run.model_dump_json(indent=2))
    elif wait:
        typer.echo(_describe_outcome(run))
    else:
        typer.echo(_describe_run(run))
    if run.status not in ("done", "running"):
        raise typer.Exit(1)


@app.command()
def list_processor_runs(
    limit: Annotated[int, typer.Option(help="How many to list.")] = 20,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """List the newest runs of processors, newest first. The last 50 are kept."""
    with _reported():
        runs = lib.list_processor_runs(limit)
    if json:
        typer.echo(RUNS.dump_json(runs, indent=2).decode())
    elif runs:
        for run in runs:
            typer.echo(_describe_run_line(run))
    else:
        typer.echo("No processor has run yet.")


@app.command()
def get_processor_run(
    run: Annotated[str, typer.Argument(help=RUN_HELP)],
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Show a run of a processor: how it is going, the entries it added or changed, and what it was given."""
    with _reported():
        found = lib.get_processor_run(run)
    typer.echo(found.model_dump_json(indent=2) if json else _describe_run(found))


@app.command()
def read_processor_run_log(
    run: Annotated[str, typer.Argument(help=RUN_HELP)],
    after: Annotated[
        int | None,
        typer.Option(help="Print only what was printed after this, which the last line says. Without it, the end."),
    ] = None,
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Print what a run of a processor printed: the end of it, or what came after --after."""
    with _reported():
        log = lib.read_processor_run_log(run, after)
    if json:
        typer.echo(log.model_dump_json(indent=2))
        return
    if log.text:
        typer.echo(log.text, nl=not log.text.endswith("\n"))
    typer.echo(f"For what it prints next: --after {log.after}")


@app.command()
def stop_processor_run(
    run: Annotated[str, typer.Argument(help=RUN_HELP)],
    json: Annotated[bool, typer.Option("--json", help=JSON_HELP)] = False,
) -> None:
    """Stop a run of a processor, and everything it started. One that has ended is shown as it is."""
    with _reported():
        stopped = lib.stop_processor_run(run)
    typer.echo(stopped.model_dump_json(indent=2) if json else _describe_run(stopped))


@app.command()
def skill() -> None:
    """Print the tool's skill, which tells an agent how to use it."""
    typer.echo(lib.skill())


@app.command("app")
def app_(
    port: Annotated[int | None, typer.Option(help="The port to bind; a free one is chosen when omitted.")] = None,
    lan: Annotated[
        bool, typer.Option("--lan", help="Let devices on the local network open it too, with the key in its URL.")
    ] = False,
) -> None:
    """Serve the app in a browser page on this machine and print its URL.

    With --lan it also prints the URL other devices on the local network open. Keeps serving until Ctrl+C.
    """
    app_server = lib.app_server()
    with _reported():
        served = app_server.open(port, lan)
    typer.echo(served.url)
    if lan:
        typer.echo(served.lan_url or "No local network was found, so only this machine can open it.")
    with contextlib.suppress(KeyboardInterrupt):
        while True:
            time.sleep(1)
    app_server.close()


def main() -> None:
    """Runs the command line."""
    # Windows gives a pipe its code page rather than UTF-8, and printing a character the code page lacks, such as an
    # emoji, would fail.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    # Click expands wildcards in arguments on Windows, which would turn a glob pattern into the files it matches here.
    app(windows_expand_args=False)
