"""The core resolver (O4b.3): from a namer's raw parts to the DatRoot path. Pure: the same input, the same path.

Order: the systems sheet by ``(company, system)`` (its values win over the namer), then the sheet's ``extra_configs``
for the seed, then the prefix, then ``prefix/company/system/collection/suffixes…``.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from datoso.seed.api import AUTO
from datoso.store.records import Calculated, Location, Naming

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from datoso.seed.api import NameParts
    from datoso.store.records import SettingsGroup

DISCS = 'Discs'


class Systems:
    """The rows of the systems sheet, found by their exact ``(company, system)`` (the first row wins)."""

    def __init__(self, rows: Iterable[Mapping[str, Any]] = ()) -> None:
        """Index the rows (``systems.json``)."""
        self._rows: dict[tuple[str | None, str | None], Mapping[str, Any]] = {}
        for row in rows:
            self._rows.setdefault((row.get('company'), row.get('system')), row)

    def find(self, company: str | None, system: str | None) -> Mapping[str, Any]:
        """Return the row of a system, or an empty one."""
        return self._rows.get((company, system), {})


def raw_naming(parts: NameParts) -> Naming:
    """Return a namer's parts as the record's ``naming`` group (kept, so a recalculation needs no DAT)."""
    return Naming(
        company=parts.company, system=parts.system, collection=parts.collection,
        suffixes=list(parts.suffixes), modifier=parts.modifier,
        system_type=parts.system_type, prefix=parts.prefix,
        tags=list(parts.suffixes if parts.tags is None else parts.tags),
    )


def resolve(  # noqa: PLR0913
    naming: Naming, file: str, *, systems: Systems, prefixes: Mapping[str, str], systems_key: str,
    use_systems: bool = True, last_folder: str | None = None, always_discs: bool = False,
) -> Calculated:
    """Return the calculated path and names; ``last_folder`` is added at the end (``ReleaseFolder``).

    ``always_discs``: a DAT with no suffix and no collection goes in ``Discs`` (the ``AlwaysDiscs`` setting, for a
    source of discs).
    """
    row = systems.find(naming.company, naming.system) if use_systems else {}
    collection = (row.get('override') or {}).get('collection') or naming.collection
    own = '/'.join(naming.suffixes) or None
    values: dict[str, str | None] = {
        'company': naming.company, 'system': naming.system, 'modifier': naming.modifier,
        'system_type': naming.system_type, 'suffix': None if collection else own,
    }
    _apply_sheet(values, row, naming.tags, systems_key)
    if always_discs and not values['suffix'] and not collection:
        values['suffix'] = DISCS
    prefix = naming.prefix
    if prefix == AUTO:
        key = values['modifier'] or values['system_type']
        prefix = prefixes.get(key) if key else None
    folders = [prefix, values['company'], values['system'], collection, values['suffix'],
               own if collection else None, last_folder]
    return Calculated(
        path='/'.join(folder.rstrip('/') or folder for folder in folders if folder), file=file,
        company=values['company'], system=values['system'], collection=collection,
        system_type=values['system_type'], prefix=prefix or None,
    )


def _apply_sheet(values: dict[str, str | None], row: Mapping[str, Any], tags: list[str], systems_key: str) -> None:
    if row.get('system_type'):
        values['system_type'] = row['system_type']
        override = row.get('override') or {}
        values.update({key: value for key, value in override.items() if value and key in values})
        if override.get('company') == '':  # the system has no company folder (null is ignored, as in 1.x)
            values['company'] = None
    extra = row.get('extra_configs') or {}
    if not values['suffix'] and (extra.get('empty_suffix') or {}).get(systems_key):
        values['suffix'] = extra['empty_suffix'][systems_key]
    if more := (extra.get('additional_suffix') or {}).get(systems_key):
        values['suffix'] = '/'.join(filter(None, (values['suffix'], more)))
    for tag, changes in (extra.get('if_suffix') or {}).items():
        if changes and tag in tags:
            values.update({key: value for key, value in changes.items() if key in values})


def target_of(settings: SettingsGroup, calculated: Calculated) -> Location:
    """Return the final place: ``settings.path`` / ``settings.file`` when set, else the calculated ones."""
    return Location(path=settings.path or calculated.path, file=settings.file or calculated.file)
