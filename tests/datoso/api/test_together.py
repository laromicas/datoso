"""Several seeds with fetches at the same time."""
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier, Event, current_thread, main_thread

import pytest

from datoso.api import LockedError, SeedLoadError, events
from datoso.errors import SeedFetchError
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


def test_the_fetches_run_together_and_the_dats_one_seed_at_a_time(work, seeds):
    barrier = Barrier(3, timeout=10)  # it opens only if the three are there at the same time
    app = seeds(**{name: writes(name, barrier.wait) for name in 'abc'})
    threads, going = [], []
    app.on(events.ProcessStarted, lambda event: going.append(event.seed))
    app.on(events.DatResult, lambda event: threads.append((current_thread() is main_thread(), going[-1], event.key)))
    done = dict(app.run_many('abc', workers=3, fetch=True, process=True))
    assert {name: run.exit_code for name, run in done.items()} == dict.fromkeys('abc', 0)
    assert sorted(threads) == [(True, name, f'{name}:{name}') for name in 'abc']
    assert sorted(work.tree()) == ['a/a.dat', 'b/b.dat', 'c/c.dat']
    runs = json.loads((work.store.root / 'datoso.json').read_text())['runs']
    assert {name: sorted(run) for name, run in runs.items()} == dict.fromkeys('abc', ['fetched', 'processed'])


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
