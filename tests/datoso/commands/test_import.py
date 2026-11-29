"""``datoso import``: formats, non-DATs, directory DATs and per-file errors, on real files (database mocked)."""
from argparse import Namespace
from unittest import mock

import pytest

from datoso.commands import commands
from datoso.configuration import config
from datoso.repositories.dat_file import ClrMameProDatFile, DirMultiDatFile, DOSCenterDatFile, XMLDatFile

XML = '''<?xml version="1.0"?>
<datafile><header><name>{name}</name><description>{name}</description><author>{author}</author></header>
<game name="A"><rom name="a.bin" size="1" sha1="{sha1}"/></game></datafile>
'''
CLRMAMEPRO = 'clrmamepro (\n\tname "Clr Set"\n\tdescription "Clr Set"\n\tauthor "clr"\n)\n'
DOSCENTER = 'DOSCenter (\n\tName: TDC Set\n\tDescription: TDC Set\n)\n'


class SeedPath:
    """Seed DAT classes set their path parts in initial_parse()."""

    def initial_parse(self):
        self.prefix, self.company, self.system = 'Test', None, self.name


class FolderDat(SeedPath, DirMultiDatFile):
    """A directory DAT class, like eggman's TeknoparrotDat."""


class XmlDat(SeedPath, XMLDatFile):
    pass


class ClrDat(SeedPath, ClrMameProDatFile):
    pass


class TdcDat(SeedPath, DOSCenterDatFile):
    pass


RULES = [
    {'seed': 'dirseed', '_class': FolderDat, 'rules': [{'key': 'author', 'value': 'folder', 'operator': 'eq'}]},
    {'seed': 'xmlseed', '_class': XmlDat, 'rules': [{'key': 'author', 'value': 'xml', 'operator': 'eq'}]},
    {'seed': 'clrseed', '_class': ClrDat, 'rules': [{'key': 'author', 'value': 'clr', 'operator': 'eq'}]},
    {'seed': 'tdcseed', '_class': TdcDat, 'rules': [{'key': 'description', 'value': 'TDC', 'operator': 'contains'}]},
]


@pytest.fixture
def datroot(tmp_path, monkeypatch):
    root = tmp_path / 'DatRoot'
    (root / 'Consoles').mkdir(parents=True)
    (root / 'Consoles' / 'Game.XML').write_text(XML.format(name='Xml Set', author='xml', sha1='a' * 40))
    (root / 'Consoles' / 'Clr.dat').write_text(CLRMAMEPRO)
    (root / 'Consoles' / 'Tdc.dat').write_text(DOSCENTER)
    (root / 'Consoles' / 'notes.dat').write_text('not a dat\n')
    (root / 'Consoles' / 'Other.xml').write_text(XML.format(name='Other', author='nobody', sha1='b' * 40))
    folder = root / 'Arcade' / 'Folder Set'
    folder.mkdir(parents=True)
    for name in ('Part 1', 'Part 2'):
        (folder / f'{name}.dat').write_text(XML.format(name=name, author='folder', sha1='c' * 40))
    monkeypatch.setitem(config['PATHS'], 'DatPath', str(root))
    monkeypatch.setitem(config['IMPORT'], 'IgnoreRegEx', '')
    monkeypatch.setattr(commands, 'Rules', mock.Mock(return_value=mock.Mock(rules=RULES)))
    return root


def run_import(monkeypatch, registered=()):
    saved = []

    class FakeDat:
        def __init__(self, **data):
            self.data = data

        def save(self):
            saved.append(self.data)

        def flush(self):
            pass

        @staticmethod
        def all():
            return [{'new_file': str(path)} for path in registered]

    monkeypatch.setattr(commands, 'Dat', FakeDat)
    commands.command_import(Namespace(ignore=None))
    return {data['new_file'].split('DatRoot/')[1]: data['seed'] for data in saved}


def test_import_formats_non_dats_and_dir_dats(datroot, monkeypatch, capsys):
    assert run_import(monkeypatch) == {
        'Arcade/Folder Set': 'dirseed',          # registered once, as the folder
        'Consoles/Clr.dat': 'clrseed',
        'Consoles/Game.XML': 'xmlseed',          # .xml, any case
        'Consoles/Tdc.dat': 'tdcseed',
    }
    out = capsys.readouterr().err
    assert 'Other.xml - ' in out and 'no seed rule matches' in out
    assert 'Imported 4, no matching seed 1, skipped 2 (not a DAT / inside a directory DAT), errors 0' in out


def test_import_skips_registered_dir_dat(datroot, monkeypatch, capsys):
    imported = run_import(monkeypatch, registered=[datroot / 'Arcade' / 'Folder Set'])
    assert 'Arcade/Folder Set' not in imported
    assert 'Imported 3, no matching seed 1, skipped 3' in capsys.readouterr().err


def test_import_continues_after_an_error(datroot, monkeypatch, capsys):
    real_load = ClrMameProDatFile.load

    def broken_load(self, **kwargs):
        if 'Clr' in str(self.file):
            msg = 'bad line'
            raise ValueError(msg)
        return real_load(self, **kwargs)

    monkeypatch.setattr(ClrMameProDatFile, 'load', broken_load)
    with pytest.raises(SystemExit) as exc:
        run_import(monkeypatch)
    assert exc.value.code == 1
    assert 'Imported 3, no matching seed 1, skipped 2 (not a DAT / inside a directory DAT), errors 1' in (
        capsys.readouterr().err)


def test_import_expands_home_in_dat_path(datroot, monkeypatch, capsys):
    monkeypatch.setenv('HOME', str(datroot.parent))
    monkeypatch.setitem(config['PATHS'], 'DatPath', '~/DatRoot')
    run_import(monkeypatch)
    assert 'does not exist' not in capsys.readouterr().err


def test_import_requires_an_existing_dat_root(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(config['PATHS'], 'DatPath', str(tmp_path / 'missing'))
    with pytest.raises(SystemExit) as exc:
        commands.command_import(Namespace(ignore=None))
    assert exc.value.code == 1
    assert 'does not exist' in capsys.readouterr().err


def test_a_directory_dat_is_its_files_folder_by_default(tmp_path):
    from datoso.repositories.dat_file import DirMultiDatFile
    assert DirMultiDatFile.root_of(tmp_path / 'TeknoParrot Collection' / 'x.dat') == tmp_path / 'TeknoParrot Collection'
