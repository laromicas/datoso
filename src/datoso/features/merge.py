"""Automerge, dedupe against parents and MIA marks, in one pass over a DAT, as byte edits (3a, O10).

- **Automerge** removes the roms the same DAT already has (the first one stays).
- **Dedupe** removes the roms a parent has. Two roms are the same if every hash that both have is equal, and the
  size. A match by CRC32 and size only is kept (different files can share them), unless ``crc_only``.
- A game, or a ``<dir>``, that this leaves with nothing is removed (a sample is nothing, a disk is not). One that had
  no roms before stays.
- **MIA** adds ``mia="yes"`` to the roms of the list (XML only).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from datoso.dats import HASHES, Edits, detect_format, iter_games

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

    from datoso.dats import Dir, Game, Rom
    from datoso.features.mia import Mias

ROM_KINDS = ('rom', 'file')  # ``disk`` and ``sample`` entries are never removed
GAME_KINDS = ('game', 'machine', 'software', 'resource', 'set')


class RomIndex:
    """Roms by each of their hashes, to find the same rom again."""

    def __init__(self) -> None:
        """Start empty."""
        self._by_hash: dict[str, dict[str, tuple]] = {kind: {} for kind in HASHES}

    @staticmethod
    def _values(rom: Rom) -> tuple[str | None, ...]:
        return *(rom.hash(kind) for kind in HASHES), rom.size or None

    def add(self, rom: Rom) -> None:
        """Add a rom (the first one with a hash stays)."""
        values = self._values(rom)
        for kind, value in zip(HASHES, values, strict=False):
            if value:
                self._by_hash[kind].setdefault(value, values)

    def match(self, rom: Rom) -> str | None:
        """Return the strongest hash by which the index has this rom, or ``None``."""
        values = self._values(rom)
        for kind, value in zip(HASHES, values, strict=False):
            found = self._by_hash[kind].get(value) if value else None
            if found and all(one == other for one, other in zip(values, found, strict=True) if one and other):
                return kind
        return None


def index_of(paths: Iterable[Path]) -> RomIndex:
    """Index the roms of some DAT files (a parent)."""
    index = RomIndex()
    for path in paths:
        for game in iter_games(path):
            for rom in game.roms:
                if rom.kind in ROM_KINDS:
                    index.add(rom)
    return index


@dataclass(frozen=True)
class Merge:
    """What to do to a DAT."""

    automerge: bool = False
    parents: tuple[RomIndex, ...] = ()
    crc_only: bool = False  # PROCESS.DedupeCrcOnly
    mias: Mias | None = None
    whole_sets: bool = False  # PROCESS.MarkAllRomsInSet: one MIA rom marks its game

    def __bool__(self) -> bool:
        """Whether there is anything to do."""
        return self.automerge or bool(self.parents) or self.mias is not None


@dataclass
class Merged:
    """What was done."""

    removed: list[str] = field(default_factory=list)  # rom names
    games: int = 0  # removed because they were left with no roms
    crc_only: list[str] = field(default_factory=list)  # match a parent by CRC32 and size only
    mias: int = 0

    def add(self, other: Merged) -> None:
        """Add the numbers of another file (a folder DAT)."""
        self.removed += other.removed
        self.crc_only += other.crc_only
        self.games += other.games
        self.mias += other.mias


def edits_for(path: Path, merge: Merge) -> tuple[Edits, Merged]:
    """Return the edits of one DAT file, and what they do."""
    edits, merged, seen = Edits(), Merged(), RomIndex()
    xml = detect_format(path) == 'xml'
    left: dict[int, int] = {}  # games and dirs that stay in each dir, by id
    dirs: dict[int, Dir] = {}  # the dirs that lost a game
    for game in iter_games(path):
        cuts = [rom for rom in game.roms if rom.kind in ROM_KINDS and _is_duplicate(rom, merge, seen, merged)]
        merged.removed += [rom.name or '' for rom in cuts]
        if cuts and len(cuts) == sum(rom.kind != 'sample' for rom in game.roms):
            edits.remove(game)
            merged.games += 1
            for folder in _folders(game):
                dirs[id(folder)] = folder
            continue
        for rom in cuts:
            edits.remove(rom)
        if game.kind in GAME_KINDS:
            for folder in _folders(game):
                left[id(folder)] = left.get(id(folder), 0) + 1
        if merge.mias and xml:
            removed = {rom.start for rom in cuts}
            _mark([rom for rom in game.roms if rom.start not in removed], merge, edits, merged)
    for folder in dirs.values():
        if not left.get(id(folder)):
            edits.cut(folder.start, folder.end)
    return edits, merged


def _folders(game: Game) -> Iterator[Dir]:
    folder = game.folder
    while folder is not None:
        yield folder
        folder = folder.parent


def _is_duplicate(rom: Rom, merge: Merge, seen: RomIndex, merged: Merged) -> bool:
    if merge.automerge:
        if seen.match(rom):
            return True
        seen.add(rom)
    matches = [found for parent in merge.parents if (found := parent.match(rom))]
    if matches and all(found == 'crc' for found in matches):
        merged.crc_only.append(rom.name or '')
        return merge.crc_only
    return bool(matches)


def _mark(roms: list[Rom], merge: Merge, edits: Edits, merged: Merged) -> None:
    found = [rom for rom in roms if merge.mias and merge.mias.has(rom)]
    for rom in roms if found and merge.whole_sets else found:
        if 'mia' not in rom.fields:
            edits.insert(rom.start + 1 + len(rom.kind.encode()), b' mia="yes"')
            merged.mias += 1
