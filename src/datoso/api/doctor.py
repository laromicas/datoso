"""Look for problems in the seeds, the records and the DatRoot; nothing is changed."""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from typing import TYPE_CHECKING

from datoso.api.errors import SeedLoadError
from datoso.domain.resolve import DISCS
from datoso.errors import SeedError
from datoso.fetch.kept import KeptFiles
from datoso.pipeline.datroot import BAK, DatRoot
from datoso.seed import SeedSettings
from datoso.seed.check import definition_problems

if TYPE_CHECKING:
    from collections.abc import Iterator

    from datoso.api.app import Datoso

NO_ROMS = ('ExtraDiscs', 'UnofficialDiscs', 'Lost Level', 'Translated-English')  # folders that are not roms (O22)


@dataclass(frozen=True)
class Problem:
    """Something to look at; ``error``: it does not work like this."""

    text: str
    seed: str | None = None
    error: bool = False


def examine(app: Datoso, seed: str | None = None, *, backups: bool = False) -> Iterator[Problem]:
    """Yield the problems (of one seed); ``backups`` also reads every kept file."""
    for name in [seed] if seed else app.seeds.names():
        yield from _seed(app, name, backups=backups)
    if seed is None:
        yield from _records(app)
        yield from _datroot(app)


def _seed(app: Datoso, name: str, *, backups: bool) -> Iterator[Problem]:
    try:
        definition = app.seeds.load(name)
    except SeedLoadError as exc:
        yield Problem(str(exc), name, error=True)
        return
    for text in definition_problems(definition, app.settings):
        yield Problem(text, name, error=True)
    for program in definition.programs:
        if not shutil.which(app.settings.get(name, f'{program}_path') or program):
            yield Problem(f'the program {program} is not installed', name, error=True)
    if backups:
        try:
            kept = KeptFiles(app.paths.downloads / (definition.folder or name) / 'backup', name)
            for text in kept.check():
                yield Problem(f'backup: {text}', name, error=True)
        except SeedError as exc:
            yield Problem(f'backup: {exc}', name, error=True)
    yield from _discs(app, name)


def _discs(app: Datoso, name: str) -> Iterator[Problem]:
    """Yield the systems that do not follow the rule: a folder ``Discs`` only if the system also has roms (O22)."""
    settings = SeedSettings(app.settings, name)
    if not any(source.discs for source in app.seeds.load(name).sources_for(settings)) \
            or app.settings.boolean('PROCESS', 'AlwaysDiscs', seed=name):
        return
    paths = {record.key: record.calculated.path or '' for record in app.records.all()
             if record.status == 'enabled' and record.placement.file}
    for record in app.records.all(name):
        path = paths.get(record.key)
        if not path or record.settings.path:
            continue
        system = path.removesuffix(f'/{DISCS}')
        roms = [other for key, other in paths.items()
                if not key.startswith(f'{name}:') and (other == system or other.startswith(f'{system}/'))
                and not any(f'/{folder}' in other[len(system):] for folder in NO_ROMS)]
        if path != system and not roms:
            yield Problem(f'{path}: the system has no roms, so the sheet needs no {DISCS}', name)
        elif path == system and roms:
            yield Problem(f'{path}: the system also has roms ({roms[0]}), so the sheet needs {DISCS}', name)


def _records(app: Datoso) -> Iterator[Problem]:
    datroot, installed = DatRoot(app.paths.dat_root), set(app.seeds.names())
    known = {record.key for record in app.records.all()}
    for name in app.store.seeds():
        if name not in installed:
            yield Problem(f'it is not installed, and has {len(app.records.all(name))} records '
                          f'("datoso seed forget {name}" removes them)', name)
    for record in app.records.all():
        path = datroot.path(record.placement)
        if path and not path.exists():
            yield Problem(f'{record.name}: its DAT is not in the DatRoot: {path}', record.seed)
        for parent in record.settings.parent:
            if parent not in known:
                yield Problem(f'{record.name}: there is no DAT {parent}, its parent', record.seed, error=True)
        if record.status == 'owned_by' and record.settings.owner not in known:
            yield Problem(f'{record.name}: there is no DAT {record.settings.owner}, its owner', record.seed, error=True)


def _datroot(app: Datoso) -> Iterator[Problem]:
    """Yield the originals (``.bak``) that belong to no DAT."""
    for path in sorted(app.paths.dat_root.rglob(f'*{BAK}')):
        if path.stem.lower().endswith(('.dat', '.xml')) and not path.with_suffix('').exists():
            yield Problem(f'{path} has no DAT')
