"""Runs through the API: events, exit codes, exports, hooks, plugins, backups."""
import json
import sys
from datetime import date, timedelta

import pytest

from datoso.api import Datoso, LockedError, Plugin, SeedLoadError, Seeds, discovery, events
from datoso.domain.plan import Action
from datoso.errors import SeedFetchError
from datoso.seed import Export
from tests.datoso.pipeline.conftest import dat_text

TODAY = date.today()  # noqa: DTZ011 - the day of the user


def fetching(**files):
    """Return a fetch that writes these DATs."""
    def fetch(ctx):
        ctx.progress('page', 1, 1)
        for name, text in files.items():
            path = ctx.folder() / name.replace('__', '/')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.with_name(path.name + '.dat').write_text(text)
    return fetch


def broken(_ctx):
    msg = 'the site is down'
    raise SeedFetchError(msg)


def listen(app, *kinds):
    for kind in kinds:
        app.on(kind, app.seen.append)
    return app.seen


def test_a_fetch_shows_the_plan_and_a_run_places_the_dats(work, make):
    app = make(fetch=fetching(one=dat_text('One')))
    seen = listen(app, events.RunStarted, events.FetchFinished, events.PlanReady, events.DatResult, events.RunFinished,
                  events.Progress)
    run = app.run('x', fetch=True)
    assert (run.exit_code, run.fetch.result, run.report.planned_only) == (0, 'ok', True)
    assert [type(one).__name__ for one in seen] == [
        'RunStarted', 'Progress', 'FetchFinished', 'PlanReady', 'RunFinished']
    assert (seen[3].only_plan, str(seen[3].plan[0].action)) == (True, 'Create')
    assert work.tree() == {}
    seen.clear()
    assert app.run('x', process=True).exit_code == 0
    assert [type(one).__name__ for one in seen] == ['RunStarted', 'PlanReady', 'DatResult', 'Progress', 'RunFinished']
    assert (seen[3].done, seen[3].total, seen[3].finished) == (1, 1, True)
    assert list(work.tree()) == ['One/one.dat']


@pytest.mark.parametrize('anyway', [False, True])
def test_a_failed_fetch_does_not_process(work, make, anyway):
    work.dats(one=dat_text('One'))
    run = make(fetch=broken).run('x', fetch=True, process=True, process_anyway=anyway)
    assert (run.exit_code, bool(run.report), bool(work.tree())) == (2, anyway, anyway)


def test_a_dat_with_an_error_gives_1(work, make):
    work.dats(one=dat_text('One'), bad=dat_text('Bad', version='crash'))
    assert make().run('x', process=True).exit_code == 1


def test_children_of_another_run_are_marked(work, placed):
    record = placed.records.get('x:Child')
    placed.records.set([record], {'settings.parent': ['x:Parent']}, follow_up='now')
    work.dats(parent=dat_text('Parent', 'b', version='2025-01-01'), child=dat_text('Child', 'ab'))
    seen = listen(placed, events.ChildrenMarked)
    placed.run('x', process=True, dat_filter='parent')
    assert seen == [events.ChildrenMarked('x', ('x:Child',))]


def test_exports_and_hooks(work, make, tmp_path):
    target, log = tmp_path / 'cues', tmp_path / 'log'
    target.mkdir()
    for name in ('old.dat', 'mine.txt'):
        (target / name).write_text('x')
    code = 'import os,sys; open(sys.argv[1],"a").write(sys.argv[2]+os.environ["DATOSO_RESULT"]+" ")'
    hook = f"{sys.executable} -c '{code}' {log}"
    app = make(
        {'X.ExportCues': target, 'X.HookAfterFetch': f'{hook} seed-', 'PROCESS.HookAfterFetch': f'{hook} all-',
         'PROCESS.HookAfterProcess': 'exit 3'},
        fetch=fetching(cues__a=dat_text('A'), cues__sub__b=dat_text('B'), cues__IBM=dat_text('I'), one=dat_text('One')),
        exports=(Export('Cues', 'cues/**/*.dat', exclude=('IBM*',), mode='mirror'), Export('Off', '*')))
    seen = listen(app, events.Exported, events.Warned)
    assert app.run('x', fetch=True, process=True).exit_code == 0
    assert sorted(path.relative_to(target).as_posix() for path in target.rglob('*') if path.is_file()) == [
        'a.dat', 'mine.txt', 'sub/b.dat']
    assert (seen[0].written, seen[0].removed) == (2, 1)
    assert 'exit code 3' in seen[1].text
    assert log.read_text() == 'seed-ok all-ok '


def test_an_export_that_finds_nothing_removes_nothing(work, make, tmp_path):
    target = tmp_path / 'cues'
    target.mkdir()
    (target / 'old.zip').write_text('x')
    exports = (Export('Cues', 'cues/*.zip', mode='mirror'), Export('Bad', '*.dat'), Export('Move', '*.dat', mode='move'))
    app = make({'X.ExportCues': target, 'X.ExportBad': work.downloads, 'X.ExportMove': tmp_path / 'moved'},
               fetch=fetching(one=dat_text('One')), exports=exports)
    seen = listen(app, events.Warned)
    app.run('x', fetch=True)
    assert (target / 'old.zip').exists()
    assert ['nothing was changed' in seen[0].text, 'inside' in seen[1].text] == [True, True]
    assert (tmp_path / 'moved/one.dat').exists()
    assert not (work.downloads / 'x/dats/one.dat').exists()


def test_a_plugin(work, make):
    seen = []

    def transform(path, key):
        path.write_text(path.read_text().replace('x.org', key))

    def bad(_event):
        raise ValueError('oops')
    plugin = Plugin('p', listeners={events.RunStarted: bad, events.Warned: bad}, transform=transform,
                    after_dat=lambda result: seen.append(result.key), after_run=lambda run: seen.append(run.exit_code))
    work.dats(one=dat_text('One'))
    app = make(plugins=[plugin])
    warned = listen(app, events.Warned)
    app.run('x', process=True)
    assert seen == ['x:One', 0]
    assert 'x:One' in work.tree()['One/one.dat']
    assert warned == [events.Warned('plugin p: ValueError: oops')]
    assert app.run('x', process=True).report.count(Action.UNCHANGED) == 1


def test_locks(make, placed):
    with placed.locked('x'), pytest.raises(LockedError):
        make().run('x', process=True, wait=False)
    with placed.locked('x'), pytest.raises(LockedError):
        make().run('x', process=True, timeout=0.1)


def test_the_seeds_of_all(make):
    def crash():
        raise ImportError('gone')
    app = make({'PROCESS.SeedIgnoreRegEx': 'z'}, seeds={'y': crash, 'z': lambda: None, 'w': lambda: None})
    assert app.chosen() == ['w', 'x', 'y']
    assert app.chosen(only=['z']) == ['z']  # asked for by its name
    assert app.chosen(only=['x', 'y'], exclude=['y']) == ['x']
    with pytest.raises(SeedLoadError, match='no'):
        app.chosen(only=['no'])
    for name, text in (('y', 'gone'), ('w', 'SeedDefinition'), ('no', 'not installed')):
        with pytest.raises(SeedLoadError, match=text):
            app.seeds.load(name)
    definitions, errors = app.seeds.load_all()
    assert ([one.name for one in definitions], len(errors)) == (['x'], 3)


def test_the_entry_points(monkeypatch, make):
    class Point:
        def __init__(self, name, value):
            self.name, self.value = name, value

        def load(self):
            if isinstance(self.value, Exception):
                raise self.value
            return self.value
    points = {discovery.SEEDS: [Point('x', make().seeds.load('x'))],
              discovery.PLUGINS: [Point('good', Plugin('good')), Point('odd', 1), Point('bad', ImportError('no'))]}
    monkeypatch.setattr(discovery, 'entry_points', lambda group: points[group])
    app = Datoso(make().settings)
    assert (app.seeds.names(), [one.name for one in app.plugins], len(app.plugin_errors)) == (['x'], ['good'], 2)
    assert Seeds().load('x').name == 'x'


@pytest.mark.parametrize('mode', ['daily', 'files'])
def test_backups(work, make, tmp_path, mode):
    app = make({'X.BackupMode': mode}, fetch=fetching(one=dat_text('One')))
    app.run('x', fetch=True)
    (work.downloads / 'x/dats/one.dat').write_text('changed')
    before = TODAY + timedelta(days=9)
    with pytest.raises(SeedFetchError, match='no backup'):
        app.restore_backup('x', before)
    assert app.restore_backup('x', before, 'lower').restored == TODAY
    assert (work.downloads / 'x/dats/one.dat').read_text() == dat_text('One')
    assert app.export_backup('x', TODAY, tmp_path / 'all.zip') == TODAY
    assert (tmp_path / 'all.zip').is_file()


def test_the_first_use_migrates(work, make):
    (work.root / 'One').mkdir()
    (work.root / 'One/one.dat').write_text(dat_text('One'))
    work.store.root.mkdir()
    (work.store.root / 'datoso.json').write_text(json.dumps({'dats': {'1': {
        'seed': 'x', 'name': 'One', 'new_file': str(work.root / 'One/one.dat')}}}))
    app = make(seeds={'y': lambda: None})
    seen = listen(app, events.Migrated, events.Warned)
    assert len(app.migrate().of('same')) == 1
    assert not (work.store.root / 'records').exists()
    seen.clear()
    assert [record.key for record in app.records.all()] == ['x:One']
    assert [type(one).__name__ for one in seen] == ['Warned', 'Migrated']
    assert make().migrate() is None


def test_a_full_screen_program_takes_the_output_of_the_hooks(make, capfd):
    lines = []
    app = make({'X.HookAfterProcess': 'echo one; echo two >&2; exit 3'})
    warned = []
    app.on(events.Warned, lambda event: warned.append(event.text))
    app.run('x', process=True, on_output=lines.append)
    assert (sorted(lines), capfd.readouterr().out, 'exit code 3' in warned[0]) == (['one', 'two'], '', True)
