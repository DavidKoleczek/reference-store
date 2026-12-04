"""What follows a change to an entry, whichever call made it."""

from reference_store.core import runs
from reference_store.core.catalog import catalog
from reference_store.core.remotes import background
from reference_store.models import Store


def made(store: Store, name: str, added: bool = False) -> None:
    """Tells the index that the entry with that name in a store was added, changed, or removed, starts the sync of a
    store that is pushed to GitHub, and notes the change in the run of a processor that made it."""
    catalog.changed(store, name)
    background.changed(store)
    runs.note_change(store, name, added)
