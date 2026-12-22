"""2.0 settings (O13): sources and priority, env forms, case, unknown keys, seed overrides, paths."""
import logging
from pathlib import Path

import pytest

from datoso.checker import CheckError
from datoso.settings import NEW_KEYS, Settings, config_files, load_settings

PACKAGE = """\
[GENERAL]
UnionCharacter = -
[PATHS]
DatPath = ~/ROMVault/DatRoot
DownloadPath =
[PROCESS]
Overwrite = false
AutoMergeEnabled = true
[DOWNLOAD]
Workers = 10
[PREFIXES]
Arcade = Arcade
"""


@pytest.fixture
def files(tmp_path):
    package, user = tmp_path / 'datoso.ini', tmp_path / 'user.config'
    package.write_text(PACKAGE, encoding='utf-8')
    return package, user


def load(files, user_text='', environ=None, cli=None, base=None):
    package, user = files
    user.write_text(user_text, encoding='utf-8')
    return load_settings([package, user, user.with_name('missing')], environ or {}, cli, base=base)


def test_files_in_order_and_case_insensitive(files):
    settings = load(files, '[process]\noverwrite = true\n')
    assert settings.get('PROCESS', 'Overwrite') == 'true'
    assert settings.get('process', 'OVERWRITE') == 'true'
    assert settings.items('PROCESS')['Overwrite'] == 'true'  # the first spelling is kept
    assert settings.get('PROCESS', 'Nope', 'x') == 'x'
    assert not settings.has('NOPE', 'Nope')


def test_environment_then_cli(files):
    environ = {'DATOSO_PATHS__DATPATH': '/env', 'DATOSO_DOWNLOAD__WORKERS': '4'}
    settings = load(files, '[PATHS]\nDatPath = /user\n', environ, cli={('download', 'workers'): '2'})
    assert settings.get('PATHS', 'DatPath') == '/env'
    assert settings.integer('DOWNLOAD', 'Workers') == 2  # a CLI value beats the environment (O13 point 2)


def test_pre_2_0_environment_form_warns(files, caplog):
    with caplog.at_level(logging.WARNING, logger='datoso.settings'):
        settings = load(files, environ={'PATHS.DATPATH': '/old', 'PATH': '/usr/bin', 'a.b': 'c'})
    assert settings.get('PATHS', 'DatPath') == '/old'
    assert 'environment variable PATHS.DATPATH is the pre-2.0 form; use DATOSO_PATHS__DATPATH' in caplog.text
    assert 'a.b' not in caplog.text  # not a datoso section


def test_unknown_key_warns_with_a_suggestion(files):
    settings = load(files, '[PROCESS]\nOverwrit = true\nTotallyNew = 1\n[PREFIXES]\nAnything = Here\n[REDUMP]\nX = 1\n')
    assert 'unknown setting PROCESS.Overwrit; did you mean Overwrite?' in settings.warnings
    assert 'unknown setting PROCESS.TotallyNew' in settings.warnings
    assert not [w for w in settings.warnings if 'Anything' in w or 'REDUMP' in w]  # free and seed sections


def test_new_2_0_keys_have_defaults(files):
    settings = load(files)
    for section, keys in NEW_KEYS.items():
        for key, value in keys.items():
            assert settings.get(section, key) == value
    assert settings.integer('DOWNLOAD', 'KeepBackups') == 0
    assert load(files, '[DOWNLOAD]\nkeepbackups = 5\n').integer('DOWNLOAD', 'KeepBackups') == 5


def test_seed_section_overrides_process_and_download_only(files):
    settings = load(files, '[REDUMP]\nOverwrite = true\nWorkers = 3\nDatPath = /seed\n')
    assert settings.boolean('PROCESS', 'Overwrite', seed='REDUMP') is True
    assert settings.boolean('PROCESS', 'Overwrite') is False
    assert settings.integer('DOWNLOAD', 'Workers', seed='redump') == 3
    assert settings.get('PATHS', 'DatPath', seed='REDUMP') == '~/ROMVault/DatRoot'  # PATHS is not overridable


def test_typed_values(files):
    settings = load(files, '[PROCESS]\nAutoMergeEnabled = ture\n[DOWNLOAD]\nWorkers =\n')
    assert settings.integer('DOWNLOAD', 'Workers', 7) == 7  # empty: the default
    with pytest.raises(CheckError, match=r'PROCESS\.AutoMergeEnabled must be true or false'):
        settings.boolean('PROCESS', 'AutoMergeEnabled')


def test_paths_are_expanded_and_absolute(files, tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    settings = load(files, '[PATHS]\nDatosoPath = data\n', base=tmp_path / 'cwd')
    assert settings.path('PATHS', 'DatPath') == tmp_path / 'ROMVault' / 'DatRoot'
    assert settings.path('PATHS', 'DatosoPath') == tmp_path / 'cwd' / 'data'
    assert settings.path('PATHS', 'DownloadPath') is None
    assert settings.path('PATHS', 'DownloadPath', '/fallback') == Path('/fallback')


def test_settings_are_frozen(files):
    settings = load(files)
    with pytest.raises(TypeError):
        settings.sections['PATHS']['DatPath'] = 'x'  # type: ignore[index]
    with pytest.raises(AttributeError):
        settings.warnings = ()  # type: ignore[misc]
    assert isinstance(settings, Settings)


def test_config_files_are_the_pre_2_0_files(monkeypatch, tmp_path):
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'xdg'))
    names = [str(path) for path in config_files()]
    assert names[0].endswith('datoso.ini')
    assert names[1].endswith('.datosorc')
    assert names[2] == str(tmp_path / 'xdg' / 'datoso' / 'datoso.config')
    assert names[3].endswith('.datosorc')


def test_load_with_defaults_reads_the_package_ini():
    settings = load_settings(environ={})
    assert settings.get('GENERAL', 'UnionCharacter') is not None
