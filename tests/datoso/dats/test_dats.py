"""2.0 DAT readers and byte editor (decision 3a): headers, games, byte ranges, edits that change nothing else."""
import xml.parsers.expat

import pytest

from datoso.dats import DatReadError, EditError, Edits, detect_format, iter_games, read_header
from datoso.dats.textdat import parse_entry

XML = b"""\xef\xbb\xbf<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE datafile PUBLIC "-//Logiqx//DTD ROM Management Datafile//EN" "http://www.logiqx.com/Dats/datafile.dtd">
<datafile>
\t<header>
\t\t<name>Sony - PlayStation</name>
\t\t<description>Sony - PlayStation (10992) (2026-12-21)</description>
\t\t<version>2026-12-21 19-15-38</version>
\t\t<clrmamepro forcenodump="ignore"/>
\t</header>
\t<game name="Alpha (Europe)" cloneof="Alpha (USA)">
\t\t<description>Alpha (Europe)</description>
\t\t<rom name="Alpha (Track 1).bin" size="16" crc="1234ABCD" sha1="AA"/>
\t\t<rom name="Alpha.cue" size="8" crc="0000ffff"></rom>
\t</game>
\t<game>
\t\t<name>Children Form</name>
\t\t<rom><name>c.bin</name><size>4</size><crc>CAFEBABE</crc></rom>
\t\t<disk name="d" sha1="bb"/> <rom name="same line" size="1" crc="1"/>
\t</game>
\t<machine name="M"><rom name="m.bin" size="2" crc="2"/></machine>
</datafile>
"""

CMP = b"""clrmamepro (
\tname "Nintendo - Game Boy"
\tdescription "Nintendo - Game Boy (2026)"
\tversion 20261221
)

game (
\tname "Tetris (World)"
\tdescription "Tetris (World)"
\trom ( name "Tetris (World).gb" size 32768 crc 46DF91AD md5 x sha1 Y )
\trom ( name "Other.gb" size 1 crc 2 )
)

resource ( name "inline" )
game (
\tname "Second"
\trom ( name Second.gb size 2 crc 3 )
)
"""

DOS = b"""DOSCenter (
\tName:The DOS Collection .dat
\tVersion: 0.24+
\tDate: Monday, December 21, 2026@00:01
)
game (
\tname "Applications\\Cracks\\Jingle Disk (1985)"
\tfile ( name Jingle Disk (1985)(ThoughtWare).zip size 100 date 1985/01/01 00:00:00 crc 11 )
\tfile ( name OTHER.TXT size 2 crc 22 )
)
"""


@pytest.fixture
def dat(tmp_path):
    def write(name, data):
        path = tmp_path / name
        path.write_bytes(data)
        return path
    return write


def test_detect_format(dat):
    assert detect_format(dat('a.xml', XML)) == 'xml'
    assert detect_format(dat('a.dat', CMP)) == 'clrmamepro'
    assert detect_format(dat('b.dat', DOS)) == 'doscenter'
    assert detect_format(dat('c.dat', b'just text')) is None
    with pytest.raises(DatReadError, match='not a DAT'):
        read_header(dat('d.dat', b'nothing'))


def test_xml_header(dat):
    header = read_header(dat('a.xml', XML))
    assert header.get('name') == 'Sony - PlayStation'
    assert header.get('VERSION') == '2026-12-21 19-15-38'
    assert header.get('clrmamepro.forcenodump') == 'ignore'
    assert header.root == 'datafile'
    assert XML[header.end - len(b'</header>'):header.end] == b'</header>'


def test_xml_header_read_stops_after_the_header(dat):
    broken = XML.replace(b'</datafile>', b'<not closed')
    assert read_header(dat('a.xml', broken)).get('name') == 'Sony - PlayStation'
    with pytest.raises(DatReadError, match='not a well-formed XML DAT'):
        list(iter_games(dat('b.xml', broken)))


def test_xml_games_attributes_and_child_elements(dat):
    games = list(iter_games(dat('a.xml', XML)))
    assert [(g.kind, g.name) for g in games] == [('game', 'Alpha (Europe)'), ('game', 'Children Form'), ('machine', 'M')]
    first, second, _ = games
    assert first.fields['cloneof'] == 'Alpha (USA)'
    assert first.fields['description'] == 'Alpha (Europe)'
    assert [r.name for r in first.roms] == ['Alpha (Track 1).bin', 'Alpha.cue']
    assert first.roms[0].hash('crc') == '1234abcd'
    assert first.roms[0].hash('sha1') == 'aa'
    assert first.roms[0].hash('md5') is None
    assert [(r.kind, r.name, r.size) for r in second.roms] == [('rom', 'c.bin', '4'), ('disk', 'd', None),
                                                               ('rom', 'same line', '1')]
    assert second.roms[0].hash('crc') == 'cafebabe'


def test_xml_ranges_are_exactly_the_elements(dat):
    data = XML
    games = list(iter_games(dat('a.xml', data)))
    assert data[games[0].start:games[0].end].startswith(b'<game name="Alpha (Europe)"')
    assert data[games[0].start:games[0].end].endswith(b'</game>')
    assert data[games[2].start:games[2].end] == b'<machine name="M"><rom name="m.bin" size="2" crc="2"/></machine>'
    rom, cue = games[0].roms
    assert data[rom.start:rom.end] == b'<rom name="Alpha (Track 1).bin" size="16" crc="1234ABCD" sha1="AA"/>'
    assert data[cue.start:cue.end] == b'<rom name="Alpha.cue" size="8" crc="0000ffff"></rom>'
    child = games[1].roms[0]
    assert data[child.start:child.end] == b'<rom><name>c.bin</name><size>4</size><crc>CAFEBABE</crc></rom>'


def test_clrmamepro(dat):
    path = dat('a.dat', CMP)
    header = read_header(path)
    assert (header.get('name'), header.get('version'), header.root) == ('Nintendo - Game Boy', '20261221', 'clrmamepro')
    games = list(iter_games(path))
    assert [(g.kind, g.name) for g in games] == [('game', 'Tetris (World)'), ('resource', None), ('game', 'Second')]
    tetris = games[0]
    assert [r.name for r in tetris.roms] == ['Tetris (World).gb', 'Other.gb']
    assert tetris.roms[0].fields == {'name': 'Tetris (World).gb', 'size': '32768', 'crc': '46DF91AD', 'md5': 'x',
                                     'sha1': 'Y'}
    assert CMP[tetris.roms[0].start:tetris.roms[0].end] == \
        b'rom ( name "Tetris (World).gb" size 32768 crc 46DF91AD md5 x sha1 Y )'
    assert CMP[tetris.start:tetris.end].startswith(b'game (') and CMP[tetris.start:tetris.end].endswith(b')')
    assert CMP[games[1].start:games[1].end] == b'resource ( name "inline" )'
    assert games[2].roms[0].name == 'Second.gb'


def test_doscenter(dat):
    path = dat('a.dat', DOS)
    header = read_header(path)
    assert header.get('name') == 'The DOS Collection .dat'
    assert header.get('date') == 'Monday, December 21, 2026@00:01'
    [game] = iter_games(path)
    assert game.name == 'Applications\\Cracks\\Jingle Disk (1985)'
    assert [(r.kind, r.name) for r in game.roms] == [('file', 'Jingle Disk (1985)(ThoughtWare).zip'),
                                                    ('file', 'OTHER.TXT')]
    assert game.roms[0].fields['date'] == '1985/01/01 00:00:00'


def test_parse_entry_quoted_and_unquoted_names():
    assert parse_entry('name "a b" size 1 crc 2') == {'name': 'a b', 'size': '1', 'crc': '2'}
    assert parse_entry('name a (b) c.zip size 1') == {'name': 'a (b) c.zip', 'size': '1'}
    assert parse_entry('size 1') == {'size': '1'}


def test_a_dat_without_header_and_an_empty_file(dat):
    path = dat('a.dat', b'game (\n\tname x\n\trom ( name a size 1 crc 2 )\n)\n')
    assert read_header(path).fields == {}
    assert [g.name for g in iter_games(path)] == ['x']
    empty = dat('e.dat', b'clrmamepro (\n)\n')
    assert read_header(empty).fields == {}
    assert list(iter_games(empty)) == []


# --------------------------------------------------------------------------- the byte editor


def test_no_edits_give_the_same_bytes(dat):
    for name, data in (('a.xml', XML), ('a.dat', CMP), ('b.dat', DOS)):
        path = dat(name, data)
        assert not Edits()
        assert Edits().render(data) == data
        Edits().apply(path)
        assert path.read_bytes() == data


def test_cut_a_rom_alone_on_its_line_takes_the_line(dat):
    path = dat('a.xml', XML)
    games = list(iter_games(path))
    edits = Edits()
    edits.remove(games[0].roms[1])
    new = edits.render(XML)
    assert new == XML.replace(b'\t\t<rom name="Alpha.cue" size="8" crc="0000ffff"></rom>\n', b'')
    xml.parsers.expat.ParserCreate().Parse(new, True)


def test_cut_with_other_content_on_the_line_keeps_the_line(dat):
    games = list(iter_games(dat('a.xml', XML)))
    edits = Edits()
    edits.remove(games[1].roms[2])  # shares its line with the disk
    assert edits.render(XML) == XML.replace(b' <rom name="same line" size="1" crc="1"/>', b' ')


def test_cut_a_game_drops_its_rom_cuts(dat):
    games = list(iter_games(dat('a.xml', XML)))
    edits = Edits()
    edits.remove(games[0].roms[0])
    edits.remove(games[0])
    new = edits.render(XML)
    assert b'Alpha' not in new
    xml.parsers.expat.ParserCreate().Parse(new, True)
    assert [g.name for g in iter_games(dat('b.xml', new))] == ['Children Form', 'M']


def test_text_formats_cut_rom_lines_and_blocks(dat):
    path = dat('a.dat', CMP)
    tetris, resource, second = iter_games(path)
    edits = Edits()
    edits.remove(tetris.roms[1])
    edits.remove(resource)
    new = edits.render(CMP)
    assert b'Other.gb' not in new and b'resource' not in new
    assert new.count(b'\n') == CMP.count(b'\n') - 2
    edits.apply(path)
    assert [g.name for g in iter_games(path)] == ['Tetris (World)', 'Second']
    assert second.name == 'Second'


def test_inserts(dat):
    rom = list(iter_games(dat('a.xml', XML)))[0].roms[0]
    edits = Edits()
    edits.insert(rom.end - 2, ' mia="yes"')  # before '/>'
    edits.insert(0, b'')
    assert b'sha1="AA" mia="yes"/>' in edits.render(XML)


def test_insert_and_cut_at_the_same_position(dat):
    edits = Edits()
    edits.cut(2, 4)
    edits.insert(2, b'XY')
    assert edits.render(b'abcdef') == b'abXYef'


@pytest.mark.parametrize(('cuts', 'inserts', 'message'), [
    ([(0, 4), (2, 6)], [], 'cuts overlap'),
    ([(0, 4)], [2], 'inside a cut'),
    ([(0, 99)], [], 'past the end'),
    ([], [99], 'past the end'),
])
def test_invalid_edits(cuts, inserts, message):
    edits = Edits()
    for start, end in cuts:
        edits.cut(start, end)
    for position in inserts:
        edits.insert(position, b'x')
    with pytest.raises(EditError, match=message):
        edits.render(b'abcdefgh')


def test_bad_positions():
    with pytest.raises(EditError, match='not a range'):
        Edits().cut(5, 2)
    with pytest.raises(EditError, match='not a position'):
        Edits().insert(-1, b'x')


def test_apply_to_another_file_and_a_failure_keeps_the_original(dat, monkeypatch, tmp_path):
    path = dat('a.dat', CMP)
    edits = Edits()
    edits.cut(0, 3)
    target = edits.apply(path, tmp_path / 'out.dat')
    assert target.read_bytes() == CMP[3:]
    assert path.read_bytes() == CMP

    def broken(self, other):
        raise OSError('disk full')
    monkeypatch.setattr(type(path), 'replace', broken)
    with pytest.raises(OSError, match='disk full'):
        edits.apply(path)
    assert path.read_bytes() == CMP
    assert sorted(p.name for p in tmp_path.iterdir()) == ['a.dat', 'out.dat']


def test_crlf_lines(dat):
    data = CMP.replace(b'\n', b'\r\n')
    path = dat('a.dat', data)
    tetris = next(iter_games(path))
    edits = Edits()
    edits.remove(tetris.roms[1])
    assert edits.render(data) == data.replace(b'\trom ( name "Other.gb" size 1 crc 2 )\r\n', b'')


def test_empty_files_and_headerless_reads(dat):
    from datoso.dats import textdat, xmldat
    empty = dat('empty.dat', b'')
    assert textdat.read_header(empty).fields == {}
    assert list(textdat.iter_games(empty)) == []
    with pytest.raises(DatReadError):
        list(xmldat.iter_games(empty))
    headerless = dat('h.dat', b'game (\n\tname x\n)\n')
    assert textdat.read_header(headerless).fields == {}
    no_header_xml = dat('h.xml', b'<?xml version="1.0"?>\n<datafile><game name="g"/></datafile>\n')
    assert xmldat.read_header(no_header_xml).fields == {}
    assert [g.name for g in xmldat.iter_games(no_header_xml)] == ['g']


def test_pair_of_a_blank_line():
    from datoso.dats.textdat import _pair
    assert _pair('') is None
    assert _pair('Key: value') == ('Key', 'value')
    assert _pair('key "quoted value"') == ('key', 'quoted value')
