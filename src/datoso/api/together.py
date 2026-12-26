"""Run several seeds: one after another, or with several fetches at the same time.

Only the fetches run together. The DATs are processed in the thread of the caller, one seed at a time, because all the
seeds share the records and the DatRoot; so the questions, Ctrl-C and the hooks after a process are there too.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Event
from typing import TYPE_CHECKING, Any

from datoso.api.events import RunFailed, SeedsFinished, SeedsStarted, Warned
from datoso.api.runs import FetchStopped, Runner, RunOptions, SeedRun

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from concurrent.futures import Future

    from datoso.api.app import Datoso
    from datoso.fetch.run import FetchResult

Outcome = tuple[str, SeedRun | Exception]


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
    """Fetch ``workers`` seeds at the same time, and process each one after its fetch."""
    halted, runs = Event(), RunOptions(**options)

    def failed(seed: str, error: Exception) -> Outcome:
        app.events.send(RunFailed(seed, str(error)))
        return seed, error
    _ = app.store  # read, or migrated, before there are threads
    app.events.send(SeedsStarted(tuple(seeds)))
    fetches: dict[Future[FetchResult], Runner] = {}
    try:
        with ThreadPoolExecutor(workers, thread_name_prefix='datoso seed') as pool:
            try:
                for seed in seeds:
                    try:
                        runner = Runner(app, app.seeds.load(seed), runs, stop,
                                        stop_fetch=lambda: halted.is_set() or stop())
                    except Exception as exc:  # noqa: BLE001 - as in one_by_one
                        yield failed(seed, exc)
                        continue
                    fetches[pool.submit(runner.fetch)] = runner
                for fetch in as_completed(fetches):
                    if stop():
                        return
                    runner = fetches[fetch]
                    try:
                        outcome = runner.seed, runner.finish(fetch.result())
                    except Exception as exc:  # noqa: BLE001 - as in one_by_one
                        outcome = failed(runner.seed, exc)
                    yield outcome
            finally:
                halted.set()
                if going := [runner.seed for fetch, runner in fetches.items() if not (fetch.cancel() or fetch.done())]:
                    app.events.send(Warned(f'stopping the fetch of {", ".join(going)}'))
    except FetchStopped:
        return
    finally:
        app.events.send(SeedsFinished())
