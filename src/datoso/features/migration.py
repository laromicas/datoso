"""Migrate the database of datoso 1.x (schema 1) to the 2.0 store (O15): files never move, any error writes nothing."""
from __future__ import annotations

import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from datoso.domain.resolve import Systems
from datoso.pipeline.datroot import DatRoot
from datoso.pipeline.planner import Planner
from datoso.pipeline.sources import Found, folder_files, is_fix_dat
from datoso.store.records import Calculated, Location, Record, RecordError, SettingsGroup, Stamp, State
from datoso.store.records import Source as RecordSource
from datoso.store.store import SCHEMA, StoreError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from datoso.pipeline.planner import Workspace
    from datoso.seed.api import SeedDefinition

SAME, MOVE, NO_FILE, UNCHECKED, REMOVED, ERROR = 'same', 'move', 'no file', 'unchecked', 'removed', 'error'
KNOWN = frozenset({
    'name', 'seed', 'full_name', 'modifier', 'company', 'system', 'file', 'new_file', 'path', 'date', 'version',
    'system_type', 'static_path', 'status', 'automerge', 'parent', 'reprocess', 'suffix', 'suffixes', 'prefix'})
OLD_SEED = 't_en'  # M1: written by an old import rule of translatedenglish
WORKERS = 8


class MigrationError(StoreError):
    """The database can't be migrated; nothing was written."""

    def __init__(self, message: str, migration: Migration | None = None) -> None:
        """``migration`` has the result of each record."""
        self.migration = migration
        super().__init__(message)


@dataclass(frozen=True)
class Migrated:
    """What the migration does with one record."""

    old: str  # its seed:name in 1.x
    result: str  # same, move (at the next --process), no file, unchecked, removed, error
    record: Record | None = None
    reason: str = ''


@dataclass
class Migration:
    """The summary."""

    results: list[Migrated] = field(default_factory=list)
    removed_keys: Counter[str] = field(default_factory=Counter)
    backup: Path | None = None  # the 1.x database

    def of(self, result: str) -> list[Migrated]:
        """Return the records with one result."""
        return [one for one in self.results if one.result == result]

    @property
    def records(self) -> list[Record]:
        """The new records."""
        return [one.record for one in self.results if one.record and one.result != REMOVED]

    @property
    def renamed(self) -> dict[str, str]:
        """The records whose ``seed:name`` changes."""
        return {one.old: one.record.key for one in self.results
                if one.record and one.result != REMOVED and one.record.key != one.old}

    @property
    def merged(self) -> list[str]:
        """The placed DATs with automerge or parents: they have no ``.bak``, and are built again from the download."""
        return [record.key for record in self.records
                if record.placement.file and (record.settings.automerge or record.settings.parent)]


def needs_migration(database: Path) -> bool:
    """Whether a file is a database of datoso 1.x."""
    return database.is_file() and _read(database).get('schema') != SCHEMA


def migrate(
    definitions: Iterable[SeedDefinition], work: Workspace, database: Path, *, dry_run: bool = False,
    on_result: Callable[[Migrated], None] | None = None,
) -> Migration:
    """Make the 2.0 store of ``work`` from a 1.x ``database``; ``dry_run`` only gives the summary."""
    if dry_run:
        return Migrator(definitions, work, _read(database)).run(on_result)
    with work.store.locks.store(shared=False):
        if work.store.exists():
            msg = f'{work.store.manifest_path} is a 2.0 store already'
            raise MigrationError(msg)
        migration = Migrator(definitions, work, _read(database)).run(on_result)
        if errors := migration.of(ERROR):
            msg = f'{len(errors)} records can not be migrated; nothing was changed'
            raise MigrationError(msg, migration)
        migration.backup = work.store.create(migration.records) or database
    return migration


def _read(database: Path) -> dict:
    try:
        data = json.loads(database.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        msg = f'{database}: cannot be read: {exc}'
        raise MigrationError(msg) from exc
    if not isinstance(data, dict):
        msg = f'{database}: is not a datoso database'
        raise MigrationError(msg)
    return data


def _plain(name: str) -> str:
    return ''.join(char for char in name.casefold() if char.isalnum())


class Migrator:
    """Converts the records of a 1.x database."""

    def __init__(self, definitions: Iterable[SeedDefinition], work: Workspace, tables: Mapping[str, Any]) -> None:
        """``tables``: the database. Its ``systems`` table tells which moves come from the new systems sheet."""
        self.rows = [row for row in (tables.get('dats') or {}).values() if row.get('seed') and row.get('name')]
        self.datroot, self.dats = DatRoot(work.dat_root), work.downloads
        old = replace(work, systems=Systems((tables.get('systems') or {}).values()))
        self.planners = {one.name: (Planner(one, work), Planner(one, old)) for one in definitions}

    def run(self, on_result: Callable[[Migrated], None] | None = None) -> Migration:
        """Convert every record."""
        placed = [row for row in self.rows if row.get('new_file')]
        if placed and not any(Path(row['new_file']).exists() for row in placed):
            msg = f'no DAT of the database is in the DatRoot ({self.datroot.root}): is its disk there?'
            raise MigrationError(msg)
        migration = Migration()
        for row in self.rows:
            migration.removed_keys.update(key for key in row if key not in KNOWN)
        with ThreadPoolExecutor(WORKERS) as pool:
            for result in pool.map(self._safe, self.rows):
                migration.results.append(result)
                if on_result:
                    on_result(result)
        migration.results = _with_parents(_without_doubles(migration.results))
        return migration

    def _safe(self, row: Mapping[str, Any]) -> Migrated:
        old = f'{row["seed"]}:{row["name"]}'
        try:
            result = self._convert(old, row)
            if result.record:
                Record.from_json(result.record.seed, result.record.name, result.record.to_json())  # is it valid?
        except (RecordError, OSError) as exc:
            return Migrated(old, ERROR, reason=str(exc))
        return result

    # ------------------------------------------------------------------ one record

    def _convert(self, old: str, row: Mapping[str, Any]) -> Migrated:  # noqa: PLR0911 - one return per result
        if row['seed'] == OLD_SEED:
            return Migrated(old, REMOVED, reason=f'{OLD_SEED} is not a seed; the DAT stays')
        if any(is_fix_dat(Path(str(row.get(key) or ''))) for key in ('name', 'file', 'new_file')):
            return Migrated(old, REMOVED, reason='a fix DAT is not for datoso; the file stays')
        path = Path(row['new_file']) if row.get('new_file') else None
        if path is None or not path.exists():
            return Migrated(old, NO_FILE, self._as_it_is(row, path))
        place = self.datroot.location(path)
        if row['seed'] not in self.planners:
            return Migrated(old, UNCHECKED, self._as_it_is(row, path, place),
                            f'the seed {row["seed"]} is not installed')
        record, is_there, reason = self._named(row, path, place)
        if record is None:
            return Migrated(old, UNCHECKED, self._as_it_is(row, path, place), reason)
        if record.target == place:
            return Migrated(old, SAME, record)
        reason = f'{place.path}/{place.file} → {record.target.path}/{record.target.file}'
        return Migrated(old, MOVE if is_there else ERROR, record, reason)

    def _named(self, row: Mapping[str, Any], path: Path, place: Location) -> tuple[Record | None, bool, str]:
        """Return the record from the DAT in the DatRoot, and whether the 1.x systems put it where it is.

        The source is the one that gives the present place (its download folder first).
        """
        planner, old_planner = self.planners[row['seed']]
        folder = Path(row.get('file') or '').parent
        sources = [source for source in planner.definition.sources_for(planner.context.settings)
                   if (source.kind == 'folder') == path.is_dir()]
        sources.sort(key=lambda source: planner.dats / source.folder != folder)
        results, reason = [], 'the seed has no source for it'
        for source in sources:
            files = folder_files(path, source.folder_files) if path.is_dir() else {'': path}
            try:
                dat = planner.name(Found(source, path, files))
                record = planner.record(dat, None)
                is_there = old_planner.record(dat, None).target == place
            except Exception as exc:  # noqa: BLE001 - whatever a namer raises, the other sources can know the DAT
                reason = f'{type(exc).__name__}: {exc}'
                continue
            settings = self._settings(row)
            if settings.path:
                record.target.path, is_there = settings.path, settings.path == place.path
            record = replace(record, settings=settings, placement=place, state=self._state(row),
                             source=replace(record.source, file=self._download(row)))
            order = (record.target != place, not is_there, record.name != row['name'])
            if not any(order):
                return record, True, ''
            results.append((order, len(results), record, is_there))
        if not results:
            return None, False, reason
        _, _, record, is_there = min(results, key=lambda result: result[:2])
        return record, is_there, ''

    def _as_it_is(self, row: Mapping[str, Any], path: Path | None, place: Location | None = None) -> Record:
        """Return the record from the 1.x fields; with no file, ``target`` keeps the last place."""
        last = self.datroot.location(path) if path else Location(row.get('path'))
        return Record(
            row['seed'], row['name'], settings=self._settings(row), state=self._state(row),
            source=RecordSource(self._download(row), row.get('full_name'), None,
                                Stamp(row.get('date'), row.get('version'))),
            calculated=Calculated(row.get('path'), last.file, row.get('company'), row.get('system'),
                                  system_type=row.get('system_type')),
            target=replace(last), placement=place or Location())

    @staticmethod
    def _settings(row: Mapping[str, Any]) -> SettingsGroup:
        parent, status = row.get('parent'), row.get('status')
        return SettingsGroup(
            status=None if status == 'enabled' else status or None, automerge=row.get('automerge'),
            parent=[parent] if isinstance(parent, str) and parent else list(parent or []),
            path=row.get('static_path') or None)

    @staticmethod
    def _state(row: Mapping[str, Any]) -> State:
        return State(reprocess=True if row.get('reprocess') else None)

    def _download(self, row: Mapping[str, Any]) -> str | None:
        """Return the downloaded file (an imported DAT has its DatRoot file there: it has no download)."""
        file = row.get('file')
        return file if file and not Path(file).is_relative_to(self.datroot.root) else None


# ---------------------------------------------------------------------- all the records


def _without_doubles(results: list[Migrated]) -> list[Migrated]:
    """Keep one record for each DAT (M2, M3, M4, M6)."""
    kept: dict[int, Migrated] = dict(enumerate(results))
    by_file: dict[tuple[str | None, str | None], int] = {}
    by_key: dict[str, int] = {}

    def drop(index: int, other: int) -> None:
        one, stays = kept[index], kept[other]
        if stays.record.settings == SettingsGroup():  # the user's settings are not lost
            kept[other] = replace(stays, record=replace(stays.record, settings=one.record.settings))
        kept[index] = Migrated(one.old, REMOVED, one.record, f'the same DAT as {stays.record.key}')

    def agrees(one: Migrated) -> bool:
        return one.old == one.record.key

    placed = [index for index, one in kept.items() if one.record and one.record.placement.file]
    for index in sorted(placed, key=lambda index: not agrees(kept[index])):  # the name of the DAT's header first
        record = kept[index].record
        place = (record.placement.path, record.placement.file)
        if place in by_file:
            drop(index, by_file[place])
        elif record.key in by_key:
            other = kept[by_key[record.key]].record.placement
            kept[index] = replace(kept[index], result=ERROR, reason=(
                f'{record.key} has two files: {place[0]}/{place[1]} and {other.path}/{other.file}'))
        else:
            by_file[place] = by_key[record.key] = index
    names = {(kept[index].record.seed, _plain(kept[index].record.name)): index for index in by_key.values()}
    for index, one in list(kept.items()):
        if one.result != NO_FILE:
            continue
        name = one.record.seed, _plain(one.record.name)
        if name in names:
            drop(index, names[name])
        else:
            names[name] = index
    return list(kept.values())


def _with_parents(results: list[Migrated]) -> list[Migrated]:
    """Point the parents to the new ``seed:name`` of their records."""
    keys = {one.old: one.record.key for one in results if one.record}
    for one in results:
        if one.record:
            one.record.settings.parent = [keys.get(parent, parent) for parent in one.record.settings.parent]
    return results
