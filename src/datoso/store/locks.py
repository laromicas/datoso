"""Locks between datoso processes (decisions 2d, 2d.1, O19), as files in ``<store>/locks/``.

- ``datoso.lock``: shared by seed runs, exclusive for global operations (migration, ``import``, rules update).
- ``<seed>.lock``: exclusive, for one seed's run.
- ``<seed>.write.lock``: exclusive, for each write of a seed's records (a run may write another seed's).
- ``places/<sha1 of the folder>.lock``: exclusive, from the check that a place of the DatRoot is free until its record
  is saved. Taken after the DAT locks, one at a time.
- DAT locks (``dats/<seed>/<sha1 of the name>.lock``): a DAT and its parents are taken together, in sorted order,
  so two processes cannot deadlock.

Linux, macOS, WSL and Docker use ``fcntl.flock`` (shared and exclusive). Native Windows uses ``msvcrt.locking``,
where a shared lock acts as exclusive. The OS releases a lock when its process ends, so a crash leaves none held;
a lock file only names its holder (pid and what it locks), for the messages.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import sys
import time
from typing import IO, TYPE_CHECKING, Self

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

if sys.platform == 'win32':  # pragma: no cover - exercised on Windows only
    import msvcrt

    def _try_lock(handle: IO, *, shared: bool) -> bool:  # noqa: ARG001 - Windows has exclusive locks only
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(handle: IO) -> None:
        handle.seek(0)
        with contextlib.suppress(OSError):
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(handle: IO, *, shared: bool) -> bool:
        try:
            fcntl.flock(handle.fileno(), (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def _unlock(handle: IO) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


POLL = 0.2  # seconds between tries while waiting


class LockHeld(RuntimeError):  # noqa: N818 - the condition, as the CLI reports it
    """A lock is held by another process (``--no-wait``, or the wait timed out)."""

    def __init__(self, what: str, holder: str) -> None:
        """Say that ``what`` is locked; ``holder`` is what its file says (pid and owner), if known."""
        self.what, self.holder = what, holder
        super().__init__(f'{what} is in use{f" by {holder}" if holder else ""}')


class FileLock:
    """One lock file: ``acquire()``/``release()`` or ``with``. Not shared between threads."""

    def __init__(self, path: Path, what: str, *, shared: bool = False) -> None:
        """Lock ``path`` (created if needed); ``what`` names it in messages (e.g. ``seed redump``)."""
        self.path, self.what, self.shared = path, what, shared
        self._handle: IO | None = None

    @property
    def held(self) -> bool:
        """Whether this object holds the lock."""
        return self._handle is not None

    def holder(self) -> str:
        """Return what the lock file says about its holder (empty if nothing)."""
        try:
            return self.path.read_text(encoding='utf-8').strip()
        except OSError:
            return ''

    def acquire(self, *, wait: bool = True, timeout: float | None = None) -> None:
        """Take the lock; with ``wait`` try until ``timeout`` seconds (``None``: forever), else raise ``LockHeld``."""
        if self._handle is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open('a+', encoding='utf-8')
        deadline = None if timeout is None else time.monotonic() + timeout
        while not _try_lock(handle, shared=self.shared):
            if not wait or (deadline is not None and time.monotonic() >= deadline):
                handle.close()
                raise LockHeld(self.what, self.holder())
            time.sleep(POLL)
        if not self.shared:  # a shared lock has several holders: its file names none
            handle.seek(0)
            handle.truncate()
            handle.write(f'pid {os.getpid()}: {self.what}\n')
            handle.flush()
        self._handle = handle

    def release(self) -> None:
        """Release the lock (nothing happens if it is not held)."""
        if self._handle is None:
            return
        handle, self._handle = self._handle, None
        if not self.shared:
            with contextlib.suppress(OSError):
                handle.seek(0)
                handle.truncate()
        _unlock(handle)
        handle.close()

    def __enter__(self) -> Self:  # noqa: D105
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:  # noqa: D105
        self.release()


class HeldLock(FileLock):
    """A lock that the caller already has."""

    def acquire(self, *, wait: bool = True, timeout: float | None = None) -> None:
        """Do nothing."""


def dat_key(seed: str, name: str) -> str:
    """Return the ``seed:name`` of a DAT, as parents and owners refer to it."""
    return f'{seed}:{name}'


class Locks:
    """The locks of one store (``<root>/locks``)."""

    def __init__(self, root: Path) -> None:
        """``root`` is the store folder."""
        self.folder = root / 'locks'
        self.store_held = False  # the caller of several runs holds ``datoso.lock`` for them (Windows can not share it)

    def store(self, *, shared: bool) -> FileLock:
        """``datoso.lock``: shared for a seed run, exclusive for a global operation."""
        if self.store_held and shared:
            return HeldLock(self.folder / 'datoso.lock', 'the datoso store', shared=True)
        return FileLock(self.folder / 'datoso.lock', 'the datoso store', shared=shared)

    def seed(self, seed: str) -> FileLock:
        """``<seed>.lock``, exclusive: one run of that seed at a time."""
        return FileLock(self.folder / f'{seed}.lock', f'seed {seed}')

    def write(self, seed: str) -> FileLock:
        """``<seed>.write.lock``, exclusive and short: while the seed's records file is read again and written."""
        return FileLock(self.folder / f'{seed}.write.lock', f'the records of {seed}')

    def place(self, folder: str | None) -> FileLock:
        """Return the lock of a folder of the DatRoot (some disks ignore the case of its name)."""
        digest = hashlib.sha1((folder or '').lower().encode('utf-8')).hexdigest()  # noqa: S324 - as in ``dat``
        return FileLock(self.folder / 'places' / f'{digest}.lock', f'the folder {folder}')

    def dat(self, seed: str, name: str) -> FileLock:
        """Return the lock of one DAT (its file name is the SHA-1 of the DAT name; the file says the real name)."""
        digest = hashlib.sha1(name.encode('utf-8')).hexdigest()  # noqa: S324 - a file name, not security
        return FileLock(self.folder / 'dats' / seed / f'{digest}.lock', f'DAT {dat_key(seed, name)}')

    @contextlib.contextmanager
    def dats(self, keys: Iterable[tuple[str, str]], *, wait: bool = True, timeout: float | None = None,
             ) -> Iterator[None]:
        """Hold the locks of these DATs (``(seed, name)``) together, taken in sorted order (no deadlock)."""
        taken: list[FileLock] = []
        try:
            for seed, name in sorted(set(keys)):
                lock = self.dat(seed, name)
                lock.acquire(wait=wait, timeout=timeout)
                taken.append(lock)
            yield
        finally:
            for lock in reversed(taken):
                lock.release()
