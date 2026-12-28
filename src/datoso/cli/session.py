"""One use of the command line: its global flags, its settings and its application."""
from __future__ import annotations

import contextlib
import logging
import os
import signal
import sys
from dataclasses import dataclass, field
from functools import cached_property
from threading import current_thread, main_thread
from typing import TYPE_CHECKING, Any

import typer
from rich.console import Console
from rich.text import Text

from datoso.api import Datoso, MoveQuestion, RenameQuestion, SeedQuestion, events
from datoso.api.report import move_text
from datoso.cli.output import ConsoleReporter, logger, set_up_logging
from datoso.settings import Settings, load_settings
from datoso.settings.paths import Paths

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from types import FrameType

    from datoso.api import SeedRun

LISTED = 20


@dataclass
class Session:
    """The global flags, given before or after the command."""

    verbose: bool = False
    quiet: bool = False
    no_color: bool = False
    logging: bool = False
    debug: bool = False
    values: dict[tuple[str, str], str] = field(default_factory=dict)  # settings that the flags give
    stopped: bool = False
    reporter: ConsoleReporter = field(init=False)  # made with the application
    show_unknown: bool = True  # warn about the settings that datoso does not know

    def add(self, flags: dict[str, bool]) -> None:
        """Turn on the flags that were given."""
        for name, value in flags.items():
            if value:
                setattr(self, name, True)

    @cached_property
    def out(self) -> Console:
        """Standard output: what the command gives."""
        return self._console()

    @cached_property
    def err(self) -> Console:
        """Standard error: what the command says."""
        return self._console(stderr=True)

    def _console(self, *, stderr: bool = False) -> Console:
        """Return a console: its colors are only for a terminal (not for cron, a pipe or a file)."""
        plain = self.no_color or bool(os.environ.get('NO_COLOR'))
        return Console(stderr=stderr, color_system=None if plain else 'auto', highlight=False)

    @cached_property
    def settings(self) -> Settings:
        """The settings with the flags on top; the log starts here."""
        for name in ('verbose', 'quiet', 'debug'):
            if getattr(self, name):
                self.values['COMMAND', name.capitalize()] = 'true'
        settings = load_settings(cli=self.values)
        level = logging.WARNING if settings.boolean('COMMAND', 'Quiet') else logging.INFO
        if settings.boolean('COMMAND', 'Verbose'):
            level = logging.DEBUG
        file = Paths(settings).log if self.logging or settings.boolean('LOG', 'Logging') else None
        set_up_logging(self.err, level, file, (settings.get('LOG', 'LogLevel') or 'DEBUG').upper(),
                       tracebacks=settings.boolean('COMMAND', 'Debug'))
        for warning in (*settings.warnings, *(settings.unknown if self.show_unknown else ())):
            logger.warning('%s', warning)
        return settings

    @cached_property
    def app(self) -> Datoso:
        """The application, with its events on the console."""
        app = Datoso(self.settings)
        for error in app.plugin_errors:
            logger.warning('%s', error)
        quiet = self.settings.boolean('COMMAND', 'Quiet')
        self.reporter = ConsoleReporter(app, self.err, live=self.err.is_terminal and not quiet)
        app.on(events.PlanReady, self._catch_stop)
        app.on(events.RunFinished, self._catch_no_stop)
        app.on(events.SeedsStarted, lambda _event: self._on_ctrl_c('Stopping'))
        app.on(events.SeedsFinished, self._catch_no_stop)
        return app

    def run(self, seed: str, **options: Any) -> SeedRun:  # noqa: ANN401
        """Run a seed; the live lines go away however it ends."""
        app = self.app
        try:
            return app.run(seed, lambda: self.stopped, **options)
        finally:
            self.reporter.stop()

    def run_many(self, seeds: Sequence[str], **options: Any) -> Iterator[tuple[str, SeedRun | Exception]]:  # noqa: ANN401
        """Run several seeds; at the same time, a hook prints its lines between the others."""
        if self.app.settings.integer('PROCESS', 'SeedWorkers', 1) > 1:
            options['on_output'] = lambda line: logger.info('  %s', line)
        with contextlib.closing(self.app.run_many(seeds, lambda: self.stopped, **options)) as runs:
            try:
                yield from runs
            finally:
                self.reporter.stop()

    # ------------------------------------------------------------------ Ctrl-C

    def _catch_stop(self, event: events.PlanReady) -> None:
        """While DATs are written, the first Ctrl-C stops after the current one, the second at once."""
        if not event.only_plan:
            self._on_ctrl_c('Stopping after this DAT')

    def _on_ctrl_c(self, text: str) -> None:
        if current_thread() is not main_thread():  # only the main thread can catch it
            return

        def stop(_number: int, _frame: FrameType | None) -> None:
            self.stopped = True
            signal.signal(signal.SIGINT, signal.default_int_handler)
            logger.warning('%s (Ctrl-C again: at once)', text)
        signal.signal(signal.SIGINT, stop)

    @staticmethod
    def _catch_no_stop(_event: events.RunFinished | events.SeedsFinished) -> None:
        if current_thread() is main_thread():
            signal.signal(signal.SIGINT, signal.default_int_handler)

    # ------------------------------------------------------------------ questions

    @property
    def terminal(self) -> bool:
        """Whether a person can answer."""
        return sys.stdin.isatty() and sys.stderr.isatty()

    @property
    def interactive(self) -> bool:
        """Whether a person can also see a full-screen program."""
        return self.terminal and sys.stdout.isatty()

    def confirm(self, question: str, *, yes: bool = False, default: bool = False) -> bool:
        """Ask; ``yes`` answers it. Without a terminal and without ``yes``, it is a usage error."""
        if yes:
            return True
        if not self.terminal:
            msg = f'"{question}" needs an answer: use --yes'
            raise typer.BadParameter(msg)
        return typer.confirm(question, default=default, err=True)

    @property
    def ask(self) -> Callable[[MoveQuestion | RenameQuestion | SeedQuestion], Any] | None:
        """Answer the questions of the API (``None``: nobody can)."""
        return self._ask if self.terminal else None

    def _ask(self, question: MoveQuestion | RenameQuestion | SeedQuestion) -> bool:
        main = current_thread() is main_thread()
        before = signal.signal(signal.SIGINT, signal.default_int_handler) if main else None
        try:  # Ctrl-C at a question stops all
            with self.reporter.paused():
                return self._answer(question)
        finally:
            if main:
                signal.signal(signal.SIGINT, before)

    def _answer(self, question: MoveQuestion | RenameQuestion | SeedQuestion) -> bool:
        if isinstance(question, SeedQuestion):
            try:
                return typer.confirm(f'{question.seed}: {question.text}', default=question.certain, err=True)
            except typer.Abort:  # else the fetch takes it as an error of the seed
                raise KeyboardInterrupt from None
        if isinstance(question, RenameQuestion):
            return typer.confirm(question.text, default=question.certain, err=True)
        self.show_list([Text(key).append_text(move_text(old, new)) for key, old, new in question.moves])
        return typer.confirm(f'Move {len(question.moves)} DATs now?', default=True, err=True)

    def show_list(self, lines: Sequence[str | Text]) -> None:
        """Show some lines, and how many more there are (``-v`` shows all)."""
        limit = len(lines) if self.verbose else LISTED
        for line in lines[:limit]:
            self.err.print(Text.assemble('  ', line), soft_wrap=True)
        if len(lines) > limit:
            self.err.print(f'  … and {len(lines) - limit} more (-v shows all)')
