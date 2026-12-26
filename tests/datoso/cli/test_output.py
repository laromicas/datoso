"""How the events are shown."""
import io
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from rich.console import Console

from datoso.api import Action, events
from datoso.api.report import _time
from datoso.cli.output import ConsoleReporter, set_up_logging
from datoso.cli.session import Session


@pytest.fixture
def screen():
    """Return a reporter on a terminal: ``(send an event, the text so far)``."""
    listeners, text = {}, io.StringIO()
    console = Console(file=text, force_terminal=True, width=120, color_system=None)
    reporter = ConsoleReporter(SimpleNamespace(on=listeners.__setitem__), console, live=True)
    set_up_logging(console, logging.DEBUG)
    yield reporter, lambda event: listeners[type(event)](event), text.getvalue
    reporter.stop()
    set_up_logging(Console(stderr=True), logging.INFO)


def rows(reporter):
    """Return the live lines, without the bars."""
    console = Console(width=120, file=io.StringIO())
    console.print(reporter.view(120))
    return [re.sub(r'[━╸╺]+', '', line).split() for line in console.file.getvalue().splitlines() if line]


def test_live_lines(screen):
    reporter, send, text = screen
    mega = 1024 * 1024
    send(events.Progress('x', 'Opening', 0, 3))
    send(events.Progress('x', 'Going', 1, 3))  # the steps of a seed share a line
    send(events.Progress('x', '[a]', mega, 2 * mega, is_file=True, state='Downloading'))
    send(events.Progress('x', 'b.zip', 1, 4, state='Extracting'))
    assert rows(reporter) == [['Going', '1', '/', '3'], ['[a]', 'Downloading', '1.0', 'MB', '/', '2.0', 'MB'],
                              ['b.zip', 'Extracting', '1', '/', '4']]
    assert reporter.live
    for state in ('Extracting', 'Done'):
        send(events.Progress('x', 'b.zip' if state == 'Extracting' else '[a]', 2 * mega, 2 * mega, is_file=True,
                             finished=True, state=state))
    send(events.Progress('x', 'Going', 3, 3, finished=True))
    send(events.Progress('x', 'c.zip', 2048, 2048, is_file=True, finished=True, state='Not changed'))
    assert rows(reporter) == [['Total', '1', 'files,', '2.0', 'MB,', '1', 'files', 'not', 'changed']]
    assert (bool(reporter.live), 'c.zip  2 KB' in text()) == (True, True)  # between two files the total stays
    reporter.stop()
    assert (rows(reporter), reporter.live) == ([], None)
    send(events.Progress('x', 'x:One', 1, 2, state='Processing'))
    send(events.Progress('x', f'x:{"Long" * 20}', 2, 3, state='Processing'))
    assert rows(reporter) == [[f'{"Long" * 10}'[:39] + '…', 'Processing', '2', '/', '3']]
    send(events.Progress('x', 'x:Three', 3, 3, finished=True, state='Processing'))
    assert reporter.live is None


def test_a_line_for_each_seed(screen):
    reporter, send, text = screen
    mega, report = 1024 * 1024, SimpleNamespace(planned_only=False, stopped=False, results=[], count=lambda _one: 0)
    send(events.SeedsStarted(('x', 'y', 'z')))
    assert (rows(reporter), bool(reporter.live)) == ([['x', 'Waiting'], ['y', 'Waiting'], ['z', 'Waiting']], True)
    for seed in 'xy':
        send(events.RunStarted(seed, fetch=True, process=True))
    send(events.Progress('x', 'Opening', 1, 3))
    for name in ('a', 'b'):  # the files of a seed share its line, and may have the same name in another seed
        send(events.Progress('y', name, mega, 2 * mega, is_file=True, state='Downloading'))
    send(events.RunFailed('z', 'it is locked'))
    assert rows(reporter) == [['x', 'Fetching', 'Opening'], ['y', 'Downloading'], ['z', 'Failed', '0', 's']]
    send(events.Progress('y', 'a', 2 * mega, 2 * mega, is_file=True, finished=True, state='Done'))
    send(events.FetchFinished('x', SimpleNamespace(result='ok', changed=True, coverage=SimpleNamespace(failed={}))))
    assert rows(reporter)[:2] == [['x', 'Fetched'], ['y', 'Downloading', '1', 'files,', '2.0', 'MB']]
    send(events.ProcessStarted('x'))
    send(events.PlanReady('x', (), only_plan=False))
    send(events.Progress('x', 'x:One', 1, 2, state='Processing'))
    assert rows(reporter)[0] == ['x', 'Processing', '1', '/', '2']
    send(events.RunFinished('x', SimpleNamespace(report=report, exit_code=0)))
    assert rows(reporter)[0][:2] == ['x', 'Done']
    with reporter.paused():
        send(events.Progress('y', 'b', mega, 2 * mega, is_file=True, state='Downloading'))
        assert reporter.live is None
    assert reporter.live
    send(events.RunFinished('y', SimpleNamespace(report=None, exit_code=2)))
    assert rows(reporter)[1][:2] == ['y', 'Failed']
    send(events.SeedsFinished())
    assert (rows(reporter), reporter.live, 'x: fetched' in text()) == ([], None, True)


def test_threads_share_the_live_lines(screen):
    reporter, send, _ = screen
    with ThreadPoolExecutor(20) as pool:
        list(pool.map(lambda number: send(events.Progress('x', str(number), 1024, is_file=True, finished=number % 2,
                                                          state='Done')), range(200)))
    assert ['Total', '100', 'files,', '100', 'KB'] == rows(reporter)[-1]


@pytest.mark.parametrize(('result', 'line'), [
    (events.DatResult('x:A', Action.UPDATE, 'newer', 'S/a.dat', 'S/b.dat', versions=('1', '2')), 'Updated    A  1 → 2'),
    (events.DatResult('x:A', Action.UPDATE, 'changed', 'S/a.dat', 'T/a.dat'),
     'Updated    A  changed\n    S → T'),
    (events.DatResult('x:A', Action.MOVE, 'why', 'S/a.dat', 'S/b.dat'), 'Moved      A\n    S/a.dat → S/b.dat'),
    (events.DatResult('x:A', Action.MOVE, 'why', 'S/a.dat', 'T/a.dat'), 'Moved      A\n    S → T'),
    (events.DatResult('x:A', Action.CREATE, place='S/a.dat', merged=SimpleNamespace(removed=[1, 2], games=1)),
     'Created    A  S, 2 roms and 1 games removed'),
    (events.DatResult('x:A', Action.ERROR, 'no file', 'S/a.dat', 'S/a.dat'), 'Failed     x:A  no file'),
])
def test_the_line_of_a_dat(screen, result, line):
    _, send, text = screen
    send(result)
    assert text().strip() == line


def test_long_times():
    assert (_time(5), _time(125)) == ('5 s', '2 min 5 s')


def test_lines(screen):
    _, send, text = screen
    send(events.ChildrenMarked('x', ('y:One', 'y:Two')))
    send(events.Exported('x', 'Cues', 'cues', 2, 1))
    coverage = SimpleNamespace(failed={'a': 'no answer', '': 'half'})
    send(events.FetchFinished('x', SimpleNamespace(result='partial', changed=True, coverage=coverage)))
    logging.getLogger('requests').warning('from a library')
    logging.getLogger('requests').info('not shown')
    for part in ('y:One, y:Two', 'export Cues to cues: 2 written, 1 removed', 'a is not complete: no answer',
                 'error: x: the download is not complete: half', 'warning: from a library', 'x: fetched    0 s'):
        assert part in text()
    assert 'not shown' not in text()


@pytest.fixture
def colors(monkeypatch, tmp_path):
    """Return a function that shows some events: what the console and the log file got."""
    monkeypatch.setenv('TERM', 'xterm-256color')
    monkeypatch.delenv('NO_COLOR', raising=False)

    def show(*, terminal, no_color=False):
        listeners, text = {}, io.StringIO()
        text.isatty = lambda: terminal
        monkeypatch.setattr('sys.stderr', text)
        console = Session(no_color=no_color).err
        reporter = ConsoleReporter(SimpleNamespace(on=listeners.__setitem__), console, live=False)
        set_up_logging(console, logging.INFO, tmp_path / 'log')
        reporter.result(events.DatResult('x:A', Action.MOVE, 'why', 'S/a.dat', 'T/a.dat'))
        reporter.result(events.DatResult('x:B', Action.ERROR, 'no file'))
        logging.getLogger('datoso').warning('careful')
        set_up_logging(Console(stderr=True), logging.INFO)
        return text.getvalue(), (tmp_path / 'log').read_text()
    return show


def test_colors_are_only_for_a_terminal(colors, monkeypatch):
    """Not for cron, a pipe, the log file, --no-color or NO_COLOR; the text is the same."""
    shown, log = colors(terminal=True)
    assert ('\x1b[35mMoved' in shown, '\x1b[32mT' in shown, '\x1b[1;31mFailed' in shown, '\x1b' in log) == (
        True, True, True, False)
    plain = re.sub(r'\x1b\[[0-9;]*m', '', shown)
    assert plain == '  Moved      A\n    S → T\n  Failed     x:B  no file\nwarning: careful\n'
    assert colors(terminal=False)[0] == plain
    assert colors(terminal=True, no_color=True)[0] == plain
    monkeypatch.setenv('NO_COLOR', '1')
    assert colors(terminal=True)[0] == plain
