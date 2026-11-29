"""ClrMamePro and DOSCenter DATs: parsing, byte-identical saves, and dedupe written back in the same format."""
import shutil
from pathlib import Path

import pytest
from datoso.repositories.dat_file import ClrMameProDatFile, DatFile, DOSCenterDatFile, parse_entry
from datoso.repositories.dedupe import Dedupe
from datoso.repositories.marker import fingerprint

FIXTURES = Path(__file__).parent / 'fixtures'


@pytest.fixture
def doscenter(tmp_path):
    return shutil.copy(FIXTURES / 'doscenter.dat', tmp_path / 'doscenter.dat')


@pytest.fixture
def clrmamepro(tmp_path):
    return shutil.copy(FIXTURES / 'clrmamepro.dat', tmp_path / 'clrmamepro.dat')


def load(path, cls=None):
    dat = (cls or DatFile.class_from_file(path))(file=str(path))
    dat.load(load_games=True)
    return dat


@pytest.mark.parametrize(('body', 'expected'), [
    ('name crack.txt size 390 date 2014/12/06 13:35:22 crc 2b8f9c36 sha1 48305d9b',
     {'@name': 'crack.txt', '@size': '390', '@date': '2014/12/06 13:35:22', '@crc': '2b8f9c36', '@sha1': '48305d9b'}),
    ('name WP PRNT.#1 size 0 crc 00000000', {'@name': 'WP PRNT.#1', '@size': '0', '@crc': '00000000'}),
    ('name Cheat Machine v2.20 (DOS)\\ size 0', {'@name': 'Cheat Machine v2.20 (DOS)\\', '@size': '0'}),
    ('name # L"sung.txt size 1 crc 2', {'@name': '# L"sung.txt', '@size': '1', '@crc': '2'}),
    ('name foo size 3 bar size 1', {'@name': 'foo size 3 bar', '@size': '1'}),
    ('name "a b (c).bin" size 5 crc ff status baddump',
     {'@name': 'a b (c).bin', '@size': '5', '@crc': 'ff', '@status': 'baddump'}),
])
def test_parse_entry(body, expected):
    assert parse_entry(body) == expected


def test_doscenter_header_and_files(doscenter):
    dat = load(doscenter)
    assert isinstance(dat, DOSCenterDatFile)
    assert dat.name == 'The DOS Collection .dat'  # despite the BOM and CRLF
    assert dat.full_name == "everything we've done so far!"
    assert dat.header['date'] == 'Wednesday, November 25, 2026@00:01'
    assert [game['name'] for game in dat.games] == [
        'Applications\\Cracks\\Jingle Disk (1985)(ThoughtWare) [Crack].zip', 'Games\\Cheat Machine (2020).zip']
    assert [rom['@name'] for rom in dat.games[1]['rom']] == ['Cheat Machine v2.20 (DOS)\\', 'WP PRNT.#1', '# L"sung.txt']


def test_clrmamepro_header_and_roms(clrmamepro):
    dat = load(clrmamepro)
    assert type(dat) is ClrMameProDatFile
    assert dat.header == {'name': 'Fruit Machine Roms', 'description': 'Fruit Machine Roms (20251022)',
                          'category': 'FME', 'version': '(20251022)', 'author': 'Geddy'}
    assert [rom['@name'] for rom in dat.games[0]['rom']] == [
        'lday72c.bin', 'lday72t-88', 'Cloud_999_(Cloud_Nine)_[C01].jpg']
    assert 'rom' not in dat.games[1]  # disk only


def test_header_only_load_skips_the_games(doscenter):
    dat = DOSCenterDatFile(file=str(doscenter))
    dat.load()
    assert dat.name == 'The DOS Collection .dat'
    assert dat.games == []


@pytest.mark.parametrize('fixture', ['doscenter', 'clrmamepro'])
def test_save_without_changes_is_byte_identical(fixture, request, tmp_path):
    path = request.getfixturevalue(fixture)
    dat = load(path)
    dat.file = str(tmp_path / 'out.dat')
    dat.save()
    assert (tmp_path / 'out.dat').read_bytes() == Path(path).read_bytes()


def test_automerge_removes_only_the_duplicate_lines(clrmamepro):
    text = Path(clrmamepro).read_text(encoding='utf-8')
    extra = ('\ngame (\n    name "Copy"\n'
             '    rom ( name "same.bin" size 65536 crc eec97b47 md5 7e42016b4a7e47e30f259f5f4c1dfef9 )\n)\n')
    Path(clrmamepro).write_text(text + extra, encoding='utf-8')
    original = fingerprint(clrmamepro)
    merged = Dedupe(str(clrmamepro))
    assert merged.dedupe() == 1
    merged.save()
    saved = Path(clrmamepro).read_text(encoding='utf-8').splitlines(keepends=True)
    marker = saved.pop(6)  # the header gained the marker comment, with the original's fingerprint
    assert marker == (f'    comment "datoso: automerged=yes; original=clrmamepro.dat; size={original["size"]}; '
                      f'crc32={original["crc32"]}; sha1={original["sha1"]}"\n')
    assert ''.join(saved) == text  # the whole duplicate game is gone, everything else untouched
    assert 'disk ( name "disk1"' in text  # rom-less games are kept


def test_doscenter_child_against_an_xml_parent(doscenter, tmp_path):
    parent = tmp_path / 'parent.xml'
    parent.write_text('<?xml version="1.0"?>\n<datafile>\n<header><name>P</name><description>P</description></header>\n'
                      '<game name="g"><rom name="x" size="390" crc="2b8f9c36" '
                      'sha1="48305d9b885510911637e1664d6e97f4d14425e0"/></game>\n</datafile>\n', encoding='utf-8')
    merged = Dedupe(str(doscenter), str(parent))
    assert merged.dedupe() == 1
    merged.save()
    saved = load(doscenter)
    assert [game['name'] for game in saved.games] == ['Games\\Cheat Machine (2020).zip']
    assert Path(doscenter).read_bytes().startswith(b'\xef\xbb\xbfDOSCenter (\r\n')  # BOM and CRLF kept


def test_crc_only_matches_are_kept_unless_enabled(clrmamepro, tmp_path):
    parent = tmp_path / 'parent.dat'
    parent.write_text('clrmamepro (\n    name "P"\n    description "P"\n)\n\ngame (\n    name "g"\n'
                      '    rom ( name "x" size 65536 crc 323dd586 )\n)\n', encoding='utf-8')
    kept = Dedupe(str(clrmamepro), str(parent), crc_only=False)
    assert kept.dedupe() == 0
    assert [rom['name'] for rom in kept.child.datfile.crc_only_roms] == ['lday72t-88']
    removed = Dedupe(str(clrmamepro), str(parent), crc_only=True)
    assert removed.dedupe() == 1
