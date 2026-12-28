"""``dat``, ``config``, ``import``, ``deduper``, ``doctor`` and ``log``."""
import csv
import io
import json
import logging

import pytest

from datoso import __version__
from datoso.api import Datoso, Plugin, discovery
from datoso.cli import session as session_module
from datoso.fetch.kept import LIST
from datoso.seed import Source
from tests.datoso.cli.conftest import Point
from tests.datoso.pipeline.conftest import dat_text, namer


def test_the_version(cli):
    assert cli('--version')[1] == f'{__version__}\n'


def test_dat_prints(placed):
    assert placed('dat', '-on')[1] == 'x:Child\nx:Parent\nx:Top\n'
    assert placed('dat', '-d', 'par', '-on')[1] == 'x:Parent\n'
    assert placed('dat', '-f', 'name~=^t', '-on')[1] == 'x:Top\n'
    table = placed('dat', '-d', 'x:Top', '-fi', 'placement.path,settings.automerge')[1]
    assert ('placement.path' in table, '| x' in table) == (True, True)
    assert 'enabled' in placed('dat', '--details')[1]
    rows = json.loads(placed('dat', '-d', 'x:Top', '-o', 'json')[1])
    assert (rows[0]['name'], rows[0]['placement']) == ('Top', {'path': 'Top', 'file': 'top.dat'})
    assert json.loads(placed('dat', '-d', 'x:Top', '-o', 'json', '-fi', 'name')[1]) == [{'name': 'Top'}]
    rows = list(csv.DictReader(io.StringIO(placed('dat', '-o', 'csv')[1])))
    assert (len(rows), rows[0]['calculated.system'], rows[0]['settings.status']) == (3, 'Child', 'enabled')


@pytest.mark.parametrize(('args', 'text'), [
    (['-d', 'x:no'], 'no DAT x:no'), (['-f', 'status=x'], 'use settings.status'), (['-fi', 'company'], 'calculated'),
    (['-a', '-d', 'x'], 'together'), (['--delete'], 'need -d'), (['-d', 'x:Top', '--delete', '-on'], 'prints no'),
    (['-d', 'x:Top', '-s', 'parent=x'], 'use settings.parent'), (['-f', 'name=no', '--delete'], 'no DAT meets'),
    (['-d', 'x:Child', '-s', 'settings.parent=x:Top'], '--follow-up now'),
    (['-f', 'seed=x', '-s', 'settings.status=disabled'], 'use --yes')])
def test_dat_wrong_usage(placed, args, text):
    code, _, err = placed('dat', *args)
    assert (code, text in err) == (4, True), err


def test_dat_edits(work, placed):
    code, _, err = placed('dat', '-d', 'x:Child', '-s', 'settings.parent=x:Parent', '--follow-up', 'now')
    assert (code, 'saved, Reprocess' in err, 'name="a"' in work.tree()['Child/child.dat']) == (0, True, False)
    assert 'saved' in placed('dat', '-f', 'seed=x', '-s', 'settings.status=disabled', '-y')[2]
    assert 'Nothing changed' in placed('dat', '-d', 'x:Top', '-s', 'settings.status=disabled')[2]
    assert placed('dat', '-d', 'x:Child', '-u', 'settings.status', '-u', 'settings.parent[0]')[0] == 0
    assert placed('dat', '-d', 'x:Child', '--delete')[0] == 0
    assert placed('dat', '-on')[1] == 'x:Parent\nx:Top\n'


@pytest.mark.parametrize(('answer', 'place'), [('y\n', 'New/top.dat'), ('n\n', 'Top/top.dat')])
def test_dat_asks_before_a_move(work, placed, terminal, answer, place):  # noqa: ARG001
    code, _, err = placed('dat', '-d', 'x:Top', '-s', 'settings.path=New', answer=answer)
    assert (code, place in work.tree(), 'x:Top\n    Top → New\n' in err) == (0, True, True)


def test_dat_asks_before_an_edit_of_several(placed, terminal):  # noqa: ARG001
    assert placed('dat', '-f', 'seed=x', '--delete', answer='n\n')[0] == 1
    assert placed('dat', '-f', 'seed=x', '--delete', answer='y\n')[0] == 0
    assert placed('dat', '-on')[1] == ''


def test_config(cli, tmp_path):
    assert json.loads(cli('config')[1])['PROCESS']['ReleaseMode'] == 'dated'
    assert cli('config', '--set', 'process.releasemode', 'both')[0] == 0
    file = tmp_path / 'xdg_config_home/datoso/datoso.config'
    file.write_text('# mine\n' + file.read_text())
    cli('config', '--set', 'PROCESS.ReleaseMode', 'release')
    assert file.read_text().count('elease') == 2
    assert '# mine' in file.read_text()
    cli('config', '--set', 'PROCESS.Overwrite', 'true', '--local')
    assert cli('config', '--get', 'PROCESS.Overwrite')[1] == 'true\n'
    assert cli('config', '--get', 'PROCESS.Overwrite', '-g')[0] == 4
    assert cli('config', '--get', 'process.releasemode', '-g')[1] == 'release\n'
    assert cli('config', '--set', 'PROCESS.Odd', '1')[0] == 4
    assert cli('config', '--set', 'PROCESS.Odd', '1', '--yes')[0] == 0
    assert 'unknown setting PROCESS.Odd' in cli('config', '--path')[2]
    for args in (('--get', 'PROCESS'), ('--get', 'A.b', '--path'), ('-g', '-l')):
        assert cli('config', *args)[0] == 4
    assert cli('config', '--save', '-d', '.')[0] == 0
    assert '[PREFIXES]' in (tmp_path / 'cwd/.datosorc').read_text()


def test_config_knows_the_settings_of_a_seed(cli):
    for key in ('Include', 'include', 'HookAfterFetch', 'ReleaseMode', 'Workers'):
        code, _, err = cli('config', '--set', f'x.{key}', '1')
        assert (code, 'not a setting' in err) == (0, False), key
    for name in ('X.Odd', 'X.Tool', 'BROKEN.Include', 'Other.HookAfterFetch'):  # Tool is in [DOWNLOAD]
        code, _, err = cli('config', '--set', name, '1')
        assert (code, 'not a setting' in err) == (4, True), name
    assert cli('config', '--set', 'BROKEN.HookAfterFetch', '1')[0] == 0


def test_config_moves_the_places_of_1x(cli, tmp_path, monkeypatch):
    for name in ('DATOSOPATH', 'DOWNLOADPATH'):
        monkeypatch.delenv(f'DATOSO_PATHS__{name}')
    old, downloads = tmp_path / 'xdg_config_home/datoso', tmp_path / 'home/.datoso/dats'
    old.mkdir(parents=True)
    downloads.mkdir(parents=True)
    (old / 'datoso.json').write_text('{"schema": 2}')
    (old / 'records').mkdir()
    out, err = cli('config', '--path')[1:]
    assert (str(downloads) in out, 'in use' in err) == (True, True)
    assert 'Moved' in cli('config', '--migrate')[2]
    new = tmp_path / 'xdg_data_home/datoso'
    assert ((new / 'records').is_dir(), (new / 'dats').is_dir(), old.joinpath('records').exists()) == (True, True, False)
    assert 'nothing to move' in cli('config', '--migrate')[2]


def test_config_updates_the_reference_files(cli, monkeypatch, tmp_path):
    seen = []

    def update(_app, name, target=None):
        seen.append((name, target and target.name))
        return tmp_path
    monkeypatch.setattr(Datoso, 'update_reference', update)
    cli('config', '-ru', '-mu', '--package')
    cli('config', '-mu')
    assert seen == [('systems', 'systems-v2.json'), ('mia', 'mia.json'), ('mia', None)]


def test_import(work, cli):
    (work.root / 'One').mkdir()
    (work.root / 'One/one.dat').write_text(dat_text('One'))
    assert 'Dry run: 1 imported' in cli('import', '--dry-run')[2]
    assert '1 imported' in cli('import', '-i', 'no,other')[2]
    (work.root / 'Two').mkdir()
    (work.root / 'Two/one.dat').write_text(dat_text('One'))
    assert cli('import')[0] == 1


def test_deduper(placed, tmp_path):
    child = tmp_path / 'child.dat'
    child.write_text(dat_text('Child', 'aab'))
    assert 'Dry run: 2 roms' in placed('deduper', '-i', child, '-p', 'x:Parent', '-dr')[2]
    assert placed('deduper', '-i', child, '-au', '-o', tmp_path / 'out.dat')[0] == 0
    assert (tmp_path / 'out.dat').read_text() == dat_text('Child', 'ab')
    code, _, err = placed('deduper', '-i', 'x:Child', '-p', 'x:Parent')
    assert (code, 'datoso dat -d "x:Child" --set settings.parent=x:Parent --follow-up now' in err) == (4, True)
    assert placed('deduper', '-i', child)[0] == 4
    child.write_text(dat_text('Child', 'a').replace('a' * 40, '').replace('sha1', 'crc="00000001" sha1'))
    parent = tmp_path / 'parent.dat'
    parent.write_text(child.read_text())
    assert '1 roms match only by CRC32' in placed('deduper', '-i', child, '-p', parent)[2]
    assert '1 roms and' in placed('deduper', '-i', child, '-p', parent, '--crc-only')[2]


def test_doctor(work, placed):
    placed.points['datoso.seeds'].pop()
    assert '0 problems' in placed('doctor')[2]
    placed.changes['programs'] = ('no-such-program',)
    code, _, err = placed('doctor', 'x', '--backups')
    assert (code, 'no-such-program is not installed' in err) == (1, True)
    (work.root / 'Top/top.dat').unlink()
    (work.root / 'Child/old.dat.bak').write_text('x')
    placed('dat', '-d', 'x:Child', '-s', 'settings.parent=x:Parent', '--follow-up', 'next')
    placed('dat', '-d', 'x:Child', '-s', 'settings.status=owned_by', '-s', 'settings.owner=x:Parent')
    placed('dat', '-d', 'x:Parent', '--delete')
    err = placed('doctor')[2]
    for text in ('its DAT is not in the DatRoot', 'old.dat.bak has no DAT', 'x:Parent, its parent', 'its owner'):
        assert text in err
    placed.points['datoso.seeds'].clear()
    assert 'it is not installed, and has 2 records' in placed('doctor')[2]


def test_doctor_finds_broken_seeds_and_backups(work, cli):
    cli.changes['rules'] = ({'name': 'odd'},)
    folder = work.downloads / 'x/backup'
    folder.mkdir(parents=True)
    (folder / LIST).write_text('no json')
    code, _, err = cli('doctor', '--backups')
    assert code == 1
    for text in ('broken: ', 'rule odd: it has no condition', 'x: backup: '):
        assert text in err


def test_doctor_reports_the_discs_rule(work, cli):
    work.source = Source('', namer, discs=True)
    work.dats(one=dat_text('One', system='Sys/Discs'), two=dat_text('Two', system='Plain'))
    cli('x', '-p')
    err = cli('doctor', 'x')[2]
    assert 'Sys/Discs: the system has no roms' in err
    assert 'Plain:' not in err
    assert 'Discs' not in cli('config', '--set', 'X.AlwaysDiscs', 'true', '--yes')[1]
    assert 'has no roms' not in cli('doctor', 'x')[2]


def test_log(cli):
    assert cli('config', '--path', '--logging')[0] == 0
    cli('seed', 'installed', '--logging')
    cli('import', '--logging')
    assert 'INFO' in cli('log')[1]


@pytest.mark.parametrize(('args', 'opened'), [
    ((), ('', None)), (('-d', 'x:Top'), ('', 'x:Top')), (('-d', 'top'), ('top', None)),
    (('-f', 'seed=x'), ('seed=x', None)), (('-o', 'table'), None), (('-on',), None)])
def test_a_plugin_browses(placed, monkeypatch, args, opened):
    """``datoso dat`` opens it on a terminal, if it prints nothing special."""
    monkeypatch.setattr(session_module.Session, 'interactive', property(lambda _self: True))
    assert ('pip install datoso_plugin_browser' in placed('dat', *args)[2]) is (opened is not None)
    calls = []

    def browse(app, text, key):
        logging.getLogger('datoso').error('not shown')
        calls.append((type(app), text, key))
    placed.points[discovery.PLUGINS].append(Point('browser', Plugin('browser', browse=browse)))
    code, out, err = placed('dat', *args)
    assert (code, calls) == (0, [(Datoso, *opened)] if opened else [])
    assert (bool(out), 'not shown' in err) == (opened is None, False)


OLD = '''# mine
[GENERAL]
Overwrite = false
UnionCharacter = -

[PROCESS]
Overwrite = true
Gone = 1
  2
[X]
Odd = kept
[Broken]
Odd = kept
[T_EN]
# old
Folder = a
'''


@pytest.fixture
def old_file(tmp_path):
    """Return a settings file of 1.x."""
    file = tmp_path / 'xdg_config_home/datoso/datoso.config'
    file.parent.mkdir(parents=True)
    file.write_text(OLD)
    return file


def test_config_unset(cli, old_file, tmp_path):
    """The warning gives the command, and that command does not warn about what it removes."""
    err = cli('config', '--path')[2]
    assert f'unknown setting GENERAL.Overwrite in {old_file} ("datoso config --unset GENERAL.Overwrite" removes' in err
    code, _, err = cli('config', '--unset', 'general.overwrite')
    assert (code, 'unknown setting' in err, 'GENERAL.overwrite removed' in err) == (0, False, True)
    assert old_file.read_text() == OLD.replace('Overwrite = false\n', '')
    assert "it is 'false' now; it was 'true'" in cli('config', '--unset', 'PROCESS.Overwrite')[2]
    cli('config', '--unset', 'PROCESS.Gone')
    assert '[PROCESS]\n[X]' in old_file.read_text()
    local = tmp_path / 'cwd/.datosorc'
    local.write_text('[PROCESS]\nGone = 1\n')
    assert '"datoso config --unset PROCESS.Gone --local" removes it' in cli('config', '--path')[2]
    code, _, err = cli('config', '--unset', 'PROCESS.Gone')
    assert (code, f'it is in {local}' in err) == (4, True)
    assert cli('config', '--unset', 'PROCESS.Gone', '-l')[0] == 0
    assert 'unknown' not in cli('config', '--path')[2]
    assert cli('config', '--unset', 'PROCESS.Gone', '--clean')[0] == 4


def test_a_warning_about_the_file_that_datoso_does_not_write(cli, tmp_path):
    home = tmp_path / 'home/.datosorc'
    home.parent.mkdir()
    home.write_text('[PROCESS]\nGone = 1\n')
    assert f'PROCESS.Gone in {home} (remove its line)' in cli('config', '--path')[2]


def test_config_clean(cli, old_file, terminal):  # noqa: ARG001
    """It keeps the sections of the installed seeds, also of one that is broken."""
    code, _, err = cli('config', '--clean', answer='n\n')
    assert (code, old_file.read_text()) == (1, OLD)
    assert 'these sections: T_EN. If you uninstalled a seed for a time, its settings are removed too' in err
    assert cli('config', '--clean', answer='y\n')[0] == 0
    assert old_file.read_text() == ('# mine\n[GENERAL]\nUnionCharacter = -\n\n[PROCESS]\nOverwrite = true\n'
                                    '[X]\nOdd = kept\n[Broken]\nOdd = kept\n')
    assert old_file.with_name('datoso.config.bak').read_text() == OLD
    assert 'nothing to remove' in cli('config', '--clean')[2]


def test_config_clean_with_no_old_section_does_not_warn_about_seeds(cli, old_file):
    old_file.write_text('[PROCESS]\nGone = 1\n')
    assert cli('config', '--clean')[0] == 4
    code, _, err = cli('config', '--clean', '--yes')
    assert (code, 'PROCESS.Gone' in err, 'uninstalled' in err) == (0, True, False)
