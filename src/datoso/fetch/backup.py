"""The backup mode ``daily`` (O9 iii): one ``<seed>-<YYYY-MM-DD>.zip`` for each fetch day.

- The newest zip is complete. An older one leaves out the files that the next zip holds unchanged (same name and
  SHA-1), so only the previous zip is rewritten at a fetch, and removing the oldest zip never breaks another.
- ``datoso-backup.json`` in each zip has the full list of files of its dates: ``{path: {"sha1": …, "size": …}}``, with
  ``"in": "<zip>"`` when the file is in the next zip.
- The same download again makes no zip: its date is added to the newest one.
- Files that come from a downloaded zip, or are in the previous backup, are copied without compressing them again.
- Zips without that JSON (made before 2.0, or by hand) are never counted, changed or removed.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
import struct
import zipfile
import zlib
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Literal

from datoso.errors import SeedFetchError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping
    from pathlib import Path
    from typing import IO

    from datoso.fetch.staging import Origin

LIST = 'datoso-backup.json'
SCHEMA = 1
CHUNK = 1024 * 1024
LOCAL_HEADER = 30  # bytes before the name in a zip member


class BackupError(SeedFetchError):
    """A backup is not there, or not whole."""


class NoBackupOfDayError(BackupError):
    """There is no backup of that day; ``lower`` and ``upper`` are the nearest days that have one."""

    def __init__(self, seed: str, day: date, lower: date | None, upper: date | None) -> None:
        """Say which days can be used instead."""
        self.day, self.lower, self.upper = day, lower, upper
        near = [f'{text} {other}' for text, other in (('before:', lower), ('after:', upper)) if other]
        super().__init__(f'{seed} has no backup of {day}; ' + (', '.join(near) if near else 'it has no backups'))


def find_day(seed: str, days: Iterable[date], day: date, pick: Literal['lower', 'upper'] | None = None) -> date:
    """Return ``day`` if it is in ``days``, else the nearest one before (``lower``) or after it (``upper``)."""
    days = set(days)
    if day in days:
        return day
    lower = max((other for other in days if other < day), default=None)
    upper = min((other for other in days if other > day), default=None)
    found = {'lower': lower, 'upper': upper}.get(pick)
    if found is None:
        raise NoBackupOfDayError(seed, day, lower, upper)
    return found


@dataclass
class Backup:
    """One zip and its list."""

    path: Path
    dates: list[str]
    files: dict[str, dict]

    def holds(self, name: str, sha1: str) -> bool:
        """Whether the backup has this file (in its zip or in a newer one)."""
        return self.files.get(name, {}).get('sha1') == sha1


class Restorable:
    """Restore and export, from what ``files(day)`` yields."""

    def files(self, day: date) -> Iterator[tuple[str, Callable[[IO[bytes]], None]]]:
        """Yield (name, function that writes the file) for the files of ``day``."""
        raise NotImplementedError

    def restore(self, day: date, folder: Path) -> None:
        """Write the files of ``day`` into ``folder``, each one checked."""
        for name, source in self.files(day):
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('wb') as file:
                source(file)

    def export(self, day: date, path: Path) -> None:
        """Write one complete zip with the files of ``day``, each one checked."""
        with writer(path) as archive:
            for name, source in self.files(day):
                with archive.open(name, 'w', force_zip64=True) as file:
                    source(file)


class Backups(Restorable):
    """The backups of one seed (``<DownloadPath>/<seed>/backup``)."""

    def __init__(self, folder: Path, seed: str) -> None:
        """``seed`` starts the names of the zips."""
        self.folder, self.seed = folder, seed

    def _path(self, day: str) -> Path:
        return self.folder / f'{self.seed}-{day}.zip'

    def all(self) -> list[Backup]:
        """Return the backups, oldest first."""
        name = re.compile(rf'{re.escape(self.seed)}-\d{{4}}-\d\d-\d\d\.zip')
        paths = sorted(path for path in self.folder.glob('*.zip') if name.fullmatch(path.name))
        return [backup for path in paths if (backup := _read_list(path))]

    def dates(self) -> list[date]:
        """Return the days that can be restored, oldest first."""
        return [date.fromisoformat(day) for backup in self.all() for day in backup.dates]

    # ------------------------------------------------------------------ writing

    def add(self, dats: Path, hashes: dict[str, str], day: date, *, keep: int = 0,
            origins: Mapping[str, Origin] | None = None) -> None:
        """Back up the folder ``dats``; keep the last ``keep`` fetch days (0: all).

        ``origins`` says which files come from a downloaded zip.
        """
        self.folder.mkdir(parents=True, exist_ok=True)
        backups, today = self.all(), day.isoformat()
        last = backups[-1] if backups else None
        if last and today < last.dates[-1]:
            msg = f'the last backup is of {last.dates[-1]}, after today ({today}): is the clock right?'
            raise BackupError(msg)
        if last and {name: entry['sha1'] for name, entry in last.files.items()} == hashes:
            if today not in last.dates:
                last.dates.append(today)
                self._rewrite(last, None, {})
        else:
            self._add_new(dats, hashes, today, backups, origins or {})
        if keep > 0:
            self._remove_oldest(keep)

    def _add_new(self, dats: Path, hashes: dict[str, str], today: str, backups: list[Backup],
                 origins: Mapping[str, Origin]) -> None:
        path = self._path(today)
        files = {name: {'sha1': sha1, 'size': (dats / name).stat().st_size} for name, sha1 in hashes.items()}
        new = Backup(path, [today], files)
        replaced = backups.pop() if backups and backups[-1].path == path else None
        previous = backups[-1] if backups else None
        if not replaced and path.exists():  # not ours: keep it
            path.rename(path.with_name(f'{path.stem} (before 2.0).zip'))
        with writer(path) as archive:
            write_files(archive, dats, hashes, origins, backups[-1:] + ([replaced] if replaced else []))
            _write_list(archive, new)
            if replaced and previous:  # what only the replaced zip has goes back to the previous one first
                both = Backup(path, [], {name: entry for name, entry in files.items()
                                         if replaced.holds(name, entry['sha1'])})
                self._rewrite(previous, both, {replaced.path.name: replaced})
        if previous:  # it may have today, from an earlier fetch that brought the same as before
            previous.dates = [day for day in previous.dates if day != today]
            self._rewrite(previous, new, {path.name: new})

    def _rewrite(self, backup: Backup, newer: Backup | None, others: dict[str, Backup]) -> None:
        """Write ``backup`` again without the files ``newer`` holds, taking back those it needs from ``others``."""
        files, take = {}, {}
        for name, entry in backup.files.items():
            files[name] = {'sha1': entry['sha1'], 'size': entry['size']}
            if newer and newer.holds(name, entry['sha1']):
                files[name]['in'] = newer.path.name
            else:
                take[name] = others[entry['in']].path if 'in' in entry else backup.path
        with writer(backup.path) as archive, contextlib.ExitStack() as stack:
            sources = {path: stack.enter_context(zipfile.ZipFile(path)) for path in set(take.values())}
            for name, path in take.items():
                copy_member(sources[path], archive, name, name)
            backup.files = files
            _write_list(archive, backup)

    def _remove_oldest(self, keep: int) -> None:
        backups = self.all()
        while len(backups) > 1 and sum(len(backup.dates) for backup in backups[1:]) >= keep:
            backups.pop(0).path.unlink()

    # ------------------------------------------------------------------ reading

    def check(self) -> list[str]:
        """Return what is wrong with the backups (a missing or damaged file)."""
        errors, backups = [], self.all()
        for position, backup in enumerate(backups):
            for name, entry in backup.files.items():
                try:
                    if 'in' in entry:  # its content is checked in the zip that has it
                        self._holder(backups, position, name)
                    else:
                        copy_checked(backup.path, name, entry['sha1'], None)
                except BackupError as exc:
                    errors.append(str(exc))
        return errors

    def files(self, day: date) -> Iterator[tuple]:
        """Yield (name, function that writes the file) for the files of ``day``."""
        backups = self.all()
        position = next((n for n, backup in enumerate(backups) if day.isoformat() in backup.dates), None)
        if position is None:
            msg = f'{self.seed} has no backup of {day}'
            raise BackupError(msg)
        for name, entry in backups[position].files.items():
            path = self._holder(backups, position, name)
            yield name, lambda file, path=path, name=name, sha1=entry['sha1']: copy_checked(path, name, sha1, file)

    @staticmethod
    def _holder(backups: list[Backup], position: int, name: str) -> Path:
        """Return the zip that has the file: this one, or the first newer one that kept it."""
        start, sha1 = backups[position], backups[position].files[name]['sha1']
        for backup in backups[position:]:
            if not backup.holds(name, sha1):
                break
            if 'in' not in backup.files[name]:
                return backup.path
        msg = f'{start.path.name}: {name} is missing: the zip that has it is not there'
        raise BackupError(msg)


def _read_list(path: Path) -> Backup | None:
    """Read the list of a zip; ``None`` if datoso 2.x did not make it."""
    try:
        with zipfile.ZipFile(path) as archive:
            if LIST not in archive.namelist():
                return None
            data = json.loads(archive.read(LIST))
        if data['schema'] > SCHEMA:
            msg = f'{path.name}: made by a newer datoso'
            raise BackupError(msg)
        return Backup(path, data['dates'], data['files'])
    except (zipfile.BadZipFile, zlib.error, ValueError, KeyError) as exc:
        msg = f'{path.name} cannot be read: {exc}'
        raise BackupError(msg) from exc


def _write_list(archive: zipfile.ZipFile, backup: Backup) -> None:
    archive.writestr(LIST, json.dumps({'schema': SCHEMA, 'dates': backup.dates, 'files': backup.files},
                                      indent=1, ensure_ascii=False))


@contextlib.contextmanager
def writer(path: Path) -> Iterator[zipfile.ZipFile]:
    """Write a zip that replaces ``path`` only when complete."""
    temporary = path.with_name(f'{path.name}.datoso-tmp')
    try:
        with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED, compresslevel=9, strict_timestamps=False) as archive:
            yield archive
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_files(archive: zipfile.ZipFile, dats: Path, hashes: dict[str, str], origins: Mapping[str, Origin],
                backups: Iterable[Backup] = ()) -> None:
    """Write files of ``dats``, copied as they are from the zip they come from, or from a backup, if there is one."""
    with contextlib.ExitStack() as stack:
        opened: dict[Path, zipfile.ZipFile | None] = {}

        def source(path: Path) -> zipfile.ZipFile | None:
            if path not in opened:
                usable = path.is_file() and zipfile.is_zipfile(path)
                opened[path] = stack.enter_context(zipfile.ZipFile(path)) if usable else None
            return opened[path]

        for name, sha1 in hashes.items():
            places = [(origin.archive, origin.member)] if (origin := origins.get(name)) and origin.member \
                and origin.sha1 == sha1 else []
            places += [(backup.path, name) for backup in backups
                       if backup.holds(name, sha1) and 'in' not in backup.files[name]]
            for path, member in places:
                if (found := source(path)) and found.getinfo(member).compress_type == zipfile.ZIP_DEFLATED:
                    copy_member(found, archive, member, name)
                    break
            else:
                archive.write(dats / name, name)


def copy_member(source: zipfile.ZipFile, target: zipfile.ZipFile, member: str, name: str) -> None:
    """Copy a member as it is, still compressed, as ``name`` (``zipfile`` has no function for it)."""
    old = source.getinfo(member)
    source.fp.seek(old.header_offset)
    name_size, extra_size = struct.unpack('<HH', source.fp.read(LOCAL_HEADER)[26:30])
    source.fp.seek(name_size + extra_size, 1)
    new = zipfile.ZipInfo(name, old.date_time)
    new.compress_type, new.external_attr = old.compress_type, old.external_attr
    new.CRC, new.file_size, new.compress_size = old.CRC, old.file_size, old.compress_size
    new.header_offset = target.start_dir
    target.fp.seek(target.start_dir)
    target.fp.write(new.FileHeader())
    left = new.compress_size
    while left:
        data = source.fp.read(min(CHUNK, left))
        if not data:
            msg = f'{source.filename}: {member} is cut'
            raise BackupError(msg)
        target.fp.write(data)
        left -= len(data)
    target.start_dir = target.fp.tell()
    target.filelist.append(new)
    target.NameToInfo[new.filename] = new


def copy_checked(path: Path, member: str | None, sha1: str, target: IO[bytes] | None) -> None:
    """Read a member of a zip (``None``: the file itself), into ``target`` if given; its SHA-1 must be ``sha1``."""
    digest, name = hashlib.sha1(), member or path.name  # noqa: S324 - an identity, not security
    try:
        with contextlib.ExitStack() as stack:
            file = stack.enter_context(path.open('rb') if member is None else
                                       stack.enter_context(zipfile.ZipFile(path)).open(member))
            while data := file.read(CHUNK):
                digest.update(data)
                if target:
                    target.write(data)
    except FileNotFoundError as exc:
        msg = f'{path.name} is missing'
        raise BackupError(msg) from exc
    except (zipfile.BadZipFile, zlib.error, EOFError, KeyError) as exc:
        msg = f'{path.name}: {name} is damaged: {exc}'
        raise BackupError(msg) from exc
    if digest.hexdigest() != sha1:
        msg = f'{path.name}: {name} is not the file that was saved'
        raise BackupError(msg)
