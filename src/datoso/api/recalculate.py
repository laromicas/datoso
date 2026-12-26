"""``--recalculate`` (O4b.3.2): where each DAT goes with the systems sheet and settings of now; no DAT is read."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from datoso.api.events import PlanReady, Warned
from datoso.api.records import MoveQuestion
from datoso.domain.plan import Action, Plan
from datoso.errors import SeedProcessError
from datoso.pipeline import DatResult, Item, Planner, RunReport
from datoso.pipeline.run import Executor, planned
from datoso.pipeline.sources import holds

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from datoso.api.app import Datoso
    from datoso.seed import Source
    from datoso.store import Record

RELEASE = ' (release)'  # the end of domain.release.record_name


class Recalculation:
    """Finds the DATs whose place changed, and moves them."""

    def __init__(self, app: Datoso) -> None:
        """Load every seed: one can have DATs in the records of another."""
        self.app = app
        definitions, errors = app.seeds.load_all()
        for error in errors:
            app.events.send(Warned(str(error)))
        self.planners = {one.name: Planner(one, app.work) for one in definitions}
        self.sources = [(planner, source) for planner in self.planners.values()
                        for source in planner.definition.sources_for(planner.context.settings)]

    def _source(self, record: Record) -> tuple[Planner, Source] | None:
        """Return the source a DAT came from; if its folder is not known, the one of its seed, if there is only one."""
        path = Path(record.source.file) if record.source.file else None
        found = next((one for one in self.sources if holds(one[1], one[0].dats, path)), None) if path else None
        if found or record.seed not in self.planners:
            return found
        kinds = {(source.systems_key, source.resolve, source.discs, source.copy_contents): (planner, source)
                 for planner, source in self.sources if planner.seed == record.seed}
        return next(iter(kinds.values())) if len(kinds) == 1 else None

    def items(self, seed: str) -> list[Item]:
        """Return the DATs of a seed that must move, or whose calculated place changed."""
        items = []
        for record in self.app.store.records(seed):
            known = self._source(record) if record.status == 'enabled' and record.naming.to_json() else None
            if known is None or not known[0].is_there(record):
                continue
            planner, source = known
            try:
                calculated, target = planner.place(
                    source, record.naming, record.settings, record.name,
                    record.calculated.file or record.placement.file, own=record.name.endswith(RELEASE))
            except SeedProcessError as exc:
                items.append(Item(seed, record.name, Plan(Action.ERROR, str(exc)), record))
                continue
            if not record.settings.file and not source.copy_contents:  # only a download changes the name of the file
                target.file = record.placement.file
            after = replace(record, calculated=calculated, target=target)
            if target != record.placement:
                reason = f'{record.placement.path} → {target.path}'
                items.append(Item(seed, record.name, Plan(Action.MOVE, reason), record, after))
            elif after != record:
                items.append(Item(seed, record.name, Plan(Action.UNCHANGED), record, after))
        return items

    def move(self, seed: str, items: list[Item], on_result: Callable[[DatResult], None]) -> RunReport:
        """Move the DATs; one whose place is taken waits until the other one is gone."""
        report, executor = RunReport(seed), Executor(self.planners[seed])
        waiting = items
        while waiting:
            results = [(item, executor.run(item)) for item in waiting]
            failed = [item for item, result in results if result.action is Action.ERROR]
            stuck = len(failed) == len(waiting)
            for _item, result in results:
                if stuck or result.action is not Action.ERROR:
                    report.results.append(result)
                    on_result(result)
            waiting = [] if stuck else failed
        return report


def recalculate(app: Datoso, seeds: Iterable[str], *, apply: bool | None = None,
                ask: Callable[[MoveQuestion], Any] | None = None) -> list[RunReport]:
    """Move the DATs whose place changed. ``apply=None`` asks; with no ``ask`` it only says which ones."""
    work = Recalculation(app)
    plans = {seed: work.items(seed) for seed in seeds if seed in work.planners}  # a broken one was a warning
    moves = tuple((item.key, result.origin or '', result.place or '') for items in plans.values() for item in items
                  if item.plan.action is Action.MOVE and (result := planned(item)))
    if apply is None and moves and ask:
        apply = bool(ask(MoveQuestion(moves)))
        if not apply:
            return [RunReport(seed, planned_only=True) for seed in plans]
    reports = []
    for seed, items in plans.items():
        shown = [planned(item) for item in items if item.plan.action is not Action.UNCHANGED]
        if shown:
            app.events.send(PlanReady(seed, tuple(shown), only_plan=not apply))
        if apply:
            with app.locked(seed):
                reports.append(work.move(seed, items, app.events.send))
        else:
            reports.append(RunReport(seed, shown, planned_only=True))
    return reports
