"""What the command line shows: events as lines on stderr, live lines on a terminal, and tables on stdout."""
from __future__ import annotations

import contextlib
import logging
import time
from dataclasses import dataclass, field
from threading import Lock
from typing import TYPE_CHECKING

from rich.markup import escape
from rich.progress import BarColumn, Progress, TextColumn
from rich.text import Text

from datoso.api import Action, events

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from rich.console import Console
    from rich.progress import Task, TaskID
    from rich.progress_bar import ProgressBar

    from datoso.api import Datoso, Migration, RunReport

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
FILE_DONE = ('Done', 'Not changed')
TOTAL = '\0total'  # the key of its live line: no file has this name
NAME = 60  # the widest column of names
PREFIXES = {logging.WARNING: 'warning: ', logging.ERROR: 'error: '}
FORMAT = logging.Formatter('[%(asctime)s - %(levelname)s] - %(message)s', '%Y-%m-%d %H:%M:%S')


class ConsoleHandler(logging.Handler):
    """Log lines on stderr, above the live lines; only the log file has the times."""

    def __init__(self, console: Console, level: int, *, tracebacks: bool) -> None:
        """Show the records from ``level``; the ones of other libraries only from WARNING."""
        super().__init__(level)
        self.console = console
        self.addFilter(lambda record: record.name.startswith('datoso') or record.levelno >= logging.WARNING)
        if tracebacks:  # they are DEBUG records: show them, but not the others
            self.setLevel(logging.DEBUG)
            self.addFilter(lambda record: record.levelno >= level or bool(record.exc_info))

    def emit(self, record: logging.LogRecord) -> None:
        """Print one record."""
        try:
            level = min(record.levelno, logging.ERROR)
            prefix = '' if getattr(record, 'plain', False) else PREFIXES.get(level, '')
            self.console.print(Text(prefix + self.format(record), style=STYLES.get(level, '')), soft_wrap=True)
        except Exception:  # noqa: BLE001 - as every logging handler
            self.handleError(record)


def set_up_logging(console: Console, level: int, file: Path | None = None, file_level: int | str = 'DEBUG', *,
                   tracebacks: bool = False) -> None:
    """Send the log to the console, and to ``file``."""
    root = logging.getLogger()
    for handler in [one for one in root.handlers if getattr(one, 'datoso', False)]:
        root.removeHandler(handler)
        handler.close()
    handlers: list[logging.Handler] = [ConsoleHandler(console, level, tracebacks=tracebacks)]
    if file:
        file.parent.mkdir(parents=True, exist_ok=True)
        to_file = logging.FileHandler(file, encoding='utf-8')
        to_file.setLevel(file_level)
        to_file.setFormatter(FORMAT)
        handlers.append(to_file)
    for handler in handlers:
        handler.datoso = True  # type: ignore[attr-defined]
        root.addHandler(handler)
    root.setLevel(logging.DEBUG)


@contextlib.contextmanager
def silent_console() -> Iterator[None]:
    """Show no log lines while a full-screen program runs (the log file still gets them)."""
    handlers = [one for one in logging.getLogger().handlers if isinstance(one, ConsoleHandler)]
    levels = [one.level for one in handlers]
    try:
        for one in handlers:
            one.setLevel(logging.CRITICAL + 1)
        yield
    finally:
        for one, level in zip(handlers, levels, strict=True):
            one.setLevel(level)


class Bar(BarColumn):
    """A bar, only if the end is known."""

    def render(self, task: Task) -> ProgressBar | Text:
        """Return the bar or nothing."""
        return super().render(task) if task.total else Text('')


class Reporter:
    """Shows the events as ``docker pull`` does: a live line for what is active, then what changed."""

    def __init__(self, app: Datoso, console: Console, *, bars: bool) -> None:
        """Listen to ``app``; ``bars``: also show the live lines."""
        self.console, self.bars = console, bars
        self.progress: Progress | None = None
        self.tasks: dict[str, TaskID] = {}
        self.lock = Lock()  # downloads report from their threads
        self.done: dict[str, SeedDone] = {}
        self.run = SeedDone()
        for event, show in (
            (events.RunStarted, self.started), (events.FetchFinished, self.fetched), (events.PlanReady, self.planned),
            (events.Progress, self.step), (events.DatResult, self.result), (events.ChildrenMarked, self.children),
            (events.Exported, self.exported), (events.RunFinished, self.finished),
            (events.Migrated, lambda event: show_migration(event.migration)),
            (events.Warned, lambda event: logger.warning('%s%s', f'{event.seed}: ' if event.seed else '', event.text)),
        ):
            app.on(event, show)

    # ------------------------------------------------------------------ live lines

    def step(self, event: events.Progress) -> None:
        """Show how far something is, and count the files that are done."""
        with self.lock:
            if event.finished and event.state in FILE_DONE:
                self.run.count(event)
                logger.debug('  %-11s %s  %s', event.state, event.label, _bytes(event.done))
            if self.bars:
                self._live(event)

    def _live(self, event: events.Progress) -> None:
        # the DATs, and the steps of a seed, share one line; each file has its own
        key = event.label if event.state and event.state != 'Processing' else ''
        if self.progress is None:
            self.progress = Progress(
                TextColumn('  {task.description}'), TextColumn('{task.fields[state]:<11}'), Bar(24),
                TextColumn('{task.fields[size]}'), console=self.console, transient=True)
            self.progress.start()
        if event.finished:
            if key in self.tasks:
                self.progress.remove_task(self.tasks.pop(key))
        else:
            label = event.label.removeprefix(f'{event.seed}:') if event.state == 'Processing' else event.label
            shown = {'description': escape(_short(label, self.console.width // 3)), 'completed': event.done,
                     'total': event.total, 'state': event.state, 'size': _size(event)}
            if key in self.tasks:
                self.progress.update(self.tasks[key], **shown)
            else:
                self.tasks[key] = self.progress.add_task(**shown)
        if event.finished and event.state in FILE_DONE:
            if TOTAL not in self.tasks:
                self.tasks[TOTAL] = self.progress.add_task('Total', total=None, state='', size='')
            self.progress.update(self.tasks[TOTAL], size=self.run.files_text())
        if not self.tasks:
            self.progress.stop()
            self.progress = None

    def stop(self) -> None:
        """Remove the live lines."""
        with self.lock:
            if self.progress:
                self.progress.stop()
            self.progress, self.tasks = None, {}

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
        rows = [('Seed', 'Fetch', *COLUMNS, 'Other', 'Time')]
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
    moved = bool(result.origin and result.place and _folder(result.origin) != _folder(result.place))
    place = f'{result.origin} → {result.place}' if moved else ''
    if action is Action.UPDATE:
        parts = [f'{old} → {new}' if old and new and old != new else result.reason, place]
    elif action is Action.MOVE:
        parts = [f'{result.origin} → {result.place}']
    elif action is Action.CREATE:
        parts = [_folder(result.place or '')]
    else:
        parts = [result.reason, place if action not in SILENT else '']
    if result.merged and result.merged.removed:
        parts.append(f'{len(result.merged.removed)} roms and {result.merged.games} games removed')
    return ', '.join(filter(None, parts))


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


def show_migration(done: Migration) -> None:
    """Show the summary of a migration (O15 v)."""
    texts = {'same': 'stay where they are', 'move': 'move at the next --process of their seed',
             'no file': 'have no file in the DatRoot and are kept',
             'unchecked': 'can not be checked and are kept as they are', 'removed': 'are removed',
             'error': 'can not be migrated'}
    logger.info('The database of datoso 1.x: %i records', len(done.results))
    for result, text in texts.items():
        found = done.of(result)
        if found:
            logger.log(logging.ERROR if result == 'error' else logging.INFO, '%6i %s', len(found), text)
        for one in found if result not in ('same', 'no file') else ():
            logger.log(logging.ERROR if result == 'error' else logging.DEBUG, '       %s: %s', one.old,
                       one.reason)
    if done.merged:
        logger.info('With automerge or parents, built again from the download at the next --process: %s',
                    ', '.join(done.merged))
    if done.backup:
        logger.warning('The database was migrated to datoso 2.0. To go back: install datoso 1.4, rename %s to '
                       'datoso.json, and remove the folder records/ next to it.', done.backup)
