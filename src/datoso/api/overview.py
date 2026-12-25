"""What is known of each installed seed, for a list of them."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

from datoso.api.errors import SeedLoadError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from datoso.api.app import Datoso
    from datoso.seed import SeedDefinition


@dataclass(frozen=True)
class SeedStatus:
    """A seed and its last runs."""

    name: str
    definition: SeedDefinition | None = None  # None: it can not be loaded
    error: str = ''
    dats: int = 0  # with a file in the DatRoot
    skipped: bool = False  # ``datoso all`` skips it
    fetched: datetime | None = None
    fetch_result: str = ''  # ok, partial, failed
    processed: datetime | None = None
    results: Mapping[str, int] = field(default_factory=dict)  # of the last process, by ``Action``


def overview(app: Datoso) -> list[SeedStatus]:
    """Return the status of each installed seed."""
    store = app.store.load()
    dats = Counter(record.seed for record in store.records() if record.placement.file)
    skipped, found = set(app.skipped()), []
    for name in app.seeds.names():
        definition, error = None, ''
        try:
            definition = app.seeds.load(name)
        except SeedLoadError as exc:
            error = str(exc)
        runs = store.manifest['runs'].get(name, {})
        fetched, processed = runs.get('fetched', {}), runs.get('processed', {})
        found.append(SeedStatus(name, definition, error, dats[name], name in skipped, _time(fetched),
                                fetched.get('result', ''), _time(processed), processed.get('results', {})))
    return found


def _time(run: Mapping[str, str]) -> datetime | None:
    return datetime.fromisoformat(run['time']).astimezone() if run.get('time') else None
