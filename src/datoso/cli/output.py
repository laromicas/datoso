"""What the command line shows: events as log lines on stderr, progress bars, and tables on stdout."""
from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING

from rich.progress import BarColumn, Progress, TextColumn
from rich.text import Text

from datoso.api import Action, events

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from rich.console import Console

    from datoso.api import Datoso, Migration

logger = logging.getLogger('datoso')
STYLES = {logging.WARNING: 'yellow', logging.ERROR: 'red'}
SILENT = (Action.UNCHANGED, Action.SKIP, Action.SKIP_OLDER, Action.MISSING)  # shown with -v
BAD = (Action.ERROR, Action.CONFLICT)
FORMAT = logging.Formatter('[%(asctime)s - %(levelname)s] - %(message)s', '%Y-%m-%d %H:%M:%S')


class ConsoleHandler(logging.Handler):
    """Log lines on stderr, above the progress bars."""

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
            style = STYLES.get(min(record.levelno, logging.ERROR), '')
            self.console.print(Text(self.format(record), style=style), soft_wrap=True)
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


class Reporter:
    """Shows the events of an application."""

    def __init__(self, app: Datoso, console: Console, *, bars: bool) -> None:
        """Listen to ``app``; ``bars``: also show progress bars."""
        self.console, self.bars = console, bars
        self.progress: Progress | None = None
        self.tasks: dict[str, int] = {}
        for event, show in (
            (events.RunStarted, self.started), (events.FetchFinished, self.fetched), (events.PlanReady, self.planned),
            (events.Progress, self.step), (events.DatResult, self.result), (events.ChildrenMarked, self.children),
            (events.Exported, self.exported), (events.RunFinished, self.finished),
            (events.Migrated, lambda event: show_migration(event.migration)),
            (events.Warned, lambda event: logger.warning('%s%s', f'{event.seed}: ' if event.seed else '', event.text)),
        ):
            app.on(event, show)

    # ------------------------------------------------------------------ bars

    def step(self, event: events.Progress) -> None:
        """Show how far something is."""
        if not self.bars:
            return
        if self.progress is None:
            self.progress = Progress(TextColumn('{task.description}'), BarColumn(), TextColumn('{task.fields[size]}'),
                                     console=self.console, transient=True)
            self.progress.start()
        is_dat = event.label.startswith(f'{event.seed}:')
        label = 'Processing' if is_dat else event.label
        if label not in self.tasks:
            self.tasks[label] = self.progress.add_task(label, total=event.total, size='')
        size = _size(event)
        self.progress.update(self.tasks[label], completed=event.done, total=event.total, size=size,
                             description=Text(event.label[:60]).markup)
        if event.finished:
            self.progress.remove_task(self.tasks.pop(label))

    def stop(self) -> None:
        """Remove the bars."""
        if self.progress:
            self.progress.stop()
        self.progress, self.tasks = None, {}

    # ------------------------------------------------------------------ lines

    def started(self, event: events.RunStarted) -> None:
        """Say which seed runs."""
        logger.info('%s: %s', event.seed, 'fetch' if event.fetch else 'process' if event.process else 'plan')

    def fetched(self, event: events.FetchFinished) -> None:
        """Say how the fetch ended."""
        self.stop()
        result = event.result
        if result.result == 'failed':
            return  # the fetch has logged why
        for folder, error in result.coverage.failed.items():
            logger.error('%s: %s is not complete: %s', event.seed, folder or 'the download', error)
        logger.info('%s: %s', event.seed, 'downloaded' if result.changed else 'the download did not change')

    def planned(self, event: events.PlanReady) -> None:
        """Show a preview."""
        for result in event.plan if event.only_plan else ():
            self.result(result)

    def result(self, result: events.DatResult) -> None:
        """Show what was done (or will be done) with a DAT."""
        level = logging.ERROR if result.action in BAD else logging.DEBUG if result.action in SILENT else logging.INFO
        moved = result.origin and result.place and result.origin != result.place
        place = f'{result.origin} → {result.place}' if moved else result.place or result.origin or ''
        reason = '' if result.action is Action.MOVE else result.reason
        parts = [f'{result.action:<10} {result.key}', *filter(None, (reason, place if level != logging.DEBUG else ''))]
        logger.log(level, '%s', ' | '.join(parts))
        for warning in result.warnings:
            logger.warning('%s: %s', result.key, warning)
        if result.merged and result.merged.removed:
            logger.info('%s: %i roms and %i games removed', result.key, len(result.merged.removed),
                        result.merged.games)

    def children(self, event: events.ChildrenMarked) -> None:
        """Say which DATs wait for their own run."""
        logger.info('%s: %i DATs of other runs have a parent that changed; their next run builds them again: %s',
                    event.seed, len(event.keys), ', '.join(event.keys))

    def exported(self, event: events.Exported) -> None:
        """Say what an export did."""
        logger.info('%s: export %s to %s: %i written, %i removed', event.seed, event.name, event.folder, event.written,
                    event.removed)

    def finished(self, event: events.RunFinished) -> None:
        """Show the numbers of a run."""
        self.stop()
        report = event.run.report
        if report is None:
            return
        counts = ', '.join(f'{number} {action}' for action in Action if (number := report.count(action)))
        state = 'stopped, ' if report.stopped else 'plan only, ' if report.planned_only else ''
        logger.info('%s: %s%s', event.seed, state, counts or 'there are no DATs')


def _size(event: events.Progress) -> str:
    unit = 1024 * 1024 if event.is_file else 1
    done, total = (f'{value / unit:.1f} MB' if event.is_file else str(value)
                   for value in (event.done, event.total or 0))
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
