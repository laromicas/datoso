"""Where a DAT goes in the DatRoot: a file, a folder, or a folder's contents (copy_contents, which needs a suffix)."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from datoso.actions.processor import dat_destination
from datoso.errors import SeedProcessError
from datoso.repositories.dat_file import DirMultiDatFile


class Contents(DirMultiDatFile):
    copy_contents = True


def process(file_dat, folder='/DatRoot'):
    return SimpleNamespace(folder=folder, file_dat=file_dat, database_dat=None)


def folder_dat(cls=DirMultiDatFile, *, path='Arcade/Fruit/EggmanPrivate', suffix='EggmanPrivate'):
    dat = cls.__new__(cls)
    dat.file, dat.name, dat.path, dat.suffix = Path('/dl/EggmanFruitMachines'), 'EggmanFruitMachines', path, suffix
    return dat


def test_a_dat_file_and_a_dat_folder():
    file_dat = SimpleNamespace(file=Path('/dl/x (2026).dat'), path='Consoles/X', name='X')
    assert dat_destination(process(file_dat)) == Path('/DatRoot/Consoles/X/x (2026).dat')
    assert dat_destination(process(folder_dat())) == Path('/DatRoot/Arcade/Fruit/EggmanPrivate/EggmanFruitMachines')


def test_copy_contents_goes_straight_into_the_path():
    assert dat_destination(process(folder_dat(Contents))) == Path('/DatRoot/Arcade/Fruit/EggmanPrivate')


def test_copy_contents_without_a_suffix_is_refused():
    with pytest.raises(SeedProcessError, match='needs a suffix'):
        dat_destination(process(folder_dat(Contents, path='Arcade/Fruit', suffix=None)))


def test_an_absolute_path_is_used_as_is():
    assert dat_destination(process(folder_dat(Contents, path='/elsewhere/x', suffix=None))) == Path('/elsewhere/x')
