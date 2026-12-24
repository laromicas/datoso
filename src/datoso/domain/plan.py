"""What to do with one DAT (O6, decision 6): decided from its record and the downloaded file, before any write."""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING

from datoso.domain.stamp import Order, compare, release_of

if TYPE_CHECKING:
    from datoso.store.records import Record


class Action(StrEnum):
    """The plan results of O6."""

    UNCHANGED = 'Unchanged'
    CREATE = 'Create'
    UPDATE = 'Update'
    SKIP_OLDER = 'SkipOlder'
    MOVE = 'Move'
    REPROCESS = 'Reprocess'
    DISABLE = 'Disable'
    SKIP = 'Skip'
    CONFLICT = 'Conflict'
    RENAME = 'Rename'
    VANISHED = 'Vanished'
    MISSING = 'Missing'
    ERROR = 'Error'


@dataclass(frozen=True)
class Policy:
    """The settings that change a plan."""

    older: str = 'skip'  # OlderPolicy: skip or replace
    allow_older: bool = False  # --allow-older, for one run
    overwrite: bool = False  # PROCESS.Overwrite
    date_format: str | None = None


@dataclass(frozen=True)
class Plan:
    """The decision for one DAT, why, and a warning if it was not certain."""

    action: Action
    reason: str = ''
    warning: str | None = None
    older: bool = False  # the download is older than the placed DAT, whose source stays

    def warn(self, text: str) -> Plan:
        """Return the plan with one more warning."""
        return replace(self, warning=f'{self.warning}; {text}' if self.warning else text)


def plan_dat(  # noqa: PLR0911 - one return per plan result
    record: Record | None, new: Record, policy: Policy, *, conflict: str | None = None, rebuild: str | None = None,
) -> Plan:
    """Decide what to do with ``new`` (the downloaded DAT: source, naming, calculated, target) given its ``record``.

    ``conflict``: the ``seed:name`` that has the target place; ``rebuild``: why the DAT must be built again although
    its source is the same (a parent changed, a setting changed).
    """
    if record is not None and (stopped := _by_status(record)):
        return stopped
    if conflict:
        return Plan(Action.CONFLICT, f'{new.target.path} belongs to {conflict}')
    if record is None:
        return Plan(Action.CREATE)
    source = _by_source(record, new, policy)
    if source.action is Action.UPDATE:
        return source
    if policy.overwrite:
        rebuild = rebuild or 'Overwrite'
    elif record.state.reprocess:
        rebuild = rebuild or 'marked for reprocessing'
    older = source.action is Action.SKIP_OLDER
    if rebuild:
        return Plan(Action.REPROCESS, rebuild, source.warning, older)
    if (record.placement.path, record.placement.file) != _place_for(record, new, source):
        return Plan(Action.MOVE, f'{record.placement.path} → {new.target.path}', source.warning, older)
    return source


def _by_status(record: Record) -> Plan | None:
    if record.status == 'disabled':
        return Plan(Action.DISABLE if record.placement.file else Action.SKIP, 'disabled')
    if record.status == 'owned_by':
        return Plan(Action.SKIP, f'owned by {record.settings.owner}')
    if record.status == 'replaced_by':
        return Plan(Action.SKIP, f'replaced by {record.settings.replaced_by}')
    return None


def _by_source(record: Record, new: Record, policy: Policy) -> Plan:  # noqa: PLR0911
    """Compare the downloaded file with the one the record was made from (decision 6)."""
    if not record.placement.file:
        return Plan(Action.UPDATE, 'not placed yet')
    if record.source.hash is not None and record.source.hash == new.source.hash:
        return Plan(Action.UNCHANGED)
    old_stamp, new_stamp = record.source.stamp, new.source.stamp
    if (release_of(old_stamp) is None) != (release_of(new_stamp) is None):
        return Plan(Action.UPDATE, 'the other kind (dated or release number)')
    order = compare(old_stamp, new_stamp, policy.date_format)
    if order is Order.EQUAL and record.source.hash is None:
        return Plan(Action.UNCHANGED, 'same stamp (the record had no hash yet)')
    if order is Order.OLDER and policy.older == 'skip' and not policy.allow_older:
        return Plan(Action.SKIP_OLDER, 'the placed DAT is newer', older=True)
    if order is Order.UNKNOWN:
        return Plan(Action.UPDATE, 'changed', 'can not tell which DAT is newer: replaced')
    return Plan(Action.UPDATE, 'newer' if order is Order.NEWER else 'changed')


def _place_for(record: Record, new: Record, source: Plan) -> tuple[str | None, str | None]:
    """Return the wanted place of a DAT whose source stays (a skipped older download does not rename the file)."""
    keep_name = source.action is Action.SKIP_OLDER and not record.settings.file
    return new.target.path, record.placement.file if keep_name else new.target.file
