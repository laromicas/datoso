"""Automerge, dedupe and MIA as byte edits."""
import pytest

from datoso.features.merge import Merge, edits_for, index_of
from datoso.features.mia import Mias

A, B, C = ('a' * 40, 'b' * 40, 'c' * 40)


def rom(name, sha1=None, crc=None, size=1, **more):
    fields = {'name': name, 'size': size, 'crc': crc, 'sha1': sha1, **more}
    return '<rom ' + ' '.join(f'{key}="{value}"' for key, value in fields.items() if value is not None) + '/>'


def game(name, *roms):
    return f'\t<game name="{name}">\n' + ''.join(f'\t\t{one}\n' for one in roms) + '\t</game>\n'


@pytest.fixture
def dat(tmp_path):
    def dat(*parts, name='x.dat'):
        path = tmp_path / name
        path.write_text('<?xml version="1.0"?>\n<datafile>\n\t<header>\n\t\t<name>X</name>\n\t</header>\n'
                        + ''.join(parts) + '</datafile>\n')
        return path
    return dat


def merged(path, **options):
    edits, done = edits_for(path, Merge(**options))
    target = path.with_name('out')
    edits.apply(path, target)
    return target.read_text(), done


def test_automerge_keeps_the_first_rom_and_drops_empty_games(dat):
    keep, empty = game('one', rom('1', A), rom('2', B)), game('no roms')
    path = dat(keep, game('two', rom('3', A)), empty, game('three', rom('4', B), rom('5', C)))
    text, done = merged(path, automerge=True)
    assert text == dat(keep, empty, game('three', rom('5', C)), name='want').read_text()
    assert (done.removed, done.games) == (['3', '4'], 1)


def test_a_rom_is_the_same_only_if_every_shared_hash_and_the_size_are_equal(dat):
    path = dat(game('one', rom('1', A, '00000001')), game('two', rom('2', A, '00000002'), rom('3', A, size=2),
                                                          rom('4', None, '00000001'), rom('5', A.upper())))
    assert merged(path, automerge=True)[1].removed == ['4', '5']


def test_dedupe_against_parents(dat):
    parents = tuple(index_of([dat(game('p', one), name=f'p{number}')]) for number, one in enumerate(
        (rom('p1', A), rom('p2', None, '00000001'))))
    path = dat(game('one', rom('1', A)), game('two', rom('2', B, '00000001'), rom('3', C)))
    text, done = merged(path, parents=parents)
    assert (done.removed, done.crc_only, done.games) == (['1'], ['2'], 1)
    assert 'name="2"' in text
    assert merged(path, parents=parents, crc_only=True)[1].removed == ['1', '2']


def test_a_dir_that_loses_all_its_games_is_removed(dat):
    full = '<dir name="full">\n' + game('kept', rom('1', A)) + '</dir>\n'
    path = dat(full, '<dir name="outer">\n<dir name="inner">\n', game('two', rom('2', A)), '</dir>\n</dir>\n',
               '<dir name="was empty">\n</dir>\n')
    text, _ = merged(path, automerge=True)
    assert text == dat(full, '<dir name="was empty">\n</dir>\n', name='want').read_text()


def test_disks_are_never_removed(dat):
    path = dat(game('one', rom('1', A), f'<disk name="d" sha1="{B}"/>'),
               game('two', rom('2', A), f'<disk name="d" sha1="{B}"/>'))
    text, done = merged(path, automerge=True)
    assert text.count('<disk') == 2
    assert (done.removed, done.games) == (['2'], 0)


def test_a_game_with_only_samples_left_is_removed(dat):
    path = dat(game('one', rom('1', A)), game('two', rom('2', A), '<sample name="s"/>'),
               game('three', '<sample name="t"/>'))
    text, done = merged(path, automerge=True)
    assert done.games == 1
    assert '"two"' not in text
    assert '"three"' in text


def test_mia(dat):
    mias = Mias([{'sha1': A.upper()}, {'md5': 'd' * 32}, {'crc32': '0000000A', 'size': '7'}, {'game': 'no hash'}])
    path = dat(game('one', rom('1', A), rom('2', B)), game('two', rom('3', None, '0000000a', 7),
                                                          rom('4', B, mia='yes')),
               game('three', rom('5', None, '0000000a', 8), rom('6', md5='d' * 32)))
    text, done = merged(path, mias=mias)
    assert done.mias == 3
    assert '<rom mia="yes" name="1"' in text
    assert [line.split('name="')[1][0] for line in text.splitlines() if 'mia=' in line] == ['1', '3', '4', '6']
    assert merged(path, mias=mias, whole_sets=True)[1].mias == 5


def test_clrmamepro_has_no_mia_but_automerges(tmp_path):
    path = tmp_path / 'c.dat'
    path.write_text('clrmamepro (\n\tname "X"\n)\n\ngame (\n\tname "one"\n\trom ( name a size 1 crc 0000000a )\n)\n\n'
                    'game (\n\tname "two"\n\trom ( name b size 1 crc 0000000a )\n)\n')
    text, done = merged(path, automerge=True, mias=Mias([{'crc32': '0000000a', 'size': 1}]))
    assert (done.removed, done.games, done.mias) == (['b'], 1, 0)
    assert '"two"' not in text


def test_the_real_mia_list_loads():
    from datoso import ROOT_FOLDER  # noqa: PLC0415
    mias = Mias.load(ROOT_FOLDER / 'mia.json')
    assert 'e7d2351698e35e3bfc29803b8c48a8d542ea81f2' in mias.sha1
