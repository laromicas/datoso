"""Who owns a DatRoot slot (decisions 2d.3, 2d.4): a DAT is never placed over a DAT of another seed.

A slot is a DatRoot folder and a DAT name (not the file name, which holds dates). Two records with the same final
folder and file name are a conflict too. Disabled, owned_by, replaced_by and vanished records own nothing.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

    from datoso.store.records import Record


def owns(record: Record) -> bool:
    """Whether a record owns the place it has in the DatRoot."""
    return record.status == 'enabled' and record.placement.path is not None


class Owners:
    """The occupied slots and files of the DatRoot, from every seed's records."""

    def __init__(self, records: Iterable[Record] = ()) -> None:
        """Index the records that own their place."""
        self._slots: dict[tuple[str, str], str] = {}
        self._files: dict[tuple[str, str], str] = {}
        self._places: dict[str, tuple[str, str, str | None]] = {}  # of each record: path, name, file
        for record in records:
            self.add(record)

    def add(self, record: Record) -> None:
        """Take the record's place (after a DAT is placed, or planned)."""
        if owns(record) and record.placement.path is not None:
            self._places[record.key] = (record.placement.path, record.name, record.placement.file)
            self._slots.setdefault((record.placement.path, record.name), record.key)
            if record.placement.file:
                self._files.setdefault((record.placement.path, record.placement.file), record.key)

    def remove(self, record: Record) -> None:
        """Free the record's place (before it moves)."""
        path, name, file = self._places.pop(record.key, (None, None, None))
        for index, place in ((self._slots, (path, name)), (self._files, (path, file))):
            if index.get(place) == record.key:
                del index[place]

    def conflict(self, record: Record) -> str | None:
        """Return the ``seed:name`` that has the record's target place, if it is another record."""
        path, file = record.target.path, record.target.file
        if path is None:
            return None
        for key in (self._slots.get((path, record.name)), self._files.get((path, file)) if file else None):
            if key is not None and key != record.key:
                return key
        return None
