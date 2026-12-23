"""Run a seed's fetch (O5 i, O9): staging, the swap, and ``runs.<seed>.fetched`` in the manifest.

It also writes the backup, and nothing else: no records, no DatRoot. The caller holds the seed's lock.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from datoso.errors import SeedFetchError, report
from datoso.fetch.backup import Backups
from datoso.fetch.context import Context
from datoso.fetch.download import Downloader, FetchProgress
from datoso.fetch.staging import Coverage, Staging, file_hashes, fingerprint
from datoso.seed.api import SeedSettings

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import date
    from pathlib import Path

    from datoso.seed.api import SeedDefinition
    from datoso.settings import Settings
    from datoso.store import Store

EXIT_CODES = {'ok': 0, 'partial': 1, 'failed': 2}


@dataclass(frozen=True)
class FetchResult:
    """How a fetch ended: ``ok``, ``partial`` (some folders or the backup failed), ``failed`` (``dats/`` unchanged)."""

    result: Literal['ok', 'partial', 'failed']
    download: str | None = None  # the fingerprint of dats/
    changed: bool = False  # dats/ is not the download of the last fetch
    coverage: Coverage = field(default_factory=Coverage)
    error: str | None = None

    @property
    def exit_code(self) -> int:
        """0, 1 or 2 (O5)."""
        return EXIT_CODES[self.result]


def run_fetch(definition: SeedDefinition, settings: Settings, store: Store, downloads: Path,
              report_progress: Callable[[FetchProgress], None] | None = None) -> FetchResult:
    """Fetch one seed into ``<downloads>/<seed>/dats``."""
    seed = definition.name
    if definition.fetch is None:
        msg = f'{seed} has no fetch: put its DATs in its download folder'
        raise SeedFetchError(msg)
    staging = Staging(downloads / (definition.folder or seed))
    downloader = Downloader(
        settings.get('DOWNLOAD', 'PrefferDownloadUtility', 'requests', seed=seed),
        retries=settings.integer('DOWNLOAD', 'Retries', 3, seed=seed),
        timeout=settings.integer('DOWNLOAD', 'Timeout', 60, seed=seed), report=report_progress)
    before = store.manifest['runs'].get(seed, {}).get('fetched', {})
    try:
        staging.begin()
        context = Context(seed, SeedSettings(settings, seed), staging, downloader)
        definition.fetch(context)
        if staging.is_empty():
            errors = '; '.join(context.coverage.failed.values())
            msg = f'nothing was downloaded{f": {errors}" if errors else ""}'
            raise SeedFetchError(msg)  # noqa: TRY301 - the same path as the seed's own errors
        staging.commit(context.coverage)
    except Exception as exc:  # noqa: BLE001 - whatever a seed raises, dats/ stays and the run goes on
        staging.discard(ignore_errors=True)
        report(exc, f'{seed}: the fetch failed, the last download stays')
        _save(store, seed, before | {'result': 'failed', 'error': str(exc) or type(exc).__name__})
        return FetchResult('failed', before.get('download'), error=str(exc) or type(exc).__name__)
    except BaseException:  # Ctrl-C
        staging.discard(ignore_errors=True)
        raise
    hashes = file_hashes(staging.current)
    download, error = fingerprint(hashes), None
    try:
        Backups(staging.current.parent / 'backup', seed).add(
            staging.current, hashes, datetime.now().astimezone().date(),
            keep=settings.integer('DOWNLOAD', 'KeepBackups', 0, seed=seed))
    except (OSError, SeedFetchError) as exc:
        report(exc, f'{seed}: the download is good, but its backup failed')
        error = f'backup: {exc}'
    result = 'partial' if context.coverage.failed or error else 'ok'
    _save(store, seed, {'result': result, 'download': download, 'coverage': context.coverage.to_json()}
          | ({'error': error} if error else {}))
    return FetchResult(result, download, download != before.get('download'), context.coverage, error)


def restore_backup(definition: SeedDefinition, store: Store, downloads: Path, day: date) -> FetchResult:
    """Put the download of ``day`` back in ``dats/``, through the staging folder; raises if it is not whole."""
    staging = Staging(downloads / (definition.folder or definition.name))
    before = store.manifest['runs'].get(definition.name, {}).get('fetched', {})
    try:
        staging.begin()
        Backups(staging.current.parent / 'backup', definition.name).restore(day, staging.new)
        staging.commit(Coverage())
    except BaseException:
        staging.discard(ignore_errors=True)
        raise
    download = fingerprint(file_hashes(staging.current))
    _save(store, definition.name, {'result': 'ok', 'restored': day.isoformat(), 'download': download,
                                   'coverage': Coverage().to_json()})
    return FetchResult('ok', download, changed=download != before.get('download'))


def _save(store: Store, seed: str, fetched: dict) -> None:
    store.update_run(seed, 'fetched', fetched | {'time': datetime.now(UTC).isoformat(timespec='seconds')})
