"""Phase 1 of a run (O5, O6 stages 1-5): what to do with each DAT, with no writes."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from datoso.domain.owner import Owners
from datoso.domain.parents import ParentGraph
from datoso.domain.plan import Action, Plan, Policy, plan_dat
from datoso.domain.release import Use, record_name, uses
from datoso.domain.resolve import Systems, raw_naming, resolve, target_of
from datoso.domain.stamp import Order, compare
from datoso.errors import SeedProcessError
from datoso.pipeline.datroot import DatRoot
from datoso.pipeline.sources import find
from datoso.seed.api import NameContext, SeedSettings
from datoso.store.records import Location, Record, SettingsGroup, Stamp
from datoso.store.records import Source as RecordSource

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from datoso.pipeline.sources import Found
    from datoso.seed.api import NameParts, SeedDefinition
    from datoso.settings import Settings
    from datoso.store import Store

BUILDS = (Action.CREATE, Action.UPDATE, Action.REPROCESS)  # they write a new DAT: its children are built again
STAYS = (Action.UNCHANGED, Action.MOVE, Action.SKIP_OLDER)  # the same content: a changed parent makes it a rebuild


@dataclass
class Workspace:
    """Where a run works."""

    settings: Settings
    store: Store
    downloads: Path
    dat_root: Path
    systems: Systems = field(default_factory=Systems)
    mias: Path | None = None  # mia.json

    @property
    def prefixes(self) -> Mapping[str, str]:
        """``[PREFIXES]``."""
        return self.settings.items('PREFIXES')


@dataclass
class Item:
    """One DAT of a run: its record before and after, and what to do."""

    seed: str
    name: str
    plan: Plan
    before: Record | None = None
    after: Record | None = None
    found: Found | None = None

    @property
    def key(self) -> str:
        """``seed:name``."""
        return f'{self.seed}:{self.name}'


@dataclass
class _Named:
    """A DAT that has been named."""

    found: Found
    parts: NameParts
    seed: str
    name: str
    full_name: str | None
    stamp: Stamp
    use: Use = Use.NORMAL

    @property
    def key(self) -> tuple[str, str]:
        return self.seed, record_name(self.name) if self.use is Use.OWN_RECORD else self.name


class Planner:
    """Plans the DATs of one seed's download."""

    def __init__(self, definition: SeedDefinition, work: Workspace, *, allow_older: bool = False) -> None:
        """``allow_older`` takes older downloads for this run."""
        self.definition, self.work, self.seed = definition, work, definition.name
        self.settings, self.store = work.settings, work.store
        self.datroot = DatRoot(work.dat_root)
        self.context = NameContext(self.seed, SeedSettings(self.settings, self.seed))
        self.policy = Policy(older=self._process('OlderPolicy') or definition.older_policy, allow_older=allow_older,
                             overwrite=self._flag('Overwrite'))
        self.owners = Owners(self.store.records())
        self.dats = work.downloads / (definition.folder or definition.name) / 'dats'

    def _process(self, key: str) -> str | None:
        return self.settings.get('PROCESS', key, seed=self.seed)

    def _flag(self, key: str) -> bool:
        return self.settings.boolean('PROCESS', key, seed=self.seed)

    # ------------------------------------------------------------------ the whole run

    def run(self, dat_filter: str | None = None) -> list[Item]:
        """Plan every DAT, parents before their children; ``dat_filter``: only paths that have this text."""
        named, items = self._name_all()
        chosen = self._choose(named, items)  # before the filter: ReleaseMode looks at every DAT
        items = [item for item in items if self._passes(item.found, dat_filter)]
        items += [self._safe(dat) for dat in chosen if self._passes(dat.found, dat_filter)]
        if not dat_filter:
            items += self._marked(items)
        return self._with_parents(items, complete=not dat_filter)

    @staticmethod
    def _passes(found: Found, dat_filter: str | None) -> bool:
        return not dat_filter or dat_filter in str(found.path)

    def _name_all(self) -> tuple[list[_Named], list[Item]]:
        ignore = self._process('DatIgnoreRegEx')

        def wanted(path: Path) -> bool:
            return not (ignore and re.match(ignore, str(path)))
        named, errors = [], []
        for source in self.definition.sources_for(self.context.settings):
            for found in find(source, self.dats, wanted):
                try:
                    named.append(self.name(found))
                except Exception as exc:  # noqa: BLE001 - whatever a namer raises, the other DATs go on
                    errors.append(self._error(found, exc))
        return named, errors

    def _error(self, found: Found, exc: Exception, name: str | None = None) -> Item:
        text = str(exc) if isinstance(exc, SeedProcessError) else f'{type(exc).__name__}: {exc}'
        return Item(self.seed, name or found.path.name, Plan(Action.ERROR, text), found=found)

    def name(self, found: Found) -> _Named:
        """Name a DAT."""
        info = found.info()
        parts = found.source.namer(info, self.context)
        name = parts.name or info.name
        if not name:
            msg = 'the DAT has no name'
            raise SeedProcessError(msg)
        return _Named(found, parts, parts.seed or self.seed, name, parts.full_name or info.full_name,
                      Stamp(parts.date, parts.version))

    def _choose(self, named: list[_Named], items: list[Item]) -> list[_Named]:
        """Return one DAT for each record: by ``ReleaseMode``, then the newest; the others are skipped."""
        mode = self._process('ReleaseMode') or 'dated'
        groups: dict[tuple[str, str], list[_Named]] = {}
        for dat in named:
            groups.setdefault(dat.key, []).append(dat)
        records: dict[tuple[str, str], _Named] = {}
        for group in groups.values():
            for dat, use in zip(group, uses([dat.stamp for dat in group], mode), strict=True):
                dat.use = use
                if use is Use.SKIP:
                    items.append(Item(dat.seed, dat.name, Plan(Action.SKIP, f'ReleaseMode is {mode}'), found=dat.found))
                    continue
                other = records.get(dat.key)
                if other and compare(other.stamp, dat.stamp) is Order.OLDER:
                    dat, other = other, dat  # noqa: PLW2901 - the newest stays
                if other:
                    items.append(Item(other.seed, other.key[1], Plan(
                        Action.SKIP, f'{dat.found.path.name} is the same DAT and is used'), found=other.found))
                records[dat.key] = dat
        return list(records.values())

    # ------------------------------------------------------------------ one DAT

    def _safe(self, dat: _Named) -> Item:
        try:
            return self._plan(dat)
        except Exception as exc:  # noqa: BLE001 - one DAT never stops the run
            return self._error(dat.found, exc, dat.key[1])

    def _plan(self, dat: _Named) -> Item:
        seed, name = dat.key
        item = Item(seed, name, Plan(Action.ERROR), self.store.get(seed, name), self.record(dat, dat.found.hash()),
                    dat.found)
        self.decide(item)
        return item

    def again(self, item: Item) -> Item:
        """Plan one DAT again, with its record as it is now."""
        dat = self.name(item.found)
        if item.name == record_name(dat.name):
            dat.use = Use.OWN_RECORD
        self.owners = Owners(self.store.records())
        fresh = self._plan(dat)
        if item.plan.action is Action.REPROCESS and fresh.plan.action in STAYS:
            self.decide(fresh, item.plan.reason)
        return fresh

    def record(self, dat: _Named, file_hash: str | None, *, target: Location | None = None) -> Record:
        """Return the record the DAT gets: named and resolved, with the settings it has (or the source's defaults).

        ``target``: where it is, for an import.
        """
        seed, name = dat.key
        source, before = dat.found.source, self.store.get(seed, name)
        settings = replace(before.settings) if before else SettingsGroup(**dict(source.defaults))
        if settings.status == 'vanished':  # it is back
            settings.status = None
        naming = raw_naming(dat.parts)
        calculated = resolve(
            naming, dat.found.path.name if not dat.found.is_folder else name, systems=self.work.systems,
            prefixes=self.work.prefixes, systems_key=source.systems_key or self.seed, use_systems=source.resolve,
            last_folder=self._process('ReleaseFolder') if dat.use is Use.OWN_RECORD else None,
            always_discs=source.discs and self._flag('AlwaysDiscs'))
        if target is None:
            target = contents_place(name, settings, calculated) if source.copy_contents \
                else target_of(settings, calculated)
        return Record(seed, name, settings=settings, naming=naming, calculated=calculated, target=target,
                      source=RecordSource(str(dat.found.path), dat.full_name, file_hash, dat.stamp))

    def decide(self, item: Item, rebuild: str | None = None) -> None:
        """Set the item's plan; ``rebuild``: a parent changed."""
        before, after = item.before, item.after
        lost = bool(before and before.placement.file and not self._is_there(before))
        known = replace(before, placement=Location()) if before and lost else before
        reason = rebuild or (self._changed_merge(before, after) if before and not lost else None)
        item.plan = plan_dat(known, after, self.policy, conflict=self.owners.conflict(after), rebuild=reason)
        if lost and item.plan.action is Action.UPDATE:
            item.plan = replace(item.plan, reason='its file is not in the DatRoot')
        if item.plan.action is Action.REPROCESS and item.plan.older and before and before.source.hash is None:
            item.plan = Plan(Action.SKIP_OLDER, 'the placed DAT is newer',
                             f'not built again ({item.plan.reason}): its original is not known', older=True)
        if item.plan.older:  # the placed DAT stays the source
            after.source = before.source
            if not after.settings.file:
                after.target.file = before.placement.file
        if item.plan.action in (*BUILDS, Action.MOVE):
            self.owners.remove(before or after)
            self.owners.add(replace(after, placement=after.target))

    def _is_there(self, record: Record) -> bool:
        path = self.datroot.path(record.placement)
        return path is not None and path.exists()

    def merges(self, record: Record) -> bool:
        """Whether automerge or dedupe is on for a record: its original is kept as ``.bak``."""
        return self.automerges(record) or bool(self.parents(record))

    def automerges(self, record: Record) -> bool:
        """Whether automerge is on for a record."""
        return bool(record.settings.automerge) and self._flag('AutoMergeEnabled')

    def parents(self, record: Record) -> list[str]:
        """Return the parents a record is deduped against."""
        return list(record.settings.parent) if self._flag('ParentMergeEnabled') else []

    def _changed_merge(self, before: Record, after: Record) -> str | None:
        """Say if automerge or dedupe was turned on or off since the DAT was built (its ``.bak`` tells)."""
        has_original = bool(self.datroot.originals(before.placement))
        if self.merges(after) == has_original:
            return None
        return 'automerge and dedupe are off' if has_original else 'automerge or dedupe is on'

    # ------------------------------------------------------------------ parents

    def _marked(self, items: list[Item]) -> list[Item]:
        """Return the DATs marked for reprocessing that are not in the download."""
        planned = {item.key for item in items}
        return [self._from_record(record, 'marked for reprocessing') for record in self.store.records(self.seed)
                if record.state.reprocess and record.key not in planned and self._can_rebuild(record)]

    @staticmethod
    def _can_rebuild(record: Record) -> bool:
        return record.status == 'enabled' and bool(record.placement.file)

    @staticmethod
    def _from_record(record: Record, reason: str) -> Item:
        after = replace(record, target=replace(record.placement))
        return Item(record.seed, record.name, Plan(Action.REPROCESS, reason, older=True), record, after)

    def graph(self, records: Iterable[Record] = ()) -> ParentGraph:
        """Return the parents of every enabled record, with ``records`` in place of the stored ones."""
        known = {record.key: record for record in (*self.store.records(), *records)}
        return ParentGraph({key: self.parents(record) for key, record in known.items() if record.status == 'enabled'})

    def _with_parents(self, items: list[Item], *, complete: bool) -> list[Item]:
        """Plan the children of the DATs that change, and put parents first; a cycle is an error."""
        graph = self.graph(item.after for item in items if item.after)
        planned = {item.key: item for item in items if item.after}
        for key in graph.cycles & set(planned):
            planned[key].plan = Plan(Action.ERROR, 'the DAT is its own parent (a cycle)')
        changed = {key for key, item in planned.items() if item.plan.action in BUILDS}
        for key in graph.order(graph.children(changed)):
            parent = next((one for one in graph.parents.get(key, ()) if one in changed), None)
            if parent is None or key in changed:
                continue
            why = f'its parent {parent} changed'
            item = planned.get(key)
            if item is None:
                seed, name = key.split(':', 1)
                record = self.store.get(seed, name)
                if complete and seed == self.seed and record and self._can_rebuild(record):
                    planned[key] = item = self._from_record(record, why)
                    items.append(item)
                    changed.add(key)
                continue
            if item.plan.action in STAYS:
                self.decide(item, why)
                if item.plan.action in BUILDS:
                    changed.add(key)
        others = [item for item in items if item.key not in planned or planned[item.key] is not item]
        return [planned[key] for key in graph.order(planned)] + others


def contents_place(name: str, settings: SettingsGroup, calculated: Any) -> Location:  # noqa: ANN401
    """Return the place of a folder DAT whose contents go straight into its path, which must be its own folder."""
    path = settings.path or calculated.path or ''
    parent, _, last = path.rstrip('/').rpartition('/')
    if not last or (not settings.path and last in (calculated.system, calculated.company, calculated.prefix)):
        msg = f'{name} copies its contents into its path ({path}), which needs a suffix: a folder of its own'
        raise SeedProcessError(msg)
    return Location(path=parent, file=last)
