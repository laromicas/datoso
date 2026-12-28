"""``datoso <seed>``, ``all`` and ``seed``."""
import json
import signal
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date

import pytest

from datoso.api import Datoso, Plugin, discovery, events
from datoso.cli import session as session_module
from datoso.errors import SeedFetchError
from datoso.seed import SeedOption
from datoso.store import Store
from tests.datoso.cli.conftest import Point
from tests.datoso.pipeline.conftest import dat_text


def fetch(ctx):
    """Bring one DAT, named by the settings."""
    name = ctx.settings.get('Include') or 'One'
    ctx.progress('page', 1, 2)
    ctx.progress('page', 2, 2)
    (ctx.folder() / 'one.dat').write_text(dat_text(name))


def test_fetch_shows_the_plan_and_process_does_it(work, cli):
    cli.changes['fetch'] = fetch
    code, out, err = cli('x', '--fetch')
    assert (code, out, 'Create' in err, 'x: checked    1 to create, 0 s' in err) == (0, '', True, True)
    assert work.tree() == {}
    code, _, err = cli('x', '-p')
    assert (code, list(work.tree()), 'Created    One  One' in err) == (0, ['One/one.dat'], True)
    _, _, err = cli('x', '-p')
    assert ('One' in err, '1 unchanged' in err) == (False, True)
    assert 'Unchanged  One' in cli('x', '-p', '-v')[2]
    assert cli('x', '-p', '-q')[2] == ''
    assert '1 rebuilt' in cli('x', '-p', '--overwrite')[2]


def asks(ctx):
    """Ask, and bring a DAT with the name of the answer."""
    (ctx.folder() / 'one.dat').write_text(dat_text(f'Said {ctx.confirm("Close it?")}'))


@pytest.mark.parametrize(('flags', 'said'), [((), True), (('--yes',), True), (('--no',), False)])
@pytest.mark.parametrize('command', [('x',), ('all', '-e', 'broken', '-w', '2')])
def test_a_seed_asks_nothing_without_a_terminal(work, cli, command, flags, said):
    cli.changes['fetch'] = asks
    code, _, err = cli(*command, '-f', '-p', *flags)
    assert (code, 'Close it?' in err, list(work.tree())) == (0, False, [f'Said {said}/one.dat'])


@pytest.mark.parametrize(('answer', 'said'), [('\n', True), ('n\n', False)])
@pytest.mark.parametrize('command', [('x',), ('all', '-e', 'broken', '-w', '2')])
def test_a_seed_asks_on_a_terminal(work, cli, terminal, command, answer, said):  # noqa: ARG001, PLR0913
    cli.changes['fetch'] = asks
    code, _, err = cli(*command, '-f', '-p', answer=answer)
    assert (code, 'x: Close it? [Y/n]' in err, list(work.tree())) == (0, True, [f'Said {said}/one.dat'])
    assert '[Y/n]' not in cli(*command, '-f', '--no')[2]


def test_ctrl_c_at_the_question_of_a_seed_stops(work, cli, terminal):  # noqa: ARG001
    cli.changes['fetch'] = asks
    code, _, err = cli('x', '-f', '-p', answer='')
    assert (code, 'the fetch failed' in err, work.tree()) == (130, False, {})


def test_the_options_of_a_seed_change_its_settings(work, cli):
    cli.changes['fetch'] = fetch
    cli('x', '-f', '-p', '-i', 'a,b', '-dl', 'curl', '--visible')
    assert list(work.tree()) == ['a,b/one.dat']
    assert cli('x', '-f', '-i', 'c')[0] == 4
    help_text = cli('x', '--help')[1]
    assert 'comma list of: a, b' in help_text


@pytest.mark.parametrize('args', [
    ['x'], ['x', '--lower', '--upper', '--restore-backup', '2024-01-01'], ['x', '--proc'], ['no'], ['broken', '-f'],
    ['seed', 'details', 'broken'], ['all'], ['all', '-f', '-o', 'no'], ['--wrong'],
    ['seed', 'forget', 'x', '--yes'], ['log'],
    ['x', '-f', '--yes', '--no']])
def test_wrong_usage_is_4(cli, args):
    assert cli(*args)[0] == 4


def test_exit_codes(work, cli):
    def down(_ctx):
        msg = 'the site is down'
        raise SeedFetchError(msg)
    work.dats(bad=dat_text('Bad', version='crash'))
    code, _, err = cli('x', '-p')
    assert (code, 'KeyError' in err) == (1, True)
    cli.changes['fetch'] = down
    code, _, err = cli('x', '-f')
    assert (code, 'the site is down' in err, 'Traceback' in err) == (2, True, False)
    assert 'in down' in cli('x', '-f', '--debug')[2]
    with Store(work.store.root).locks.seed('x'):
        code, _, err = cli('x', '-p', '--no-wait')
    assert (code, 'in use' in err) == (3, True)
    assert cli('x', '--restore-backup', '2020-01-01')[0] == 2


def test_a_seed_with_a_flag_of_datoso(cli):
    cli.changes['options'] = (SeedOption('-f', config='F'),)
    code, _, err = cli('x', '-f')
    assert (code, 'uses a flag of datoso: -f' in err) == (4, True)
    assert '(broken)' in cli('--help')[1]


def test_all(work, cli):
    work.dats(one=dat_text('One'))
    code, _, err = cli('all', '-p')
    assert (code, list(work.tree()), 'Seeds with errors: broken' in err) == (1, ['One/one.dat'], True)
    rows = [line.split() for line in err.splitlines()]
    assert ['x', '-', '1', '0', '0', '0', '0', '0', '0', '0', 's'] in rows
    assert ['broken', 'not', 'run', *'---------'][:3] in [row[:3] for row in rows]
    code, _, err = cli('all', '-p', '-e', 'broken')
    assert (code, 'Total' in err) == (0, False)
    assert cli('all', '--dry-run', '--only', 'x')[0] == 0
    err = cli('all', '--dry-run')[2]  # nothing was created
    assert ('To create' in err, 'Created' in err) == (True, False)
    with Store(work.store.root).locks.seed('x'):
        assert cli('all', '-p', '-o', 'x', '--no-wait')[0] == 3


def test_all_skips_the_seeds_of_the_settings(work, cli, monkeypatch):
    work.dats(one=dat_text('One'))
    monkeypatch.setenv('DATOSO_PROCESS__SKIPSEEDS', 'Broken, not-installed')
    code, _, err = cli('all', '-p')
    assert (code, 'Skipped by the settings: broken\n' in err, list(work.tree())) == (0, True, ['One/one.dat'])
    code, _, err = cli('all', '-p', '-o', 'broken')
    assert (code, 'Skipped by' in err) == (1, False)


def test_the_lists_mark_the_skipped_seeds(cli, monkeypatch):
    mark = '(not in "all")'
    assert mark not in cli('--help')[1] + cli('seed', 'installed')[1]
    monkeypatch.setenv('DATOSO_PROCESS__SKIPSEEDS', 'x')
    for args in (('--help',), ('seed', 'installed')):
        marked = [line.strip('│ ').split()[0] for line in cli(*args)[1].splitlines() if mark in line]
        assert marked == ['x']
    assert mark not in cli('x', '--help')[1]
    assert 'In "all":    no' in cli('seed', 'details', 'x')[1]


def test_a_wrong_regular_expression(cli, monkeypatch):
    monkeypatch.setenv('DATOSO_PROCESS__SEEDIGNOREREGEX', '(')
    code, _, err = cli('seed', 'installed')
    assert (code, 'SeedIgnoreRegEx is not a regular expression' in err) == (4, True)
    code, out, _ = cli('--help')
    assert (code, 'Seeds' in out) == (0, True)


def test_all_with_workers(work, cli):
    def fetch(name):
        def fetch(ctx):
            (ctx.folder() / f'{name}.dat').write_text(dat_text(name))
        return fetch
    cli.changes['fetch'] = fetch('One')
    cli.points[discovery.SEEDS].append(
        Point('y', lambda: replace(work.definition(), name='y', fetch=fetch('Two'))))
    code, _, err = cli('all', '-f', '-p', '-w', '2', '-e', 'broken')
    assert (code, sorted(work.tree())) == (0, ['One/One.dat', 'Two/Two.dat'])
    assert [line.split()[0] for line in err.splitlines()[-4:]] == ['Seed', 'x', 'y', 'Total']
    code, _, err = cli('all', '-f', '-w', '2')
    assert (code, 'Seeds with errors: broken' in err) == (1, True)
    assert cli('all', '-f', '-w', '0')[0] == 4


def test_ctrl_c_stops_after_the_dat(work, cli, monkeypatch):
    work.dats(one=dat_text('One'), two=dat_text('Two'))
    monkeypatch.setattr(session_module.Session, 'app', property(press_ctrl_c(session_module.Session.app)))
    code, _, err = cli('all', '-p', '-o', 'x')
    assert (code, len(work.tree()), 'stopped, 1 created' in err) == (1, 1, True)
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def press_ctrl_c(original):
    """Return the application, with a Ctrl-C after its first DAT."""
    def app(self):
        found = original.func(self) if 'app' not in self.__dict__ else self.__dict__['app']
        if 'app' not in self.__dict__:
            self.__dict__['app'] = found
            found.on(events.DatResult, lambda _event: signal.raise_signal(signal.SIGINT))
        return found
    return app


def test_backups(work, cli, tmp_path):
    cli.changes['fetch'] = fetch
    cli('x', '-f')
    today = date.today().isoformat()  # noqa: DTZ011 - the day of the user
    (work.downloads / 'x/dats/one.dat').write_text('changed')
    assert cli('x', '--restore-backup', today)[0] == 0
    assert (work.downloads / 'x/dats/one.dat').read_text() == dat_text('One')
    assert cli('x', '--backup-export', '2099-01-01', tmp_path / 'all.zip')[0] == 2
    assert cli('x', '--backup-export', '2099-01-01', tmp_path / 'all.zip', '--lower')[0] == 0
    with zipfile.ZipFile(tmp_path / 'all.zip') as archive:
        assert archive.namelist() == ['one.dat']


def test_seed_commands(work, placed):
    out = placed('seed', 'installed')[1]
    assert ('x ' in out, '(broken)' in out) == (True, True)
    for args in (('seed', 'details', 'x'), ('x', '--details')):
        assert 'Records:     3' in placed(*args)[1]
    code, _, err = placed('seed', 'forget', 'x', '--remove-files')
    assert (code, 'use --yes' in err, len(work.tree())) == (4, True, 3)
    assert placed('seed', 'forget', 'x', '--remove-files', '-y')[0] == 0
    assert work.tree() == {}


def test_a_plugin_adds_a_command(cli):
    import typer  # noqa: PLC0415
    sub = typer.Typer()

    @sub.command()
    def hello() -> None:
        print('hello')
    cli.points['datoso.plugins'] = [Point('p', Plugin('p', commands=sub)), Point('odd', 1)]
    assert cli('p')[1] == 'hello\n'
    assert 'the plugin odd' in cli('dat')[2]


def test_datoso_alone(cli, monkeypatch):
    """The help, or the full-screen program of a plugin on a terminal."""
    code, out, err = cli()
    assert (code, 'Usage:' in out, err) == (4, True, '')
    monkeypatch.setattr(session_module.Session, 'interactive', property(lambda _self: True))
    assert 'pip install datoso_plugin_browser' in cli()[2]
    opened = []
    cli.points['datoso.plugins'] = [Point('p', Plugin('p', home=lambda app, reporter: opened.append((app, reporter))))]
    assert cli()[:2] == (0, '')
    assert cli('-v')[0] == 0
    app, reporter = opened[0]
    assert (type(app), reporter.active, len(opened)) == (Datoso, False, 2)


def test_a_run_in_another_thread(work, placed, monkeypatch):
    """The full-screen program does so: only the main thread can catch Ctrl-C."""
    monkeypatch.setattr(session_module.Session, 'interactive', property(lambda _self: True))
    codes = []

    def home(app, _reporter):
        with ThreadPoolExecutor() as pool:
            codes.append(pool.submit(app.run, 'x', process=True).result().exit_code)
    placed.points['datoso.plugins'] = [Point('p', Plugin('p', home=home))]
    assert (placed()[0], codes) == (0, [0])


def test_the_first_command_migrates(work, cli):
    (work.root / 'One').mkdir()
    (work.root / 'One/one.dat').write_text(dat_text('One'))
    work.store.root.mkdir()
    database = work.store.root / 'datoso.json'
    row = {'seed': 'x', 'name': 'One', 'new_file': str(work.root / 'One/one.dat')}

    def write(*rows):
        database.write_text(json.dumps({'dats': {str(number): one for number, one in enumerate(rows)}}))
    write(row, {**row, 'name': 'Two', 'status': 'odd', 'new_file': str(work.root / 'One/one.dat')})
    code, _, err = cli('dat', '-on')
    assert (code, 'can not be migrated' in err, 'x:Two' in err) == (1, True, True)
    assert cli('migrate', '--dry-run')[0] == 1
    write(row)
    assert cli('migrate', '--dry-run')[0] == 0
    assert not (work.store.root / 'records').exists()
    code, out, err = cli('dat', '-on')
    assert (code, out, 'To go back' in err) == (0, 'x:One\n', True)
    assert 'no database' in cli('migrate')[2]


def test_migrate_does_it(work, cli):
    (work.root / 'One').mkdir()
    (work.root / 'One/one.dat').write_text(dat_text('One'))
    work.store.root.mkdir()
    (work.store.root / 'datoso.json').write_text(json.dumps({'dats': {'1': {
        'seed': 'x', 'name': 'One', 'new_file': str(work.root / 'One/one.dat'), 'automerge': True}}}))
    code, _, err = cli('migrate')
    assert (code, 'built again' in err) == (0, True)
    assert Datoso(seeds=None).records.get('x:One').settings.automerge
