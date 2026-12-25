"""The output of a run, the same for every seed and every interface."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from threading import Lock
from typing import TYPE_CHECKING

from rich.progress_bar import ProgressBar
from rich.table import Table
from rich.text import Text

from datoso.api import events
from datoso.api.events import Action

if TYPE_CHECKING:
    from datoso.api.app import Datoso
    from datoso.pipeline import RunReport

logger = logging.getLogger('datoso')
STYLES = {logging.WARNING: 'yellow', logging.ERROR: 'red'}
SILENT = (Action.UNCHANGED, Action.SKIP, Action.SKIP_OLDER, Action.MISSING)  # shown with -v
BAD = (Action.ERROR, Action.CONFLICT)
WORDS = {
    Action.UNCHANGED: 'Unchanged', Action.CREATE: 'Created', Action.UPDATE: 'Updated', Action.SKIP_OLDER: 'Older',
    Action.MOVE: 'Moved', Action.REPROCESS: 'Rebuilt', Action.DISABLE: 'Disabled', Action.SKIP: 'Skipped',
    Action.CONFLICT: 'Conflict', Action.RENAME: 'Renamed', Action.VANISHED: 'Vanished', Action.MISSING: 'Missing',
    Action.ERROR: 'Failed'}
DOING = (Action.CREATE, Action.UPDATE, Action.MOVE, Action.REPROCESS, Action.DISABLE, Action.RENAME)
COLUMNS = {'Created': (Action.CREATE,), 'Updated': (Action.UPDATE,), 'Moved': (Action.MOVE, Action.RENAME),
           'Rebuilt': (Action.REPROCESS,), 'Unchanged': (Action.UNCHANGED,), 'Failed': BAD}
PLANNED = {'Created': 'To create', 'Updated': 'To update', 'Moved': 'To move', 'Rebuilt': 'To rebuild'}
FILE_DONE = ('Done', 'Not changed')
NAME = 60  # the widest column of names
PREFIXES = {logging.WARNING: 'warning: ', logging.ERROR: 'error: '}


def line_of(record: logging.LogRecord, text: str) -> Text:
    """Return a log record as a line for the screen: errors and warnings say what they are."""
    level = min(record.levelno, logging.ERROR)
    return Text(('' if getattr(record, 'plain', False) else PREFIXES.get(level, '')) + text,
                style=STYLES.get(level, ''))


class Reporter:
    """Tells the events as ``docker pull`` does: live lines for what is active, and log lines for what changed.

    Every interface uses it, so a run looks the same everywhere. ``view`` gives the live lines; who shows them, and the
    log lines, is the interface.
    """

    def __init__(self, app: Datoso) -> None:
        """Listen to ``app``."""
        self.rows: dict[str, events.Progress] = {}
        self.shown: tuple[events.Progress, ...] = ()  # the rows, for another thread
        self.active = self.fetching = False  # there is something to show; it is a fetch
        self.lock = Lock()  # downloads report from their threads
        self.done: dict[str, SeedDone] = {}
        self.run = SeedDone()
        for event, show in (
            (events.RunStarted, self.started), (events.FetchFinished, self.fetched), (events.PlanReady, self.planned),
            (events.Progress, self.step), (events.DatResult, self.result), (events.ChildrenMarked, self.children),
            (events.Exported, self.exported), (events.RunFinished, self.finished),
            (events.Warned, lambda event: logger.warning('%s%s', f'{event.seed}: ' if event.seed else '', event.text)),
        ):
            app.on(event, show)

    # ------------------------------------------------------------------ live lines

    def step(self, event: events.Progress) -> None:
        """Keep how far something is, and count the files that are done."""
        # the DATs, and the steps of a seed, share one line; each file has its own
        key = event.label if event.state and event.state != 'Processing' else ''
        with self.lock:
            if event.finished and event.state in FILE_DONE:
                self.run.count(event)
                logger.debug('  %-11s %s  %s', event.state, event.label, _bytes(event.done))
            if event.finished:
                self.rows.pop(key, None)
            else:
                self.rows[key] = event
            self.fetching = event.state != 'Processing'
            # between two files the total stays
            self._show(active=bool(self.rows) or (self.fetching and bool(event.state)))

    def _show(self, *, active: bool) -> None:
        self.active, self.shown = active, tuple(self.rows.values())
        self.changed()

    def changed(self) -> None:
        """Do something when the live lines change (called in any thread)."""

    def view(self, width: int) -> Table:
        """Return the live lines."""
        table = Table.grid(padding=(0, 1))
        for row in self.shown:
            label = row.label.removeprefix(f'{row.seed}:') if row.state == 'Processing' else row.label
            table.add_row('', Text(_short(label, width // 3)), f'{row.state:<11}',
                          ProgressBar(row.total, row.done, 24) if row.total else '', _size(row))
        if self.active and self.fetching and (total := self.run.files_text()):
            table.add_row('', 'Total', '', '', total)
        return table

    def stop(self) -> None:
        """Remove the live lines."""
        with self.lock:
            self.rows.clear()
            self._show(active=False)

    # ------------------------------------------------------------------ lines that stay

    def started(self, event: events.RunStarted) -> None:
        """Say which seed runs."""
        self.run = self.done[event.seed] = SeedDone(process=event.process)
        if event.fetch:
            logger.info('%s: fetching', event.seed)

    def fetched(self, event: events.FetchFinished) -> None:
        """Say how the fetch ended."""
        self.stop()
        result, self.run.fetch = event.result, event.result.result
        if result.result == 'failed':
            return  # the fetch has logged why
        for folder, error in result.coverage.failed.items():
            logger.error('%s: %s is not complete: %s', event.seed, folder or 'the download', error)
        parts = [self.run.files_text(), '' if result.changed else 'nothing changed', self.run.lap()]
        logger.info('%s: fetched    %s', event.seed, ', '.join(filter(None, parts)))

    def planned(self, event: events.PlanReady) -> None:
        """Say how many DATs there are, and show a preview."""
        self.run.planned_only = event.only_plan
        self.run.width = min(NAME, max((len(_name(one.key)) for one in event.plan if one.action not in SILENT),
                                       default=0))
        logger.info('%s: %s %i DATs', event.seed, 'checking' if event.only_plan else 'processing', len(event.plan))
        for result in event.plan if event.only_plan else ():
            self.result(result)

    def result(self, result: events.DatResult) -> None:
        """Show what was done (or will be done) with a DAT."""
        level = logging.ERROR if result.action in BAD else logging.DEBUG if result.action in SILENT else logging.INFO
        word = result.action.value if self.run.planned_only else WORDS[result.action]
        name = result.key if level == logging.ERROR else _name(result.key)  # an error may be all that -q shows
        line = f'  {word:<10} {name:<{self.run.width}}  {_detail(result)}'.rstrip()
        if result.action not in SILENT:
            line += move_text(result.origin, result.place, always=result.action is Action.MOVE)
        logger.log(level, '%s', line, extra={'plain': True})
        for warning in result.warnings:
            logger.warning('%s: %s', result.key, warning)

    def children(self, event: events.ChildrenMarked) -> None:
        """Say which DATs wait for their own run."""
        self.stop()
        logger.info('%s: %i DATs of other runs have a parent that changed; their next run builds them again: %s',
                    event.seed, len(event.keys), ', '.join(event.keys))

    def exported(self, event: events.Exported) -> None:
        """Say what an export did."""
        logger.info('%s: export %s to %s: %i written, %i removed', event.seed, event.name, event.folder, event.written,
                    event.removed)

    def finished(self, event: events.RunFinished) -> None:
        """Show the numbers of a run."""
        self.stop()
        report = self.run.report = event.run.report
        if report is None:
            return
        counts = [f'{number} {"to " if report.planned_only and action in DOING else ""}'
                  f'{(action.value if report.planned_only and action in DOING else WORDS[action]).lower()}'
                  for action in Action if (number := report.count(action))]
        logger.info('%s: %s%s', event.seed, 'checked    ' if report.planned_only else 'processed  ',
                    ', '.join([*(['stopped'] if report.stopped else []), *(counts or ['there are no DATs']),
                               self.run.lap()]))

    def totals(self, seeds: list[str]) -> None:
        """Show a table of the seeds that ran."""
        self.stop()
        if len(seeds) < 2:  # noqa: PLR2004 - its own summary says it all
            return
        ran = [self.done[seed] for seed in seeds if seed in self.done and self.done[seed].report]
        planned = bool(ran) and all(one.planned_only for one in ran)
        rows = [('Seed', 'Fetch', *(PLANNED.get(one, one) if planned else one for one in COLUMNS), 'Other', 'Time')]
        rows += [(seed, *(self.done[seed].row() if seed in self.done else ('not run', *['-'] * (len(COLUMNS) + 2))))
                 for seed in seeds]
        sums = [sum(int(row[column]) for row in rows[1:] if row[column].isdigit())
                for column in range(2, len(COLUMNS) + 3)]
        rows.append(('Total', '', *map(str, sums), _time(sum(self.done[one].seconds for one in seeds
                                                             if one in self.done))))
        widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
        for row in rows:
            logger.info('%s', '  '.join(
                text.ljust(width) if number < 2 else text.rjust(width)  # noqa: PLR2004 - the two columns of text
                for number, (text, width) in enumerate(zip(row, widths, strict=True))).rstrip())


@dataclass
class SeedDone:
    """What the run of a seed did so far."""

    process: bool = False
    fetch: str = '-'
    files: int = 0
    same: int = 0  # files of the backup that the site did not change
    size: int = 0
    seconds: float = 0
    width: int = 0  # of the names
    planned_only: bool = False
    report: RunReport | None = None
    since: float = field(default_factory=time.monotonic)

    def count(self, event: events.Progress) -> None:
        """Add a file."""
        if event.state == 'Done':
            self.files, self.size = self.files + 1, self.size + event.done
        else:
            self.same += 1

    def files_text(self) -> str:
        """Return the files as text; nothing if the seed downloads in its own way."""
        parts = [f'{self.files} files, {_bytes(self.size)}'] if self.files else []
        return ', '.join([*parts, *([f'{self.same} files not changed'] if self.same else [])])

    def lap(self) -> str:
        """Return the time since the last call."""
        now = time.monotonic()
        spent, self.since = now - self.since, now
        self.seconds += spent
        return _time(spent)

    def row(self) -> tuple[str, ...]:
        """Return the columns of the table."""
        counts = [sum(self.report.count(one) for one in actions) if self.report else 0 for actions in COLUMNS.values()]
        other = len(self.report.results) - sum(counts) if self.report else 0
        return (self.fetch, *map(str, [*counts, other]), _time(self.seconds))


def _name(key: str) -> str:
    return key.split(':', 1)[-1]


def _short(text: str, width: int) -> str:
    return text if len(text) <= width else f'{text[:max(width - 1, 0)]}…'


def _detail(result: events.DatResult) -> str:
    """Return what changed: the version, the place, or why."""
    action, (old, new) = result.action, result.versions
    if action is Action.UPDATE:
        parts = [f'{old} → {new}' if old and new and old != new else result.reason]
    elif action is Action.MOVE:
        parts = []
    elif action is Action.CREATE:
        parts = [_folder(result.place or '')]
    else:
        parts = [result.reason]
    if result.merged and result.merged.removed:
        parts.append(f'{len(result.merged.removed)} roms and {result.merged.games} games removed')
    return ', '.join(filter(None, parts))


def move_text(old: str | None, new: str | None, *, always: bool = True) -> str:
    """Return two more lines, the old place over the new one; the name of the file only if it changes too.

    ``always=False``: nothing if the folder is the same.
    """
    if not (old and new) or (_folder(old) == _folder(new) and not always):
        return ''
    if old.rpartition('/')[2] == new.rpartition('/')[2]:
        old, new = _folder(old) or '.', _folder(new) or '.'
    return f'\n{" " * 15}{old}\n{" " * 13}→ {new}'


def _folder(place: str) -> str:
    return place.rpartition('/')[0]


def _bytes(size: int) -> str:
    return f'{size / 1024:.0f} KB' if size < 1024 * 1024 else f'{size / 1024 / 1024:.1f} MB'


def _time(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    return f'{minutes} min {rest} s' if minutes else f'{rest} s'


def _size(event: events.Progress) -> str:
    done, total = (_bytes(value) if event.is_file else str(value) for value in (event.done, event.total or 0))
    return f'{done} / {total}' if event.total else done
