"""``Datoso``: the only entry point of the interfaces and the plugins (O11). It never prints and never exits."""
from __future__ import annotations

import contextlib
import json
import re
import shutil
from dataclasses import replace
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import requests

from datoso.api.discovery import Plugin, Seeds, installed_plugins
from datoso.api.doctor import Problem, examine
from datoso.api.errors import DatosoError, QueryError, SeedLoadError, SettingsError
from datoso.api.events import DatResult, Events, Migrated, RunFinished, Warned
from datoso.api.overview import SeedStatus, overview
from datoso.api.recalculate import Recalculation, recalculate
from datoso.api.records import Records
from datoso.api.runs import Runner, RunOptions, SeedRun
from datoso.api.together import one_by_one, together
from datoso.domain.plan import Action
from datoso.features.importer import Imported, import_datroot
from datoso.features.merge import Merge, Merged, edits_for, index_of
from datoso.features.migration import Migration, migrate, needs_migration
from datoso.fetch.backup import Backups, find_day
from datoso.fetch.kept import KeptFiles
from datoso.fetch.run import restore_backup
from datoso.pipeline import Workspace
from datoso.pipeline.datroot import DatRoot
from datoso.pipeline.sources import folder_files
from datoso.reference import SYSTEMS, load_systems
from datoso.settings import Settings, config_files, load_settings
from datoso.settings.edit import with_value, without
from datoso.settings.paths import Paths
from datoso.store import Store, write_atomic

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from datetime import date

    from datoso.fetch.run import FetchResult
    from datoso.pipeline import RunReport
    from datoso.store.locks import Locks

MIAS = 'mia.json'
REFERENCES = {'systems': (SYSTEMS, 'SystemsUrl', list), 'mia': (MIAS, 'GoogleSheetMIAUrl', dict)}


class Datoso:
    """One set of settings, its store, and the installed seeds and plugins."""

    def __init__(self, settings: Settings | None = None, *, seeds: Seeds | None = None,
                 plugins: Iterable[Plugin] | None = None) -> None:
        """Read the settings files if there are no ``settings``; the seeds and plugins are the installed ones."""
        self.settings = settings or load_settings()
        self.paths, self.events = Paths(self.settings), Events()
        self.seeds, self.records = seeds or Seeds(), Records(self)
        self.plugins, self.plugin_errors = (list(plugins), []) if plugins is not None else installed_plugins()
        for plugin in self.plugins:
            listeners = [*plugin.listeners.items()]
            if plugin.after_dat:
                listeners.append((DatResult, plugin.after_dat))
            if plugin.after_run:
                listeners.append((RunFinished, lambda event, call=plugin.after_run: call(event.run)))
            for event, listener in listeners:
                self.events.on(event, listener, name=plugin.name)

    def on(self, event: type, listener: Callable[[Any], None]) -> None:
        """Call ``listener`` with each event of a kind (``datoso.api.events``)."""
        self.events.on(event, listener)

    @property
    def transforms(self) -> tuple[Callable[[Path, str], None], ...]:
        """What the plugins do to a built DAT file."""
        def alone(transform: Callable[[Path, str], None]) -> Callable[[Path, str], None]:
            def run(path: Path, key: str) -> None:
                with self.events.plugins:
                    transform(path, key)
            return run
        return tuple(alone(plugin.transform) for plugin in self.plugins if plugin.transform)

    # ------------------------------------------------------------------ the store

    @cached_property
    def store(self) -> Store:
        """The records. The first use migrates a 1.x database."""
        store = Store(self.paths.store)
        if not store.exists() and needs_migration(self.paths.database):
            self.events.send(Migrated(self._migrate(store, dry_run=False)))
        return store.load()

    @cached_property
    def work(self) -> Workspace:
        """What a run needs."""
        return self._workspace(self.store)

    def _workspace(self, store: Store) -> Workspace:
        return Workspace(self.settings, store, self.paths.downloads, self.paths.dat_root,
                         load_systems(self.paths.reference(SYSTEMS)), self.paths.reference(MIAS))

    def migrate(self) -> Migration | None:
        """Say what the migration of the 1.x database will do, and write nothing (``None``: there is none)."""
        store = Store(self.paths.store)
        if store.exists() or not needs_migration(self.paths.database):
            return None
        return self._migrate(store, dry_run=True)

    def _migrate(self, store: Store, *, dry_run: bool) -> Migration:
        definitions, errors = self.seeds.load_all()
        for error in errors:
            self.events.send(Warned(str(error)))
        return migrate(definitions, self._workspace(store), self.paths.database, dry_run=dry_run)

    def own_work(self) -> Workspace:
        """Return what a run needs in its own thread: a store that no other thread reads or writes.

        The caller holds ``datoso.lock`` for it.
        """
        store = Store(self.paths.store).load()
        store.locks.store_held = True
        return replace(self.work, store=store)

    @contextlib.contextmanager
    def locked(self, seed: str, *, wait: bool = True, timeout: float | None = None,
               locks: Locks | None = None) -> Iterator[None]:
        """Hold the locks of a run of ``seed`` (``locks``: of its own store)."""
        locks = locks or self.store.locks
        shared, own = locks.store(shared=True), locks.seed(seed)
        try:
            shared.acquire(wait=wait, timeout=timeout)
            own.acquire(wait=wait, timeout=timeout)
            yield
        finally:
            own.release()
            shared.release()

    # ------------------------------------------------------------------ runs

    def run(self, seed: str, stop: Callable[[], bool] = lambda: False, **options: Any) -> SeedRun:  # noqa: ANN401
        """Run one seed; ``options`` are the ones of ``RunOptions``. With no ``process`` it only plans."""
        return Runner(self, self.seeds.load(seed), RunOptions(**options), stop).run()

    def run_many(self, seeds: Iterable[str], stop: Callable[[], bool] = lambda: False, *, workers: int | None = None,
                 **options: Any) -> Iterator[tuple[str, SeedRun | Exception]]:  # noqa: ANN401
        """Run several seeds; yield each one when it ends, with what it did or its error (which stops no other).

        ``workers``: how many run at the same time (``None``: ``PROCESS.SeedWorkers``). ``ask`` is always called in
        this thread, one question at a time.
        """
        seeds = list(seeds)
        workers = min(len(seeds), self.settings.integer('PROCESS', 'SeedWorkers', 1) if workers is None else workers)
        if workers > 1:
            return together(self, seeds, workers, stop, options)
        return one_by_one(self, seeds, stop, options)

    def chosen(self, only: Iterable[str] = (), exclude: Iterable[str] = ()) -> list[str]:
        """Return the seeds of ``datoso all``: the ones in ``only``, else all that the settings do not skip."""
        only, exclude = set(only), set(exclude)
        if unknown := (only | exclude) - set(self.seeds.names()):
            msg = f'not installed: {", ".join(sorted(unknown))}'
            raise SeedLoadError(msg)
        wanted = only or set(self.seeds.names()) - set(self.skipped())
        return [name for name in self.seeds.names() if name in wanted - exclude]

    def skipped(self) -> list[str]:
        """Return the installed seeds that ``datoso all`` skips: ``PROCESS.SkipSeeds`` and ``SeedIgnoreRegEx``."""
        names = {name.strip().lower() for name in self.settings.get('PROCESS', 'SkipSeeds', '').split(',')}
        pattern = self.settings.get('PROCESS', 'SeedIgnoreRegEx')
        try:
            return [name for name in self.seeds.names()
                    if name.lower() in names or (pattern and re.match(pattern, name))]
        except re.error as exc:
            msg = f'PROCESS.SeedIgnoreRegEx is not a regular expression: {exc}'
            raise SettingsError(msg) from exc

    def recalculate(self, seeds: Iterable[str], *, apply: bool | None = None,
                    ask: Callable[[Any], Any] | None = None) -> list[RunReport]:
        """Move the DATs whose place changed with the systems sheet or the settings; the download is not needed.

        ``apply=None`` asks; ``False``, or no ``ask``, only plans.
        """
        return recalculate(self, seeds, apply=apply, ask=ask)

    def pending_moves(self) -> int:
        """Return how many DATs of the installed seeds have another place now."""
        if not Store(self.paths.store).exists():
            return 0
        work = Recalculation(self)
        return sum(item.plan.action is Action.MOVE for seed in work.planners for item in work.items(seed))

    def overview(self) -> list[SeedStatus]:
        """Return what is known of each installed seed, read again from disk. Not while a run is going."""
        return overview(self)

    def save_setting(self, section: str, key: str, value: str | None) -> Path:
        """Write a setting in the user's file (``None`` removes it), and use the settings as they are now."""
        file = config_files()[2]
        text = file.read_text(encoding='utf-8') if file.is_file() else ''
        section = section.upper()
        text = with_value(text, section, key, value) if value is not None else without(text, {(section, key.lower())})
        write_atomic(file, text)
        self.settings = load_settings(cli=self.settings.cli)
        self.paths = Paths(self.settings)
        for name in ('store', 'work'):
            self.__dict__.pop(name, None)
        return file

    # ------------------------------------------------------------------ backups

    def restore_backup(self, seed: str, day: date, pick: Literal['lower', 'upper'] | None = None) -> FetchResult:
        """Put the download of a day back; the next run processes it."""
        definition = self.seeds.load(seed)
        with self.locked(seed, wait=False):
            return restore_backup(definition, self.store, self.paths.downloads, day, pick)

    def export_backup(self, seed: str, day: date, path: Path, pick: Literal['lower', 'upper'] | None = None) -> date:
        """Write one zip with the whole download of a day; return that day."""
        definition = self.seeds.load(seed)
        folder = self.paths.downloads / (definition.folder or seed) / 'backup'
        with self.locked(seed, wait=False):
            kept, daily = KeptFiles(folder, seed), Backups(folder, seed)
            day = find_day(seed, [*kept.dates(), *daily.dates()], day, pick)
            (kept if day in kept.dates() else daily).export(day, path)
        return day

    # ------------------------------------------------------------------ the DatRoot

    def import_dats(self, *, ignore: Iterable[str] = (), dry_run: bool = False,
                    on_result: Callable[[Imported], None] | None = None) -> list[Imported]:
        """Make the records of the DATs that are in the DatRoot; no file moves."""
        definitions, errors = self.seeds.load_all()
        for error in errors:
            self.events.send(Warned(str(error)))
        return import_datroot(definitions, self.work, ignore=ignore, dry_run=dry_run, on_result=on_result)

    def forget(self, seed: str, *, remove_files: bool = False) -> int:
        """Remove the records of a seed, and its DATs with ``remove_files``; return how many records it had."""
        with self.store.locks.store(shared=False), self.store.locks.seed(seed):
            self.store.load()
            records = self.records.all(seed)
            if not records and seed not in self.store.manifest['runs']:
                msg = f'datoso has nothing of the seed {seed}'
                raise QueryError(msg)
            datroot = DatRoot(self.paths.dat_root)
            for record in records if remove_files else ():
                if record.status == 'enabled' and record.placement.file:
                    datroot.remove(record.placement)
            self.store.forget(seed)
        return len(records)

    def dedupe(self, dat: str, parents: Iterable[str] = (), *, output: Path | None = None,  # noqa: PLR0913
               automerge: bool = False, crc_only: bool | None = None, dry_run: bool = False) -> Merged:
        """Remove from a DAT file the roms of its ``parents``, or its own repeated ones (``automerge``).

        A DAT is a file, a folder, or ``seed:name``. Without ``output`` the file itself changes; a DAT of the
        DatRoot needs an ``output``, because its settings say how it is built.
        """
        (files, key), parents = self._files(dat), tuple(parents)
        if key and output is None and not dry_run:
            change = ' '.join(f'--set settings.parent={one}' for one in parents) or '--set settings.automerge=true'
            msg = (f'{key} is built from its settings, so the next run would undo this. To keep it: datoso dat '
                   f'-d "{key}" {change} --follow-up now. To write another file: --output')
            raise QueryError(msg)
        if crc_only is None:
            crc_only = self.settings.boolean('PROCESS', 'DedupeCrcOnly')
        merge = Merge(automerge, tuple(index_of(self._files(one)[0].values()) for one in parents), crc_only)
        if not merge:
            msg = 'give a parent, or automerge'
            raise QueryError(msg)
        merged = Merged()
        for name, path in files.items():
            edits, done = edits_for(path, merge)
            merged.add(done)
            target = (output / name if name else output) if output else path
            if dry_run or (target == path and not done.removed):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(f'{target.name}.datoso-tmp')
            try:
                edits.apply(path, temporary)
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
        return merged

    def _files(self, dat: str) -> tuple[dict[str, Path], str | None]:
        """Return the files of a DAT, and its ``seed:name`` if it is a record."""
        path = Path(dat).expanduser()
        if path.is_file():
            return {'': path}, None
        if path.is_dir():
            files, key = folder_files(path, ('*.dat', '*.xml')), None
        else:
            record = self.records.get(dat)
            files, key = DatRoot(self.paths.dat_root).files(record.placement), record.key
        if not files:
            msg = f'{dat} has no DAT files'
            raise QueryError(msg)
        return files, key

    # ------------------------------------------------------------------ problems, places

    def examine(self, seed: str | None = None, *, backups: bool = False) -> Iterator[Problem]:
        """Yield what is wrong in the seeds, the records and the DatRoot (``backups``: read the kept files too)."""
        return examine(self, seed, backups=backups)

    def move_legacy(self) -> list[tuple[Path, Path]]:
        """Move the files of the default places of 1.x to the XDG folders; return the moves."""
        moves = self.paths.legacy_moves()
        with Store(self.paths.store).locks.store(shared=False):
            for old, new in moves:
                new.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(old, new)
        for name in ('store', 'work'):
            self.__dict__.pop(name, None)
        return moves

    # ------------------------------------------------------------------ reference files

    def update_reference(self, name: Literal['systems', 'mia'], *, target: Path | None = None) -> Path:
        """Download the systems sheet or the MIA list; the old file stays if the new one is not valid."""
        file, key, kind = REFERENCES[name]
        url = self.settings.get('UPDATE_URLS', key)
        if not url:
            msg = f'UPDATE_URLS.{key} is not set'
            raise QueryError(msg)
        try:
            answer = requests.get(url, timeout=self.settings.integer('DOWNLOAD', 'Timeout', 60))
            answer.raise_for_status()
            data = json.loads(answer.content)
        except (requests.RequestException, ValueError) as exc:
            msg = f'{url} can not be read: {exc}'
            raise DatosoError(msg) from exc
        if not isinstance(data, kind) or not data:
            msg = f'{url} is not a {name} file; nothing was changed'
            raise DatosoError(msg)
        target = target or self.paths.reference_target(file)
        with Store(self.paths.store).locks.store(shared=False):
            write_atomic(target, answer.content.decode('utf-8'))
        self.__dict__.pop('work', None)
        return target
