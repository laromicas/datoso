"""What a DAT reader gives (decision 3a): the header, and each game with its roms, all with byte ranges.

A range is ``(start, end)`` in the original file's bytes: ``data[start:end]`` is exactly the element (``<rom …/>``,
``<game …>…</game>``, ``rom ( … )``, a ``game ( … )`` block). The byte editor cuts and inserts at these positions,
so nothing else in the file changes.
"""
from __future__ import annotations

from dataclasses import dataclass, field

HASHES = ('sha256', 'sha1', 'md5', 'crc')  # strongest first


@dataclass
class Rom:
    """One rom-like entry of a game (``rom``, ``disk``, ``sample``, DOSCenter ``file``)."""

    kind: str
    fields: dict[str, str]  # attributes (or child elements) by name: name, size, crc, md5, sha1, sha256, status, …
    start: int
    end: int

    @property
    def name(self) -> str | None:
        """The rom's name."""
        return self.fields.get('name')

    @property
    def size(self) -> str | None:
        """The rom's size, as written."""
        return self.fields.get('size')

    def hash(self, kind: str) -> str | None:
        """One hash in lower case (``crc``, ``md5``, ``sha1``, ``sha256``), if the rom has it."""
        value = self.fields.get(kind)
        return value.strip().lower() if value and value.strip() else None


@dataclass
class Dir:
    """A ``<dir>`` of an XML DAT, which holds games and other ``<dir>``s; ``end`` is known when it ends."""

    name: str | None
    start: int
    end: int = 0
    parent: Dir | None = None


@dataclass
class Game:
    """One game-like entry (``game``, ``machine``, ``software``, ``resource``, …) and its roms."""

    kind: str
    fields: dict[str, str]  # attributes and simple child elements: name, description, year, cloneof, …
    roms: list[Rom] = field(default_factory=list)
    start: int = 0
    end: int = 0
    folder: Dir | None = None  # the ``<dir>`` it is in

    @property
    def name(self) -> str | None:
        """The game's name."""
        return self.fields.get('name')


@dataclass
class Header:
    """The DAT's header fields (keys in lower case) and where the header ends in the file."""

    fields: dict[str, str]
    end: int = 0  # byte position just after the header (``</header>`` or the header block)
    root: str | None = None  # XML: the root element (``datafile``, ``softwarelist``, …)

    def get(self, key: str, default: str | None = None) -> str | None:
        """Return a header field (``name``, ``description``, ``version``, ``date``, …)."""
        return self.fields.get(key.lower(), default)
