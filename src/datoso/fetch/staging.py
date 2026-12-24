"""The staging folder of a fetch (O9 ii): the seed writes ``dats.new/``, which replaces ``dats/`` only when complete.

``dats/`` → ``dats.old/``, ``dats.new/`` → ``dats/``, then ``dats.old/`` is removed. If datoso stops between the two
renames, the next run puts ``dats.old/`` back.
"""
from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from datoso.errors import SeedFetchError


def clean_folder(name: str) -> str:
    """Return a folder of the download as ``a/b`` (``''``: the whole download); it must stay inside."""
    path = PurePosixPath(str(name).replace('\\', '/'))
    if path.is_absolute() or '..' in path.parts or path.as_posix()[1:2] == ':':
        msg = f'{name!r} is not a folder of the download'
        raise SeedFetchError(msg)
    return '' if path == PurePosixPath() else str(path)


def _within(path: str, folder: str) -> bool:
    return not folder or path == folder or path.startswith(f'{folder}/')


@dataclass(frozen=True)
class Origin:
    """Where a file of the download comes from: a member of a zip, or a downloaded file (``member`` is ``None``)."""

    archive: Path
    member: str | None
    sha1: str


@dataclass
class Coverage:
    """What a fetch brought: ``folders`` (``None``: everything) with an optional list of names, and what failed."""

    folders: dict[str, list[str] | None] | None = None
    failed: dict[str, str] = field(default_factory=dict)
    same: set[str] = field(default_factory=set)  # nothing new in them
    partial: set[str] = field(default_factory=set)  # failed, but its new files are used without the old ones

    def keeps_old(self, path: str) -> bool:
        """Whether the old file or folder ``path`` stays (it failed, did not change, or was not covered)."""
        if any(_within(path, folder) for folder in (*(set(self.failed) - self.partial), *self.same)):
            return True
        return self.folders is not None and not any(_within(path, folder) for folder in self.folders)

    def brings(self, path: str, name: str) -> bool:
        """Whether the DAT ``name``, at ``path``, would be in the download if its source still had it."""
        if any(_within(path, folder) for folder in self.failed):
            return False
        return self.folders is None or any(_within(path, folder) and (names is None or name in names)
                                           for folder, names in self.folders.items())

    def looks_inside(self, path: str) -> bool:
        """Whether part of the folder ``path`` is covered or failed on its own."""
        return any(name != path and _within(name, path) for name in (*(self.folders or ()), *self.failed, *self.same))

    def to_json(self) -> dict:
        """Return what the manifest keeps."""
        return {'folders': self.folders, 'failed': self.failed}


class Staging:
    """``dats.new/`` and the swap, in one seed's download folder."""

    def __init__(self, seed_folder: Path) -> None:
        """``seed_folder`` is ``<DownloadPath>/<seed>``."""
        self.current = seed_folder / 'dats'
        self.new = seed_folder / 'dats.new'
        self.old = seed_folder / 'dats.old'
        self.work = seed_folder / 'fetch.tmp'

    def recover(self) -> None:
        """Repair what a stopped run left: ``dats/`` is always there again if it was."""
        if self.old.exists() and not self.current.exists():
            self.old.replace(self.current)
        self.discard()

    def discard(self, *, ignore_errors: bool = False) -> None:
        """Remove the temporary folders; ``dats/`` does not change."""
        for folder in (self.new, self.work, *((self.old,) if self.current.exists() else ())):
            if folder.exists():
                shutil.rmtree(folder, ignore_errors=ignore_errors)

    def begin(self) -> None:
        """Start with empty staging and work folders."""
        self.recover()
        self.new.mkdir(parents=True)
        self.work.mkdir()

    def is_empty(self) -> bool:
        """Whether the fetch wrote no file."""
        return not any(path.is_file() for path in self.new.rglob('*'))

    def commit(self, coverage: Coverage) -> None:
        """Add the old files that stay, then swap."""
        for folder in set(coverage.failed) - coverage.partial:
            if (self.current / folder).is_dir() and (self.new / folder).is_dir():
                shutil.rmtree(self.new / folder)
        if self.current.is_dir():
            self.new.mkdir(exist_ok=True)
            self._bring_old(self.current, '', coverage)
        try:
            if self.current.exists():
                self.current.replace(self.old)
            try:
                self.new.replace(self.current)
            except OSError:
                if self.old.exists():
                    self.old.replace(self.current)
                raise
        except OSError as exc:
            msg = f'{self.current} cannot be replaced (is a file in it open in another program?): {exc}'
            raise SeedFetchError(msg) from exc
        # From here the new download is in place: a folder that cannot be removed now goes at the next run.
        shutil.rmtree(self.old, ignore_errors=True)

    def finish(self) -> None:
        """Remove the work folder (after the backup, which uses the downloaded files)."""
        shutil.rmtree(self.work, ignore_errors=True)

    def _bring_old(self, folder: Path, name: str, coverage: Coverage) -> None:
        for old in sorted(folder.iterdir()):
            path = f'{name}/{old.name}' if name else old.name
            if old.is_dir() and coverage.looks_inside(path):
                self._bring_old(old, path, coverage)
            elif coverage.keeps_old(path) and not (self.new / path).exists():
                _copy(old, self.new / path)


def _copy(origin: Path, target: Path) -> None:
    """Copy a file or folder; hard links where the disk allows them (nothing is written in place)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if origin.is_dir():
        shutil.copytree(origin, target, copy_function=_link)
    else:
        _link(origin, target)


def _link(origin: str | Path, target: str | Path) -> None:
    try:
        os.link(origin, target)
    except OSError:
        shutil.copy2(origin, target)


def file_sha1(path: Path) -> str:
    """Return the SHA-1 of a file."""
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha1').hexdigest()


def file_hashes(folder: Path) -> dict[str, str]:
    """Return the SHA-1 of every file, by its path in ``folder``."""
    hashes = {}
    for path in sorted(folder.rglob('*')):
        if path.is_file():
            hashes[path.relative_to(folder).as_posix()] = file_sha1(path)
    return hashes


def fingerprint(hashes: dict[str, str]) -> str:
    """SHA-1 of the sorted SHA-1s of the files: the same download gives the same value, whatever the names."""
    return hashlib.sha1('\n'.join(sorted(hashes.values())).encode()).hexdigest()  # noqa: S324 - not security
