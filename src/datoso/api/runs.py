"""Run a seed (O5): fetch, exports, hooks, process or preview."""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from datoso.api.events import (
    ChildrenMarked,
    DatResult,
    Exported,
    FetchFinished,
    PlanReady,
    ProcessStarted,
    Progress,
    RunFinished,
    RunStarted,
    Warned,
)
from datoso.errors import SeedError
from datoso.features.exports import run_export
from datoso.fetch.run import FetchResult, run_fetch
from datoso.pipeline import RunReport, process_seed

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from datoso.api.app import Datoso
    from datoso.fetch.download import FetchProgress
    from datoso.pipeline import Workspace
    from datoso.pipeline.missing import RenameQuestion
    from datoso.seed import SeedDefinition


@dataclass(frozen=True)
class SeedQuestion:
    """A yes/no question of a seed while it fetches."""

    seed: str
    text: str
    certain: bool = True  # the default answer


@dataclass(frozen=True)
class RunOptions:
    """How to run a seed."""

    fetch: bool = False
    process: bool = False
    dry_run: bool = False  # plan, write nothing in the DatRoot
    dat_filter: str | None = None  # only the paths that have this text
    allow_older: bool = False
    redownload: bool = False  # ignore the files that the backup keeps
    process_anyway: bool = False  # also after a failed fetch
    wait: bool = True  # for the locks
    timeout: float | None = None  # seconds; None: no limit
    ask: Callable[[RenameQuestion | SeedQuestion], Any] | None = None  # answers the questions; None: nobody can
    answer: bool | None = None  # to every SeedQuestion, without asking
    on_output: Callable[[str], None] | None = None  # takes each line that the hooks print; None: they print it


@dataclass(frozen=True)
class SeedRun:
    """What a run did."""

    seed: str
    fetch: FetchResult | None = None
    report: RunReport | None = None

    @property
    def exit_code(self) -> int:
        """2: the fetch failed; 1: something of the fetch, or a DAT, failed; else 0."""
        codes = [part.exit_code for part in (self.fetch, self.report) if part]
        return max(codes, default=0)


class RunStopped(BaseException):
    """The user stopped a run of another thread. As KeyboardInterrupt, a seed must not take it as a failed file."""


class Runner:
    """One run of one seed."""

    def __init__(self, app: Datoso, definition: SeedDefinition, options: RunOptions,
                 stop: Callable[[], bool] = lambda: False, work: Workspace | None = None) -> None:
        """``stop`` is asked before each DAT; in a thread with its own ``work``, also at each progress of a download."""
        self.work, self.stop_fetch = work or app.work, stop if work else lambda: False
        self.app, self.definition, self.options, self.stop = app, definition, options, stop
        self.seed, self.send = definition.name, app.events.send

    @property
    def dats(self) -> Path:
        """The download."""
        return self.app.paths.downloads / (self.definition.folder or self.seed) / 'dats'

    def run(self) -> SeedRun:
        """Fetch, then process (or only plan)."""
        options, fetched, report = self.options, None, None
        self.send(RunStarted(self.seed, options.fetch, options.process))
        if options.fetch:
            fetched = self._fetch()
        failed = fetched is not None and fetched.result == 'failed'
        if not failed or (options.process and options.process_anyway):
            report = self._process(dry_run=options.dry_run or not options.process)
        run = SeedRun(self.seed, fetched, report)
        self.send(RunFinished(self.seed, run))
        return run

    def _fetch(self) -> FetchResult:
        app, options = self.app, self.options
        with app.locked(self.seed, wait=options.wait, timeout=options.timeout, locks=self.work.store.locks):
            result = run_fetch(self.definition, app.settings, self.work.store, app.paths.downloads, self._progress,
                               redownload=options.redownload, confirm=self._confirm)
            self.send(FetchFinished(self.seed, result))
            if result.result != 'failed':
                self._export()
        self._hooks('HookAfterFetch', result.result)
        return result

    def _confirm(self, question: str, default: bool) -> bool:  # noqa: FBT001
        options = self.options
        if options.answer is not None:
            return options.answer
        return bool(options.ask(SeedQuestion(self.seed, question, default))) if options.ask else default

    def _progress(self, step: FetchProgress) -> None:
        if self.stop_fetch():
            raise RunStopped
        self.send(Progress(self.seed, step.label, step.done, step.total, step.is_file, step.finished,
                           step.state))

    def _export(self) -> None:
        for export in self.definition.exports:
            try:
                target = self.app.settings.path(self.seed, f'Export{export.name}')
                if target is None:
                    continue
                written, removed = run_export(export, self.dats, target)
                self.send(Exported(self.seed, export.name, target, written, removed))
            except (SeedError, OSError, ValueError) as exc:
                self.send(Warned(str(exc), self.seed))

    def _process(self, *, dry_run: bool) -> RunReport:
        total, done = 0, 0
        self.send(ProcessStarted(self.seed))

        def on_plan(plan: list[DatResult]) -> None:
            nonlocal total
            total = len(plan)
            self.send(PlanReady(self.seed, tuple(plan), dry_run))

        def on_result(result: DatResult) -> None:
            nonlocal done
            done += 1
            if not dry_run:
                self.send(result)
                self.send(Progress(self.seed, result.key, done, total, finished=done == total,
                                   state='Processing'))
        options = self.options
        report = process_seed(
            self.definition, self.work, dat_filter=options.dat_filter, dry_run=dry_run,
            allow_older=options.allow_older, wait=options.wait, timeout=options.timeout, on_plan=on_plan,
            on_result=on_result, stop=self.stop, transforms=self.app.transforms, ask=options.ask)
        if report.marked:
            self.send(ChildrenMarked(self.seed, tuple(report.marked)))
        if not dry_run:
            self._hooks('HookAfterProcess', 'errors' if report.exit_code else 'ok')
        return report

    def _hooks(self, key: str, result: str) -> None:
        """Run the user's command of the seed, then the global one (O4a)."""
        settings = self.app.settings
        for command in (settings.get(self.seed, key), settings.get('PROCESS', key)):
            if not command or not command.strip():
                continue
            environment = os.environ | {'DATOSO_SEED': self.seed, 'DATOSO_DOWNLOAD': str(self.dats),
                                        'DATOSO_RESULT': result}
            show = self.options.on_output
            quiet = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.PIPE, 'stderr': subprocess.STDOUT, 'text': True,
                     'errors': 'replace'} if show else {}
            done = subprocess.run(command, shell=True, env=environment, check=False, **quiet)  # noqa: S602 - the user's
            for line in (done.stdout or '').splitlines() if show else ():
                show(line)
            if done.returncode:
                self.send(Warned(f'{key} ended with exit code {done.returncode}: {command}', self.seed))
