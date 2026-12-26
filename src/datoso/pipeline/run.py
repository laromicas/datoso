"""Phase 2 of a run (O6, stages 6-10): place each planned DAT, and the report."""
from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from datoso.dats import detect_format
from datoso.domain.owner import Owners
from datoso.domain.plan import Action
from datoso.errors import SeedProcessError
from datoso.features.merge import Merge, Merged, edits_for, index_of
from datoso.features.mia import Mias
from datoso.pipeline.datroot import find_original
from datoso.pipeline.planner import BUILDS, Planner
from datoso.pipeline.sources import folder_files, holds
from datoso.store.records import Location, State

if TYPE_CHECKING:
    from datoso.features.merge import RomIndex
    from datoso.pipeline.missing import RenameQuestion
    from datoso.pipeline.planner import Item, Workspace
    from datoso.pipeline.sources import Files
    from datoso.seed.api import SeedDefinition
    from datoso.store.records import Record

logger = logging.getLogger(__name__)


Transform = Callable[[Path, str], None]  # the built DAT file and its seed:name


class SourceChangedError(SeedProcessError):
    """The downloaded file is not the one that was planned."""


@dataclass(frozen=True)
class DatResult:
    """What was done with one DAT."""

    key: str
    action: Action
    reason: str = ''
    origin: str | None = None  # its place before
    place: str | None = None  # its place now
    warnings: tuple[str, ...] = ()
    merged: Merged | None = None
    versions: tuple[str | None, str | None] = (None, None)  # its date (or version) before and now


@dataclass
class RunReport:
    """The result of a run."""

    seed: str
    results: list[DatResult] = field(default_factory=list)
    marked: list[str] = field(default_factory=list)  # children to build at their own next run
    planned_only: bool = False
    stopped: bool = False

    def count(self, action: Action) -> int:
        """Return how many DATs had this result."""
        return sum(result.action is action for result in self.results)

    @property
    def exit_code(self) -> int:
        """0, or 1 if a DAT had an error or a conflict (O5)."""
        return int(any(result.action in (Action.ERROR, Action.CONFLICT) for result in self.results))


def _is_placed(record: Record) -> bool:
    return record.status == 'enabled' and bool(record.placement.file)


def _to_rebuild(record: Record) -> Record:
    if record.state.reprocess or not _is_placed(record):
        return record
    return replace(record, state=replace(record.state, reprocess=True))


def _text(place: Location) -> str | None:
    return f'{place.path}/{place.file}' if place.path is not None and place.file else None


def process_seed(  # noqa: PLR0913
    definition: SeedDefinition, work: Workspace, *, dat_filter: str | None = None, dry_run: bool = False,
    allow_older: bool = False, wait: bool = True, timeout: float | None = None,
    on_plan: Callable[[list[DatResult]], None] | None = None, on_result: Callable[[DatResult], None] | None = None,
    stop: Callable[[], bool] = lambda: False, transforms: tuple[Transform, ...] = (),
    ask: Callable[[RenameQuestion], Any] | None = None,
) -> RunReport:
    """Process the download of a seed; ``dry_run`` only plans. ``stop`` is asked before each DAT.

    ``transforms`` change each built DAT file before it is placed (plugins). ``ask`` answers the questions about new
    names; a dry run asks nothing.
    """
    locks, report = work.store.locks, RunReport(definition.name, planned_only=dry_run)

    def add(result: DatResult) -> None:
        report.results.append(result)
        if on_result:
            on_result(result)
    shared, own = locks.store(shared=True), locks.seed(definition.name)
    shared.acquire(wait=wait, timeout=timeout)
    try:
        own.acquire(wait=wait, timeout=timeout)
        work.store.load()
        planner = Planner(definition, work, allow_older=allow_older)
        if not dry_run:
            for record in work.store.records(definition.name):
                planner.datroot.clean(record.placement)
        items = planner.run(dat_filter, None if dry_run else ask)
        plan = [planned(item) for item in items]
        if on_plan:
            on_plan(plan)
        if dry_run:
            for result in plan:
                add(result)
            return report
        executor = Executor(planner, transforms)
        for item in items:
            if stop():
                report.stopped = True
                break
            add(executor.run(item))
        report.marked = executor.mark_children()
        _save_run(report, work, complete=not dat_filter and not report.stopped)
    finally:
        own.release()
        shared.release()
    return report


def planned(item: Item) -> DatResult:
    """Return the result that an item will have if nothing fails."""
    return DatResult(item.key, item.plan.action, item.plan.reason,
                     _text(item.previous.placement) if item.previous else None,
                     _text(item.after.target) if item.after else None,
                     (item.plan.warning,) if item.plan.warning else (),
                     versions=(_version(item.previous), _version(item.after)))


def _version(record: Record | None) -> str | None:
    return (record.source.stamp.date or record.source.stamp.version) if record else None


def _save_run(report: RunReport, work: Workspace, *, complete: bool) -> None:
    fetched = work.store.manifest['runs'].get(report.seed, {}).get('fetched', {})
    counts = {action.value: number for action in Action if (number := report.count(action))}
    work.store.update_run(report.seed, 'processed', {
        'time': datetime.now(UTC).isoformat(timespec='seconds'), 'complete': complete, 'results': counts,
    } | ({'download': fetched['download']} if complete and fetched.get('download') else {}))


class Executor:
    """Executes the items of a plan."""

    def __init__(self, planner: Planner, transforms: tuple[Transform, ...] = ()) -> None:
        """Use the settings and the store of the planner."""
        self.transforms = transforms
        self.planner, self.store, self.datroot = planner, planner.store, planner.datroot
        self.built: set[str] = set()
        self.renamed: dict[str, str] = {}  # done: old seed:name -> new one
        self.owners = Owners(self.store.records())
        self._parents: dict[str, tuple[object, RomIndex]] = {}

    def run(self, item: Item) -> DatResult:
        """Do one item, under the locks of the DAT and its parents; an error leaves the DAT as it was."""
        if item.plan.action in (Action.MISSING, Action.VANISHED):
            return self._missing(item)
        if item.after is None or item.plan.action in (Action.SKIP, Action.CONFLICT, Action.ERROR, Action.SKIP_OLDER):
            self._is_back(item)
            return planned(item)
        try:
            keys = [(item.seed, item.name)]
            keys += [tuple(parent.split(':', 1)) for parent in self.planner.parents(item.after) if ':' in parent]
            keys += [(item.renamed.seed, item.renamed.name)] if item.renamed else []
            with self.store.locks.dats(keys):
                item = self._checked(item)
                try:
                    return self._do(item)
                except SourceChangedError:
                    return self._do(self.planner.again(item))
        except Exception as exc:
            logger.debug('%s', item.key, exc_info=exc)
            if item.renamed:
                self.planner.renamed.pop(item.renamed.key, None)
            text = str(exc) if isinstance(exc, SeedProcessError) else f'{type(exc).__name__}: {exc}'
            return replace(planned(item), action=Action.ERROR, reason=text,
                           place=_text(item.previous.placement) if item.previous else None)

    def _checked(self, item: Item) -> Item:
        """Plan again if the record changed since the plan (another process, or a hand edit)."""
        self.store.refresh(item.seed)
        current = self.store.get(item.seed, item.name)
        item = replace(item, before=self._follow(item.before), after=self._follow(item.after),
                       renamed=self._follow(item.renamed))
        if item.renamed and self.store.get(item.renamed.seed, item.renamed.name) != item.renamed:
            msg = f'the record of its old name ({item.renamed.name}) changed during the run; run it again'
            raise SeedProcessError(msg)
        if (current.to_json() if current else None) == (item.before.to_json() if item.before else None):
            return item
        if item.found is None or current is None:
            msg = 'its record changed during the run; run it again'
            raise SeedProcessError(msg)
        return self.planner.again(item)

    def _follow(self, record: Record | None) -> Record | None:
        """Return a record with the new names that this run gave to its parents and its owner."""
        if record is None:
            return None
        settings, done = record.settings, self.renamed
        if not done.keys() & {settings.owner, *settings.parent}:
            return record
        return replace(record, settings=replace(
            settings, parent=[done.get(key, key) for key in settings.parent],
            owner=done.get(settings.owner, settings.owner)))

    def _rename(self, old: Record, new: Record) -> None:
        """Close the record of the old name, and write the new one in the records that name it."""
        self.store.save(replace(old, settings=replace(old.settings, status='replaced_by', replaced_by=new.key),
                                placement=Location(), state=State()))
        self.owners.remove(old)
        self.renamed[old.key] = new.key
        self.store.refresh_all()
        for record in list(self.store.records()):
            if self._follow(record) is not record:
                self.store.change(record.seed, record.name, self._follow)

    def _missing(self, item: Item) -> DatResult:
        """Save how long a DAT is missing, on its record as it is now."""
        def edit(current: Record) -> Record:
            if current.status != 'enabled':
                return current
            state = replace(current.state, missing_runs=item.after.state.missing_runs,
                            missing_since=item.after.state.missing_since)
            settings = replace(current.settings, status=item.after.settings.status)
            if (state, settings) == (current.state, current.settings):
                return current
            return replace(current, state=state, settings=settings)
        self.store.change(item.seed, item.name, edit)
        return planned(item)

    def _is_back(self, item: Item) -> None:
        """Forget that a DAT was missing: it is in the download, also if it is not used."""
        record = self.store.get(item.seed, item.name) if item.found else None
        if record and record.state.missing_runs:
            self.store.change(item.seed, item.name,
                              lambda current: replace(current, state=State(current.state.reprocess)))

    def _do(self, item: Item) -> DatResult:
        if item.plan.action not in (*BUILDS, Action.MOVE):
            return self._place(item)
        with self.store.locks.place(item.after.target.path):  # until it is saved, no other run can take the place
            return self._place(item)

    def _place(self, item: Item) -> DatResult:
        action, before, after = item.plan.action, item.before, item.after
        result = planned(item)
        if action in (*BUILDS, Action.MOVE):
            self._check_owner(after)
        if action in BUILDS:
            merged, warnings = self._build(item)
            result = replace(result, merged=merged, warnings=(*result.warnings, *warnings))
            self.built.add(item.key)
        elif action is Action.MOVE:
            self.datroot.move(before.placement, after.target)
        elif action is Action.DISABLE:
            self.datroot.remove(before.placement)
            self.store.save(replace(before, placement=Location(), state=State()))
            self.owners.remove(before)
            return replace(result, place=None)
        elif action is not Action.UNCHANGED:
            return result
        state = State()
        if item.found is None:  # it was not in the download: it is still missing
            state = replace(after.state, reprocess=None if action in BUILDS else after.state.reprocess)
        saved = replace(after, placement=replace(after.target), state=state)
        if before is None or saved.to_json() != before.to_json():
            self.store.save(saved)
        self.owners.remove(saved)
        if item.renamed:
            self._rename(item.renamed, saved)
        self.owners.add(saved)
        return result

    def _check_owner(self, after: Record) -> None:
        """Stop if another DAT has the place now: one that this run did not move yet, or of another process."""
        if self.store.refresh_all():
            self.owners = Owners(self.store.records())
        owner = self.owners.conflict(after)
        if owner and self.planner.renamed.get(owner) != after.key:
            msg = f'{after.target.path} still belongs to {owner}; run it again'
            raise SeedProcessError(msg)

    # ------------------------------------------------------------------ building

    def _build(self, item: Item) -> tuple[Merged | None, list[str]]:
        before, after = item.previous, item.after
        merge, warnings = self._merge(after, mia=self._marks_mia(item))
        merged = Merged()

        def build(original: Path, target: Path) -> None:
            is_dat = detect_format(original) is not None
            if merge and is_dat:
                edits, done = edits_for(original, merge)
                edits.apply(original, target)
                merged.add(done)
            else:
                shutil.copyfile(original, target)
            for transform in self.transforms if is_dat else ():
                transform(target, item.key)
        self.datroot.place(self._originals(item), after.target, build, keep=self.planner.merges(after),
                           ours=before is not None and self.datroot.same(before.placement, after.target))
        if before and before.placement.file and not self.datroot.same(before.placement, after.target):
            self.datroot.remove(before.placement)
        if merged.crc_only:
            what = 'removed' if merge.crc_only else 'kept ([PROCESS] DedupeCrcOnly = true removes them)'
            warnings.append(f'{len(merged.crc_only)} roms match a parent by CRC32 and size only: {what}')
        return merged if merge else None, warnings

    def _marks_mia(self, item: Item) -> bool:
        """Whether the DAT's source marks MIA roms (a DAT that is not in the download: the source it came from)."""
        if item.found:
            return item.found.source.mia
        path = Path(item.after.source.file or '')
        return any(source.mia and holds(source, self.planner.dats, path)
                   for source in self.planner.definition.sources_for(self.planner.context.settings))

    def _originals(self, item: Item) -> Files:
        """Return the files to build from: they must be the ones of ``source.hash``."""
        wanted, candidates = item.after.source.hash, []
        if item.found:
            candidates.append(item.found.files)
        if item.before:
            candidates.append(self.datroot.originals(item.before.placement))
            candidates.append(self._downloaded(item))
            candidates.append(self.datroot.files(item.before.placement))
        found = find_original(wanted, candidates)
        if found is None:
            if item.found and not item.plan.older:
                msg = 'the downloaded file changed during the run; run it again'
                raise SourceChangedError(msg)
            msg = 'its original file was not found (no .bak, and the download has another one)'
            raise SeedProcessError(msg)
        return found

    @staticmethod
    def _downloaded(item: Item) -> Files:
        path = Path(item.before.source.file or '')
        if path.is_file():
            return {'': path}
        patterns = item.found.source.folder_files if item.found else ('*.dat', '*.xml')
        return folder_files(path, patterns) if item.before.source.file and path.is_dir() else {}

    def _merge(self, record: Record, *, mia: bool) -> tuple[Merge, list[str]]:
        planner, indexes, warnings = self.planner, [], []
        for key in planner.parents(record):
            index = self._parent(key)
            if index is None:
                warnings.append(f'its parent {key} is not in the DatRoot: not deduped against it')
            else:
                indexes.append(index)
        settings = planner.settings
        return Merge(
            automerge=planner.automerges(record), parents=tuple(indexes),
            crc_only=settings.boolean('PROCESS', 'DedupeCrcOnly', seed=planner.seed),
            mias=self._mias if mia and settings.boolean(
                'PROCESS', 'ProcessMissingInAction', seed=planner.seed) else None,
            whole_sets=settings.boolean('PROCESS', 'MarkAllRomsInSet', seed=planner.seed)), warnings

    @cached_property
    def _mias(self) -> Mias:
        return Mias.load(self.planner.work.mias) if self.planner.work.mias else Mias()

    def _parent(self, key: str) -> RomIndex | None:
        """Return the roms of a parent as it is in the DatRoot (the last one read is kept in memory)."""
        seed, _, name = key.partition(':')
        self.store.refresh(seed)
        record = self.store.get(seed, name)
        files = self.datroot.files(record.placement) if record else {}
        if not files:
            return None
        state = [(str(path), path.stat().st_mtime_ns, path.stat().st_size) for path in files.values()]
        if key not in self._parents or self._parents[key][0] != state:
            self._parents.clear()
            self._parents[key] = (state, index_of(files.values()))
        return self._parents[key][1]

    def mark_children(self) -> list[str]:
        """Mark the children of the built DATs that this run did not build (another seed, or a filtered run)."""
        marked = []
        for key in sorted(self.planner.graph().children(self.built) - self.built):
            seed, name = key.split(':', 1)
            with self.store.locks.dats([(seed, name)]):  # its own run can be building it
                record = self.store.change(seed, name, _to_rebuild)
            if record and _is_placed(record):
                marked.append(key)
        return marked
