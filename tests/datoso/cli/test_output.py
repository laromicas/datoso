"""How the events are shown."""
import io
import logging
from types import SimpleNamespace

import pytest
from rich.console import Console

from datoso.api import events
from datoso.cli.output import Reporter, set_up_logging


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


def test_bars(screen):
    reporter, send, _ = screen
    send(events.Progress('x', '[a] file', 1024 * 1024, None, is_file=True))
    send(events.Progress('x', '[a] file', 1024 * 1024, 2 * 1024 * 1024, is_file=True))
    send(events.Progress('x', 'x:One', 1, 3))
    send(events.Progress('x', 'x:Two', 2, 3))
    tasks = {task.description: (task.completed, task.total, task.fields['size']) for task in reporter.progress.tasks}
    assert len(tasks) == 2
    assert (1024 * 1024, 2 * 1024 * 1024, '1.0 MB / 2.0 MB') in tasks.values()
    assert (2, 3, '2 / 3') in tasks.values()
    send(events.Progress('x', 'x:Three', 3, 3, finished=True))
    assert len(reporter.progress.tasks) == 1
    reporter.stop()
    assert reporter.progress is None


def test_lines(screen):
    _, send, text = screen
    send(events.ChildrenMarked('x', ('y:One', 'y:Two')))
    send(events.Exported('x', 'Cues', 'cues', 2, 1))
    coverage = SimpleNamespace(failed={'a': 'no answer', '': 'half'})
    send(events.FetchFinished('x', SimpleNamespace(result='partial', changed=True, coverage=coverage)))
    logging.getLogger('requests').warning('from a library')
    logging.getLogger('requests').info('not shown')
    for part in ('y:One, y:Two', 'export Cues to cues: 2 written, 1 removed', 'a is not complete: no answer',
                 'the download is not complete: half', 'from a library'):
        assert part in text()
    assert 'not shown' not in text()
