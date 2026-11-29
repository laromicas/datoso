"""The console handler: one line per record on stderr, colored by level, below an unfinished status line."""
import io
import logging
import sys

import pytest

from datoso.configuration.logger import ConsoleHandler, LiveLine
from datoso.helpers import Bcolors


@pytest.fixture
def log():
    handler = ConsoleHandler()
    test_logger = logging.getLogger('datoso.test_console')
    test_logger.addHandler(handler)
    test_logger.propagate = False
    yield test_logger
    test_logger.removeHandler(handler)
    LiveLine.open = False


def test_one_line_per_record_on_stderr(log, capsys):
    log.info('first')
    log.info('\nsecond\n')  # stray newlines are trimmed
    captured = capsys.readouterr()
    assert captured.out == ''
    assert captured.err == 'first\nsecond\n'


def test_warnings_and_errors_are_colored(log, capsys):
    log.warning('careful')
    log.error('broken')
    assert capsys.readouterr().err == (f'{Bcolors.WARNING}careful{Bcolors.ENDC}\n'
                                       f'{Bcolors.FAIL}broken{Bcolors.ENDC}\n')


def test_stderr_is_looked_up_when_writing(log, monkeypatch):
    redirected = io.StringIO()  # e.g. a rich progress bar's proxy
    monkeypatch.setattr(sys, 'stderr', redirected)
    log.info('above the bar')
    assert redirected.getvalue() == 'above the bar\n'


def test_set_stream_and_restore(log, capsys):
    handler = log.handlers[0]
    target = io.StringIO()
    old = handler.setStream(target)
    log.info('to the stream')
    handler.setStream(old)
    log.info('back on stderr')
    assert target.getvalue() == 'to the stream\n'
    assert capsys.readouterr().err == 'back on stderr\n'


def test_a_log_line_ends_the_unfinished_status_line(log, capsys):
    LiveLine.write('Processing x.dat')
    log.error('x.dat: broken')
    captured = capsys.readouterr()
    assert captured.out == 'Processing x.dat \n'
    assert 'x.dat: broken' in captured.err
    assert not LiveLine.open
