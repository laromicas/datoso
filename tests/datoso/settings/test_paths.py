"""Where datoso keeps its files."""
from pathlib import Path

import pytest

from datoso.checker import CheckError
from datoso.settings import load_settings
from datoso.settings.paths import Paths


@pytest.fixture
def paths(tmp_path, monkeypatch):
    for name in ('DATA', 'CONFIG', 'STATE'):
        monkeypatch.setenv(f'XDG_{name}_HOME', str(tmp_path / name))
    monkeypatch.setenv('HOME', str(tmp_path))

    def make(**values):
        return Paths(load_settings(environ={}, cli={('PATHS', key): value for key, value in values.items()}))
    return make


def test_the_defaults(paths, tmp_path):
    one = paths()
    data = tmp_path / 'DATA/datoso'
    assert (one.store, one.downloads, one.log) == (data, data / 'dats', tmp_path / 'STATE/datoso/datoso.log')
    assert (one.dat_root, one.database) == (tmp_path / 'ROMVault/DatRoot', data / 'datoso.json')


def test_the_places_of_1x_while_they_are_in_use(paths, tmp_path):
    (tmp_path / 'CONFIG/datoso').mkdir(parents=True)
    (tmp_path / 'CONFIG/datoso/datoso.json').write_text('{}')
    (tmp_path / '.datoso/dats').mkdir(parents=True)
    assert (paths().store, paths().downloads) == (tmp_path / 'CONFIG/datoso', tmp_path / '.datoso/dats')
    (tmp_path / 'DATA/datoso/dats').mkdir(parents=True)
    (tmp_path / 'DATA/datoso/datoso.json').write_text('{}')
    assert (paths().store, paths().downloads) == (tmp_path / 'DATA/datoso', tmp_path / 'DATA/datoso/dats')


def test_the_settings_win(paths):
    one = paths(DatosoPath='/a', DownloadPath='/b', DatPath='/c')
    assert (one.store, one.downloads, one.dat_root, one.log) == (
        Path('/a'), Path('/b'), Path('/c'), Path('/a/datoso.log'))
    assert (one.reference_target('x'), paths(LogPath='/d').log) == (Path('/a/x'), Path('/d/datoso.log'))
    with pytest.raises(CheckError):
        _ = paths(DatPath='').dat_root
