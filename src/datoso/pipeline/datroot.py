"""The only writer of the DatRoot (2d.3, O6.bak): a DAT is built beside its place, then swapped in.

- A file: ``<name>.datoso-tmp`` → ``<name>``. A folder: ``<folder>.datoso-tmp/`` → ``<folder>/``, with the old one as
  ``<folder>.datoso-old/`` for that moment.
- While automerge or dedupe is on, the original of each file is beside it as ``<file>.bak``. It is written first, so
  a stop between the two only makes the next run build the DAT again.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from datoso.errors import SeedProcessError
from datoso.pipeline.sources import hash_files
from datoso.store.records import Location

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from datoso.pipeline.sources import Files

BAK, TMP, OLD = '.bak', '.datoso-tmp', '.datoso-old'
TRIES = 10


def _beside(path: Path, ending: str) -> Path:
    return path.with_name(path.name + ending)


def _clear(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _hold(temporary: Path, *, folder: bool = False) -> None:
    """Make an empty file (or folder): another run removes the folders that are empty, also between two steps."""
    _clear(temporary)
    for left in reversed(range(TRIES)):
        try:
            temporary.parent.mkdir(parents=True, exist_ok=True)
            (temporary.mkdir if folder else temporary.touch)()
        except FileNotFoundError:
            if not left:
                raise
        else:
            return


class DatRoot:
    """The DatRoot folder."""

    def __init__(self, root: Path) -> None:
        """``root`` is ``PATHS.DatPath``."""
        self.root = root

    def path(self, place: Location) -> Path | None:
        """Return the file or folder of a place (an absolute ``path`` is outside the DatRoot)."""
        if place.path is None or not place.file:
            return None
        return self.root / Path(place.path).expanduser() / place.file

    def location(self, path: Path) -> Location:
        """Return the place of a file or folder."""
        folder = path.parent
        inside = folder.is_relative_to(self.root)
        return Location(folder.relative_to(self.root).as_posix() if inside else str(folder), path.name)

    def same(self, one: Location, other: Location) -> bool:
        """Whether two places are the same file (names that differ only in case, on a disk that ignores it)."""
        first, second = self.path(one), self.path(other)
        return bool(first and second and first.exists() and second.exists() and first.samefile(second))

    # ------------------------------------------------------------------ reading

    def files(self, place: Location) -> Files:
        """Return the DAT files of a placed DAT, without their ``.bak``."""
        path = self.path(place)
        if path is None:
            return {}
        if path.is_file():
            return {'': path}
        return {one.relative_to(path).as_posix(): one for one in sorted(path.rglob('*'))
                if one.is_file() and one.suffix != BAK}

    def originals(self, place: Location) -> Files:
        """Return the ``.bak`` files of a placed DAT, under the names of its files."""
        path = self.path(place)
        if path is None:
            return {}
        if path.is_dir():
            return {one.relative_to(path).as_posix().removesuffix(BAK): one for one in sorted(path.rglob(f'*{BAK}'))}
        return {'': bak} if (bak := _beside(path, BAK)).is_file() else {}

    # ------------------------------------------------------------------ writing

    def clean(self, place: Location) -> None:
        """Remove what a stopped run left at a place; a folder that was being swapped comes back."""
        path = self.path(place)
        if path is None:
            return
        old = _beside(path, OLD)
        if old.exists() and not path.exists():
            old.replace(path)
        for leftover in (old, _beside(path, TMP), _beside(path, BAK + TMP)):
            _clear(leftover)

    def place(self, originals: Files, place: Location, build: Callable[[Path, Path], None], *, keep: bool,
              ours: bool = False) -> Path:
        """Build a DAT from its ``originals`` and swap it into ``place``; ``keep`` the originals as ``.bak``.

        ``ours``: the folder in that place is this DAT's last copy (a folder that is not is never replaced).
        """
        path = self.path(place)
        if path is None:
            msg = 'the DAT has no place in the DatRoot'
            raise SeedProcessError(msg)
        temporary = _beside(path, TMP)
        _hold(temporary, folder='' not in originals)
        try:
            if '' in originals:
                self._place_file(originals[''], path, temporary, build, keep=keep)
            else:
                self._place_folder(originals, path, temporary, build, keep=keep, ours=ours)
        finally:
            _clear(temporary)
            _clear(_beside(path, BAK + TMP))
        return path

    @staticmethod
    def _place_file(original: Path, path: Path, temporary: Path, build: Callable[[Path, Path], None], *,
                    keep: bool) -> None:
        if path.is_dir():
            msg = f'{path} is a folder'
            raise SeedProcessError(msg)
        bak = _beside(path, BAK)
        build(original, temporary)
        if keep and original != bak:
            shutil.copyfile(original, _beside(path, BAK + TMP))
            _beside(path, BAK + TMP).replace(bak)
        temporary.replace(path)
        if not keep:
            bak.unlink(missing_ok=True)

    def _place_folder(self, originals: Files, path: Path, temporary: Path,  # noqa: PLR0913
                      build: Callable[[Path, Path], None], *, keep: bool, ours: bool) -> None:
        old = _beside(path, OLD)
        if path.exists() and not ours and not self._only(path, originals):
            msg = f'{path} exists and has files that are not of this DAT'
            raise SeedProcessError(msg)
        for name, original in originals.items():
            target = temporary / name
            target.parent.mkdir(parents=True, exist_ok=True)
            build(original, target)
            if keep:
                shutil.copyfile(original, _beside(target, BAK))
        _clear(old)
        if path.exists():
            path.replace(old)
        temporary.replace(path)
        _clear(old)

    @staticmethod
    def _only(folder: Path, names: Iterable[str]) -> bool:
        """Whether a folder has nothing but these files (and their ``.bak``)."""
        known = set(names)
        files = [path for path in folder.rglob('*') if path.is_file()]
        return folder.is_dir() and all(
            path.relative_to(folder).as_posix().removesuffix(BAK) in known for path in files)

    def move(self, old: Location, new: Location) -> Path:
        """Move a DAT and its ``.bak``."""
        origin, path = self.path(old), self.path(new)
        if origin is None or path is None or not origin.exists():
            msg = f'{origin} is not there'
            raise SeedProcessError(msg)
        if not self.same(old, new) and (path.is_dir() or (origin.is_dir() and path.exists())):
            msg = f'{path} exists'
            raise SeedProcessError(msg)
        _hold(_beside(path, TMP))
        try:
            if (bak := _beside(origin, BAK)).is_file():
                shutil.move(bak, _beside(path, BAK))
            shutil.move(origin, path)
        finally:
            _clear(_beside(path, TMP))
        self._remove_empty(origin.parent)
        return path

    def remove(self, place: Location) -> None:
        """Remove a DAT, its ``.bak`` and the folders this leaves empty."""
        path = self.path(place)
        if path is None:
            return
        _clear(path)
        _beside(path, BAK).unlink(missing_ok=True)
        self._remove_empty(path.parent)

    def _remove_empty(self, folder: Path) -> None:
        while folder != self.root and folder.is_relative_to(self.root) and folder.is_dir() \
                and not any(folder.iterdir()):
            try:
                folder.rmdir()
            except OSError:  # another run uses it since the check, or removed it
                return
            folder = folder.parent


def find_original(wanted: str | None, candidates: Iterable[Files]) -> Files | None:
    """Return the first candidate whose hash is ``wanted``."""
    for files in candidates:
        if files and all(path.is_file() for path in files.values()) and hash_files(files) == wanted:
            return files
    return None
