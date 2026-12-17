"""End-to-end: how seed fetch/process errors are reported (SeedFetchError, SeedProcessError, unexpected errors)."""
import importlib
import logging
import sys
import textwrap
from unittest import mock

import pytest
from typer.testing import CliRunner

from datoso.commands import cli
from datoso.configuration import config

runner = CliRunner()

FETCH = {
    'errfetch': "from datoso.errors import SeedFetchError\n"
                "def fetch():\n    raise SeedFetchError('download page unreachable')\n",
    'errbug': "def fetch():\n    raise RuntimeError('unexpected bug')\n",
    'errok': "def fetch():\n    pass\n",
}
PROCESS_SEED = {
    'actions.py': """
        from datoso_seed_errproc.dats import BadDat
        def get_actions():
            return {'{dat_origin}': [{'action': 'LoadDatFile', '_class': BadDat}, {'action': 'SaveToDatabase'}]}
    """,
    'dats.py': """
        from datoso.errors import SeedProcessError
        from datoso.repositories.dat_file import XMLDatFile
        class BadDat(XMLDatFile):
            def __init__(self, file, seed):
                raise SeedProcessError(f'unknown system in {file.name}')
    """,
    'fetch.py': "def fetch():\n    pass\n",
}


@pytest.fixture
def error_seeds(tmp_path, monkeypatch):
    seeds = {name: {'fetch.py': code} for name, code in FETCH.items()} | {'errproc': PROCESS_SEED}
    for name, files in seeds.items():
        package = tmp_path / 'seeds' / f'datoso_seed_{name}'
        package.mkdir(parents=True)
        (package / '__init__.py').write_text(f'__description__ = "fake {name}"\n__prefix__ = "{name}"\n')
        for file_name, code in files.items():
            (package / file_name).write_text(textwrap.dedent(code))
    dats = tmp_path / 'download' / 'errproc' / 'dats'
    dats.mkdir(parents=True)
    (dats / 'a.dat').write_text('')
    (dats / 'b.dat').write_text('')
    monkeypatch.syspath_prepend(str(tmp_path / 'seeds'))
    monkeypatch.setitem(config['PATHS'], 'DownloadPath', str(tmp_path / 'download'))
    monkeypatch.setattr(cli, 'initial_setup', mock.Mock())
    monkeypatch.setattr('datoso.commands.commands.check_module', doctor := mock.Mock())
    importlib.invalidate_caches()
    yield doctor
    for module in [m for m in sys.modules if m.startswith('datoso_seed_err')]:
        del sys.modules[module]


@pytest.mark.usefixtures('error_seeds')
def test_seed_fetch_error_shows_message_without_traceback(error_seeds, caplog):
    caplog.set_level(logging.DEBUG)
    result = runner.invoke(cli.app, ['errfetch', '-f'])
    assert result.exit_code == 1
    assert 'Errors fetching errfetch: download page unreachable' in caplog.text
    assert 'Traceback' not in caplog.text
    assert 'Finished fetching' not in result.output
    error_seeds.assert_called_once()


@pytest.mark.usefixtures('error_seeds')
def test_unexpected_fetch_error_logs_traceback_at_debug(caplog):
    caplog.set_level(logging.DEBUG)
    result = runner.invoke(cli.app, ['errbug', '-f'])
    assert result.exit_code == 1
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert 'Errors fetching errbug: RuntimeError: unexpected bug' in errors[0].getMessage()
    debug = [r for r in caplog.records if r.levelno == logging.DEBUG and r.exc_info]
    assert debug, 'traceback is logged at debug level'


@pytest.mark.usefixtures('error_seeds')
def test_seed_process_error_marks_each_dat_and_exits_1(error_seeds, caplog):
    result = runner.invoke(cli.app, ['errproc', '-p'])
    assert result.exit_code == 1
    assert 'a.dat: unknown system in a.dat' in caplog.text
    assert 'b.dat: unknown system in b.dat' in caplog.text
    assert 'Errors processing errproc: 2 dats failed' in caplog.text
    assert 'Finished processing' in result.output
    error_seeds.assert_not_called()


@pytest.mark.usefixtures('error_seeds')
def test_all_continues_past_a_failing_seed(monkeypatch, caplog):
    names = ['datoso_seed_errfetch', 'datoso_seed_errok']
    monkeypatch.setattr('datoso.commands.helpers.seed.installed_seeds', lambda: names)
    result = runner.invoke(cli.app, ['all', '-f'])
    assert result.exit_code == 1
    assert 'Finished fetching' in result.output  # errok still ran
    assert 'Seeds with errors: errfetch' in caplog.text
