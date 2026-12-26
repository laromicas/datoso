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
from datoso.pipeline.missing import Missing
from datoso.pipeline.sources import find
from datoso.seed.api import NameContext, SeedSettings
from datoso.store.records import Location, Record, SettingsGroup, Stamp
from datoso.store.records import Source as RecordSource

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from pathlib import Path

    from datoso.pipeline.missing import RenameQuestion
    from datoso.pipeline.sources import Found
    from datoso.seed.api import NameParts, SeedDefinition, Source
    from datoso.settings import Settings
    from datoso.store import Store
    from datoso.store.records import Calculated, Naming

# They write a new DAT: its children are built again
BUILDS = (Action.CREATE, Action.UPDATE, Action.REPROCESS, Action.RENAME)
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
    renamed: Record | None = None  # the record of its old name

    @property
    def key(self) -> str:
        """``seed:name``."""
        return f'{self.seed}:{self.name}'

    @property
    def previous(self) -> Record | None:
        """The record of the DAT that this one replaces in the DatRoot."""
        return self.renamed or self.before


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
        self.renamed: dict[str, str] = {}  # old seed:name -> new one
        self.dats = work.downloads / (definition.folder or definition.name) / 'dats'

    def _process(self, key: str) -> str | None:
        return self.settings.get('PROCESS', key, seed=self.seed)

    def _flag(self, key: str) -> bool:
        return self.settings.boolean('PROCESS', key, seed=self.seed)

    # ------------------------------------------------------------------ the whole run

    def run(self, dat_filter: str | None = None, ask: Callable[[RenameQuestion], Any] | None = None) -> list[Item]:
        """Plan every DAT, parents before their children; ``dat_filter``: only paths that have this text.

        ``ask`` answers the questions about new names.
        """
        named, items = self._name_all()
        chosen = self._choose(named, items)  # before the filter: ReleaseMode looks at every DAT
        items = [item for item in items if self._passes(item.found, dat_filter)]
        items += [self._safe(dat) for dat in chosen if self._passes(dat.found, dat_filter)]
        if dat_filter:
            return self._with_parents(items, complete=False)
        missing = Missing(self, items)
        missing.renames(ask)
        missing.similar()
        items += self._marked(items)
        items = self._with_parents(items, complete=True)
        return items + missing.results(items)

    @staticmethod
    def _passes(found: Found, dat_filter: str | None) -> bool:
        return not dat_filter or dat_filter in str(found.path)

    def _name_all(self) -> tuple[list[_Named], list[Item]]:
        ignore = self._process('DatIgnoreRegEx')

        def wanted(path: Path) -> bool:
            return not (ignore and re.match(ignore, str(path)))
        named, errors = [], []
        for source in self.definition.sources_for(self.context.settings):
            for found in find(source, self.dats, wanted) if source.process else ():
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
                order = compare(other.stamp, dat.stamp) if other else None
                if order is Order.OLDER or (order is Order.EQUAL and self._is_placed(other)):
                    dat, other = other, dat  # noqa: PLW2901 - the newest stays, or the one in the DatRoot
                if other:
                    items.append(Item(other.seed, other.key[1], Plan(
                        Action.SKIP, f'{dat.found.path.name} is the same DAT and is used'), found=other.found))
                records[dat.key] = dat
        return list(records.values())

    def _is_placed(self, dat: _Named) -> bool:
        record = self.store.get(*dat.key)
        return record is not None and dat.found.path.name == record.placement.file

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
        self.owners = Owners(self.store.records())
        fresh = self._plan(self._named(item))
        if item.renamed and (fresh.before is None or fresh.before.status == 'replaced_by'):
            self.rename(fresh, item.renamed)
            return fresh
        if item.plan.action is Action.REPROCESS and fresh.plan.action in STAYS:
            self.decide(fresh, item.plan.reason)
        return fresh

    def _named(self, item: Item) -> _Named:
        dat = self.name(item.found)
        if item.name == record_name(dat.name):
            dat.use = Use.OWN_RECORD
        return dat

    def rename(self, item: Item, old: Record) -> bool:
        """Plan a new DAT as the new name of ``old``, with its settings; return whether its place is free."""
        settings = replace(old.settings, status=None, owner=None, replaced_by=None, parent=list(old.settings.parent))
        after = self.record(self._named(item), item.after.source.hash, settings=settings)
        self.owners.remove(item.after)
        self.owners.remove(old)
        if conflict := self.owners.conflict(after):
            self.owners.add(old)
            item.plan = Plan(Action.CONFLICT,
                             f'the new name of {old.key}, but {after.target.path} belongs to {conflict}')
            return False
        self.owners.add(replace(after, placement=after.target))
        self.renamed[old.key] = item.key
        item.after, item.renamed, item.plan = after, old, Plan(Action.RENAME, f'it was {old.name}')
        return True

    def record(self, dat: _Named, file_hash: str | None, *, target: Location | None = None,
               settings: SettingsGroup | None = None) -> Record:
        """Return the record the DAT gets: named and resolved, with the settings it has (or the source's defaults).

        ``target``: where it is, for an import; ``settings``: the ones of its old name.
        """
        seed, name = dat.key
        source, before = dat.found.source, self.store.get(seed, name)
        if settings is None:
            settings = replace(before.settings) if before else SettingsGroup(**dict(source.defaults))
        if settings.status == 'vanished':  # it is back
            settings.status = None
        naming = raw_naming(dat.parts)
        calculated, place = self.place(source, naming, settings, name,
                                       dat.found.path.name if not dat.found.is_folder else name,
                                       own=dat.use is Use.OWN_RECORD, resolve_target=target is None)
        return Record(seed, name, settings=settings, naming=naming, calculated=calculated, target=target or place,
                      source=RecordSource(str(dat.found.path), dat.full_name, file_hash, dat.stamp))

    def place(self, source: Source, naming: Naming, settings: SettingsGroup, name: str, file: str,  # noqa: PLR0913
              *, own: bool, resolve_target: bool = True) -> tuple[Calculated, Location | None]:
        """Resolve the place of a DAT; ``own``: a release-number DAT with its own record."""
        calculated = resolve(
            naming, file, systems=self.work.systems, prefixes=self.work.prefixes,
            systems_key=source.systems_key or self.seed, use_systems=source.resolve,
            last_folder=self._process('ReleaseFolder') if own else None,
            always_discs=source.discs and self._flag('AlwaysDiscs'))
        if not resolve_target:
            return calculated, None
        return calculated, contents_place(name, settings, calculated) if source.copy_contents \
            else target_of(settings, calculated)

    def decide(self, item: Item, rebuild: str | None = None) -> None:
        """Set the item's plan; ``rebuild``: a parent changed."""
        before, after = item.before, item.after
        lost = bool(before and before.placement.file and not self.is_there(before))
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

    def is_there(self, record: Record) -> bool:
        """Whether the DAT of a record is in the DatRoot."""
        path = self.datroot.path(record.placement)
        return path is not None and path.exists()

    def merges(self, record: Record) -> bool:
        """Whether automerge or dedupe is on for a record: its original is kept as ``.bak``."""
        return self.automerges(record) or bool(self.parents(record))

    def automerges(self, record: Record) -> bool:
        """Whether automerge is on for a record."""
        return bool(record.settings.automerge) and self._flag('AutoMergeEnabled')

    def parents(self, record: Record) -> list[str]:
        """Return the parents a record is deduped against (their new names)."""
        if not self._flag('ParentMergeEnabled'):
            return []
        return [self.renamed.get(key, key) for key in record.settings.parent]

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

    def _can_rebuild(self, record: Record) -> bool:
        return record.status == 'enabled' and bool(record.placement.file) and record.key not in self.renamed

    @staticmethod
    def _from_record(record: Record, reason: str) -> Item:
        after = replace(record, target=replace(record.placement))
        return Item(record.seed, record.name, Plan(Action.REPROCESS, reason, older=True), record, after)

    def graph(self, records: Iterable[Record] = ()) -> ParentGraph:
        """Return the parents of every enabled record, with ``records`` in place of the stored ones."""
        known = {record.key: record for record in (*self.store.records(), *records)}
        return ParentGraph({key: self.parents(record) for key, record in known.items()
                            if record.status == 'enabled' and key not in self.renamed})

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
