"""The output of a run, the same for every seed and every interface."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from threading import Lock, local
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
ACTION_STYLES = {
    Action.CREATE: 'green', Action.UPDATE: 'cyan', Action.MOVE: 'magenta', Action.RENAME: 'magenta',
    Action.REPROCESS: 'blue', Action.DISABLE: 'yellow', Action.VANISHED: 'yellow', Action.MISSING: 'yellow',
    Action.CONFLICT: 'bold red', Action.ERROR: 'bold red'}  # the others changed nothing: dim
FETCH_STYLES = {'ok': 'green', 'partial': 'yellow', 'failed': 'bold red'}
STATE_STYLES = {'Fetching': 'cyan', 'Downloading': 'cyan', 'Extracting': 'blue', 'Processing': 'green',
                'Done': 'bold green', 'Stopped': 'yellow', 'Failed': 'bold red'}
SEED_ENDS = ('Done', 'Stopped', 'Failed')
SEED = 'bold cyan'
OLD, NEW = 'dim', 'green'  # the two sides of a change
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
    styled = getattr(record, 'styled', None)
    if styled is not None and styled.plain == text:
        line = styled.copy()
        line.stylize_before(STYLES.get(level, ''))
        return line
    return Text(PREFIXES.get(level, '') + text, style=STYLES.get(level, ''))


def say(*parts: str | Text | tuple[str, str], level: int = logging.INFO) -> None:
    """Log a line made of texts and ``(text, style)``: only a screen gets the styles."""
    text = Text.assemble(*parts)
    logger.log(level, '%s', text.plain, extra={'styled': text})


class Reporter:
    """Tells the events as ``docker pull`` does: live lines for what is active, and log lines for what changed.

    Every interface uses it, so a run looks the same everywhere. ``view`` gives the live lines; who shows them, and the
    log lines, is the interface.
    """

    def __init__(self, app: Datoso) -> None:
        """Listen to ``app``."""
        self.rows: dict[tuple[str, str], events.Progress] = {}  # by seed and file
        self.seeds: dict[str, str] = {}  # at the same time: what each one does
        self.began = self.spent = 0.0  # when they started, and their time together
        self.shown: tuple[events.Progress, ...] = ()  # the rows, for another thread
        self.active = self.fetching = False  # there is something to show; it is a fetch
        self.lock = Lock()  # downloads report from their threads
        self.done: dict[str, SeedDone] = {}
        self.run = SeedDone()
        self.here = local()  # .run: the seed whose DATs come in this thread; a run can write DATs of another seed
        for event, show in (
            (events.SeedsStarted, self.many), (events.SeedsFinished, self.many_ended),
            (events.RunFailed, lambda event: self.state(event.seed, 'Failed')),
            (events.ProcessStarted, self.processing), (events.RunStarted, self.started),
            (events.FetchFinished, self.fetched), (events.PlanReady, self.planned),
            (events.Progress, self.step), (events.DatResult, self.result), (events.ChildrenMarked, self.children),
            (events.Exported, self.exported), (events.RunFinished, self.finished),
            (events.Warned, lambda event: logger.warning('%s%s', f'{event.seed}: ' if event.seed else '', event.text)),
        ):
            app.on(event, show)

    # ------------------------------------------------------------------ live lines

    def step(self, event: events.Progress) -> None:
        """Keep how far something is, and count the files that are done."""
        # the DATs, and the steps of a seed, share one line; each file has its own
        key = event.seed, event.label if event.state and event.state != 'Processing' else ''
        with self.lock:
            if event.finished and event.state in FILE_DONE:
                self.of(event.seed).count(event)
                logger.debug('  %-11s %s  %s', event.state, event.label, _bytes(event.done))
            if event.finished:
                self.rows.pop(key, None)
            else:
                self.rows[key] = event
            self.fetching = event.state != 'Processing'
            # between two files the total stays
            self._show(active=bool(self.rows) or (self.fetching and bool(event.state)))

    def _show(self, *, active: bool) -> None:
        self.active, self.shown = active or bool(self.seeds), tuple(self.rows.values())
        self.changed()

    def of(self, seed: str) -> SeedDone:
        """Return the numbers of a seed."""
        return self.done.get(seed, self.run)

    def state(self, seed: str, state: str) -> None:
        """Say what a seed does now, if several run."""
        with self.lock:
            if seed in self.seeds:
                self.seeds[seed] = state
                self._show(active=True)

    def changed(self) -> None:
        """Do something when the live lines change (called in any thread)."""

    def view(self, width: int) -> Table:
        """Return the live lines."""
        if self.seeds:
            return self._view_seeds(width)
        table = Table.grid(padding=(0, 1))
        for row in self.shown:
            label = row.label.removeprefix(f'{row.seed}:') if row.state == 'Processing' else row.label
            state = Text(f'{row.state:<11}', STATE_STYLES.get(row.state, ''))
            table.add_row('', Text(_short(label, width // 3)), state,
                          ProgressBar(row.total, row.done, 24) if row.total else '', Text(_size(row), 'dim'))
        if self.active and self.fetching and (total := self.run.files_text()):
            table.add_row('', Text('Total', 'bold'), '', '', total)
        return table

    def _view_seeds(self, width: int) -> Table:
        """Return one line for each seed."""
        table, shown = Table.grid(padding=(0, 1)), self.shown
        for seed, state in tuple(self.seeds.items()):
            rows, done = [row for row in shown if row.seed == seed], self.of(seed)
            files = [row for row in rows if row.state and row.state != 'Processing']
            bars = [row for row in files or rows if row.total]
            if files:
                state = 'Downloading' if any(row.is_file for row in files) else files[0].state  # noqa: PLW2901
            bar = ProgressBar(sum(row.total for row in bars), sum(row.done for row in bars), 24) if bars else ''
            if state == 'Processing':
                detail = _size(rows[0]) if rows else ''
            elif state in SEED_ENDS:
                detail = _time(done.seconds)
            else:
                detail = done.files_text() or (_short(rows[0].label, width // 3) if rows and not files else '')
            table.add_row('', Text(seed, SEED), Text(f'{state:<11}', STATE_STYLES.get(state, 'dim')), bar,
                          Text(detail, 'dim'))
        return table

    def stop(self, seed: str | None = None) -> None:
        """Remove the live lines, or only what a seed does now if several run."""
        with self.lock:
            if seed is None or not self.seeds:
                self.rows.clear()
                self.seeds = {}
            else:
                self.rows = {key: row for key, row in self.rows.items() if key[0] != seed}
            self._show(active=False)

    # ------------------------------------------------------------------ lines that stay

    def many(self, event: events.SeedsStarted) -> None:
        """Show a line for each of the seeds."""
        with self.lock:
            self.seeds, self.began = dict.fromkeys(event.seeds, 'Waiting'), time.monotonic()
            self._show(active=True)

    def many_ended(self, _event: events.SeedsFinished) -> None:
        """Remove their lines, and keep the time."""
        self.spent = time.monotonic() - self.began
        self.stop()

    def processing(self, event: events.ProcessStarted) -> None:
        """Say it, if several run."""
        self.state(event.seed, 'Processing')

    def started(self, event: events.RunStarted) -> None:
        """Say which seed runs."""
        done = self.done[event.seed] = SeedDone(process=event.process)
        if self.seeds:
            self.state(event.seed, 'Fetching')
        else:
            self.stop()
            self.run, self.spent = done, 0.0
        if event.fetch:
            say((event.seed, SEED), ': fetching')

    def fetched(self, event: events.FetchFinished) -> None:
        """Say how the fetch ended."""
        self.stop(event.seed)
        self.state(event.seed, 'Fetched')
        done, result = self.of(event.seed), event.result
        done.fetch = result.result
        if result.result == 'failed':
            return  # the fetch has logged why
        for folder, error in result.coverage.failed.items():
            logger.error('%s: %s is not complete: %s', event.seed, folder or 'the download', error)
        parts = [Text(done.files_text()), Text('' if result.changed else 'nothing changed', 'dim'),
                 Text(done.lap(), 'dim')]
        say((event.seed, SEED), ': ', ('fetched', FETCH_STYLES.get(result.result, '')), '    ', _list(parts))

    def planned(self, event: events.PlanReady) -> None:
        """Say how many DATs there are, and show a preview."""
        run = self.here.run = self.of(event.seed)
        run.planned_only, run.whole = event.only_plan, bool(self.seeds)
        run.width = min(NAME, max((len(run.name(one.key)) for one in event.plan if one.action not in SILENT),
                                  default=0))
        say((event.seed, SEED), f': {"checking" if event.only_plan else "processing"} {len(event.plan)} DATs')
        for result in event.plan if event.only_plan else ():
            self.result(result)

    def result(self, result: events.DatResult) -> None:
        """Show what was done (or will be done) with a DAT."""
        level = logging.ERROR if result.action in BAD else logging.DEBUG if result.action in SILENT else logging.INFO
        run = getattr(self.here, 'run', self.run)
        word = result.action.value if run.planned_only else WORDS[result.action]
        name = result.key if level == logging.ERROR else run.name(result.key)  # an error may be all that -q shows
        line = Text.assemble('  ', (f'{word:<10}', ACTION_STYLES.get(result.action, 'dim')),
                             f' {name:<{run.width}}  ', _detail(result))
        line.rstrip()
        if result.action not in SILENT:
            line.append_text(move_text(result.origin, result.place, always=result.action is Action.MOVE))
        say(line, level=level)
        for warning in result.warnings:
            logger.warning('%s: %s', result.key, warning)

    def children(self, event: events.ChildrenMarked) -> None:
        """Say which DATs wait for their own run."""
        self.stop(event.seed)
        logger.info('%s: %i DATs of other runs have a parent that changed; their next run builds them again: %s',
                    event.seed, len(event.keys), ', '.join(event.keys))

    def exported(self, event: events.Exported) -> None:
        """Say what an export did."""
        logger.info('%s: export %s to %s: %i written, %i removed', event.seed, event.name, event.folder, event.written,
                    event.removed)

    def finished(self, event: events.RunFinished) -> None:
        """Show the numbers of a run."""
        self.stop(event.seed)
        done = self.of(event.seed)
        report = done.report = event.run.report
        if report is None:
            self.state(event.seed, 'Failed')
            return
        counts = [Text(f'{number} {"to " if report.planned_only and action in DOING else ""}'
                       f'{(action.value if report.planned_only and action in DOING else WORDS[action]).lower()}',
                       ACTION_STYLES.get(action, 'dim'))
                  for action in Action if (number := report.count(action))]
        say((event.seed, SEED), ': ', 'checked    ' if report.planned_only else 'processed  ',
            _list([Text('stopped' if report.stopped else '', 'yellow'),
                   *(counts or [Text('there are no DATs', 'dim')]), Text(done.lap(), 'dim')]))
        self.state(event.seed, 'Stopped' if report.stopped else 'Failed' if event.run.exit_code else 'Done')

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
        spent = self.spent or sum(self.done[one].seconds for one in seeds if one in self.done)
        rows.append(('Total', '', *map(str, sums), _time(spent)))
        widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
        for number, row in enumerate(rows):
            line = Text('  ').join(
                Text(text.ljust(width) if column < 2 else text.rjust(width),  # noqa: PLR2004 - the two of text
                     'bold' if number in (0, len(rows) - 1) else _cell_style(column, text))
                for column, (text, width) in enumerate(zip(row, widths, strict=True)))
            line.rstrip()
            say(line)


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
    whole: bool = False  # the names have their seed: the lines of several seeds are mixed
    report: RunReport | None = None
    since: float = field(default_factory=time.monotonic)

    def name(self, key: str) -> str:
        """Return the name of a DAT for its line."""
        return key if self.whole else _name(key)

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


def _list(parts: list[Text]) -> Text:
    return Text(', ').join(part for part in parts if part.plain)


def _cell_style(column: int, text: str) -> str:
    """Return the style of a cell in the table of the seeds; a zero is dim."""
    if column == 0:
        return SEED
    if column == 1:
        return FETCH_STYLES.get(text, 'dim')
    actions = list(COLUMNS.values())
    if text in ('0', '-') or column - 2 >= len(actions):
        return 'dim'
    return ACTION_STYLES.get(actions[column - 2][0], '')


def _detail(result: events.DatResult) -> Text:
    """Return what changed: the version, the place, or why."""
    action, (old, new) = result.action, result.versions
    if action is Action.UPDATE:
        parts = [_change(old, new) if old and new and old != new else Text(result.reason)]
    elif action is Action.MOVE:
        parts = []
    elif action is Action.CREATE:
        parts = [Text(_folder(result.place or ''), 'dim')]
    else:
        parts = [Text(result.reason)]
    if result.merged and result.merged.removed:
        parts.append(Text(f'{len(result.merged.removed)} roms and {result.merged.games} games removed', 'yellow'))
    return _list(parts)


def _change(old: str, new: str) -> Text:
    return Text.assemble((old, OLD), ' → ', (new, NEW))


def move_text(old: str | None, new: str | None, *, always: bool = True) -> Text:
    """Return one more line, with the old and the new place; the name of the file only if it changes too.

    ``always=False``: nothing if the folder is the same.
    """
    if not (old and new) or (_folder(old) == _folder(new) and not always):
        return Text()
    if old.rpartition('/')[2] == new.rpartition('/')[2]:
        old, new = _folder(old) or '.', _folder(new) or '.'
    return Text('\n    ').append_text(_change(old, new))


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
