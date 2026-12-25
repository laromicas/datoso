"""The status of the seeds, and saving a setting."""
from datetime import datetime

import pytest

from datoso.api.discovery import Seeds
from datoso.settings import config_files
from tests.datoso.pipeline.conftest import dat_text


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Use an empty home."""
    for name in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME'):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    monkeypatch.chdir(tmp_path)


def test_overview(make, work):
    def crash():
        raise ImportError('gone')
    app = make({'PROCESS.SkipSeeds': 'y'}, seeds={'y': crash})
    new, broken = app.overview()
    assert (new.name, new.dats, new.fetched, new.processed, new.skipped) == ('x', 0, None, None, False)
    assert (broken.name, broken.definition, 'gone' in broken.error, broken.skipped) == ('y', None, True, True)
    work.dats(one=dat_text('One'))
    app.run('x', process=True)
    done = app.overview()[0]
    assert (done.dats, done.results, done.processed.date()) == (1, {'Create': 1}, datetime.now().astimezone().date())


def test_save_a_setting(make, home, monkeypatch):
    app = make({})
    file = app.save_setting('process', 'SkipSeeds', 'x')
    assert (file, file.read_text()) == (config_files()[2], '[PROCESS]\nSkipSeeds = x\n')
    assert app.settings.get('PROCESS', 'SkipSeeds') == 'x'
    monkeypatch.setattr(app, 'seeds', Seeds({'x': None, 'y': None}))
    assert (app.skipped(), app.chosen()) == (['x'], ['y'])
    app.save_setting('PROCESS', 'skipseeds', None)
    assert (file.read_text(), app.skipped()) == ('[PROCESS]\n', [])
