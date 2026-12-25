"""How the events are shown."""
import io
import logging
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from rich.console import Console

from datoso.api import Action, events
from datoso.cli.output import Reporter, _time, set_up_logging


@pytest.fixture
def screen():
    """Return a reporter on a terminal: ``(send an event, the text so far)``."""
    listeners, text = {}, io.StringIO()
    console = Console(file=text, force_terminal=True, width=120, color_system=None)
    reporter = Reporter(SimpleNamespace(on=listeners.__setitem__), console, bars=True)
    set_up_logging(console, logging.DEBUG)
    yield reporter, lambda event: listeners[type(event)](event), text.getvalue
    reporter.stop()
    set_up_logging(Console(stderr=True), logging.INFO)


def rows(reporter):
    """Return the live lines."""
    return [(task.description, task.fields['state'], task.fields['size']) for task in reporter.progress.tasks]


def test_live_lines(screen):
    reporter, send, text = screen
    mega = 1024 * 1024
    send(events.Progress('x', 'Opening', 0, 3))
    send(events.Progress('x', 'Going', 1, 3))  # the steps of a seed share a line
    send(events.Progress('x', '[a] file', mega, 2 * mega, is_file=True, state='Downloading'))
    send(events.Progress('x', 'b.zip', 1, 4, state='Extracting'))
    assert rows(reporter) == [('Going', '', '1 / 3'), ('\\[a] file', 'Downloading', '1.0 MB / 2.0 MB'),
                              ('b.zip', 'Extracting', '1 / 4')]
    send(events.Progress('x', '[a] file', 2 * mega, 2 * mega, is_file=True, finished=True, state='Done'))
    send(events.Progress('x', 'c.zip', 2048, 2048, is_file=True, finished=True, state='Not changed'))
    assert rows(reporter)[-1] == ('Total', '', '1 files, 2.0 MB, 1 files not changed')
    assert 'c.zip  2 KB' in text()
    reporter.stop()
    send(events.Progress('x', 'x:One', 1, 2, state='Processing'))
    send(events.Progress('x', f'x:{"Long " * 20}', 2, 3, state='Processing'))
    (row,) = rows(reporter)
    assert (row[0][-1], len(row[0]), row[1:]) == ('…', 40, ('Processing', '2 / 3'))
    send(events.Progress('x', 'x:Three', 3, 3, finished=True, state='Processing'))
    assert reporter.progress is None


def test_threads_share_the_live_lines(screen):
    reporter, send, _ = screen
    with ThreadPoolExecutor(20) as pool:
        list(pool.map(lambda number: send(events.Progress('x', str(number), 1024, is_file=True, finished=True,
                                                          state='Done')), range(200)))
    assert rows(reporter) == [('Total', '', '200 files, 200 KB')]


@pytest.mark.parametrize(('result', 'line'), [
    (events.DatResult('x:A', Action.UPDATE, 'newer', 'S/a.dat', 'S/b.dat', versions=('1', '2')), 'Updated    A  1 → 2'),
    (events.DatResult('x:A', Action.UPDATE, 'changed', 'S/a.dat', 'T/a.dat'),
     'Updated    A  changed, S/a.dat → T/a.dat'),
    (events.DatResult('x:A', Action.MOVE, 'why', 'S/a.dat', 'S/b.dat'), 'Moved      A  S/a.dat → S/b.dat'),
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
