"""The dedupe marker: written only when roms are removed, readable after a reload, keeping the original's fingerprint."""
import shutil
from pathlib import Path

import pytest
from datoso.repositories.dat_file import DatFile
from datoso.repositories.dedupe import Dedupe
from datoso.repositories.marker import fingerprint, read_marker

FIXTURES = Path(__file__).parent / 'fixtures'
ROM = '<rom name="{name}" size="4" crc="{crc}" sha1="{sha1}"/>'


def xml(path, games, header_extra=''):
    body = ''.join(f'<game name="{game}"><description>{game}</description>{"".join(roms)}</game>\n'
                   for game, roms in games.items())
    path.write_text('<?xml version="1.0"?>\n<datafile>\n<header><name>Test</name><description>Test</description>'
                    f'{header_extra}</header>\n{body}</datafile>\n', encoding='utf-8')
    return path


def rom(name, sha1):
    return ROM.format(name=name, crc='00000000', sha1=sha1 * 40)


def load(path):
    dat = DatFile.from_file(path)
    dat.load(load_games=True)
    return dat


def test_automerge_writes_the_xml_fields(tmp_path):
    path = xml(tmp_path / 'child.xml', {'A': [rom('a', 'a'), rom('s', 'c')], 'B': [rom('b', 'b'), rom('s', 'c')]})
    original = fingerprint(path)
    merged = Dedupe(str(path))
    assert merged.dedupe() == 1
    merged.save()
    text = path.read_text(encoding='utf-8')
    assert '<automerged>yes</automerged>' in text
    assert read_marker(load(path)) == {'automerged': 'yes', **original}


def test_nothing_removed_means_no_marker(tmp_path):
    path = xml(tmp_path / 'child.xml', {'A': [rom('a', 'a')], 'B': [rom('b', 'b')]})
    merged = Dedupe(str(path))
    assert merged.dedupe() == 0
    assert read_marker(merged.child.datfile) == {}


def test_parent_dedupe_names_the_parent_and_a_second_dedupe_keeps_the_original(tmp_path):
    child = xml(tmp_path / 'child.xml', {'A': [rom('a', 'a'), rom('p', 'p')], 'B': [rom('b', 'b'), rom('b', 'b')]})
    parent = xml(tmp_path / 'parent.xml', {'P': [rom('p', 'p')]})
    original = fingerprint(child)
    first = Dedupe(str(child), str(parent))
    assert first.dedupe() == 1
    first.save()
    assert read_marker(load(child)) == {'parent': str(parent), **original}
    second = Dedupe(str(child))  # automerge later: the DAT on disk is no longer the original
    assert second.dedupe() == 1
    second.save()
    assert read_marker(load(child)) == {'automerged': 'yes', 'parent': str(parent), **original}


def test_doscenter_marker_goes_in_the_comment(tmp_path):
    path = tmp_path / 'doscenter.dat'
    shutil.copy(FIXTURES / 'doscenter.dat', path)
    text = path.read_bytes().decode('utf-8-sig')  # read_text(newline=) needs Python 3.13
    path.write_text('﻿' + text.replace(')\r\n\r\ngame (', ')\r\n\r\ngame (\r\n    name "dup.zip"\r\n'
                    '    file ( name crack.txt size 390 date 2014/12/06 13:35:22 crc 2b8f9c36 sha1 '
                    '48305d9b885510911637e1664d6e97f4d14425e0 )\r\n)\r\n\r\ngame (', 1), encoding='utf-8', newline='')
    original = fingerprint(path)
    merged = Dedupe(str(path))
    assert merged.dedupe() == 1
    merged.save()
    raw = path.read_bytes()
    assert raw.startswith(b'\xef\xbb\xbfDOSCenter (\r\n')  # BOM and CRLF kept
    line = next(line for line in raw.decode('utf-8-sig').split('\r\n') if line.strip().startswith('Comment:'))
    assert line.startswith('    Comment: The daily build | datoso: automerged=yes; original=doscenter.dat;')
    assert read_marker(load(path)) == {'automerged': 'yes', **original}


@pytest.mark.parametrize('name', ['clrmamepro.dat', 'doscenter.dat'])
def test_unmarked_comment_formats_read_empty(name):
    assert read_marker(load(FIXTURES / name)) == {}
