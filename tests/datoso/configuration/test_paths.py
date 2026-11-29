"""Tests for datoso.configuration.paths: XDG defaults, PATHS overrides, pre-2.0 locations and migration."""
import pytest

from datoso.configuration import config, paths


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An empty HOME, no XDG variables, and no PATHS / LOG overrides."""
    monkeypatch.setenv('HOME', str(tmp_path))
    for variable in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME'):
        monkeypatch.delenv(variable, raising=False)
    for option in ('DatosoPath', 'LogPath', 'DownloadPath', 'DatabaseFile'):
        monkeypatch.setitem(config['PATHS'], option, '')
    monkeypatch.setitem(config['LOG'], 'LogFile', '')
    return tmp_path


def test_xdg_defaults(home):
    assert paths.config_file() == home / '.config/datoso/datoso.config'
    assert paths.database_file() == home / '.local/share/datoso/datoso.json'
    assert paths.log_file() == home / '.local/state/datoso/datoso.log'
    assert paths.download_dir() == home / '.local/share/datoso/dats'
    assert paths.legacy_moves() == []


def test_xdg_variables(home, monkeypatch):
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / 'cfg'))
    monkeypatch.setenv('XDG_DATA_HOME', str(home / 'data'))
    monkeypatch.setenv('XDG_STATE_HOME', str(home / 'state'))
    assert paths.config_file() == home / 'cfg/datoso/datoso.config'
    assert paths.database_file() == home / 'data/datoso/datoso.json'
    assert paths.log_file() == home / 'state/datoso/datoso.log'
    assert paths.download_dir() == home / 'data/datoso/dats'


def test_settings_win(home, monkeypatch):
    monkeypatch.setitem(config['PATHS'], 'DatosoPath', '~/db')
    monkeypatch.setitem(config['PATHS'], 'DatabaseFile', 'mine.json')
    monkeypatch.setitem(config['PATHS'], 'DownloadPath', '/srv/downloads')
    monkeypatch.setitem(config['LOG'], 'LogFile', 'run.log')
    assert paths.database_file() == home / 'db/mine.json'
    assert paths.log_file() == home / 'db/run.log'  # next to the database, as before 2.0
    assert paths.download_dir().as_posix() == '/srv/downloads'
    monkeypatch.setitem(config['PATHS'], 'LogPath', '~/logs')
    assert paths.log_file() == home / 'logs/run.log'


def test_pre_2_0_locations_are_still_used(home):
    old_db = home / '.config/datoso'
    old_db.mkdir(parents=True)
    (old_db / 'datoso.json').write_text('{}')
    (old_db / 'datoso.json.bak').write_text('{}')
    (home / '.datoso/dats').mkdir(parents=True)
    assert paths.database_file() == old_db / 'datoso.json'
    assert paths.download_dir() == home / '.datoso/dats'
    assert paths.legacy_moves() == [
        (old_db / 'datoso.json', home / '.local/share/datoso/datoso.json'),
        (old_db / 'datoso.json.bak', home / '.local/share/datoso/datoso.json.bak'),
        (home / '.datoso/dats', home / '.local/share/datoso/dats'),
    ]


def test_new_location_wins_once_it_exists(home):
    for folder in (home / '.config/datoso', home / '.local/share/datoso'):
        folder.mkdir(parents=True)
        (folder / 'datoso.json').write_text('{}')
    assert paths.database_file() == home / '.local/share/datoso/datoso.json'
    assert paths.legacy_moves() == []


def test_migrate_legacy(home):
    old_db = home / '.config/datoso'
    old_db.mkdir(parents=True)
    (old_db / 'datoso.json').write_text('{"db": 1}')
    (old_db / 'datoso.config').write_text('[PATHS]\n')
    (home / '.datoso/dats/redump').mkdir(parents=True)
    moved = paths.migrate_legacy()
    assert len(moved) == 2
    assert (home / '.local/share/datoso/datoso.json').read_text() == '{"db": 1}'
    assert (home / '.local/share/datoso/dats/redump').is_dir()
    assert (old_db / 'datoso.config').exists()  # settings stay in the config dir
    assert paths.database_file() == home / '.local/share/datoso/datoso.json'
    assert paths.migrate_legacy() == []


def test_explicit_settings_are_never_migrated(home, monkeypatch):
    old_db = home / '.config/datoso'
    old_db.mkdir(parents=True)
    (old_db / 'datoso.json').write_text('{}')
    monkeypatch.setitem(config['PATHS'], 'DatosoPath', str(old_db))
    assert paths.legacy_moves() == []


def test_reference_files_prefer_the_user_copy(home):
    from datoso import ROOT_FOLDER
    assert paths.reference_file('mia.json') == ROOT_FOLDER / 'mia.json'
    user = home / '.local/share/datoso/mia.json'
    user.parent.mkdir(parents=True)
    user.write_text('{}')
    assert paths.reference_file('mia.json') == user
    assert paths.reference_file('mia.json', bundled=True) == ROOT_FOLDER / 'mia.json'


def test_reference_target(home, monkeypatch):
    from datoso import ROOT_FOLDER
    assert paths.reference_target('systems.json') == home / '.local/share/datoso/systems.json'
    assert paths.reference_target('systems.json', bundled=True) == ROOT_FOLDER / 'systems.json'
    monkeypatch.setitem(config['PATHS'], 'DatosoPath', '~/db')
    assert paths.reference_target('systems.json') == home / 'db/systems.json'  # next to the database


def test_mia_update_writes_the_user_copy_not_the_package(home, monkeypatch):
    from datoso import ROOT_FOLDER
    from datoso.database.seeds import mia
    bundled_before = (ROOT_FOLDER / 'mia.json').read_bytes()
    monkeypatch.setattr(mia, 'get_mia', lambda: {'abc': {'game': 'Lost'}})
    target = mia.import_mias()
    assert target == home / '.local/share/datoso/mia.json'
    assert mia.get_mias() == {'abc': {'game': 'Lost'}}
    assert (ROOT_FOLDER / 'mia.json').read_bytes() == bundled_before
