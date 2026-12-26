"""Find the DATs of a download and read what a plan needs (O6, stages 1 and 2): the header and the hash."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from datoso.dats import DatReadError, detect_format, read_header
from datoso.errors import SeedProcessError
from datoso.fetch.staging import file_sha1
from datoso.seed.api import DatInfo

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from pathlib import Path

    from datoso.seed.api import Source

SUFFIXES = ('.dat', '.xml')
Files = dict[str, 'Path']  # the files of a DAT: {'': path} for a file, {relative path: path} for a folder


def is_fix_dat(path: Path) -> bool:
    """Whether a file is a fix DAT (the roms that are missing), which datoso never processes."""
    return path.name.casefold().startswith('fix_')


def hash_files(files: Mapping[str, Path]) -> str:
    """Return the ``source.hash``: the SHA-1 of the file, or of the sorted names and SHA-1s of a folder's files."""
    if list(files) == ['']:
        return f'sha1:{file_sha1(files[""])}'
    lines = [f'{name}\0{file_sha1(path)}' for name, path in sorted(files.items())]
    return f'sha1:{hashlib.sha1(chr(10).join(lines).encode()).hexdigest()}'  # noqa: S324 - an identity


@dataclass(frozen=True)
class Found:
    """One DAT of the download."""

    source: Source
    path: Path
    files: Files
    folder: str = ''  # inside the source

    @property
    def is_folder(self) -> bool:
        """Whether the DAT is a folder."""
        return '' not in self.files

    def info(self) -> DatInfo:
        """Read the headers: what the namer sees."""
        if not self.is_folder:
            return replace(_info(self.path, self.source.format), folder=self.folder)
        members = tuple(_info(path, self.source.format) for _, path in sorted(self.files.items())
                        if path.suffix.lower() in SUFFIXES)
        header = dict(self.source.header(self.path)) if self.source.header else {}  # its name is the folder's
        return DatInfo(name=header.get('name') or self.path.name, full_name=header.get('description'), header=header,
                       file=self.path, format='folder', members=members)

    def hash(self) -> str:
        """Hash the files."""
        return hash_files(self.files)


def _info(path: Path, expected: str) -> DatInfo:
    kind = detect_format(path)
    if kind is None or expected not in ('auto', kind):
        msg = f'{path.name} is not a DAT' if kind is None else f'{path.name} is {kind}, not {expected}'
        raise SeedProcessError(msg)
    try:
        header = read_header(path).fields
    except DatReadError as exc:
        msg = f'{path.name}: {exc}'
        raise SeedProcessError(msg) from exc
    return DatInfo(name=header.get('name'), full_name=header.get('description'), header=header, file=path, format=kind)


def folder_files(folder: Path, patterns: tuple[str, ...]) -> Files:
    """Return the files of a folder DAT that match its patterns, by relative path."""
    return {path.relative_to(folder).as_posix(): path for pattern in patterns
            for path in sorted(folder.rglob(pattern)) if path.is_file()}


def holds(source: Source, dats: Path, path: Path) -> bool:
    """Whether a DAT of the download at ``path`` is of this source."""
    folder = dats / source.folder
    return path.parent == folder or (source.recursive and path.is_relative_to(folder))


def find(source: Source, dats: Path, wanted: Callable[[Path], bool] = lambda _path: True) -> Iterator[Found]:
    """Yield the DATs of one source folder: its DAT files, or its sub-folders."""
    folder = dats / source.folder if source.folder else dats
    for path in sorted(folder.rglob('*') if source.recursive else folder.iterdir()) if folder.is_dir() else []:
        if not wanted(path):
            continue
        if source.kind == 'folder':
            if path.is_dir() and (files := folder_files(path, source.folder_files)):
                yield Found(source, path, files)
        elif path.is_file() and path.suffix.lower() in SUFFIXES and not is_fix_dat(path):
            inside = path.parent.relative_to(folder)
            yield Found(source, path, {'': path}, inside.as_posix() if inside.parts else '')
