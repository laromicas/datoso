"""Several seeds at the same time."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier, Event, current_thread, main_thread

import pytest

from datoso.api import LockedError, SeedLoadError, events
from datoso.domain.plan import Action
from datoso.errors import SeedFetchError
from datoso.pipeline.datroot import DatRoot
from datoso.store import Store
from tests.datoso.pipeline.conftest import dat_text


@pytest.fixture
def seeds(work, make):
    """Return a function that makes an application with a seed for each fetch."""
    def seeds(**fetches):
        def definition(name, fetch):
            return lambda: replace(work.definition(), name=name, fetch=fetch)
        return make(seeds={name: definition(name, fetch) for name, fetch in fetches.items()})
    return seeds


def writes(name, before=lambda: None):
    def fetch(ctx):
        before()
        ctx.progress('page', 1, 1)
        (ctx.folder() / f'{name}.dat').write_text(dat_text(name))
    return fetch


def test_the_seeds_run_together(work, seeds):
    """The fetches, and also the writes: each barrier opens only if the three seeds are there at the same time."""
    fetching, writing = Barrier(3, timeout=10), Barrier(3, timeout=10)
    app = seeds(**{name: writes(name, fetching.wait) for name in 'abc'})
    app.on(events.DatResult, lambda _event: writing.wait())
    done = dict(app.run_many('abc', workers=3, fetch=True, process=True))
    assert {name: run.exit_code for name, run in done.items()} == dict.fromkeys('abc', 0)
    assert sorted(work.tree()) == ['a/a.dat', 'b/b.dat', 'c/c.dat']
    assert [record.key for record in app.records.all()] == ['a:a', 'b:b', 'c:c']  # the caller sees them
    runs = json.loads((work.store.root / 'datoso.json').read_text())['runs']
    assert {name: sorted(run) for name, run in runs.items()} == dict.fromkeys('abc', ['fetched', 'processed'])


def test_two_seeds_want_the_same_place(work, seeds, monkeypatch):
    """Both plan it, and find it free. One gets it; the other one is an error, and its next run knows the owner."""
    planned, place = Barrier(2, timeout=10), DatRoot.place

    def slow(*args, **options):
        time.sleep(0.2)  # between the check and the record
        return place(*args, **options)
    monkeypatch.setattr(DatRoot, 'place', slow)

    def fetch(roms):
        return lambda ctx: (ctx.folder() / 'same.dat').write_text(dat_text('Same', roms))
    app = seeds(a=fetch('a'), b=fetch('b'))
    app.on(events.PlanReady, lambda _event: planned.wait())
    done = dict(app.run_many('ab', workers=2, fetch=True, process=True))
    assert sorted(run.exit_code for run in done.values()) == [0, 1]
    placed = [record.seed for record in app.records.all() if record.placement.file]
    assert len(placed) == 1
    assert placed[0] * 40 in work.tree()['Same/same.dat']


def test_the_result_is_the_one_of_one_after_another(work, seeds):
    """Many DATs, places that change, folders that get empty, and parents in the other seeds."""
    def fetch(seed, system):
        def fetch(ctx):
            for number in range(25):
                (ctx.folder() / f'{seed}{number}.dat').write_text(
                    dat_text(f'{seed}{number}', 'abc', system=f'{system}{number % 5}/{seed}'))
        return fetch
    for system in ('One/', 'Two/', 'One/'):
        app = seeds(**{seed: fetch(seed, system) for seed in 'abcd'})
        done = dict(app.run_many('abcd', workers=4, fetch=True, process=True))
        assert [run.exit_code for run in done.values()] == [0] * 4
        tree = work.tree()
        assert len(tree) == 100
        assert {f'{one.placement.path}/{one.placement.file}' for one in app.records.all()} == set(tree)
    assert not [path for path in work.root.rglob('*') if path.is_dir() and not any(path.iterdir())]
    assert not [run for run in dict(app.run_many('abcd', workers=4, process=True)).values()
                if run.report.count(Action.UNCHANGED) != 25]


def test_the_questions_come_in_the_thread_of_the_caller(seeds):
    def twice(version, name):
        def fetch(ctx):
            (ctx.folder() / 'one.dat').write_text(dat_text(name, 'abcdef', version, system='Same'))
        return fetch
    dict(seeds(a=twice('2024-01-01', 'Old name'), b=twice('2024-01-01', 'Other old')).run_many(
        'a', workers=1, fetch=True, process=True))
    asked = []

    def ask(question):
        asked.append((current_thread() is main_thread(), question.text))
        return True
    app = seeds(a=twice('2024-02-01', 'New name'), b=writes('b'))
    done = dict(app.run_many('ab', workers=2, fetch=True, process=True, ask=ask))
    assert ([one[0] for one in asked], done['a'].exit_code) == ([True], 0)


@pytest.mark.parametrize('workers', [None, 1])
def test_one_worker_is_one_after_another(seeds, workers):
    order = []
    app = seeds(a=writes('a', lambda: order.append('fetch a')), b=writes('b', lambda: order.append('fetch b')))
    app.on(events.RunFinished, lambda event: order.append(f'end {event.seed}'))
    app.on(events.SeedsStarted, order.append)
    list(app.run_many(['a', 'b'], workers=workers, fetch=True))
    assert order == ['fetch a', 'end a', 'fetch b', 'end b']


@pytest.mark.parametrize('workers', [1, 4])
def test_a_seed_that_fails_stops_no_other(work, seeds, workers):
    def down(_ctx):
        msg = 'the site is down'
        raise SeedFetchError(msg)
    app = seeds(a=writes('a'), down=down, locked=writes('locked'))
    app.seeds._loaders['broken'] = lambda: 1 / 0
    with app.store.locks.seed('locked'):
        done = dict(app.run_many(['broken', 'down', 'locked', 'a'], workers=workers, fetch=True, process=True,
                                 wait=False))
    assert (isinstance(done['broken'], SeedLoadError), isinstance(done['locked'], LockedError)) == (True, True)
    assert (done['down'].exit_code, done['a'].exit_code, list(work.tree())) == (2, 0, ['a/a.dat'])


def test_a_stop_ends_the_other_fetches(work, seeds):
    """The download of the last time stays, and nothing half-written."""
    started, stop, never = Event(), Event(), []

    def endless(ctx):
        (ctx.folder() / 'half.dat').write_text('half')
        for number in range(10_000):
            started.set()
            ctx.progress('page', number)
            stop.wait(0.01)
        never.append('ended')
    app = seeds(a=writes('a', lambda: started.wait(10)), b=endless, c=writes('c', lambda: never.append('c')))
    ran = []
    for name, _ in app.run_many('abc', stop.is_set, workers=2, fetch=True):
        ran.append(name)
        stop.set()
    assert (ran, 'ended' in never, (work.downloads / 'b/dats').exists()) == (['a'], False, False)
    assert not list(work.downloads.glob('b/dats.new/*'))


def test_a_run_is_saved_while_the_store_is_read_again(tmp_path):
    store = Store(tmp_path)
    store.write_manifest()
    names = [f's{number}' for number in range(40)]
    with ThreadPoolExecutor(8) as pool:
        saved = [pool.submit(store.update_run, name, 'fetched', {'result': 'ok'}) for name in names]
        while not all(one.done() for one in saved):
            store.load()
    assert sorted(Store(tmp_path).load().manifest['runs']) == sorted(names)
