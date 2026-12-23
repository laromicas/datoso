"""XML DATs read with the stdlib expat parser (decision 3a): streaming, with the byte range of each element.

The file is mapped (``mmap``), not loaded, and fed to expat in chunks; each game is built into an
``ElementTree.Element`` by a ``TreeBuilder`` and given with its range and the ranges of its roms, then dropped, so
memory stays small even for MAME. Values are read as an attribute or a child element: both forms work, there is no
dict-or-list. A header-only read stops after ``</header>``.
"""
from __future__ import annotations

import mmap
import xml.etree.ElementTree as ET
import xml.parsers.expat
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from datoso.dats.model import Dir, Game, Header, Rom

if TYPE_CHECKING:
    from collections.abc import Iterator

CHUNK = 1 << 20
ROM_KINDS = ('rom', 'disk', 'sample', 'file')  # children of a game that are dumps


class DatReadError(ValueError):
    """A DAT can't be read (not well formed, not a DAT)."""


class _Stop(Exception):  # noqa: N818 - internal: stop parsing early
    pass


@contextmanager
def _mapped(path: Path) -> Iterator[bytes | mmap.mmap]:
    with path.open('rb') as handle:
        if path.stat().st_size == 0:
            yield b''
            return
        with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
            yield data


def _text(element: ET.Element, key: str) -> str | None:
    value = element.get(key)
    if value is None:
        child = element.find(key)
        value = child.text if child is not None and len(child) == 0 else None
    return value.strip() if value is not None else None


def _fields(element: ET.Element) -> dict[str, str]:
    """Attributes, then simple child elements (text only) that are not dumps."""
    values = dict(element.attrib)
    for child in element:
        if child.tag not in ROM_KINDS and len(child) == 0 and child.tag not in values:
            values[child.tag] = (child.text or '').strip()
    return values


class _Reader:
    """One pass of expat over a mapped file, calling back for the header and each game."""

    def __init__(self, data: bytes | mmap.mmap) -> None:
        self.data = data
        self.parser = xml.parsers.expat.ParserCreate()
        self.parser.buffer_text = True
        self.parser.StartElementHandler = self.start
        self.parser.EndElementHandler = self.end
        self.parser.CharacterDataHandler = self.text
        self.depth = 0
        self.dirs: list[Dir] = []  # the open ``<dir>``s
        self.root: str | None = None
        self.header: Header | None = None
        self.builder: ET.TreeBuilder | None = None
        self.game_start = 0
        self.rom_starts: list[int] = []
        self.rom_ranges: list[tuple[int, int]] = []
        self.games: list[Game] = []
        self.stop_after_header = False

    def end_position(self) -> int:
        """Where the element that just ended stops: expat is at ``</tag`` (then find ``>``), or after ``/>``."""
        here = self.parser.CurrentByteIndex
        if self.data[here:here + 2] == b'</':
            return self.data.find(b'>', here) + 1
        return here

    def start(self, name: str, attrs: dict[str, str]) -> None:
        self.depth += 1
        if self.depth == 1:
            self.root = name
        elif self.builder is None and name == 'dir':
            self.dirs.append(Dir(attrs.get('name'), self.parser.CurrentByteIndex,
                                 parent=self.dirs[-1] if self.dirs else None))
        elif self.builder is None:  # a child of the root or of a ``<dir>``: the header or a game
            self.builder = ET.TreeBuilder()
            self.game_start = self.parser.CurrentByteIndex
            self.rom_ranges = []
        if self.builder is not None:
            if self.depth == len(self.dirs) + 3 and name in ROM_KINDS:  # a dump of the game
                self.rom_starts.append(self.parser.CurrentByteIndex)
            self.builder.start(name, attrs)

    def text(self, data: str) -> None:
        if self.builder is not None:
            self.builder.data(data)

    def end(self, name: str) -> None:
        if self.builder is not None:
            self.builder.end(name)
            if self.depth == len(self.dirs) + 3 and name in ROM_KINDS:
                self.rom_ranges.append((self.rom_starts.pop(), self.end_position()))
            elif self.depth == len(self.dirs) + 2:
                self.finish(name, self.builder.close())
        elif self.dirs and self.depth > 1:
            self.dirs.pop().end = self.end_position()
        self.depth -= 1

    def finish(self, name: str, element: ET.Element) -> None:
        end = self.end_position()
        self.builder = None
        if name == 'header' and self.header is None:
            fields = {child.tag.lower(): (child.text or '').strip() for child in element if len(child) == 0}
            fields |= {f'{child.tag.lower()}.{key}': value for child in element for key, value in child.attrib.items()}
            self.header = Header(fields, end, self.root)
            if self.stop_after_header:
                raise _Stop
            return
        roms = [Rom(child.tag, {key: value for key in _keys(child) if (value := _text(child, key)) is not None},
                    *self.rom_ranges[index])
                for index, child in enumerate(child for child in element if child.tag in ROM_KINDS)]
        self.games.append(Game(name, _fields(element), roms, self.game_start, end,
                               self.dirs[-1] if self.dirs else None))

    def feed(self, *, until_header: bool = False) -> Iterator[Game]:
        """Parse the data; yield each game as soon as it ends."""
        self.stop_after_header = until_header
        size = len(self.data)
        try:
            for offset in range(0, size, CHUNK):
                self.parser.Parse(self.data[offset:offset + CHUNK], False)  # noqa: FBT003 - expat's API
                yield from self.games
                self.games.clear()
            self.parser.Parse(b'', True)  # noqa: FBT003
            yield from self.games
        except _Stop:
            return
        except xml.parsers.expat.ExpatError as exc:
            msg = f'not a well-formed XML DAT: {exc}'
            raise DatReadError(msg) from exc


def _keys(element: ET.Element) -> list[str]:
    return [*element.attrib, *(child.tag for child in element if child.tag not in element.attrib)]


def read_header(path: str | Path) -> Header:
    """Read the header of an XML DAT (parsing stops after it)."""
    with _mapped(Path(path)) as data:
        reader = _Reader(data)
        for _ in reader.feed(until_header=True):
            break  # a game before any header: the DAT has no header
        return reader.header or Header({}, 0, reader.root)


def iter_games(path: str | Path) -> Iterator[Game]:
    """Each game of an XML DAT, in file order, with its byte range and its roms' ranges."""
    with _mapped(Path(path)) as data:
        yield from _Reader(data).feed()
