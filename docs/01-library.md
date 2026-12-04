# Library Reference

Everything Reference Store does is in `reference_store.lib`. The CLI and the app are thin wrappers over it.

Any function can be called from several processes at once, such as agents working side by side.

## Stores

A store is a place that holds entries: a directory, or a GitHub repository. Stores are registered on each machine, and one of them is the default.

```python
class Store(BaseModel):
    name: str
    kind: Literal["directory", "github"]
    location: str
    path: Path  # where its files are on this machine
    default: bool
    priority_order: int  # 1 is the highest, and 0 is the project's store
    available: bool  # False when it can't be reached, such as a NAS that is offline
    push: bool  # its changes are committed and pushed to GitHub
    read_only: bool  # a clone of a repository that isn't pushed to, which can't be changed
    synced: datetime | None  # when it last synced with GitHub
    sync_error: str | None  # what went wrong the last time it synced, if it did
```

A project can have its own store: a `.reference-store` folder in the project.
It is found by looking in the current directory and then in each folder above it, so inside the project it is used without being registered.
It is named after the project's folder, and comes before every other store.
To use it from anywhere else, such as the app, register the same folder with `add_store`. It then goes by the name it was registered with, and inside the project it still comes first.

Most functions take an optional `store`. Without it:

- `add_entry` writes to the project's store when there is one, and to the default store otherwise.
- Anything that lists, greps, or globs covers every store.
- Anything that takes an entry's name uses the store with the highest priority that has that name.

A store that is not available is skipped. Naming it in `store` raises.

### Stores on GitHub

A store can be kept in a GitHub repository, in one of two ways. Which one is said when the store is added, with `push`.

- Pushed: the repository is nothing but a store, shared by every device that adds it. The library commits each change and pushes it, and pulls what the other devices pushed. It does this in the background, so no call waits for the network, and what is changed offline goes up later.
- Not pushed: the repository is cloned to be read, and can't be changed. This is for a project's repository, where the store is the `.reference-store` folder beside the code. Only that folder is downloaded.

A pushed store is a quick way to share a small store between devices. It is not for everything:

- Big files don't belong in one. GitHub refuses a file over 100 MB, and recommends a repository stay under 1 GB. A deleted file stays in the repository's history, so the repository only grows.
- Neither do rapid changes. Each sync is a commit and a push that takes a few seconds, and two devices changing the same thing at once are merged by rule, not by anyone looking.
- For a large store, or one with video and other heavy media, use a folder on a drive, a NAS, or OneDrive. [`move_entry`](#move_entry) takes an entry from one store to another.

The library never commits to a project's repository. Where the project is checked out, register its folder as a store. The library writes the files, and they wait there to be committed with the code.

`git` has to be installed and signed in to GitHub. The library keeps no token.

- A clone made from a URL is in `stores/` in the [configuration](#configuration) folder, so its files have real paths like any other store's.
- A folder that is already a clone of the repository can be added with `push` too, which keeps a pushed store on a drive of your choosing.
- A store syncs after every change to it, and when it is read and hasn't synced in 3 hours or its last sync failed. [`sync_store`](#sync_store) syncs it now.
- Files added by hand in a pushed store's folder are pushed with the next sync.
- When two devices changed the same entry, both changes are kept. A field both changed, or a file both changed, is the one changed later. The repository's history has both.
- GitHub refuses files over 100 MB, so adding or moving one into a pushed store is refused with an error that names the file. Put it in a store that isn't pushed.
- A file like that added by hand is left out of what is pushed, and so is a folder that is a git repository of its own. `sync_store` lists them.

### `add_store`

```python
def add_store(name: str, location: str, default: bool = False, push: bool = False) -> Store
```

Registers a store on this machine. The first store added is the default, and a new store gets the lowest priority.

- `location`: a directory path or a GitHub repository URL. An empty or missing directory becomes a new store, and one that already holds a store is connected as it is. A directory with other things in it becomes a store too, and they are left alone. A project's folder, one with a `.reference-store` in it, registers that store.
- `push`: commit the store's changes and push them to GitHub, as [Stores on GitHub](#stores-on-github) says. It takes a GitHub URL, or a folder that is a clone of the repository. The repository has to be one you can push to, and nothing but a store. One that holds no store yet is made one. Without `push`, a GitHub URL has to hold a store already: at its top, or in a `.reference-store` folder.

### `list_stores`

```python
def list_stores() -> list[Store]
```

Returns the stores in priority order.

### `set_default_store`

```python
def set_default_store(name: str) -> Store
```

Makes a registered store the default.

### `set_store_priority`

```python
def set_store_priority(name: str, priority_order: int) -> list[Store]
```

Gives a store a place in the order, from 1 to the number of stores, and returns every store. The others shift to make room.

### `remove_store`

```python
def remove_store(name: str) -> None
```

Unregisters a store. Nothing in a folder is deleted. When it was the default, the store with the highest priority left becomes the default.

The clone of a store added by its GitHub URL is deleted, since the repository has what was in it. A pushed store with changes that aren't on GitHub yet raises instead.

### `sync_store`

```python
def sync_store(store: str | None = None) -> list[StoreSync]


class StoreSync(BaseModel):
    store: str
    pulled: int  # commits that came from GitHub
    pushed: int  # commits that went to it
    left_out: list[str]  # what is in the store but can't be pushed
    error: str | None  # None when it worked
```

Syncs a store with GitHub now, or every store kept there. Stores sync by themselves, so this is only for not waiting, or for seeing why a sync failed.
A sync that fails says why in `error`, and nothing is raised.

## Entries

An entry is one reference: a repo, a website, a tweet, or a game with its screenshots and videos.

```python
class EntrySummary(BaseModel):
    id: str  # stays the same when the entry is renamed or moved
    name: str
    title: str | None  # shown in place of the name
    store: str
    description: str
    url: str | None
    tags: list[str]
    notes: str
    rating: int | None  # 1 to 5, where 5 is the best
    preview: Preview | None
    file_count: int
    size: int  # of all its files, in bytes
    source_published_at: datetime | None  # when the reference itself was first published, as far as is known
    created: datetime
    updated: datetime


class Entry(EntrySummary):
    folder: Path  # where its files are on this machine
    files: list[EntryFile]


class EntryFile(BaseModel):
    path: str  # inside the entry, such as screenshots/menu.png
    full_path: Path  # on this machine
    size: int
    modified: datetime
    description: str
    notes: str
    tags: list[str]


class Preview(BaseModel):
    path: Path  # the image on this machine
    url: str | None  # where the image came from
```

- `name` is unique in its store, and is the name of the entry's folder. [Names and paths](#names-and-paths) says what it can be.
- `title` is for a title the name can't be, such as one with a colon. Every function still takes the `name`.
- `description` says what the reference is. `notes` is free text for anything else, such as why it was saved. The app shows it as Markdown.
- A tag is any short text, such as `ux` or `Concept Art`. Tags that differ only by case are the same tag.
- `preview` is an image that shows what the entry is about: a PNG, JPEG, WebP, GIF, AVIF, BMP, or SVG.
- `source_published_at` is when the reference itself was first published, as far as is known, and None when that isn't known.
- `created` is when the entry was added, and `updated` when it last changed, renaming and moving included. Times are kept in UTC, and one passed with no time zone is taken as local time.

### `add_entry`

```python
def add_entry(
    name: str,
    title: str | None = None,
    description: str = "",
    url: str | None = None,
    tags: list[str] | None = None,
    notes: str = "",
    rating: int | None = None,
    preview: NewPreview | None = None,
    files: list[NewFile] | None = None,
    created: datetime | None = None,
    source_published_at: datetime | None = None,
    store: str | None = None,
) -> Entry


class NewPreview(BaseModel):
    source: Path | None = None  # an image anywhere on the machine
    file: str | None = None  # or the path of one of the entry's files
    url: str | None = None  # where the image came from
```

Adds an entry with what it is given. It never fetches anything.

- `preview`: a `source` is copied into the entry, and a `file` uses one of the entry's own files.
- `files`: copied in as [`add_files`](#files-in-an-entry) does.
- `created`: pass it to keep the date of a reference that was saved somewhere else before. Without it, now.
- `source_published_at`: when the reference itself was first published, as far as is known.

### `get_entry`

```python
def get_entry(name: str, store: str | None = None) -> Entry
```

Returns an entry and its files, including files put in its folder by hand.

### `list_entries`

```python
def list_entries(
    tags: list[str] | None = None,
    file_tags: list[str] | None = None,
    tag_match: Literal["all", "any"] = "all",
    min_rating: int | None = None,
    sites: list[str] | None = None,
    without_tags: bool = False,
    without_site: bool = False,
    store: str | None = None,
    sort: Literal["name", "created", "updated", "published", "rating", "size", "files", "tags", "store"] = "created",
    descending: bool | None = None,
    limit: int = 100,
    after: str | None = None,
) -> EntryListing


class EntryListing(BaseModel):
    entries: list[EntrySummary]
    total: int  # how many there are in all
    after: str | None  # None on the last page
```

Returns a page of entries.

- `tags`: keeps the entries that have every one.
- `file_tags`: keeps the entries with a file that has every one.
- `tag_match`: with `any`, one of the tags is enough, and a file with one of the file tags.
- `min_rating`: keeps the entries rated that or better.
- `sites`: keeps the entries whose `url` is on one of them. Each is a site, such as `github.com`, or one group on it, such as `github.com/octocat`. See [`list_sites`](#list_sites).
- `without_tags`: keeps the entries with no tags.
- `without_site`: keeps the entries that link to no site, which are the ones `list_sites` doesn't count.
- `sort`: names, tags, and stores go from A, and the rest start with the newest, the best, or the largest. The title counts as the name, and an entry's tags are read as one line of text. `published` is `source_published_at`. Ties go by name, and an entry with no published time, no rating, or no tags comes last.
- `descending`: turns the sort's order around.
- `after`: the `after` of the page before, to get the next one with the same `sort`. It marks the last entry shown, so entries added or removed in between don't make the next page skip or repeat any.

### `update_entry`

```python
def update_entry(
    name: str,
    title: str | NotGiven | None = NOT_GIVEN,
    description: str | NotGiven = NOT_GIVEN,
    url: str | NotGiven | None = NOT_GIVEN,
    notes: str | NotGiven = NOT_GIVEN,
    rating: int | NotGiven | None = NOT_GIVEN,
    preview: NewPreview | NotGiven | None = NOT_GIVEN,
    source_published_at: datetime | NotGiven | None = NOT_GIVEN,
    add_tags: list[str] | None = None,
    remove_tags: list[str] | None = None,
    store: str | None = None,
) -> Entry
```

Changes an entry. A field left out is `NOT_GIVEN` and stays as it is, and None clears `title`, `url`, `rating`, `preview`, or `source_published_at`. A call that changes nothing leaves `updated` as it was.

- `add_tags` and `remove_tags`: tags are added and removed rather than replaced, so two callers tagging the same entry don't undo each other. A tag can't be in both.
- `preview`: as in `add_entry`. One with only a `url` keeps the image and changes where it came from. A copied-in image is deleted once it is no longer the preview.

### `rename_entry`

```python
def rename_entry(name: str, new_name: str, store: str | None = None) -> Entry
```

Renames the entry's folder, even when only the case changes. It is refused when the store already has the new name.

### `move_entry`

```python
def move_entry(name: str, to_store: str, store: str | None = None) -> Entry
```

Moves an entry and its files to another store, under the same name. It is refused when that store already has the name.

### `delete_entry`

```python
def delete_entry(name: str, store: str | None = None) -> None
```

Deletes the entry and its files. When a file in it is open in a program that keeps it from being deleted, nothing is.

### `list_tags`

```python
def list_tags(store: str | None = None) -> list[TagCount]


class TagCount(BaseModel):
    tag: str
    entries: int
    files: int
```

Returns each tag with how many entries and how many files have it, the most used first. Check it before making up a new tag.

### `list_sites`

```python
def list_sites(store: str | None = None) -> list[SiteCount]


class SiteCount(BaseModel):
    site: str  # such as github.com
    entries: int
    groups: list[GroupCount]


class GroupCount(BaseModel):
    group: str  # such as an owner on GitHub, a user on X, or a subreddit
    entries: int
```

Returns each site the entries link to with how many do, the most first. A site is named without `www.`.

On some sites, a link is also in a group, and each group has its count. Out of the box, that is GitHub, GitLab, Codeberg, Hugging Face, X, Bluesky, Reddit, YouTube, itch.io, and GitHub Pages, and `twitter.com` counts as `x.com`. [`sites`](#sites) in the configuration changes or adds to them.

## Files in an entry

An entry can hold any files: a backup of the page, a summary, screenshots, videos. Folders inside the entry organize them.

- A file's `description` says what it is, so a reader knows what a screenshot shows without opening it. `notes` is for anything else, such as what the file is useful for. Both are for a single file, not a folder.
- A file's `tags` work as an entry's do, and say what one file out of many is useful for.

### `add_files`

```python
def add_files(name: str, files: list[NewFile], store: str | None = None) -> Entry


class NewFile(BaseModel):
    source: Path  # a file or a folder anywhere on the machine
    path: str | None = None  # where it goes in the entry
    description: str = ""
    notes: str = ""
    tags: list[str] | None = None
    move: bool = False
```

Copies files and folders into an entry. Everything is checked first, so when one file can't go in, such as one that is already there, none do.

- `source`: a folder is copied with everything in it.
- `path`: without it, the source goes at the top of the entry under its own name. One that ends in `/` is a folder to put it in, under its own name. With `.`, what is in a folder goes at the top instead.
- `tags`: on a folder, every file in it gets them.
- `move`: moves the source into the entry instead of copying it.

```python
add_files(
    "game-1",
    [
        NewFile(
            source=Path("menu.png"),
            path="screenshots/menu.png",
            description="The pause menu.",
            tags=["ux"],
        ),
        NewFile(source=Path("captures"), path="screenshots/captures", tags=["gameplay"]),
    ],
)
```

### `update_file`

```python
def update_file(
    name: str,
    path: str,
    description: str | NotGiven = NOT_GIVEN,
    notes: str | NotGiven = NOT_GIVEN,
    add_tags: list[str] | None = None,
    remove_tags: list[str] | None = None,
    store: str | None = None,
) -> Entry
```

Changes what is said about a file. What is left out stays as it is, as in `update_entry`.

- `path`: a file, or a folder. A folder only takes tags, and changes them on every file in it.

### `rename_file`

```python
def rename_file(name: str, path: str, new_path: str, store: str | None = None) -> Entry
```

Renames a file or a folder, or moves it to another folder in the entry. What was said about it, and the preview, go with it.

A `new_path` that ends in `/` is a folder to move it into, under its own name. A folder it leaves empty is deleted.

### `delete_file`

```python
def delete_file(name: str, path: str, store: str | None = None) -> Entry
```

Deletes a file, or a folder and everything in it, with what was said about them. A folder it leaves empty is deleted too. When the preview was one of them, the entry has none.

## Plain files

A store is plain files:

```text
<store>/
  .store.json
  game-1/
    .entry.json
    .preview.png
    trailer.mp4
    screenshots/
      menu.png
      captures/
        level-1.png
```

What the library keeps for itself starts with a dot, so it is easy to tell from the references and easy for other programs to skip.

- `.store.json` marks the folder as a store. A folder in it is an entry when it has an `.entry.json`.
- `.processors/`, when there is one, has the store's own [processors](#processors).
- `.preview.png`, or `.preview` with another image's extension, is the preview copied in from a `source`. An entry whose preview is one of its own files has none.
- `.entry.json` has everything about the entry but its name, and what was said about its files:

```json
{
  "id": "0d3f6c2e-8a41-4a57-9d0b-5e2c7f1b9a64",
  "title": "Game 1: The First One",
  "description": "A co-op puzzle game.",
  "url": "https://example.com/game-1",
  "tags": ["game", "puzzle"],
  "notes": "Good menus, and a clear tutorial.",
  "rating": 4,
  "preview": {
    "file": ".preview.png",
    "url": "https://example.com/game-1/cover.png"
  },
  "source_published_at": "2025-12-14T16:00:00Z",
  "created": "2026-01-05T18:30:00Z",
  "updated": "2026-01-09T09:12:00Z",
  "files": {
    "screenshots/menu.png": {
      "description": "The pause menu.",
      "notes": "",
      "tags": ["ux"]
    },
    "screenshots/captures/level-1.png": {
      "description": "",
      "notes": "",
      "tags": ["gameplay"]
    }
  }
}
```

`.entry.json` and a copied-in preview are all the library adds to an entry's folder, and they aren't among its files. The folder can be handed to any other program as it is.
Files you put in an entry's folder yourself are its files like any other, and renaming the folder renames the entry. [Large stores](#large-stores) says how soon listings show them.
An `.entry.json` you write yourself only needs what you want to say, even `{}`. The library adds the `id` and the dates the first time it reads it.
One that can't be read, such as one with a typo in its JSON, leaves its entry out of listings, and `get_entry` says what is wrong with it.
A file you rename yourself loses what was said about it, and stops being the preview if it was. `rename_file` keeps both.

## Names and paths

Windows is the strictest about files, so its rules apply on every system. A store made on one works on the others.

- A store's or an entry's name, and each part of a file's path, can't contain `\ / : * ? " < > |` or a control character, end in a dot or a space, or be a name Windows keeps for itself, such as `CON` or `NUL`.
- A store's or an entry's name can't start with a dot, since what the library keeps for itself does.
- Names and paths that differ only by case count as the same.
- A name is at most 64 characters, and a file's path inside its entry at most 150.
- Paths inside an entry are written with `/` on every system.
- Most Windows programs can't open a path longer than 259 characters, and Windows can't make a folder whose path is longer than 247. A call that would make a longer one on the machine is refused, with an error that says what to shorten. Keeping a store in a folder with a short path leaves the most room.

## Search

Two ways to find things: `grep_entries` looks through what entries say and what their files hold, and `glob_files` finds files by their paths.
Both take the same filters as [`list_entries`](#list_entries), and both return pages with a `total` and an `after`, as it does.

### `grep_entries`

```python
def grep_entries(
    pattern: str,
    fields: list[GrepField] | None = None,
    glob: str | None = None,
    ignore_case: bool = False,
    tags: list[str] | None = None,
    file_tags: list[str] | None = None,
    tag_match: Literal["all", "any"] = "all",
    min_rating: int | None = None,
    sites: list[str] | None = None,
    without_tags: bool = False,
    without_site: bool = False,
    store: str | None = None,
    matches_per_entry: int = 5,
    limit: int = 100,
    after: str | None = None,
) -> GrepListing


GrepField = Literal[
    "name",
    "title",
    "description",
    "url",
    "tags",
    "notes",
    "file_descriptions",
    "file_notes",
    "file_tags",
    "file_contents",
]


class GrepMatch(BaseModel):
    field: GrepField
    path: str | None  # the file, for the fields about files
    full_path: Path | None  # the same file on this machine
    line: int | None  # for file_contents, counting from 1
    text: str  # the line or value that matched


class GrepResult(BaseModel):
    entry: EntrySummary
    matches: list[GrepMatch]  # the first matches_per_entry of them
    match_count: int


class GrepListing(BaseModel):
    results: list[GrepResult]
    total: int
    after: str | None  # None on the last page
```

Returns each entry that matches a regular expression, with its first matches, sorted by name as `list_entries` does. An entry with a long saved page counts once, however many of its lines match.

- `fields`: what it looks in. By default, everything. Text is matched a line at a time, and `file_contents` reads the files that are UTF-8 text. A long line is cut to the part around its match.
- `glob`: keeps the fields about files to the files whose paths match, as in `glob_files`. `file_tags` does the same with the files that have them.
- `matches_per_entry`: how many matches each result holds. `match_count` counts them all.
- `limit`: counts entries, not matches.

```python
grep_entries("assist mode", fields=["notes", "file_descriptions"], tags=["game"])
```

### `glob_files`

```python
def glob_files(
    pattern: str,
    file_tags: list[str] | None = None,
    tags: list[str] | None = None,
    tag_match: Literal["all", "any"] = "all",
    min_rating: int | None = None,
    sites: list[str] | None = None,
    without_tags: bool = False,
    without_site: bool = False,
    store: str | None = None,
    sort: Literal["path", "name", "modified", "size", "type"] = "path",
    descending: bool | None = None,
    limit: int = 100,
    after: str | None = None,
) -> FileListing


class FileMatch(EntryFile):
    entry: str
    store: str


class FileListing(BaseModel):
    files: list[FileMatch]
    total: int
    after: str | None  # None on the last page
```

Returns the files whose path matches a pattern, entry by entry in the order of their paths, unless sorted.

- `pattern`: a glob, where `*` matches within a name and `**` any number of folders. It is matched against the file's path starting with the entry's name, whatever the case, so `game-1/**/*.png` is every PNG in one entry and `**/*.md` every Markdown file in all of them.
- `file_tags`: keeps the files that have every tag, or one of them with `tag_match="any"`. The other filters are about the files' entries.
- `sort`: `name` is the file's name without its folders, `modified` when the file last changed, and `type` the end of its name, such as `.png`. Paths, names, and types go from A, and the rest start with the newest or the largest. Ties go in the order of the paths.
- `descending`: turns the sort's order around.

```python
glob_files("game-1/screenshots/**/*.png")
glob_files("**/*.png", file_tags=["ux"])
glob_files("**", sort="modified", limit=20)
```

## Large stores

Listing, grep, and glob return a page at a time, so a caller never has to hold a whole store.
A page of `list_entries` or `glob_files` from a store of ten thousand entries takes a fraction of a second.
For that, the library keeps an index of what the stores hold, in `index/` beside the [configuration](#configuration), and listing, grep, and glob read it.
The stores' files are still what counts. The index is made from them, and can be deleted at any time.
After an update that changes what the index keeps, the first read makes it again.
The first read of a store makes its part of the index, which takes a few seconds for ten thousand entries.

How soon a change shows in listing, grep, and glob depends on what made it:

- A change the library makes shows at once.
- An entry added, renamed, or removed any other way, such as by hand or by a folder that syncs, shows at once too.
- A file added to an entry, changed, or removed any other way shows after the store's daily check, and so does an `.entry.json` edited by hand. A read starts the check when the last one is a day old, and doesn't wait for it.
- `get_entry` always reads the files, and what it finds shows from then on.
- `rebuild_index` makes everything show right away.

`grep_entries` looks at every entry, so it takes longer the more the stores hold. Over `file_contents` it reads the files too.

### `rebuild_index`

```python
def rebuild_index(store: str | None = None) -> None
```

Reads a store into the index again from its files, or every store that is available. Run it after changing files in an entry by hand, to list them right away.

## Processors

A processor is a script that adds or fills in references, given a few things to go on, such as a box of links. It can be in any language, and it saves what it finds through the tool, as an agent does. None are built in.
A processor runs as you, with everything you can reach, so only keep ones you trust.
With a processor, the app's Add opens on the default one, with adding by hand beside it, and Runs lists the runs and follows their logs.
A processor is a folder named after it, with a `processor.json` and whatever its command needs, in one of two places:

- `processors/` in the [configuration](#configuration) folder, which makes it global.
- `.processors/` in a store, which makes it that store's, so it goes wherever the store goes. A store's comes before a global one of the same name. Read-only stores do not allow processors.

```text
%APPDATA%\reference-store\
  processors\
    web-page\
      processor.json
      web_page.py
```

`processor.json` says how to run it and what it takes as input:

```json
{
  "description": "Saves a copy of the page at each link as an entry.",
  "command": ["uv", "run", "--script", "web_page.py"],
  "timeout_seconds": 600,
  "store": true,
  "parameters": [
    {"name": "links", "type": "text", "label": "Links", "help": "One link on each line.", "required": true},
    {"name": "tag", "type": "string", "label": "Tag", "default": "web"},
    {"name": "format", "type": "choice", "label": "Save", "choices": [{"value": "html", "label": "The page"}, {"value": "text", "label": "Its text"}], "default": "html"},
    {"name": "scripts", "type": "boolean", "label": "Keep its scripts", "default": false, "when": {"format": "html"}}
  ]
}
```

Args:
- `command`: the program and its arguments. The program is found on `PATH` as a terminal finds it, so a `.exe` or a `.cmd` works. One given as a path is found from the processor's folder.
- `timeout_seconds`: how long a run may go before it is stopped and failed. Default 600.
- `store`: with `true`, the run is given a store to save to, as a last parameter named `store`. Its choices are the stores that can be changed, in the order the tool searches them, and it defaults to the processor's own store, or else the one `add_entry` would put an entry in.
- `parameters`: what a run is given. Each has:
  - `name`, and a `type`: `text` for several lines, `string` for one line, `choice`, or `boolean`. `store` is taken.
  - `label` and `help`, which the app shows. Without a label, the name.
  - `required`
  - `default`
  - `choices`: for a choice, each a value, or a value with a label to show for it.
  - `when`: it only counts while another parameter has that value, or one of a list of values. The other one can't have a `when` of its own. A parameter that doesn't count isn't given to the run, and can't be.

A processor whose `processor.json` has a mistake is listed with what it is in `error`, and can't be run.

```python
class Processor(BaseModel):
    name: str
    store: str | None  # the store it is kept in, or None for a global one
    folder: Path
    default: bool  # the one to offer first
    description: str
    command: list[str]
    timeout_seconds: int
    parameters: list[ProcessorParameter]
    error: str | None  # what is wrong with its processor.json, when it can't be run


class ProcessorParameter(BaseModel):
    name: str
    type: Literal["text", "string", "choice", "boolean", "store"]  # store for the one `"store": true` adds
    label: str
    help: str
    required: bool
    choices: list[ProcessorChoice]
    default: str | bool | None  # what it is when it isn't given: the one saved on this machine, or the processor's
    own_default: str | bool | None  # the processor's own
    when: dict[str, str | bool | list[str]] | None


class ProcessorChoice(BaseModel):
    value: str
    label: str
```

### `list_processors`

```python
def list_processors() -> list[Processor]
```

Returns each processor once: the global ones by name, then each store's in priority order.

### `set_default_processor`

```python
def set_default_processor(name: str) -> Processor
```

Makes a processor the default on this machine, which is the one the app offers first. Until one is set, the first that can be run is.

### `set_processor_defaults`

```python
def set_processor_defaults(name: str, defaults: dict[str, str | bool | None]) -> Processor
```

Saves defaults for a processor's parameters on this machine, by name, such as `{"tag": "articles"}`. A run uses them for the parameters it isn't given. None puts one back to the processor's own.

- A required parameter is given every time, so it has none.
- One saved that no longer fits the processor, such as a choice it no longer has, is left out.

### `run_processor`

```python
def run_processor(
    name: str, parameters: dict[str, str | bool] | None = None, timeout_seconds: int | None = None
) -> ProcessorRun


class ProcessorRun(BaseModel):
    id: str
    processor: str
    parameters: dict[str, str | bool]  # what it was given, with the defaults filled in
    status: Literal["running", "done", "failed", "stopped"]
    error: str | None  # why it failed
    started: datetime
    ended: datetime | None
    entries: list[RunEntry]  # what it added or changed that is still there, in the order it did
    log: Path  # what it printed


class RunEntry(BaseModel):
    store: str
    name: str
    added: bool  # False for one that was there before the run
```

Starts a processor and returns as soon as it is going. Everything is checked first: the parameters, the stores they name, and the command.

- `parameters`: by name. A boolean also takes `"true"` or `"false"`.
- `timeout_seconds`: without it, the processor's own.

A run goes on in a process of its own, so it outlives whatever started it, and the app shows one started from the CLI. Its record is in `runs/` in the [configuration](#configuration) folder, and the last 50 are kept. A run whose process is gone without saying how it went, such as after a restart, has failed.

### `list_processor_runs`

```python
def list_processor_runs(limit: int = 20) -> list[ProcessorRun]
```

Returns the newest runs, newest first.

### `get_processor_run`

```python
def get_processor_run(run: str) -> ProcessorRun
```

Returns a run as it is now.

### `read_processor_run_log`

```python
def read_processor_run_log(run: str, after: int | None = None) -> ProcessorRunLog


class ProcessorRunLog(BaseModel):
    text: str
    after: int  # pass it back to get what was printed since
```

Returns what a run printed, stdout and stderr together. Without `after`, the end of it, up to 64 KB.

### `stop_processor_run`

```python
def stop_processor_run(run: str) -> ProcessorRun
```

Stops a run, and every process its command started, and returns it. One that has ended is returned as it is.

### Writing a processor

A run:

1. Starts the command from the processor's own folder, so it can name its script by its file name. It never runs from inside an entry, since an entry can hold a copy of someone else's project, and uv and other tools read settings from the folder they run in.
1. Gives it one JSON object on stdin, UTF-8:

   ```json
   {
     "run": "20261203-091455-3f2a",
     "processor": "web-page",
     "folder": "C:\\Users\\me\\AppData\\Roaming\\reference-store\\processors\\web-page",
     "work_folder": "C:\\Users\\me\\AppData\\Roaming\\reference-store\\runs\\20261203-091455-3f2a\\work",
     "parameters": {"links": "https://example.com/game-1\n", "store": "main", "tag": "web", "format": "html", "scripts": false},
     "stores": [{"name": "main", "path": "D:\\references", "default": true}]
   }
   ```

1. Sets `REFERENCE_STORE_HOME` to the configuration it was started with, `REFERENCE_STORE_RUN` to the run, and `PYTHONUTF8=1` and `PYTHONUNBUFFERED=1`, so a Python script reads and prints UTF-8 on Windows too, and its lines reach the log as it prints them. The tool that runs it is first on `PATH`, so `reference-store` in the processor is the same tool, with the same stores.
1. Sends what it prints, stdout and stderr together, to the run's log.
1. Deletes `work_folder`, with whatever the processor left in it, once it ends.

A processor changes the stores through the tool, the CLI or `reference_store.lib`. It names the store in every command, since its own folder can be in a project, whose store would come first. Each entry added or changed that way is the run's, however deep in what the processor started the change was made, and changes other processes make at the same time aren't.

Exiting with 0 is done. Anything else is failed, with the last line it printed as the reason.

For example, a Python script with its dependencies declared inline, run with [uv](https://docs.astral.sh/uv/):

```python
# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx"]
# ///
import json
import re
import subprocess
import sys
from pathlib import Path

import httpx

given = json.load(sys.stdin)
parameters = given["parameters"]
for url in parameters["links"].split():
    page = httpx.get(url, follow_redirects=True).text
    if parameters["format"] == "text":
        saved = Path(given["work_folder"], "page.txt")
        saved.write_text(re.sub(r"<[^>]+>", "", page), encoding="utf-8")
    else:
        saved = Path(given["work_folder"], "page.html")
        kept = page if parameters["scripts"] else re.sub(r"(?s)<script.*?</script>", "", page)
        saved.write_text(kept, encoding="utf-8")
    name = re.sub(r"[^A-Za-z0-9.-]+", "-", url.split("://")[-1]).strip("-")[:64]
    where = ["--tag", parameters["tag"], "--store", parameters["store"]]
    subprocess.run(["reference-store", "add-entry", name, "--url", url, "--file", str(saved), *where], check=True)
    print(f"Saved {url} as {name}.")
```

## App

```python
def app_server() -> AppServer


class AppServer:
    def open(self, port: int | None = None, lan: bool = False) -> App: ...
    def close(self) -> None: ...


class App(BaseModel):
    url: str  # where to open the app on this machine
    lan_url: str | None  # where other devices open it, with `lan`
```

Returns the app's server. `open` serves the app in a browser page and returns once it listens, and `close` stops it.

- `port`: without it, a free one.
- `lan`: makes the app accessible on the local network too. Without it, it listens on `127.0.0.1` only.

### On the local network

With `lan`, the app only answers devices on a private network. Other devices log in with the key in `lan_url`, which the app's settings show as a QR code. After that a cookie keeps them logged in.

- It is plain HTTP, so only use it on a network you trust.
- Windows asks once to let it through the firewall, and the network has to be set to Private.
- Other devices can't show files in File Explorer, add or remove stores, set the default processor or a processor's saved defaults, or change the Windows app's settings.
- Other devices can run [processors](#processors), follow their runs, and stop them. So a device with the key can have this computer run a processor on whatever it types, and a processor that hands that to an agent has the agent act on it.
- Delete `lan-key` in the configuration folder to log every device out.

## Configuration

Everything kept on the machine is in one `reference-store` folder in the user's config folder: `%APPDATA%` on Windows, `~/Library/Application Support` on macOS, and `$XDG_CONFIG_HOME` or `~/.config` on Linux.
Set `REFERENCE_STORE_HOME` to use another folder.

- `config.json` has the stores, the default store, the sites, the default processor, and the defaults saved for processors.
- `processors/` has the global [processors](#processors).
- `runs/` has the record of each of the last 50 runs of a processor, with what it printed.
- `index/` is what makes [large stores](#large-stores) quick to list. Deleting it is safe, since the next read makes it again.
- `locks/` keeps two processes from changing the same thing at once.
- `stores/` has the clones of stores added by a GitHub URL.
- `app.json` is what the app remembers, such as its theme, pane sizes, and sorts.
- `desktop.json` is what the Windows app remembers: whether it serves on the local network, and its port.
- `cache/` has the app's thumbnails and image sizes. Deleting it is safe, since the app makes them again.
- `uploads/` holds files sent to the app until they are added to an entry.
- `lan-key` is the key other devices log in with, made the first time the app is served with `lan`.

A project's store is not in `config.json`. Its `.reference-store` folder is all there is to it.

```json
{
  "default_store": "main",
  "stores": [
    {"name": "main", "location": "D:/references", "priority_order": 1, "push": false},
    {"name": "shared", "location": "https://github.com/<owner>/<repo>", "priority_order": 2, "push": true}
  ],
  "sites": {
    "substack.com": {"pattern": "(?P<group>[^./]+)\\.substack\\.com"},
    "docs.example.com": {"pattern": "docs\\.example\\.com/(?P<group>[^/]+)"},
    "youtube.com": null
  },
  "default_processor": "web-page",
  "processors": {
    "web-page": {"tag": "articles", "format": "text"}
  }
}
```

### Sites

`sites` says how to tell which site a link is on, and its group there. Edit it by hand to add a site the library doesn't know, or to change one it does, without waiting for a new version.

- `pattern` is a regular expression, matched without regard to case against the start of a link with no scheme or `www.`, such as `github.com/octocat/hello-world`. It has to cover the whole host.
- A link the pattern matches is on that site, and what the pattern captures as `group` is its group. So `(?:x|twitter)\.com` counts `twitter.com` links as `x.com`.
- A site here replaces the library's own pattern for it, and `null` turns that off. Patterns here are tried first, in order, then the library's.
- A link no pattern matches is on the site its host names, with no group.
- A pattern that isn't a regular expression makes `list_sites` and the `sites` filters raise, saying which one. Nothing else stops working.

The library's own patterns are in [sites.py](../src/reference_store/core/sites.py).

## Skill

```python
def skill() -> str
```

The skill an agent reads to learn the tool. `reference-store skill` prints it.

## Version

```python
def version() -> str
```
