"""The 2.0 store (decisions 2a, 2c, 2d.2, O19): a manifest and one JSON file of records for each seed.

``<root>/datoso.json`` is the manifest (``{"schema": 2, "runs": {...}}``); ``<root>/records/<seed>.json`` holds that
seed's records (``{name: record}``). Everything is read into memory; a change writes only its seed file, atomically
(a temporary file, then a rename), so a seed file is always whole. An edit saves only if the record on disk still
equals the copy the edit started from (``save_if_unchanged``).
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from datoso.store.locks import FileLock, Locks
from datoso.store.records import Record, RecordError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

SCHEMA = 2
MANIFEST = 'datoso.json'
RECORDS = 'records'


class StoreError(RuntimeError):
    """The store can't be read or written (a wrong schema, a broken file)."""


class EditConflictError(StoreError):
    """A record changed on disk since the edit read it (decision 2d.2); nothing was saved."""

    def __init__(self, record: Record, current: Record | None) -> None:
        """``record`` is the edit; ``current`` what is on disk now (``None``: it was deleted)."""
        self.record, self.current = record, current
        state = 'was deleted' if current is None else 'changed'
        super().__init__(f'{record.key} {state} since it was read; nothing was saved')


def write_atomic(path: Path, text: str) -> None:
    """Write ``path`` through ``<name>.datoso-tmp`` in the same folder, then rename: never a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'{path.name}.datoso-tmp')
    try:
        with temporary.open('w', encoding='utf-8') as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _free(path: Path) -> Path:
    """Return a path that is not in use: ``path``, else with a number."""
    number, free = 1, path
    while free.exists():
        number += 1
        free = path.with_name(f'{path.name}.{number}')
    return free


def _dump(data: object) -> str:
    return json.dumps(data, indent=1, ensure_ascii=False, sort_keys=False) + '\n'


class Store:
    """The records of every seed, in memory, and the manifest."""

    def __init__(self, root: Path) -> None:
        """``root`` is the store folder (the folder of today's database, O19)."""
        self.root = Path(root)
        self.locks = Locks(self.root)
        self.manifest: dict = {'schema': SCHEMA, 'runs': {}}
        self._records: dict[str, dict[str, Record]] = {}
        self._read: dict[str, tuple[int, int] | None] = {}  # each seed file as it was when read or written

    # ------------------------------------------------------------------ paths

    @property
    def manifest_path(self) -> Path:
        """``<root>/datoso.json``."""
        return self.root / MANIFEST

    def seed_path(self, seed: str) -> Path:
        """``<root>/records/<seed>.json``."""
        return self.root / RECORDS / f'{seed}.json'

    # ------------------------------------------------------------------ reading

    def exists(self) -> bool:
        """Whether a 2.0 manifest is there."""
        return self.manifest_path.is_file() and self._read_json(self.manifest_path).get('schema') == SCHEMA

    def load(self) -> Store:
        """Read the manifest and every seed file into memory (a new store starts empty)."""
        if self.manifest_path.is_file():
            manifest = self._read_json(self.manifest_path)
            if manifest.get('schema') != SCHEMA:
                found = manifest.get('schema', 'none (a pre-2.0 database)')
                msg = f'{self.manifest_path}: schema {found}, expected {SCHEMA}; run the migration'
                raise StoreError(msg)
            self.manifest = manifest
            self.manifest.setdefault('runs', {})
        self._records = {}
        folder = self.root / RECORDS
        for path in sorted(folder.glob('*.json')) if folder.is_dir() else []:
            self._records[path.stem] = self._read_seed(path.stem)
        return self

    def _read_json(self, path: Path) -> dict:
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError) as exc:
            msg = f'{path}: cannot be read: {exc}'
            raise StoreError(msg) from exc
        if not isinstance(data, dict):
            msg = f'{path}: must be a JSON object'
            raise StoreError(msg)
        return data

    def _read_seed(self, seed: str) -> dict[str, Record]:
        path = self.seed_path(seed)
        if not path.is_file():
            return {}
        where = f'{RECORDS}/{seed}.json'
        self._read[seed] = self._signature(seed)
        try:
            return {name: Record.from_json(seed, name, data, where)
                    for name, data in self._read_json(path).items()}
        except RecordError as exc:
            raise StoreError(str(exc)) from exc

    def _signature(self, seed: str) -> tuple[int, int] | None:
        """Return what changes when another process writes a seed file."""
        try:
            stat = self.seed_path(seed).stat()
        except FileNotFoundError:
            return None
        return stat.st_mtime_ns, stat.st_ino

    def refresh(self, seed: str) -> bool:
        """Read a seed file again if another process wrote it; return whether it did."""
        changed = self._signature(seed) != self._read.get(seed)
        if changed:
            self._records[seed] = self._read_seed(seed)
        return changed

    def refresh_all(self) -> bool:
        """Read again every seed file that another process wrote, also the new ones; return whether there is one."""
        on_disk = {path.stem for path in (self.root / RECORDS).glob('*.json')}
        return any([self.refresh(seed) for seed in sorted(on_disk | self._records.keys())])  # noqa: C419 - every one

    # ------------------------------------------------------------------ queries (in memory)

    def seeds(self) -> list[str]:
        """Return the seeds that have a records file (installed or not, decision 2d.5)."""
        return sorted(self._records)

    def records(self, seed: str | None = None) -> Iterator[Record]:
        """Every record (of one seed, or of all, by seed then name)."""
        for name in [seed] if seed else self.seeds():
            yield from (self._records.get(name, {})[key] for key in sorted(self._records.get(name, {})))

    def get(self, seed: str, name: str) -> Record | None:
        """One record, or ``None``."""
        return self._records.get(seed, {}).get(name)

    def find(self, match: Callable[[Record], bool]) -> list[Record]:
        """Return the records ``match`` accepts (in memory, decision 2a)."""
        return [record for record in self.records() if match(record)]

    # ------------------------------------------------------------------ writing

    def save(self, record: Record) -> None:
        """Put a record in memory and write its seed file (atomic, decision 2c), with what others wrote in it."""
        with self.locks.write(record.seed):
            self.refresh(record.seed)
            self._records.setdefault(record.seed, {})[record.name] = record
            self.write_seed(record.seed)

    def change(self, seed: str, name: str, edit: Callable[[Record], Record]) -> Record | None:
        """Save what ``edit`` makes of a record as it is on disk now; return it (``None``: there is no record)."""
        with self.locks.write(seed):
            self.refresh(seed)
            record = self.get(seed, name)
            if record is None:
                return None
            changed = edit(record)
            if changed is not record:
                self._records[seed][name] = changed
                self.write_seed(seed)
            return changed

    def delete(self, seed: str, name: str) -> None:
        """Remove a record and write its seed file."""
        with self.locks.write(seed):
            self.refresh(seed)
            if self._records.get(seed, {}).pop(name, None) is not None:
                self.write_seed(seed)

    def forget(self, seed: str) -> None:
        """Remove the records file of a seed and what the manifest says about its runs."""
        with self.locks.write(seed), FileLock(self.locks.folder / 'manifest.lock', 'the manifest'):
            self._records.pop(seed, None)
            self._read.pop(seed, None)
            self.seed_path(seed).unlink(missing_ok=True)
            if self.manifest_path.is_file():
                self.manifest = self._read_json(self.manifest_path)
            self.manifest.setdefault('runs', {}).pop(seed, None)
            self.write_manifest()

    def write_seed(self, seed: str) -> None:
        """Write one seed file from memory (by name, for stable diffs)."""
        records = self._records.get(seed, {})
        write_atomic(self.seed_path(seed), _dump({name: records[name].to_json() for name in sorted(records)}))
        self._read[seed] = self._signature(seed)

    def create(self, records: Iterable[Record]) -> Path | None:
        """Write a new store with these records; return the copy of the 1.x database that was in its place.

        The manifest is written last: until then the 1.x database is there, and a stopped migration starts again.
        """
        old, new, folder = self.manifest_path, self.root / f'{RECORDS}.new', self.root / RECORDS
        seeds: dict[str, dict] = {}
        for record in sorted(records, key=lambda record: record.key):
            seeds.setdefault(record.seed, {})[record.name] = record.to_json()
        shutil.rmtree(new, ignore_errors=True)
        for seed, data in seeds.items():
            write_atomic(new / f'{seed}.json', _dump(data))
        new.mkdir(parents=True, exist_ok=True)
        if folder.exists():
            folder.replace(_free(self.root / f'{RECORDS}.old'))
        new.replace(folder)
        backup = _free(self.root / f'{MANIFEST}.schema1.bak') if old.is_file() else None
        if backup:
            shutil.copy2(old, backup)
        self.manifest = {'schema': SCHEMA, 'runs': {}}
        self.write_manifest()
        self.load()
        return backup

    def write_manifest(self) -> None:
        """Write ``datoso.json``."""
        write_atomic(self.manifest_path, _dump(self.manifest | {'schema': SCHEMA}))

    def update_run(self, seed: str, key: str, value: dict) -> None:
        """Save ``runs.<seed>.<key>``, on the manifest as it is on disk now (other seeds may run at the same time)."""
        with FileLock(self.locks.folder / 'manifest.lock', 'the manifest'):
            manifest = self._read_json(self.manifest_path) if self.manifest_path.is_file() else self.manifest
            manifest.setdefault('runs', {}).setdefault(seed, {})[key] = value
            write_atomic(self.manifest_path, _dump(manifest | {'schema': SCHEMA}))
            self.manifest = manifest

    def save_if_unchanged(self, record: Record, original: Record | None) -> None:
        """Save an edit only if the record on disk still equals ``original`` (decision 2d.2).

        The seed file is read again under the record's DAT lock and that seed's lock; if the record changed (by
        another process, or by hand), ``EditConflictError`` says what is there now (also in memory) and nothing is
        written.
        """
        with self.locks.dats([(record.seed, record.name)], timeout=30), self.locks.seed(record.seed), \
                self.locks.write(record.seed):
            on_disk = self._records[record.seed] = self._read_seed(record.seed)
            current = on_disk.get(record.name)
            if (current.to_json() if current else None) != (original.to_json() if original else None):
                raise EditConflictError(record, current)
            on_disk[record.name] = record
            self.write_seed(record.seed)
