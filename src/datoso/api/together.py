"""Run several seeds: one after another, or some at the same time.

At the same time, each run has its own thread and its own copy of the records, as if it were another datoso: the locks
of the store keep them apart. The questions are asked in the thread of the caller, one at a time.
"""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from queue import Empty, SimpleQueue
from threading import Event
from typing import TYPE_CHECKING, Any

from datoso.api.events import RunFailed, SeedsFinished, SeedsStarted, Warned
from datoso.api.runs import Runner, RunOptions, RunStopped, SeedRun

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

    from datoso.api.app import Datoso

Outcome = tuple[str, SeedRun | Exception]
LOOK = 0.2  # seconds between two looks at a stop


def one_by_one(app: Datoso, seeds: Sequence[str], stop: Callable[[], bool], options: dict[str, Any],
               ) -> Iterator[Outcome]:
    """Run each seed when the one before it is ready."""
    for seed in seeds:
        if stop():
            return
        try:
            outcome = app.run(seed, stop, **options)
        except Exception as exc:  # noqa: BLE001 - the caller says what an error means
            outcome = exc
        yield seed, outcome


def together(app: Datoso, seeds: Sequence[str], workers: int, stop: Callable[[], bool], options: dict[str, Any],
             ) -> Iterator[Outcome]:
    """Run ``workers`` seeds at the same time; yield each one when it ends."""
    lock = app.store.locks.store(shared=True)  # the first use of the store reads or migrates it: before the threads
    try:
        lock.acquire(wait=options.get('wait', True), timeout=options.get('timeout'))
    except Exception as exc:  # noqa: BLE001 - as in one_by_one
        yield from ((seed, exc) for seed in seeds)
        return
    app.events.send(SeedsStarted(tuple(seeds)))
    try:
        yield from _Crew(app, stop, RunOptions(**options)).run(seeds, workers)
    finally:
        app.store.load()  # what the runs wrote
        lock.release()
        app.events.send(SeedsFinished())


class _Crew:
    """The threads, and what they ask of the caller's thread."""

    def __init__(self, app: Datoso, stop: Callable[[], bool], options: RunOptions) -> None:
        self.app, self.stop, self.halted = app, stop, Event()
        self.answer = options.ask
        self.options = replace(options, ask=self.ask) if options.ask else options
        self.inbox: SimpleQueue[Future | tuple[Any, Future]] = SimpleQueue()  # a run that ended, or a question

    def stopping(self) -> bool:
        return self.halted.is_set() or self.stop()

    def one(self, seed: str) -> SeedRun:
        """Run a seed (in its thread)."""
        if self.stopping():
            raise RunStopped
        return Runner(self.app, self.app.seeds.load(seed), self.options, self.stopping,
                      self.app.own_work()).run()

    def ask(self, question: object) -> Any:  # noqa: ANN401
        """Let the caller's thread ask, and wait for the answer (in the thread of a run)."""
        answer: Future = Future()
        self.inbox.put((question, answer))
        while not self.stopping():
            try:
                return answer.result(LOOK)
            except TimeoutError:
                continue
        raise RunStopped

    def run(self, seeds: Sequence[str], workers: int) -> Iterator[Outcome]:
        """Start the runs; answer the questions, and yield the runs that end."""
        _ = self.app.work  # made before there are threads
        going: dict[Future[SeedRun], str] = {}
        with ThreadPoolExecutor(workers, thread_name_prefix='datoso seed') as pool:
            try:
                for seed in seeds:
                    run = pool.submit(self.one, seed)
                    going[run] = seed
                    run.add_done_callback(self.inbox.put)
                while going:
                    try:
                        found = self.inbox.get(timeout=LOOK)
                    except Empty:
                        continue
                    if isinstance(found, tuple):
                        question, answer = found
                        if not self.stopping():
                            answer.set_result(self.answer(question))
                        continue
                    seed = going.pop(found)
                    try:
                        outcome = found.result()
                    except RunStopped:
                        continue
                    except Exception as exc:  # noqa: BLE001 - as in one_by_one
                        self.app.events.send(RunFailed(seed, str(exc)))
                        outcome = exc
                    yield seed, outcome
            finally:
                self.halted.set()
                if left := [seed for run, seed in going.items() if not (run.cancel() or run.done())]:
                    self.app.events.send(Warned(f'stopping {", ".join(left)}'))
