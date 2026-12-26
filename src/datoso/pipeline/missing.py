"""The records whose DAT is not in the download any more: a new name, missing, or vanished (decision 4, O5.v)."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from datoso.checker import as_choice
from datoso.domain.plan import Action, Plan
from datoso.domain.rename import MODES, Candidate, best_first, normalized, same_names
from datoso.features import rename
from datoso.fetch.staging import Coverage
from datoso.pipeline.sources import holds

if TYPE_CHECKING:
    from collections.abc import Callable

    from datoso.dats import Rom
    from datoso.pipeline.planner import Item, Planner
    from datoso.store.records import Record


@dataclass(frozen=True)
class RenameQuestion:
    """``ask``: is ``new`` the new name of ``old``? ``True`` gives it the settings and the place of the old one."""

    old: str  # seed:name
    new: str
    share: float  # which part of the old roms the new DAT has
    certain: bool  # at least PROCESS.RenameMinMatch

    @property
    def text(self) -> str:
        """The question for a person."""
        return (f'{self.new} is new and has {self.share:.0%} of the roms of {self.old}, which is not in the download '
                'any more. Is it the same DAT with a new name?')


def today() -> date:
    """Return the day (UTC)."""
    return datetime.now(UTC).date()


class Missing:
    """Finds the missing records of a complete run, and the new names among them."""

    def __init__(self, planner: Planner, items: list[Item]) -> None:
        """``items`` is the plan of every DAT of the download."""
        self.planner, self.items = planner, items
        self.last = planner.store.manifest['runs'].get(planner.seed, {})
        self.fetched: dict[str, Any] = self.last.get('fetched', {})
        self.records = {record.key: record for record in self._find()}

    # ------------------------------------------------------------------ which records are missing

    def _find(self) -> list[Record]:
        """Return the enabled records that this download should have and does not.

        Not after a failed fetch or a restored backup, or before the first fetch of 2.0 (nobody knows what the download
        should have), and not in a folder that the fetch did not bring whole or where a DAT has no name: it may be it.
        """
        planner = self.planner
        known = self.fetched.get('result') in ('ok', 'partial') and not self.fetched.get('restored')
        if not known and planner.definition.fetch is not None:
            return []
        present = {item.key for item in self.items if item.found}
        coverage = Coverage(self.fetched.get('coverage', {}).get('folders'),
                            self.fetched.get('coverage', {}).get('failed', {}))
        sources = [source for source in planner.definition.sources_for(planner.context.settings) if source.process]
        unknown = {item.found.path.parent for item in self.items
                    if item.found and item.plan.action is Action.ERROR and item.name == item.found.path.name}
        ignore = planner.settings.get('PROCESS', 'DatIgnoreRegEx', seed=planner.seed)

        def is_missing(record: Record) -> bool:
            if record.status != 'enabled' or record.key in present:
                return False
            if not record.source.file:  # nobody knows its folder: only a fetch of everything says that it is gone
                return record.seed == planner.seed and coverage.folders is None and not coverage.failed
            path = Path(record.source.file)
            if path.parent in unknown or not any(holds(source, planner.dats, path) for source in sources):
                return False
            return not (ignore and re.match(ignore, str(path))) \
                and coverage.brings(path.relative_to(planner.dats).as_posix(), record.name)
        return [record for record in planner.store.records() if is_missing(record)]

    # ------------------------------------------------------------------ new names

    @cached_property
    def new(self) -> dict[str, Item]:
        """The DATs that have no record yet."""
        return {item.key: item for item in self.items
                if item.found and item.after and item.before is None
                and item.plan.action in (Action.CREATE, Action.CONFLICT)}

    def renames(self, ask: Callable[[RenameQuestion], Any] | None) -> None:
        """Find the new names; with no ``ask``, one that needs an answer is only a warning."""
        mode = as_choice(self.planner.settings.get('PROCESS', 'RenameMode', seed=self.planner.seed) or 'confirm',
                         'PROCESS.RenameMode', MODES)
        if mode == 'off' or not self.records:
            return
        for item in self.items:  # the old name is back
            before = item.before
            if item.found and before and before.status == 'replaced_by' and before.settings.replaced_by in self.records:
                self._rename(item, before.settings.replaced_by)
        for new, old in same_names(self.records, self.new).items():
            self._rename(self.new[new], old)
        self._by_content(mode, ask)

    def _rename(self, item: Item, old: str) -> None:
        if self.planner.rename(item, self.records[old]):
            del self.records[old]
            self.new.pop(item.key, None)

    def _by_content(self, mode: str, ask: Callable[[RenameQuestion], Any] | None) -> None:
        minimum = self.planner.settings.integer('PROCESS', 'RenameMinMatch', 90, seed=self.planner.seed) / 100
        seeds = {item.seed for item in self.new.values()}
        samples = {key: roms for key, record in self.records.items()
                   if record.seed in seeds and (roms := self._sample(record))}
        candidates = []
        for key, item in self.new.items() if samples else ():
            index = rename.index(item.found.files.values())
            candidates += [Candidate(old, key, rename.share(roms, index)) for old, roms in samples.items()
                           if self.records[old].seed == item.seed]
        for one in best_first(candidates):
            if one.old not in self.records or one.new not in self.new:
                continue
            certain = one.share >= minimum
            if mode == 'auto' and certain:
                self._rename(self.new[one.new], one.old)
            elif mode == 'confirm' and ask:
                if ask(RenameQuestion(one.old, one.new, one.share, certain)):
                    self._rename(self.new[one.new], one.old)
            else:
                item = self.new[one.new]
                item.plan = item.plan.warn(
                    f'may be the new name of {one.old} ({one.share:.0%} of its roms are in it)')
                del self.new[one.new]  # only the best one is shown

    def _sample(self, record: Record) -> list[Rom]:
        planner = self.planner
        files = planner.datroot.originals(record.placement) or planner.datroot.files(record.placement)
        if any(path.is_file() for path in files.values()):
            return rename.sample(files.values())
        if not record.source.file:
            return []
        name = Path(record.source.file).relative_to(planner.dats).as_posix()
        return rename.sample_of_backup(planner.dats.parent / 'backup', planner.definition.name, name)

    def similar(self) -> None:
        """Warn about a new DAT with the name of a DAT of another seed."""
        known: dict[str, list[Record]] = {}
        for record in self.planner.store.records() if self.new else ():
            if record.status == 'enabled':
                known.setdefault(normalized(record.name), []).append(record)
        for item in self.new.values():
            others = [record.key for record in known.get(normalized(item.name), ()) if record.seed != item.seed]
            if others:
                item.plan = item.plan.warn(f'another seed has a DAT with this name: {", ".join(others)}')

    # ------------------------------------------------------------------ missing and vanished

    def results(self, items: list[Item]) -> list[Item]:
        """Return an item for each record that is still missing, with its new state.

        One that is built again in this run (it is in ``items``) only gets the state.
        """
        planner, others = self.planner, {item.key: item for item in items if item.after}
        download = self.fetched.get('download')
        is_new = bool(download) and download != self.last.get('processed', {}).get('download')
        runs = planner.settings.integer('PROCESS', 'VanishedAfter', 3, seed=planner.seed)
        days = planner.settings.integer('PROCESS', 'VanishedAfterDays', 7, seed=planner.seed)
        missing = []
        for key, record in self.records.items():
            item = self._result(record, runs, days, is_new=is_new)
            if key in others:
                others[key].after.state = item.after.state
            else:
                missing.append(item)
        return missing

    def _result(self, record: Record, runs: int, days: int, *, is_new: bool) -> Item:
        from datoso.pipeline.planner import Item  # noqa: PLC0415 - the planner uses this module
        state, settings, action = replace(record.state), replace(record.settings), Action.MISSING
        if is_new:
            state.missing_runs = (state.missing_runs or 0) + 1
            state.missing_since = state.missing_since or today().isoformat()
        reason = 'not in the download'
        if state.missing_runs and state.missing_since:
            reason += f' since {state.missing_since} ({state.missing_runs} downloads)'
            if runs and state.missing_runs >= runs and not self.planner.is_there(record) \
                    and (today() - date.fromisoformat(state.missing_since)).days >= days:
                action, settings.status = Action.VANISHED, 'vanished'
        return Item(record.seed, record.name, Plan(action, reason), record,
                    replace(record, state=state, settings=settings, target=replace(record.placement)))
