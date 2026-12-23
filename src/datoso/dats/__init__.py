"""DAT formats for datoso 2.0 (decision 3a, overhaul phase 2): readers with byte ranges, and the byte editor.

``detect_format(path)`` names the format; ``read_header(path)`` and ``iter_games(path)`` work for XML, ClrMamePro
and DOSCenter alike; ``Edits`` changes a DAT by byte ranges. Nothing uses them yet: the 1.x ``DatFile`` classes
work as before.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from datoso.dats import textdat, xmldat
from datoso.dats.edit import EditError, Edits
from datoso.dats.model import HASHES, Dir, Game, Header, Rom
from datoso.dats.xmldat import DatReadError

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = ['HASHES', 'DatReadError', 'Dir', 'EditError', 'Edits', 'Game', 'Header', 'Rom', 'detect_format',
           'iter_games', 'read_header']

XML, CLRMAMEPRO, DOSCENTER = 'xml', 'clrmamepro', 'doscenter'
SNIFF = 4096


def detect_format(path: str | Path) -> str | None:
    """``xml``, ``clrmamepro`` or ``doscenter`` from the first bytes of the file; ``None`` if it is none of them."""
    with Path(path).open('rb') as handle:
        head = handle.read(SNIFF).lstrip(b'\xef\xbb\xbf \t\r\n')
    if head.startswith((b'<?xml', b'<!DOCTYPE', b'<!doctype', b'<datafile', b'<softwarelist', b'<mame')):
        return XML
    first = head.split(b'(', 1)[0].strip().lower()
    if first == b'doscenter':
        return DOSCENTER
    if first and first.replace(b'_', b'').isalnum() and b'(' in head:
        return CLRMAMEPRO
    return None


def _module(path: str | Path) -> object:
    kind = detect_format(path)
    if kind is None:
        msg = f'{path}: not a DAT (XML, ClrMamePro or DOSCenter)'
        raise DatReadError(msg)
    return xmldat if kind == XML else textdat


def read_header(path: str | Path) -> Header:
    """Read the header of a DAT of any supported format (reading stops after it)."""
    return _module(path).read_header(path)  # type: ignore[attr-defined]


def iter_games(path: str | Path) -> Iterator[Game]:
    """Each game of a DAT of any supported format, with byte ranges, streamed."""
    yield from _module(path).iter_games(path)  # type: ignore[attr-defined]
