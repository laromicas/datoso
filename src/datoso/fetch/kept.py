"""The backup mode ``files`` (O9 iii): each downloaded file is kept as published, for groups that publish versions.

``backup/[<group>/]<file>``, and ``backup/datoso-backup.json`` with:

- ``sources``: for each URL, its file and what the server said, so a file that did not change is not downloaded again;
- ``snapshots``: for some dates, every file of ``dats/``: its SHA-1, the kept file it is in and its name there;
- ``own``: the files datoso 2.x put there, the only ones ``KeepBackups`` may remove.

Files of ``dats/`` that do not come from a kept file go into ``<seed>-<date> loose.zip``.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING

from datoso.fetch.backup import LIST, SCHEMA, BackupError, Restorable, copy_checked, write_files, writer
from datoso.fetch.download import SiteFile
from datoso.fetch.staging import file_sha1
from datoso.store.store import write_atomic

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from pathlib import Path
    from typing import IO

    from datoso.fetch.staging import Origin


@dataclass(frozen=True)
class Published:
    """A file of this fetch: its place in the backup (``group/name``), its URL and what the server said."""

    place: str
    url: str | None = None
    site: SiteFile | None = None


class KeptFiles(Restorable):
    """The kept files of one seed."""

    def __init__(self, folder: Path, seed: str) -> None:
        """``folder`` is ``<DownloadPath>/<seed>/backup``."""
        self.folder, self.seed, self.path = folder, seed, folder / LIST
        self.data: dict = {'schema': SCHEMA, 'sources': {}, 'snapshots': [], 'own': []}
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding='utf-8'))
                newer = data['schema'] > SCHEMA
                self.data |= data
            except (OSError, ValueError, KeyError, TypeError) as exc:
                msg = f'{self.path} cannot be read: {exc}'
                raise BackupError(msg) from exc
            if newer:
                msg = f'{self.path}: made by a newer datoso'
                raise BackupError(msg)

    # ------------------------------------------------------------------ reading

    def dates(self) -> list[date]:
        """Return the days that can be restored, oldest first."""
        return [date.fromisoformat(day) for snapshot in self.data['snapshots'] for day in snapshot['dates']]

    def last(self) -> dict | None:
        """Return the last snapshot."""
        return self.data['snapshots'][-1] if self.data['snapshots'] else None

    def find(self, url: str, place: str | None) -> tuple[Path, str, SiteFile] | None:
        """Return the kept file of ``url`` (or at ``place``, for one from before 2.0), its place and its state."""
        source = self.data['sources'].get(url, {})
        for name in (source.get('file'), place):
            if name and (path := self.folder / name).is_file():
                known = source if name == source.get('file') else {}
                return path, name, SiteFile(known.get('etag'), known.get('modified'), path.stat().st_size)
        return None

    def files(self, day: date) -> Iterator[tuple[str, Callable[[IO[bytes]], None]]]:
        """See ``Restorable.files``."""
        snapshot = next((one for one in self.data['snapshots'] if day.isoformat() in one['dates']), None)
        if snapshot is None:
            msg = f'{self.seed} has no backup of {day}'
            raise BackupError(msg)
        for name, entry in snapshot['files'].items():
            yield name, lambda file, entry=entry: copy_checked(
                self.folder / entry['in'], entry.get('member'), entry['sha1'], file)

    def check(self) -> list[str]:
        """Return what is wrong with the kept files (a missing or damaged one)."""
        errors = {}
        wanted = {(entry['in'], entry.get('member'), entry['sha1'])
                  for snapshot in self.data['snapshots'] for entry in snapshot['files'].values()}
        for name, member, sha1 in sorted(wanted, key=str):
            try:
                copy_checked(self.folder / name, member, sha1, None)
            except BackupError as exc:
                errors[str(exc)] = None
        return list(errors)

    # ------------------------------------------------------------------ writing

    def add(self, dats: Path, hashes: dict[str, str], day: date, *, keep: int = 0,  # noqa: PLR0913
            origins: Mapping[str, Origin] | None = None, published: Mapping[Path, Published] | None = None,
            download: str = '', version: str = '') -> None:
        """Keep the ``published`` files (one already in the backup stays there) and list the files of ``dats``.

        ``download`` (the fingerprint of ``dats``) and ``version`` (of the seed) say later what was made from what.
        """
        self.folder.mkdir(parents=True, exist_ok=True)
        today, last = day.isoformat(), self.last()
        if last and today < last['dates'][-1]:
            msg = f'the last backup is of {last["dates"][-1]}, after today ({today}): is the clock right?'
            raise BackupError(msg)
        reused = {path for path in published or {} if path.is_relative_to(self.folder)}
        places = {path: self._keep(path, file, reused) for path, file in (published or {}).items()}
        files = self._list(dats, hashes, origins or {}, places, today)
        snapshot = {'dates': [today], 'download': download, 'version': version,
                    'kept': sorted({*places.values(), *(entry['in'] for entry in files.values())}), 'files': files}
        last = self.last()
        if last and {name: entry['sha1'] for name, entry in last['files'].items()} == hashes:
            snapshot['dates'] = sorted({today, *last['dates']})
            self.data['snapshots'].pop()
        elif last:
            last['dates'] = [other for other in last['dates'] if other != today]
            if not last['dates']:  # a later fetch of the same day replaces the list; its files stay
                self.data['snapshots'].pop()
        self.data['snapshots'].append(snapshot)
        unused = self._remove_oldest(keep) if keep > 0 else []
        self._write()
        for name in unused:
            (self.folder / name).unlink(missing_ok=True)

    def _write(self) -> None:
        write_atomic(self.path, json.dumps(self.data, indent=1, ensure_ascii=False) + '\n')

    def _keep(self, path: Path, file: Published, reused: set[Path]) -> str:
        """Move one file into the backup; an older file with the same name gets its date in the name."""
        target, place = self.folder / file.place, file.place
        if path != target:
            if target in reused:  # another URL has a file with this name
                target = _free(target)
                place = target.relative_to(self.folder).as_posix()
            if target.exists() and file_sha1(target) != file_sha1(path):
                self._set_aside(target, place)
            if not target.exists() or file_sha1(target) != file_sha1(path):
                target.parent.mkdir(parents=True, exist_ok=True)
                self.data['own'] = sorted({*self.data['own'], place})
                shutil.move(path, target)
        if file.url:
            self.data['sources'][file.url] = {'file': place} | {
                key: value for key, value in asdict(file.site or SiteFile()).items() if value and key != 'size'}
        return place

    def _set_aside(self, path: Path, place: str) -> None:
        """Copy ``path`` to ``<name> (<date>)`` and point the list to it, before the new file takes its place."""
        stamp = datetime.fromtimestamp(path.stat().st_mtime).astimezone().date()
        copy = _free(path.with_name(f'{path.stem} ({stamp}){path.suffix}'))
        name = copy.relative_to(self.folder).as_posix()
        shutil.copy2(path, copy)
        for snapshot in self.data['snapshots']:
            snapshot['kept'] = [name if kept == place else kept for kept in snapshot['kept']]
            for entry in snapshot['files'].values():
                if entry['in'] == place:
                    entry['in'] = name
        if place in self.data['own']:
            self.data['own'] = sorted({*self.data['own'], name} - {place})
        for url in [url for url, source in self.data['sources'].items() if source['file'] == place]:
            del self.data['sources'][url]
        self._write()

    def _list(self, dats: Path, hashes: dict[str, str], origins: Mapping[str, Origin], places: dict[Path, str],
              today: str) -> dict[str, dict]:
        """Say where each file of ``dats`` is kept; the ones that are nowhere go into a zip of their own."""
        before = (self.last() or {'files': {}})['files']
        files, loose = {}, {}
        for name, sha1 in hashes.items():
            origin = origins.get(name)
            if origin and origin.sha1 == sha1 and origin.archive in places:
                files[name] = {'sha1': sha1, 'in': places[origin.archive]}
                if origin.member:
                    files[name]['member'] = origin.member
            elif before.get(name, {}).get('sha1') == sha1:
                files[name] = before[name]
            else:
                loose[name] = sha1
        if loose:
            path = _free(self.folder / f'{self.seed}-{today} loose.zip')
            with writer(path) as archive:
                write_files(archive, dats, loose, origins)
            self.data['own'] = sorted({*self.data['own'], path.name})
            files |= {name: {'sha1': sha1, 'in': path.name, 'member': name} for name, sha1 in loose.items()}
        return {name: files[name] for name in hashes}

    def _remove_oldest(self, keep: int) -> list[str]:
        """Drop the oldest lists; return the files of ours that no list needs any more."""
        snapshots = self.data['snapshots']
        while len(snapshots) > 1 and sum(len(one['dates']) for one in snapshots[1:]) >= keep:
            snapshots.pop(0)
        needed = {name for one in snapshots for name in one['kept']}
        needed |= {entry['in'] for one in snapshots for entry in one['files'].values()}
        unused = [name for name in self.data['own'] if name not in needed]
        self.data['own'] = [name for name in self.data['own'] if name in needed]
        self.data['sources'] = {url: source for url, source in self.data['sources'].items()
                                if source['file'] not in unused}
        return unused


def _free(path: Path) -> Path:
    """Return ``path``, or ``path (2)``, ``(3)``… if it exists."""
    free, number = path, 1
    while free.exists():
        number += 1
        free = path.with_name(f'{path.stem} ({number}){path.suffix}')
    return free
