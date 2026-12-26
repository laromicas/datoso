"""What the command line shows: events as lines on stderr, live lines on a terminal, and tables on stdout."""
from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING

from rich.live import Live

from datoso.api import events
from datoso.api.report import Reporter, line_of

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from rich.console import Console

    from datoso.api import Datoso, Migration

logger = logging.getLogger('datoso')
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
            self.console.print(line_of(record, self.format(record)), soft_wrap=True)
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


class ConsoleReporter(Reporter):
    """The live lines on a terminal, under the log lines."""

    def __init__(self, app: Datoso, console: Console, *, live: bool) -> None:
        """``live``: show the live lines too."""
        super().__init__(app)
        self.console, self.wanted = console, live
        self.live: Live | None = None
        self.held = False  # a question is on the screen
        app.on(events.Migrated, lambda event: show_migration(event.migration))

    def changed(self) -> None:
        """Start and stop the live lines."""
        show = self.active and self.wanted and not self.held
        if show and self.live is None:
            self.live = Live(get_renderable=lambda: self.view(self.console.width), console=self.console, transient=True)
            self.live.start()
        elif not show and self.live:
            self.live.stop()
            self.live = None

    @contextlib.contextmanager
    def paused(self) -> Iterator[None]:
        """Hide the live lines while the user answers a question."""
        self._hold(held=True)
        try:
            yield
        finally:
            self._hold(held=False)

    def _hold(self, *, held: bool) -> None:
        with self.lock:
            self.held = held
            self.changed()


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
