"""Which roms are missing in action (``mia.json``)."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from datoso.dats import Rom


class Mias:
    """The MIA list, found by SHA-1, MD5, or CRC32 with the same size."""

    def __init__(self, rows: Iterable[Mapping[str, str]] = ()) -> None:
        """``rows``: the values of ``mia.json``."""
        self.sha1: set[str] = set()
        self.md5: set[str] = set()
        self.crc: set[tuple[str, str]] = set()
        for row in rows:
            if sha1 := row.get('sha1'):
                self.sha1.add(sha1.lower())
            elif md5 := row.get('md5'):
                self.md5.add(md5.lower())
            elif row.get('crc32') and row.get('size'):
                self.crc.add((row['crc32'].lower(), str(row['size'])))

    @classmethod
    def load(cls, path: Path) -> Mias:
        """Read ``mia.json``."""
        return cls(json.loads(path.read_text(encoding='utf-8')).values())

    def has(self, rom: Rom) -> bool:
        """Whether the rom is in the list."""
        return rom.hash('sha1') in self.sha1 or rom.hash('md5') in self.md5 \
            or (rom.hash('crc'), rom.size) in self.crc
