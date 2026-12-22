"""ClrMamePro and DOSCenter DATs (decision 3a): a line parser that gives the same model and byte ranges as XML.

``clrmamepro ( … )`` (or ``DOSCenter ( … )``) is the header; each other top-level ``name ( … )`` block is a game
(``game``, ``machine``, ``resource``, …); inside, ``rom ( … )`` (DOSCenter: ``file ( … )``) lines are the dumps.
A whole block on one line is kept as a game with no roms. DOSCenter writes ``Key: value`` header lines and file
names without quotes that may hold spaces and parentheses.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from datoso.dats.model import Game, Header, Rom
from datoso.dats.xmldat import _mapped

if TYPE_CHECKING:
    import mmap
    from collections.abc import Iterator

ENTRY_KEYS = ('size', 'date', 'crc', 'md5', 'sha1', 'sha256', 'merge', 'status', 'flags', 'region', 'offset', 'serial')
VALUE = r'(?:"[^"]*"|\S+)'
UNQUOTED_NAME = re.compile(rf'(.*?)((?: (?:{"|".join(ENTRY_KEYS)}) {VALUE}(?: \d\d:\d\d:\d\d)?)*)', re.DOTALL)
ENTRY_LINE = re.compile(r'^\s*(\w+)\s*\(\s*(.*\S)?\s*\)\s*$')
PAIR = re.compile(r'(\w+) ("[^"]*"|\S+(?: \d\d:\d\d:\d\d)?)')
BLOCK_START = re.compile(r'^\s*(\w+)\s*\(\s*$')
HEADER_BLOCKS = ('clrmamepro', 'doscenter')
ROM_KINDS = ('rom', 'disk', 'sample', 'file')


def unquote(value: str) -> str:
    """Strip one pair of surrounding double quotes."""
    return value[1:-1] if len(value) > 1 and value[0] == value[-1] == '"' else value


def parse_entry(body: str) -> dict[str, str]:
    """``name <name> size 1 crc ab …`` (the inside of ``rom ( … )``) as ``{'name': …, 'size': …}``.

    An unquoted name may hold spaces and parentheses (DOSCenter): it runs until the known keys that end the line.
    """
    entry: dict[str, str] = {}
    if body.startswith('name '):
        rest = body[5:]
        if rest.startswith('"') and (close := rest.find('"', 1)) > 0:
            entry['name'], body = rest[1:close], rest[close + 1:]
        else:
            name, body = UNQUOTED_NAME.fullmatch(rest).groups()  # type: ignore[union-attr]
            entry['name'] = name
    for key, value in PAIR.findall(body):
        entry.setdefault(key, unquote(value))
    return entry


def _pair(line: str) -> tuple[str, str] | None:
    """``key value`` (ClrMamePro) or ``Key: value`` (DOSCenter header) of one line."""
    key, colon, value = line.partition(':')
    if colon and key and ' ' not in key.strip() and '"' not in key:
        return key.strip(), value.strip()
    parts = line.split(None, 1)
    if not parts:
        return None
    return parts[0], unquote(parts[1].strip()) if len(parts) > 1 else ''


def _lines(data: bytes | mmap.mmap) -> Iterator[tuple[int, int, str]]:
    """(start, end, text) of each line; end includes the line end; text has none, bad bytes kept as escapes."""
    position, size = 0, len(data)
    while position < size:
        newline = data.find(b'\n', position)
        end = size if newline == -1 else newline + 1
        yield position, end, data[position:end].decode('utf-8', 'surrogateescape').rstrip('\r\n')
        position = end


def _bytes(text: str) -> int:
    """Return the length of ``text`` in the file's bytes."""
    return len(text.encode('utf-8', 'surrogateescape'))


def _span(line_start: int, text: str, strip: str = ' \t') -> tuple[int, int]:
    """Return the byte range of a line's content, without its leading ``strip`` characters and trailing spaces."""
    lead = len(text) - len(text.lstrip(strip))
    return line_start + _bytes(text[:lead]), line_start + _bytes(text.rstrip())


def _game(kind: str, start: int, end: int, inner: list[tuple[int, int, str]]) -> Game:
    fields: dict[str, str] = {}
    roms = []
    for line_start, _line_end, text in inner:
        entry = ENTRY_LINE.match(text)
        if entry and entry.group(1) in ROM_KINDS:
            roms.append(Rom(entry.group(1), parse_entry(entry.group(2) or ''), *_span(line_start, text)))
            continue
        if entry:  # other entries (driver, a header's version ( … )): kept as text
            fields.setdefault(entry.group(1), entry.group(2) or '')
            continue
        if text.strip() and (pair := _pair(text.strip())):
            fields.setdefault(pair[0], pair[1])
    return Game(kind, fields, roms, start, end)


def _blocks(data: bytes | mmap.mmap) -> Iterator[tuple[str, int, int, list[tuple[int, int, str]]]]:
    """(name, start, end, inner lines) of each top-level block; ``end`` is just after its closing ``)``."""
    name: str | None = None
    start, inner = 0, []
    for line_start, line_end, text in _lines(data):
        stripped = text.lstrip('\ufeff')
        if name is None:
            if match := BLOCK_START.match(stripped):
                name, inner = match.group(1), []
                start = _span(line_start, text, '\ufeff \t')[0]
            elif match := ENTRY_LINE.match(stripped):  # a whole block on one line
                yield (match.group(1), *_span(line_start, text, '\ufeff \t'), [])
            continue
        if text.strip() == ')':
            yield name, start, _span(line_start, text)[1], inner
            name = None
            continue
        inner.append((line_start, line_end, text))


def _read(path: Path, *, header_only: bool) -> Iterator[Header | Game]:
    """Yield the header (first, an empty one if the DAT has none) then each game, streamed from the mapped file."""
    header_seen = False
    with _mapped(path) as data:
        for name, start, end, inner in _blocks(data):
            if not header_seen and name.lower() in HEADER_BLOCKS:
                fields = _game(name, start, end, inner).fields
                header_seen = True
                yield Header({key.lower(): value for key, value in fields.items()}, end, name)
                if header_only:
                    return
                continue
            if not header_seen:
                header_seen = True
                yield Header({})
                if header_only:
                    return
            yield _game(name, start, end, inner)
    if not header_seen:
        yield Header({})


def read_header(path: str | Path) -> Header:
    """Read the header of a ClrMamePro or DOSCenter DAT (reading stops after it)."""
    first = next(_read(Path(path), header_only=True))
    assert isinstance(first, Header)  # noqa: S101 - _read always starts with the header
    return first


def iter_games(path: str | Path) -> Iterator[Game]:
    """Each game of a ClrMamePro or DOSCenter DAT, in file order (streamed)."""
    for item in _read(Path(path), header_only=False):
        if isinstance(item, Game):
            yield item
