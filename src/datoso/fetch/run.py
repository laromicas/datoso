"""Run a seed's fetch (O5 i, O9): staging, the swap, and ``runs.<seed>.fetched`` in the manifest.

It also writes the backup, and nothing else: no records, no DatRoot. The caller holds the seed's lock.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from datoso.errors import SeedFetchError, report
from datoso.fetch.backup import Backups, find_day
from datoso.fetch.context import Context
from datoso.fetch.download import Downloader, FetchProgress
from datoso.fetch.kept import KeptFiles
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
    restored: date | None = None  # the day that was put back (``restore_backup``)

    @property
    def exit_code(self) -> int:
        """0, 1 or 2 (O5)."""
        return EXIT_CODES[self.result]


def backup_mode(definition: SeedDefinition, settings: Settings) -> str:
    """Return ``daily`` or ``files``: ``[DOWNLOAD] BackupMode`` (global or per seed), else what the seed says."""
    mode = (settings.get('DOWNLOAD', 'BackupMode', seed=definition.name) or definition.backup).strip().lower()
    if mode not in ('daily', 'files'):
        msg = f'[DOWNLOAD] BackupMode must be daily or files, not {mode}'
        raise SeedFetchError(msg)
    return mode


def run_fetch(definition: SeedDefinition, settings: Settings, store: Store, downloads: Path,  # noqa: PLR0913
              report_progress: Callable[[FetchProgress], None] | None = None, *,
              redownload: bool = False, confirm: Callable[[str, bool], bool] | None = None) -> FetchResult:
    """Fetch one seed into ``<downloads>/<seed>/dats``.

    ``redownload`` ignores the files already kept; ``confirm(question, default)`` answers the questions of the seed.
    """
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
        folder = staging.current.parent / 'backup'
        kept = KeptFiles(folder, seed) if backup_mode(definition, settings) == 'files' else None
        staging.begin()
        context = Context(seed, SeedSettings(settings, seed), staging, downloader, kept=kept, redownload=redownload,
                          made=_made(kept, before, definition), confirm=confirm)
        definition.fetch(context)
        if staging.is_empty() and not context.coverage.same:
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
        day, keep = datetime.now().astimezone().date(), settings.integer('DOWNLOAD', 'KeepBackups', 0, seed=seed)
        if kept:
            kept.add(staging.current, hashes, day, keep=keep, origins=context.origins, published=context.published,
                     download=download, version=definition.version)
        else:
            Backups(folder, seed).add(staging.current, hashes, day, keep=keep, origins=context.origins)
    except (OSError, SeedFetchError) as exc:
        report(exc, f'{seed}: the download is good, but its backup failed')
        error = f'backup: {exc}'
    staging.finish()
    result = 'partial' if context.coverage.failed or error else 'ok'
    _save(store, seed, {'result': result, 'download': download, 'coverage': context.coverage.to_json()}
          | ({'error': error} if error else {}))
    return FetchResult(result, download, download != before.get('download'), context.coverage, error)


def restore_backup(definition: SeedDefinition, store: Store, downloads: Path, day: date,
                   pick: Literal['lower', 'upper'] | None = None) -> FetchResult:
    """Put the download of ``day`` back in ``dats/``, through the staging folder; raises if it is not whole.

    With no backup of that day, ``pick`` takes the nearest one before or after it; without ``pick``, nothing changes
    and ``NoBackupOfDayError`` says which ones there are.
    """
    staging = Staging(downloads / (definition.folder or definition.name))
    before = store.manifest['runs'].get(definition.name, {}).get('fetched', {})
    folder = staging.current.parent / 'backup'
    kept, daily = KeptFiles(folder, definition.name), Backups(folder, definition.name)
    day = find_day(definition.name, [*kept.dates(), *daily.dates()], day, pick)
    try:
        staging.begin()
        (kept if day in kept.dates() else daily).restore(day, staging.new)
        staging.commit(Coverage())
        staging.finish()
    except BaseException:
        staging.discard(ignore_errors=True)
        raise
    download = fingerprint(file_hashes(staging.current))
    _save(store, definition.name, {'result': 'ok', 'restored': day.isoformat(), 'download': download,
                                   'coverage': Coverage().to_json()})
    return FetchResult('ok', download, changed=download != before.get('download'), restored=day)


def _made(kept: KeptFiles | None, before: dict, definition: SeedDefinition) -> dict | None:
    """Return the last snapshot if it says how ``dats/`` was made (not after a restore, or by another version)."""
    last = kept.last() if kept else None
    if last and last['download'] == before.get('download') and last['version'] == definition.version:
        return last
    return None


def _save(store: Store, seed: str, fetched: dict) -> None:
    store.update_run(seed, 'fetched', fetched | {'time': datetime.now(UTC).isoformat(timespec='seconds')})
