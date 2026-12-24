"""Field names, filters and changes of records as text (decision 5a): only explicit names, ``settings.parent``."""
from __future__ import annotations

import re
from dataclasses import fields
from pathlib import PurePath
from typing import TYPE_CHECKING, Any

from datoso.api.errors import QueryError
from datoso.checker import CheckError
from datoso.store.records import GROUPS, SettingsGroup, Stamp

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from datoso.store import Record

OPERATORS = ('!=', '~=', '=')
SETTINGS = tuple(f'settings.{one.name}' for one in fields(SettingsGroup))
LISTS = ('settings.parent',)
STAMP = tuple(f'source.stamp.{one.name}' for one in fields(Stamp))
FIELDS = ('seed', 'name', *(
    name for group, cls in GROUPS.items() for one in fields(cls)
    for name in (STAMP if (group, one.name) == ('source', 'stamp') else (f'{group}.{one.name}',))),
    'placement.full_path', 'target.full_path')
OLD_NAMES = {
    'parent': 'settings.parent', 'automerge': 'settings.automerge', 'status': 'settings.status',
    'static_path': 'settings.path', 'owner': 'settings.owner', 'replaced_by': 'settings.replaced_by',
    'full_name': 'source.full_name', 'date': 'source.stamp.date', 'version': 'source.stamp.version',
    'company': 'calculated.company', 'system': 'calculated.system', 'system_type': 'calculated.system_type',
    'prefix': 'calculated.prefix', 'modifier': 'naming.modifier', 'suffix': 'naming.suffixes', 'path': 'target.path',
    'new_file': 'placement.full_path', 'file': 'source.file', 'reprocess': 'state.reprocess',
}
SET = re.compile(r'^([\w.]+)(?:\[(\d+)\])?=(.*)$', re.DOTALL)
UNSET = re.compile(r'^([\w.]+)(?:\[(\d+)\])?$')


def check_field(name: str, known: Iterable[str] = FIELDS) -> str:
    """Return a field name if it is one of ``known``; else the error says the right one."""
    known = tuple(known)
    if name in known:
        return name
    if name in OLD_NAMES:
        msg = f'use {OLD_NAMES[name]}, not {name}'
    elif name in FIELDS:
        msg = f'{name} can not be edited; the fields to edit are {", ".join(known)}'
    else:
        msg = f'no field {name}; the fields are {", ".join(known)}'
    raise QueryError(msg)


def value_of(record: Record, name: str, dat_root: Path | None = None) -> Any:  # noqa: ANN401
    """Return the value of a field (``full_path``: with the DatRoot)."""
    if name.endswith('.full_path'):
        place = getattr(record, name.removesuffix('.full_path'))
        if place.path is None or not place.file:
            return None
        return str((dat_root or PurePath()) / place.path / place.file)
    value: Any = record
    for part in name.split('.'):
        value = getattr(value, part)
    return value


# ---------------------------------------------------------------------- filters


def parse_filter(text: str) -> list[tuple[str, str, str]]:
    """Read ``field=value;field!=value;field~=regex``."""
    conditions = []
    for part in filter(None, (raw.strip() for raw in text.split(';'))):
        found = [(part.find(operator), operator) for operator in OPERATORS if part.find(operator) > 0]
        if not found:
            msg = f'invalid filter "{part}": expected <field><operator><value>; the operators are =, != and ~='
            raise QueryError(msg)
        index, operator = min(found)
        value = part[index + len(operator):].strip()
        if operator == '~=':
            try:
                re.compile(value)
            except re.error as exc:
                msg = f'invalid regular expression in "{part}": {exc}'
                raise QueryError(msg) from exc
        conditions.append((check_field(part[:index].strip()), operator, value))
    if not conditions:
        msg = 'empty filter'
        raise QueryError(msg)
    return conditions


def _text(value: object) -> str:
    return '' if value is None else str(value).lower() if isinstance(value, bool) else str(value)


def matches(record: Record, conditions: list[tuple[str, str, str]], dat_root: Path | None = None) -> bool:
    """Whether a record meets every condition; a list matches with any of its values, no value is empty text."""
    for name, operator, wanted in conditions:
        value = record.status if name == 'settings.status' else value_of(record, name, dat_root)
        texts = [_text(one) for one in value] or [''] if isinstance(value, list) else [_text(value)]
        if operator == '~=':
            found = any(re.search(wanted, text, re.IGNORECASE) for text in texts)
        else:
            found = (wanted in texts) == (operator == '=')
        if not found:
            return False
    return True


# ---------------------------------------------------------------------- changes


def _read(pattern: re.Pattern, text: str, form: str) -> re.Match:
    found = pattern.match(text)
    if not found:
        msg = f'invalid {text!r}: use {form}'
        raise QueryError(msg)
    name = check_field(found[1], SETTINGS)
    if found[2] is not None and name not in LISTS:
        msg = f'{name} is not a list: only {", ".join(LISTS)} takes [number]'
        raise QueryError(msg)
    return found


def _check_index(name: str, index: int, size: int) -> None:
    if index >= size:
        msg = f'{name}[{index}] is out of range (it has {size})'
        raise QueryError(msg)


def changes_from(record: Record, sets: Iterable[str] = (), unsets: Iterable[str] = ()) -> dict[str, Any]:
    """Return the settings that ``field=value`` / ``field[0]=value`` and ``field`` / ``field[0]`` change."""
    changes, indexed = _parse(sets, unsets)
    if mixed := {name for name, _, _ in indexed} & changes.keys():
        msg = f'{", ".join(sorted(mixed))}: with and without [number] can not be mixed'
        raise QueryError(msg)
    for name in dict.fromkeys(name for name, _, _ in indexed):
        values: list[str | None] = list(value_of(record, name))
        size = len(values)
        for _, index, value in (one for one in indexed if one[0] == name):
            if value is not None and index == len(values):  # the next number adds one
                values.append(value)
                continue
            _check_index(name, index, size)
            values[index] = value
        changes[name] = [value for value in values if value is not None]
    return changes


def _parse(sets: Iterable[str], unsets: Iterable[str]) -> tuple[dict[str, Any], list[tuple[str, int, str | None]]]:
    """Return the changes of whole fields, and the ones of one entry of a list."""
    changes: dict[str, Any] = {}
    indexed: list[tuple[str, int, str | None]] = []
    for text in sets:
        name, index, value = _read(SET, text, 'field=value or field[number]=value').groups()
        if index is not None:
            indexed.append((name, int(index), value))
        elif name in LISTS:
            changes.setdefault(name, []).append(value)
        elif name in changes:
            msg = f'{name} is given two times'
            raise QueryError(msg)
        else:
            changes[name] = value
    for text in unsets:
        name, index = _read(UNSET, text, 'field or field[number]').groups()
        if index is not None:
            indexed.append((name, int(index), None))
        elif name in changes:
            msg = f'{name} is set and cleared at the same time'
            raise QueryError(msg)
        else:
            changes[name] = [] if name in LISTS else None
    return changes, indexed


def checked(changes: Mapping[str, Any]) -> dict[str, Any]:
    """Check the values of ``settings`` fields; return them by their short name, as the record has them."""
    result = {}
    for name, value in changes.items():
        short = check_field(name, SETTINGS).split('.')[1]
        try:
            result[short] = SettingsGroup.check(short, value, name)
        except CheckError as exc:
            raise QueryError(str(exc)) from None
        if name in LISTS and result[short] is None:
            result[short] = []
    return result
