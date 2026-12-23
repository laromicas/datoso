"""The 2.0 record (decision 2b): one DAT of one seed, grouped by owner, read and written as plain JSON.

``settings`` belongs to the user; ``source`` to the parser; ``naming`` to the namer (its raw output); ``calculated``
and ``target`` to the resolver; ``placement`` to the DatRoot writer; ``state`` to datoso for work not done yet.
``None`` values and empty groups are not written. Reading checks every field (decision 3c): an error names the
file, the record and the field.
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, ClassVar

from datoso.checker import CheckError, as_bool, as_choice, as_int, as_list, as_optional_str

STATUSES = ('enabled', 'disabled', 'owned_by', 'replaced_by', 'vanished')


class RecordError(CheckError):
    """A record in a seed file is not valid."""


def _read_group(cls: type, data: object, where: str) -> Any:  # noqa: ANN401
    if data is None:
        return cls()
    if not isinstance(data, dict):
        msg = f'{where} must be an object, not {data!r}'
        raise RecordError(msg)
    names = {f.name for f in fields(cls)}
    unknown = sorted(set(data) - names)
    if unknown:
        msg = f'{where}: unknown field(s) {", ".join(unknown)} (known: {", ".join(sorted(names))})'
        raise RecordError(msg)
    return cls(**{name: cls.check(name, value, f'{where}.{name}') for name, value in data.items()})


class Group:
    """A record group: its fields, how each is checked, and its JSON without empty values."""

    checks: ClassVar[dict[str, Any]] = {}

    @classmethod
    def check(cls, name: str, value: object, where: str) -> object:
        """Check one field value (``None`` is always allowed: the field is not set)."""
        return None if value is None else cls.checks.get(name, as_optional_str)(value, where)

    def to_json(self) -> dict:
        """Return the fields that are set (not ``None``, not an empty list or object)."""
        result = {}
        for f in fields(self):  # type: ignore[arg-type]
            value = getattr(self, f.name)
            if value is None or value in ([], {}):
                continue
            result[f.name] = value
        return result


@dataclass
class SettingsGroup(Group):
    """What the user sets (``dat --set``, the browser); datoso writes only ``status`` vanished / replaced_by."""

    status: str | None = None
    owner: str | None = None  # seed:name of the owner, with status owned_by
    replaced_by: str | None = None  # seed:name of the new record, with status replaced_by
    automerge: bool | None = None
    parent: list[str] = field(default_factory=list)  # seed:name of each parent
    path: str | None = None  # replaces the calculated path
    file: str | None = None  # replaces the calculated file name only

    checks: ClassVar[dict[str, Any]] = {
        'status': lambda value, where: as_choice(value, where, STATUSES),
        'automerge': as_bool,
        'parent': as_list,
    }


@dataclass
class Stamp(Group):
    """How new a source file is: its date and its version, as the DAT gives them."""

    date: str | None = None
    version: str | None = None


@dataclass
class Source(Group):
    """The downloaded file: written by the parser."""

    file: str | None = None
    full_name: str | None = None
    hash: str | None = None  # sha1:<hex> of the downloaded file (decision 6)
    stamp: Stamp = field(default_factory=Stamp)

    checks: ClassVar[dict[str, Any]] = {'stamp': lambda value, where: _read_group(Stamp, value, where)}

    def __post_init__(self) -> None:  # noqa: D105
        if self.stamp is None:
            self.stamp = Stamp()

    def to_json(self) -> dict:  # noqa: D102
        result = super().to_json()
        stamp = self.stamp.to_json()
        if stamp:
            result['stamp'] = stamp
        else:
            result.pop('stamp', None)
        return result


@dataclass
class Naming(Group):
    """The namer's raw output, before the resolver (O4b.3.1): a recalculation needs no DAT."""

    company: str | None = None
    system: str | None = None
    collection: str | None = None
    suffixes: list[str] = field(default_factory=list)
    modifier: str | None = None
    system_type: str | None = None
    prefix: str | None = None  # 'AUTO' stays AUTO here
    tags: list[str] = field(default_factory=list)  # words for the sheet's if_suffix rows (O4b.2.1)

    checks: ClassVar[dict[str, Any]] = {'suffixes': as_list, 'tags': as_list}


@dataclass
class Calculated(Group):
    """The resolver's result."""

    path: str | None = None
    file: str | None = None
    company: str | None = None
    system: str | None = None
    collection: str | None = None
    system_type: str | None = None
    prefix: str | None = None


@dataclass
class Location(Group):
    """A DatRoot place: ``path`` relative to the DatRoot (absolute when it starts with / or ~), ``file`` a name."""

    path: str | None = None
    file: str | None = None


@dataclass
class State(Group):
    """Work datoso has not done yet."""

    reprocess: bool | None = None
    missing_runs: int | None = None
    missing_since: str | None = None

    checks: ClassVar[dict[str, Any]] = {'reprocess': as_bool,
                                        'missing_runs': lambda value, where: as_int(value, where, minimum=0)}


GROUPS: dict[str, type[Group]] = {
    'settings': SettingsGroup, 'source': Source, 'naming': Naming, 'calculated': Calculated,
    'target': Location, 'placement': Location, 'state': State,
}


@dataclass
class Record:
    """One DAT of one seed. ``name`` (the key in the seed file) and ``seed`` (the file) are its identity."""

    seed: str
    name: str
    settings: SettingsGroup = field(default_factory=SettingsGroup)
    source: Source = field(default_factory=Source)
    naming: Naming = field(default_factory=Naming)
    calculated: Calculated = field(default_factory=Calculated)
    target: Location = field(default_factory=Location)
    placement: Location = field(default_factory=Location)
    state: State = field(default_factory=State)

    @property
    def key(self) -> str:
        """``seed:name``, as parents and owners refer to a record."""
        return f'{self.seed}:{self.name}'

    @property
    def status(self) -> str:
        """The record's status (``enabled`` when none is set)."""
        return self.settings.status or 'enabled'

    def to_json(self) -> dict:
        """Return the record's JSON (the value under its name in the seed file): only the groups that are set."""
        groups = {name: getattr(self, name).to_json() for name in GROUPS}
        return {name: group for name, group in groups.items() if group}

    @classmethod
    def from_json(cls, seed: str, name: str, data: object, where: str = '') -> Record:
        """Read and check a record; ``where`` (e.g. the file) starts the error messages."""
        place = f'{where}: "{name}"' if where else f'"{name}"'
        if not isinstance(data, dict):
            msg = f'{place} must be an object, not {data!r}'
            raise RecordError(msg)
        unknown = sorted(set(data) - set(GROUPS))
        if unknown:
            msg = f'{place}: unknown group(s) {", ".join(unknown)} (known: {", ".join(GROUPS)})'
            raise RecordError(msg)
        try:
            groups = {group: _read_group(GROUPS[group], data.get(group), f'{place}: {group}') for group in GROUPS}
        except RecordError:
            raise
        except CheckError as exc:  # a field's value: the message already names the file, record and field
            raise RecordError(str(exc)) from None
        return cls(seed=seed, name=name, **groups)
