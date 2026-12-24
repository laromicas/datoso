"""Send files of a download to a folder of the user (O4a): ``[<SEED>] Export<Name> = folder``, after a good fetch."""
from __future__ import annotations

import shutil
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from datoso.errors import SeedError

if TYPE_CHECKING:
    from datoso.seed.api import Export


def _split(pattern: str) -> tuple[str, str]:
    """Return the fixed folder of a pattern and the rest: ``cues/*.zip`` → ``cues``, ``*.zip``."""
    parts = PurePosixPath(pattern).parts
    fixed = next((number for number, part in enumerate(parts) if any(char in part for char in '*?[')), len(parts) - 1)
    return '/'.join(parts[:fixed]), '/'.join(parts[fixed:])


def _find(folder: Path, pattern: str) -> dict[str, Path]:
    return {path.relative_to(folder).as_posix(): path for path in sorted(folder.glob(pattern)) if path.is_file()} \
        if folder.is_dir() else {}


def _same(one: Path, other: Path) -> bool:
    first, second = one.stat(), other.stat()
    return first.st_size == second.st_size and int(first.st_mtime) == int(second.st_mtime)


def run_export(export: Export, dats: Path, target: Path) -> tuple[int, int]:
    """Copy the files to ``target``; return how many were written and removed.

    ``mirror`` also removes from ``target`` the files that match the pattern and are not in the download. ``move``
    takes the files out of the download.
    """
    if target.is_relative_to(dats) or dats.is_relative_to(target):
        msg = f'Export{export.name}: {target} and the download {dats} can not be one inside the other'
        raise SeedError(msg)
    base, pattern = _split(export.files)
    files = {name: path for name, path in _find(dats / base, pattern).items()
             if not any(fnmatch(Path(name).name, one) for one in export.exclude)}
    if not files:
        msg = f'Export{export.name}: the download has no {export.files}; nothing was changed'
        raise SeedError(msg)
    written = removed = 0
    for name, path in files.items():
        place = target / name
        if not place.is_file() or not _same(path, place):
            place.parent.mkdir(parents=True, exist_ok=True)
            temporary = place.with_name(f'{place.name}.datoso-tmp')
            shutil.copy2(path, temporary)
            temporary.replace(place)
            written += 1
        if export.mode == 'move':
            path.unlink()
    if export.mode == 'mirror':
        for name, path in _find(target, pattern).items():
            if name not in files:
                path.unlink()
                removed += 1
    return written, removed
