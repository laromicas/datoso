"""How much of an old DAT is in a new one (decision 4)."""
from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from datoso.dats import detect_format, iter_games
from datoso.errors import SeedFetchError
from datoso.features.merge import RomIndex
from datoso.fetch.backup import Backups
from datoso.fetch.kept import KeptFiles

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from datoso.dats import Rom

logger = logging.getLogger(__name__)
SAMPLE = 500  # roms of the old DAT, at least (if it has them)
KINDS = ('rom', 'file', 'disk')


def _roms(paths: Iterable[Path]) -> Iterator[Rom]:
    for path in paths:
        if detect_format(path) is None:
            continue
        for game in iter_games(path):
            yield from (rom for rom in game.roms if rom.kind in KINDS and (rom.hash('sha1') or rom.hash('md5')
                                                                          or rom.hash('crc')))


def sample(paths: Iterable[Path]) -> list[Rom]:
    """Return roms of some DAT files, taken evenly from all of them."""
    taken: list[Rom] = []
    step = 1
    for number, rom in enumerate(_roms(paths)):
        if number % step:
            continue
        taken.append(rom)
        if len(taken) >= 2 * SAMPLE:
            taken, step = taken[::2], step * 2
    return taken


def index(paths: Iterable[Path]) -> RomIndex:
    """Index the roms of a new DAT."""
    found = RomIndex()
    for rom in _roms(paths):
        found.add(rom)
    return found


def share(old: list[Rom], new: RomIndex) -> float:
    """Return which part of the old roms the new DAT has."""
    return sum(new.match(rom) is not None for rom in old) / len(old) if old else 0.0


def sample_of_backup(folder: Path, seed: str, name: str) -> list[Rom]:
    """Return roms of a DAT (its path in the download) from the last backup that has it; none if no one has."""
    for backups in (KeptFiles(folder, seed), Backups(folder, seed)):
        try:
            for day in sorted(backups.dates(), reverse=True):
                found = [write for one, write in backups.files(day) if one == name or one.startswith(f'{name}/')]
                if found:
                    return _written(found)
        except (OSError, ValueError, KeyError, SeedFetchError) as exc:  # a damaged backup: the DAT is not compared
            logger.warning('%s: the backups can not be read: %s', seed, exc)
    return []


def _written(writers: list) -> list[Rom]:
    with tempfile.TemporaryDirectory(prefix='datoso-') as folder:
        paths = []
        for number, write in enumerate(writers):
            paths.append(Path(folder) / f'{number}.dat')
            with paths[-1].open('wb') as target:
                write(target)
        return sample(paths)
