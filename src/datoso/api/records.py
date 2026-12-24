"""Find and edit records (decisions 5a, 5b, 2d.2, O4b.3.2): the CLI and the browser use this same logic."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal

from datoso.api.errors import DatosoError, EditConflictError, FollowUpNeededError, LockedError, QueryError
from datoso.api.query import checked, matches, parse_filter
from datoso.domain.owner import Owners
from datoso.domain.parents import ParentGraph
from datoso.domain.plan import Action, Plan
from datoso.errors import SeedProcessError
from datoso.pipeline import Item, Planner
from datoso.pipeline.planner import contents_place
from datoso.pipeline.run import Executor
from datoso.store.records import Location

if TYPE_CHECKING:
    from datoso.api.app import Datoso
    from datoso.store import Record

FollowUp = Literal['now', 'next']
Changes = Mapping[str, Any] | Callable[['Record'], Mapping[str, Any]]


@dataclass(frozen=True)
class MoveQuestion:
    """``ask``: move these DATs now? ``True``/``False``; no: the next run moves them."""

    moves: tuple[tuple[str, str, str], ...]  # seed:name, from, to


@dataclass(frozen=True)
class EditResult:
    """What an edit did with one record."""

    key: str
    saved: bool
    done: Action | None = None  # what was done with its DAT now
    pending: bool = False  # the next run does the rest
    error: str = ''
    conflict: bool = False  # not saved: the record changed since it was read (``Records.get`` gives the new one)


@dataclass(frozen=True)
class EditPreview:
    """What an edit will need: nothing is saved yet."""

    changed: tuple[str, ...] = ()  # seed:name
    rebuild: tuple[str, ...] = ()  # the ones to build again: ``follow_up`` is needed
    moves: tuple[tuple[str, str, str], ...] = ()  # seed:name, from, to


@dataclass
class EditReport:
    """What an edit did."""

    results: list[EditResult] = field(default_factory=list)
    marked: list[str] = field(default_factory=list)  # children to build at their own next run

    @property
    def exit_code(self) -> int:
        """1 if a record was not saved."""
        return int(any(not one.saved for one in self.results))


@dataclass
class _Edit:
    old: Record
    new: Record
    rebuild: bool  # automerge or the parents change
    move: bool


def _place(place: Location) -> str:
    return f'{place.path}/{place.file}'


def retarget(old: Record, new: Record) -> Location:
    """Return the target of a record whose ``settings`` changed."""
    settings, calculated, target = new.settings, new.calculated, old.target
    before = old.settings.path or old.calculated.path
    if target.file and before == _place(target):  # its contents are in the path itself
        return contents_place(new.name, settings, calculated)
    file = calculated.file if old.settings.file else target.file
    return Location(settings.path or calculated.path or target.path, settings.file or file or calculated.file)


class Records:
    """The records of an application."""

    def __init__(self, app: Datoso) -> None:
        """Use the store of ``app``."""
        self.app = app

    # ------------------------------------------------------------------ reading

    def all(self, seed: str | None = None) -> list[Record]:
        """Return every record (of one seed)."""
        return list(self.app.store.records(seed))

    def get(self, key: str) -> Record:
        """Return the record ``seed:name``."""
        seed, found, name = key.partition(':')
        record = self.app.store.get(seed, name) if found else None
        if record is None:
            msg = f'there is no DAT {key}' if found else f'{key} is not seed:name'
            raise QueryError(msg)
        return record

    def find(self, text: str) -> list[Record]:
        """Return the records of a filter: ``settings.status=disabled;seed=redump``."""
        conditions, root = parse_filter(text), self.app.paths.dat_root
        return self.app.store.find(lambda record: matches(record, conditions, root))

    # ------------------------------------------------------------------ writing

    def delete(self, keys: Iterable[str]) -> int:
        """Remove records; their DATs stay in the DatRoot."""
        records = [self.get(key) for key in keys]
        for record in records:
            with self.app.locked(record.seed, wait=False):
                self.app.store.delete(record.seed, record.name)
        return len(records)

    def set(self, records: Iterable[Record], changes: Changes, *, follow_up: FollowUp | None = None,
            move: bool | None = None, ask: Callable[[MoveQuestion], Any] | None = None) -> EditReport:
        """Change ``settings`` fields: ``{'settings.automerge': True}``, or a function that gives them for a record.

        ``follow_up``: build the placed DATs again ``now`` or at the ``next`` run; needed if automerge or the parents
        change (``FollowUpNeededError``). ``move``: move the DATs whose place changes now; ``None`` asks, and with no
        ``ask`` the next run moves them. An error, or a record that changed since it was read, saves nothing of it.
        """
        edits, needs = self._plan(records, changes)
        if follow_up is None and needs.rebuild:
            raise FollowUpNeededError(list(needs.rebuild))
        if needs.moves and move is None:
            move = bool(ask and ask(MoveQuestion(needs.moves)))
        report = EditReport()
        for edit in edits:
            now = (edit.rebuild and follow_up == 'now') or (edit.move and move)
            report.results.append(self._now(edit, report, move=bool(move)) if now else self._save(edit))
        return report

    def preview(self, records: Iterable[Record], changes: Changes) -> EditPreview:
        """Check an edit (``QueryError``) and say what it needs; nothing is saved."""
        return self._plan(records, changes)[1]

    def _plan(self, records: Iterable[Record], changes: Changes) -> tuple[list[_Edit], EditPreview]:
        edits = [edit for record in records if (edit := self._edit(record, changes))]
        self._check(edits)
        return edits, EditPreview(
            tuple(edit.new.key for edit in edits), tuple(edit.new.key for edit in edits if edit.rebuild),
            tuple((edit.new.key, _place(edit.old.placement), _place(edit.new.target)) for edit in edits if edit.move))

    def _edit(self, record: Record, changes: Changes) -> _Edit | None:
        values = checked(changes(record) if callable(changes) else changes)
        settings = replace(record.settings, **values)
        if settings.status == 'enabled':
            settings.status = None
        if settings == record.settings:
            return None
        new = replace(record, settings=settings)
        try:
            new.target = retarget(record, new)
        except SeedProcessError as exc:
            raise QueryError(str(exc)) from exc
        if settings.status == 'owned_by' and 'owner' not in values:
            settings.owner = Owners(self.app.store.records()).conflict(new) or settings.owner
        placed = {record.status, new.status} == {'enabled'} and bool(record.placement.file)
        same_merge = (bool(settings.automerge), settings.parent) == (bool(record.settings.automerge),
                                                                    record.settings.parent)
        moves = placed and new.target not in (record.target, record.placement)
        return _Edit(record, new, placed and not same_merge, moves)

    def _check(self, edits: list[_Edit]) -> None:
        """Check the DATs that the settings point to."""
        known = {record.key: record for record in self.app.store.records()} | {edit.new.key: edit.new for edit in edits}
        for edit in edits:
            settings = edit.new.settings
            for status, name in (('owned_by', 'owner'), ('replaced_by', 'replaced_by')):
                if settings.status == status and getattr(settings, name) not in known:
                    msg = f'{edit.new.key}: the status {settings.status} needs settings.{name}=seed:name of a DAT'
                    raise QueryError(msg)
            for parent in settings.parent:
                if parent not in known:
                    msg = f'{edit.new.key}: there is no DAT {parent} to be its parent'
                    raise QueryError(msg)
        cycles = ParentGraph({key: list(record.settings.parent) for key, record in known.items()}).cycles
        if wrong := sorted(cycles & {edit.new.key for edit in edits if edit.new.settings.parent}):
            msg = f'{", ".join(wrong)}: a DAT can not be its own parent, also through another one'
            raise QueryError(msg)

    def _save(self, edit: _Edit) -> EditResult:
        if edit.rebuild:
            edit.new.state = replace(edit.new.state, reprocess=True)
        try:
            self.app.store.save_if_unchanged(edit.new, edit.old)
        except (EditConflictError, LockedError) as exc:
            return EditResult(edit.new.key, saved=False, error=str(exc), conflict=isinstance(exc, EditConflictError))
        return EditResult(edit.new.key, saved=True, pending=edit.rebuild or edit.move)

    def _now(self, edit: _Edit, report: EditReport, *, move: bool) -> EditResult:
        """Build or move the DAT now; the record is saved only if that is done."""
        old, new = edit.old, edit.new
        wanted = new.target
        after = replace(new, target=wanted if move or not edit.move else replace(old.placement))
        plan = Plan(Action.REPROCESS, 'its settings changed', older=True) if edit.rebuild else Plan(Action.MOVE)
        try:
            planner = Planner(self.app.seeds.load(new.seed), self.app.work)
            with self.app.locked(new.seed, wait=False):
                executor = Executor(planner, self.app.transforms)
                result = executor.run(Item(new.seed, new.name, plan, old, after))
                if result.action is Action.ERROR:
                    return EditResult(new.key, saved=False, error=result.reason,
                                      conflict=self.app.store.get(new.seed, new.name) != old)
                report.marked += executor.mark_children()
                if after.target != wanted:  # the move waits for the next run
                    saved = self.app.store.get(new.seed, new.name)
                    self.app.store.save(replace(saved, target=wanted))
        except (DatosoError, LockedError) as exc:
            return EditResult(new.key, saved=False, error=str(exc))
        return EditResult(new.key, saved=True, done=result.action, pending=after.target != wanted)
