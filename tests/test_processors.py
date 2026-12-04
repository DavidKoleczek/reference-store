"""Processors: what their `processor.json` says, checking what a run is given, and running them, from the CLI."""

import json
from pathlib import Path
import sys
import time
from typing import Any

import pytest
from typer.testing import CliRunner

from reference_store import lib
from reference_store.capabilities.run_processors import parameters
from reference_store.cli import app
from reference_store.models import Processor, ReferenceStoreError

runner = CliRunner()

LINKS = {"name": "links", "type": "text", "label": "Links", "required": True}
FORMAT = {
    "name": "format",
    "type": "choice",
    "choices": [{"value": "html", "label": "A web page"}, "markdown"],
    "default": "html",
}
CHECKED = {
    "store": True,
    "parameters": [
        LINKS,
        FORMAT,
        {"name": "images", "type": "boolean", "when": {"format": "html"}},
        {"name": "mode", "type": "choice", "choices": ["a", "b", "c"]},
        {"name": "extra", "type": "string", "when": {"mode": ["a", "b"]}},
    ],
}
# Adds an entry for each line of `links`, and tags an entry that was there before, through the tool on PATH.
FILL = """
import json, subprocess, sys
given = json.load(sys.stdin)
parameters = given["parameters"]
print(f"{given['processor']} of {given['folder']} into {parameters['store']}")
def tool(*arguments):
    subprocess.run(["reference-store", *arguments, "--store", parameters["store"]], check=True, capture_output=True)
for name in parameters["links"].split():
    tool("add-entry", name, "--tag", parameters["tag"])
    print(f"added {name}")
tool("update-entry", "known", "--add-tag", "seen")
open(given["work_folder"] + "/scratch.txt", "w").write("left behind")
"""
OOPS = """
import sys
print("Looking at the links.")
print("The links can't be read.", file=sys.stderr)
sys.exit(3)
"""
# Starts a process that adds to a file every tenth of a second, then waits.
SLOW = """
import subprocess, sys, time
ticking = "import sys, time\\nwhile True:\\n    open(sys.argv[1], 'a').write('.')\\n    time.sleep(0.1)"
subprocess.Popen([sys.executable, "-c", ticking, sys.argv[1]])
print("counting", flush=True)
time.sleep(60)
"""


def processor(folder: Path, manifest: dict[str, Any], script: str = "", *arguments: str) -> None:
    folder.mkdir(parents=True)
    if script:
        (folder / "run.py").write_text(script, encoding="utf-8")
        manifest = {"command": [sys.executable, "run.py", *arguments], **manifest}
    (folder / "processor.json").write_text(json.dumps(manifest), encoding="utf-8")


def named(name: str) -> Processor:
    return next(each for each in lib.list_processors() if each.name == name)


def run(*args: str) -> Any:
    result = runner.invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def refused(*args: str) -> str:
    result = runner.invoke(app, list(args))
    assert (result.exit_code, bool(result.stderr)) == (1, True), result.output
    return result.stderr


@pytest.fixture
def home(workspace: Path) -> Path:
    lib.add_store("main", str(workspace / "main"))
    return workspace.parent / "home"


def test_a_run_is_given_each_parameter_that_counts_at_its_default_or_as_given(home: Path) -> None:
    processor(home / "processors" / "fill", {"command": ["fill"], **CHECKED})
    fill = named("fill")
    assert [(choice.value, choice.label) for choice in fill.parameters[1].choices] == [
        ("html", "A web page"),
        ("markdown", "markdown"),
    ]
    store = fill.parameters[-1]
    assert (store.name, store.type, [choice.value for choice in store.choices], store.default) == (
        "store",
        "store",
        ["main"],
        "main",
    )
    assert parameters.checked(fill, {"links": "a"}) == {
        "links": "a",
        "store": "main",
        "format": "html",
        "images": False,
        "mode": "a",
        "extra": "",
    }
    given = parameters.checked(fill, {"links": "a", "format": "markdown", "mode": "c", "store": "MAIN"})
    assert given == {"links": "a", "store": "main", "format": "markdown", "mode": "c"}
    assert parameters.checked(fill, {"links": "a", "images": "yes", "mode": "b", "extra": "x"})["images"] is True

    refusals: list[tuple[dict[str, str | bool], str]] = [
        ({}, "fill needs links"),
        ({"links": "  \n"}, "fill needs links"),
        ({"links": "a", "colour": "red"}, "has no parameter colour"),
        ({"links": "a", "format": "pdf"}, "format is html or markdown, not 'pdf'"),
        ({"links": "a", "format": "markdown", "images": True}, "images counts only when format is html"),
        ({"links": "a", "mode": "c", "extra": "x"}, "extra counts only when mode is a or b, and mode is c"),
        ({"links": "a", "images": "maybe"}, "images is true or false, not 'maybe'"),
        ({"links": "a", "extra": "two\nlines"}, "extra is one line"),
        ({"links": True}, "links is text, not true"),
        ({"links": "a", "store": "nope"}, "There is no store named nope"),
    ]
    for wrong, reason in refusals:
        with pytest.raises(ReferenceStoreError, match=reason):
            parameters.checked(fill, wrong)

    lib.set_processor_defaults("fill", {"format": "markdown", "mode": "b"})
    fill = named("fill")
    assert (fill.parameters[1].default, fill.parameters[1].own_default) == ("markdown", "html")
    assert "images" not in parameters.checked(fill, {"links": "a"})
    unsaved: list[tuple[dict[str, str | bool | None], str]] = [
        ({"links": "a"}, "links is required"),
        ({"format": "pdf"}, "not 'pdf'"),
        ({"colour": "red"}, "has no parameter colour"),
    ]
    for wrong, reason in unsaved:
        with pytest.raises(ReferenceStoreError, match=reason):
            lib.set_processor_defaults("fill", wrong)

    # A saved default that no longer fits the processor is left out.
    config = json.loads((home / "config.json").read_text(encoding="utf-8"))
    config["processors"]["fill"]["format"] = "pdf"
    (home / "config.json").write_text(json.dumps(config), encoding="utf-8")
    assert parameters.checked(named("fill"), {"links": "a"})["format"] == "html"
    lib.set_processor_defaults("fill", {"format": None, "mode": None})
    assert json.loads((home / "config.json").read_text(encoding="utf-8"))["processors"] == {}


def test_a_processor_that_asks_for_a_store_is_offered_those_that_can_be_changed_in_the_order_they_are_searched(
    home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib.add_store("spare", str(workspace / "spare"))
    lib.add_store("away", str(workspace / "away"))
    (workspace / "away").rename(workspace / "gone")
    processor(home / "processors" / "fill", {"command": ["fill"], "store": True})
    processor(workspace / "spare" / ".processors" / "own", {"command": ["own"], "store": True})
    processor(home / "processors" / "plain", {"command": ["plain"]})

    def offered(name: str) -> tuple[list[str], str | bool | None]:
        store = named(name).parameters[-1]
        assert (store.name, store.type) == ("store", "store")
        return [choice.value for choice in store.choices], store.default

    assert offered("fill") == (["main", "spare"], "main")
    assert offered("own") == (["main", "spare"], "spare")
    assert named("plain").parameters == []
    lib.set_store_priority("spare", 1)
    assert offered("fill") == (["spare", "main"], "main")
    project = workspace / "game"
    (project / ".reference-store").mkdir(parents=True)
    monkeypatch.chdir(project)
    assert offered("fill") == (["game", "spare", "main"], "game")
    monkeypatch.chdir(workspace)

    lib.set_processor_defaults("fill", {"store": "SPARE"})
    assert offered("fill") == (["spare", "main"], "spare")
    lib.remove_store("spare")
    assert offered("fill") == (["main"], "main")
    with pytest.raises(ReferenceStoreError, match="no store named spare"):
        lib.run_processor("fill", {"store": "spare"})


@pytest.mark.parametrize(
    ("parameters_json", "mistake"),
    [
        ([{"name": "count", "type": "number"}], "parameters.0.type"),
        ([{"name": "where", "type": "store"}], "parameters.0.type"),
        ([{"name": "store", "type": "string"}], 'Ask for it with "store": true instead'),
        ([{"name": "links", "type": "text", "requried": True}], "parameters.0.requried"),
        ([{"name": "pick", "type": "choice"}], "pick is a choice with nothing to choose"),
        ([{"name": "pick", "type": "choice", "choices": ["a", "a"]}], "has the same choice twice"),
        ([{**FORMAT, "default": "pdf"}], "The default of format, 'pdf', isn't html or markdown"),
        ([{**LINKS, "default": "x"}], "links is required, so it is given every time and can't have a default"),
        ([{"name": "on", "type": "boolean", "required": True}], "on is true or false"),
        ([{"name": "tag", "type": "string", "choices": ["a"]}], "only a choice has them"),
        ([LINKS, LINKS], "There are two parameters named links"),
        ([{"name": "two words", "type": "text"}], "can't be the name of a parameter"),
        ([{"name": "images", "type": "boolean", "when": {"format": "html"}}], "no other parameter format"),
        ([FORMAT, {"name": "images", "type": "boolean", "when": {"format": "pdf"}}], "format can only be html"),
        (
            [
                FORMAT,
                {**LINKS, "required": False, "when": {"format": "html"}},
                {"name": "x", "type": "text", "when": {"links": "a"}},
            ],
            "one step too many",
        ),
    ],
)
def test_a_processor_json_with_a_mistake_is_listed_with_it_and_cant_be_run(
    home: Path, parameters_json: list[Any], mistake: str
) -> None:
    processor(home / "processors" / "broken", {"command": ["broken"], "parameters": parameters_json})
    broken = named("broken")
    assert broken.error is not None
    assert mistake in broken.error
    assert broken.parameters == []
    assert not broken.default
    with pytest.raises(ReferenceStoreError, match="broken can't be run"):
        lib.run_processor("broken")


def test_processors_run_in_processes_of_their_own_and_their_runs_are_followed(home: Path, workspace: Path) -> None:
    lib.add_entry("known", store="main")
    tag = {"name": "tag", "type": "string", "default": "game"}
    processor(home / "processors" / "fill", {"description": "The global one.", "parameters": [LINKS, tag]}, FILL)
    processor(home / "processors" / "oops", {}, OOPS)
    ticks = workspace / "ticks.txt"
    processor(home / "processors" / "slow", {"timeout_seconds": 120}, SLOW, str(ticks))
    processor(home / "processors" / "broken", {"command": []})
    store_folder = workspace / "main" / ".processors" / "fill"
    store_tag = {**tag, "default": "puzzle"}
    store_fill = {"description": "Main's own.", "store": True, "parameters": [LINKS, store_tag]}
    processor(store_folder, store_fill, FILL)

    listed = run("list-processors")
    assert [(each["name"], each["store"], each["default"]) for each in listed] == [
        ("broken", None, False),
        ("fill", "main", True),
        ("oops", None, False),
        ("slow", None, False),
    ]
    assert "command" in listed[0]["error"]
    assert run("set-default-processor", "slow")["default"]
    assert run("set-processor-defaults", "fill", "--set", "tag=co-op")["parameters"][1]["default"] == "co-op"
    assert "can't be run" in refused("set-default-processor", "broken")

    links = workspace / "links.txt"
    links.write_text("game-1\ngame-2\n", encoding="utf-8")
    result = runner.invoke(app, ["run-processor", "fill", "--param", f"links=@{links}"])
    assert result.exit_code == 0, result.output
    assert f"fill of {store_folder} into main\nadded game-1\nadded game-2\n" in result.stdout
    assert result.stdout.endswith("fill is done: 2 added, 1 changed.\n")
    assert sorted(entry["tags"][0] for entry in run("list-entries", "--tag", "co-op")["entries"]) == ["co-op"] * 2
    filled = run("list-processor-runs")[0]
    assert (filled["processor"], filled["status"], filled["parameters"]["store"]) == ("fill", "done", "main")
    assert [(entry["name"], entry["added"]) for entry in filled["entries"]] == [
        ("game-1", True),
        ("game-2", True),
        ("known", False),
    ]
    runs = home / "runs"
    assert not (runs / filled["id"] / "work").exists()
    lib.delete_entry("game-2", store="main")
    assert [entry["name"] for entry in run("get-processor-run", filled["id"])["entries"]] == ["game-1", "known"]
    whole = run("read-processor-run-log", filled["id"])
    rest = run("read-processor-run-log", filled["id"], "--after", "8")
    assert (whole["text"][8:], rest["after"]) == (rest["text"], whole["after"])

    result = runner.invoke(app, ["run-processor", "oops"])
    assert result.exit_code == 1
    assert result.stdout.endswith("oops failed: It exited with 3: The links can't be read.\n")
    assert "fill needs links" in refused("run-processor", "fill")
    assert "There is no processor named nope" in refused("run-processor", "nope")

    slow = run("run-processor", "slow", "--no-wait")
    assert slow["status"] == "running"
    deadline = time.monotonic() + 60
    while not ticks.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    stopped = run("stop-processor-run", slow["id"])
    assert (stopped["status"], stopped["error"]) == ("stopped", None)
    # What the command started is gone too.
    time.sleep(0.5)
    size = ticks.stat().st_size
    time.sleep(0.5)
    assert ticks.stat().st_size == size
    assert run("stop-processor-run", slow["id"])["status"] == "stopped"

    over = runner.invoke(app, ["run-processor", "slow", "--timeout-seconds", "2", "--json"])
    assert over.exit_code == 1
    assert json.loads(over.stdout)["error"] == "It ran over its timeout of 2 seconds, so it was stopped."
    assert [each["status"] for each in run("list-processor-runs", "--limit", "3")] == ["failed", "stopped", "failed"]
    assert not any((folder / "work").exists() for folder in runs.iterdir())

    # A run whose process is gone without saying how it went, as after a restart, has failed.
    record = json.loads((runs / slow["id"] / "run.json").read_text(encoding="utf-8"))
    record.update(status="running", ended=None)
    (runs / slow["id"] / "run.json").write_text(json.dumps(record), encoding="utf-8")
    gone = run("get-processor-run", slow["id"])
    assert (gone["status"], gone["error"][:31]) == ("failed", "The run's process ended without")
    assert "isn't the id of a run" in refused("get-processor-run", "../home")
