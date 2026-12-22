"""Locks between processes (decisions 2d, 2d.1): real processes, shared versus exclusive, no wait, timeout, order."""
import multiprocessing
import sys
import time

import pytest

from datoso.store.locks import FileLock, LockHeld, Locks

pytestmark = pytest.mark.skipif(sys.platform == 'win32', reason='shared locks are exclusive on Windows')


def hold(path, shared, ready, release):
    """In another process: take the lock, say so, wait to be told to release it."""
    lock = FileLock(path, 'test', shared=shared)
    lock.acquire()
    ready.set()
    release.wait(30)
    lock.release()


@pytest.fixture
def other_process():
    """Start a process that holds a lock until the test ends."""
    started = []

    def start(path, *, shared):
        context = multiprocessing.get_context('spawn')
        ready, release = context.Event(), context.Event()
        process = context.Process(target=hold, args=(path, shared, ready, release))
        process.start()
        assert ready.wait(30), 'the other process did not take the lock'
        started.append((process, release))
        return release

    yield start
    for process, release in started:
        release.set()
        process.join(30)


def test_shared_locks_coexist_and_block_exclusive(tmp_path, other_process):
    path = tmp_path / 'locks' / 'datoso.lock'
    other_process(path, shared=True)
    shared = FileLock(path, 'the store', shared=True)
    shared.acquire(wait=False)  # another seed run: fine
    assert shared.held
    with pytest.raises(LockHeld, match='the store is in use'):
        FileLock(path, 'the store').acquire(wait=False)  # a global operation must wait
    shared.release()
    assert not shared.held


def test_exclusive_lock_names_its_holder(tmp_path, other_process):
    path = tmp_path / 'redump.lock'
    other_process(path, shared=False)
    with pytest.raises(LockHeld) as held:
        FileLock(path, 'seed redump').acquire(wait=False)
    assert held.value.what == 'seed redump'
    assert held.value.holder.startswith('pid ')
    assert 'seed redump is in use by pid' in str(held.value)


def test_wait_with_timeout(tmp_path, other_process):
    path = tmp_path / 'x.lock'
    other_process(path, shared=False)
    start = time.monotonic()
    with pytest.raises(LockHeld):
        FileLock(path, 'x').acquire(timeout=0.5)
    assert time.monotonic() - start >= 0.4


def test_wait_until_released(tmp_path, other_process):
    path = tmp_path / 'x.lock'
    release = other_process(path, shared=False)
    lock = FileLock(path, 'x')
    multiprocessing.get_context('spawn')  # keep the import used on every platform
    release.set()
    lock.acquire(timeout=30)
    assert lock.held
    lock.release()


def test_context_manager_and_release_twice(tmp_path):
    with FileLock(tmp_path / 'a.lock', 'a') as lock:
        assert lock.held
        lock.acquire()  # already held: nothing happens
    assert not lock.held
    lock.release()  # not held: nothing happens
    assert lock.holder() == ''


def test_store_seed_and_dat_lock_paths(tmp_path):
    locks = Locks(tmp_path)
    assert locks.store(shared=True).path == tmp_path / 'locks' / 'datoso.lock'
    assert locks.seed('redump').path == tmp_path / 'locks' / 'redump.lock'
    dat = locks.dat('redump', 'Sony - PlayStation')
    assert dat.path.parent == tmp_path / 'locks' / 'dats' / 'redump'
    assert dat.what == 'DAT redump:Sony - PlayStation'
    with dat:
        assert 'redump:Sony - PlayStation' in dat.holder()


def test_dat_locks_are_taken_in_sorted_order_and_all_released(tmp_path, monkeypatch):
    locks, order = Locks(tmp_path), []
    real = FileLock.acquire

    def acquire(self, **kwargs):
        order.append(self.what)
        real(self, **kwargs)
    monkeypatch.setattr(FileLock, 'acquire', acquire)
    with locks.dats([('redump', 'B'), ('nointro', 'Z'), ('redump', 'A'), ('redump', 'A')]):
        assert order == ['DAT nointro:Z', 'DAT redump:A', 'DAT redump:B']
    assert all(not locks.dat(seed, name).held for seed, name in [('redump', 'A')])


def test_dat_locks_release_the_taken_ones_when_one_is_held(tmp_path, other_process):
    locks = Locks(tmp_path)
    other_process(locks.dat('redump', 'B').path, shared=False)
    with pytest.raises(LockHeld, match='DAT redump:B'), locks.dats([('redump', 'A'), ('redump', 'B')], wait=False):
        pass
    with locks.dats([('redump', 'A')], wait=False):  # A was released
        pass
