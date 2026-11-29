"""A DAT can have several parents; a pre-2.0 string parent still works."""
import pytest
from datoso.database.models.dat import parents_of
from datoso.repositories.dat_file import DatFile
from datoso.repositories.dedupe import Dedupe
from datoso.repositories.marker import read_marker


def xml(path, games):
    body = ''.join(f'<game name="{game}"><description>{game}</description>'
                   + ''.join(f'<rom name="{rom}" size="4" crc="00000000" sha1="{rom * 40}"/>' for rom in roms)
                   + '</game>\n' for game, roms in games.items())
    path.write_text('<?xml version="1.0"?>\n<datafile>\n<header><name>T</name><description>T</description></header>\n'
                    f'{body}</datafile>\n', encoding='utf-8')
    return path


@pytest.mark.parametrize(('value', 'expected'), [
    (None, []), ('', []), ('redump:psx', ['redump:psx']), (['a:b', '', 'c:d'], ['a:b', 'c:d']), ([], []),
])
def test_parents_of(value, expected):
    assert parents_of(value) == expected


def test_dedupe_against_two_parents(tmp_path):
    child = xml(tmp_path / 'child.xml', {'A': ['a', 'b'], 'B': ['c', 'd']})
    first = xml(tmp_path / 'first.xml', {'P': ['a']})
    second = xml(tmp_path / 'second.xml', {'Q': ['c']})
    merged = Dedupe(str(child), [str(first), str(second)])
    assert merged.dedupe() == 2  # a from the first parent, c from the second
    merged.save()
    loaded = DatFile.from_file(child)
    loaded.load(load_games=True)
    assert read_marker(loaded)['parent'] == f'{first} | {second}'


def test_a_single_parent_still_works(tmp_path):
    child = xml(tmp_path / 'child.xml', {'A': ['a', 'b']})
    parent = xml(tmp_path / 'parent.xml', {'P': ['a']})
    assert Dedupe(str(child), str(parent)).dedupe() == 1  # one value, as before
    assert Dedupe(str(child), [str(parent)]).dedupe() == 1
