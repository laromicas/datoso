"""Import the DATs that are in the DatRoot into the store (O10 ii): records are written, files never move."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from datoso.dats import DatReadError, detect_format, read_header
from datoso.domain.rules import matches
from datoso.errors import SeedProcessError
from datoso.pipeline.datroot import DatRoot
from datoso.pipeline.planner import Planner
from datoso.pipeline.sources import SUFFIXES, Found, folder_files, hash_files, is_fix_dat

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping
    from pathlib import Path

    from datoso.pipeline.planner import Workspace
    from datoso.seed.api import SeedDefinition, Source
    from datoso.store.records import Location, Record

logger = logging.getLogger(__name__)
NOT_PLACED = ('disabled', 'owned_by')  # datoso has no file for them: one in the DatRoot is the user's


@dataclass(frozen=True)
class Imported:
    """What was done with one DAT of the DatRoot."""

    place: str
    result: str  # imported, known, unknown (no rule matches), skipped (not a DAT, or a disabled record), error
    key: str | None = None  # seed:name
    reason: str = ''


def import_datroot(
    definitions: Iterable[SeedDefinition], work: Workspace, *, ignore: Iterable[str] = (), dry_run: bool = False,
    on_result: Callable[[Imported], None] | None = None,
) -> list[Imported]:
    """Import every DAT of the DatRoot that has no record; ``ignore``: skip the paths with one of these texts."""
    results = []
    with work.store.locks.store(shared=dry_run):
        work.store.load()
        importer = Importer(definitions, work, dry_run=dry_run)
        for result in importer.run(tuple(ignore)):
            results.append(result)
            if on_result:
                on_result(result)
        for one in sorted(importer.unused):
            logger.warning('--ignore %s: no DAT has this text in its path (upper and lower case are different)', one)
    return results


class Importer:
    """Finds the seed of each DAT and makes its record."""

    def __init__(self, definitions: Iterable[SeedDefinition], work: Workspace, *, dry_run: bool) -> None:
        """Take the rules of every seed, the highest priority first."""
        self.work, self.store, self.dry_run = work, work.store, dry_run
        self.datroot = DatRoot(work.dat_root)
        self.planners = {definition.name: Planner(definition, work) for definition in definitions}
        rules = [(rule, planner) for planner in self.planners.values() for rule in planner.definition.rules]
        self.rules = sorted(rules, key=lambda pair: pair[0].get('priority', 50), reverse=True)
        self.placed = {path for record in self.store.records()
                       if record.status == 'enabled' and (path := self.datroot.path(record.placement))}

    def run(self, ignore: tuple[str, ...]) -> Iterator[Imported]:
        """Import each DAT file, or the folder DAT it is in."""
        pattern = self.work.settings.get('IMPORT', 'IgnoreRegEx')
        self.unused = set(ignore)
        folders: set[Path] = set()  # folder DATs of this import
        for path in sorted(self.work.dat_root.rglob('*')):
            text = str(path)
            if not path.is_file() or path.suffix.lower() not in SUFFIXES or is_fix_dat(path) \
                    or self._ignored(text, ignore) \
                    or (pattern and re.match(pattern, text)) or not folders.isdisjoint(path.parents):
                continue
            if known := next((one for one in (path, *path.parents) if one in self.placed), None):
                if known != path:
                    folders.add(known)
                yield Imported(str(known), 'known')
                continue
            try:
                result, root = self._import(path)
            except Exception as exc:  # noqa: BLE001 - one DAT never stops the import
                known_error = isinstance(exc, SeedProcessError | DatReadError)
                yield Imported(text, 'error', reason=str(exc) if known_error else f'{type(exc).__name__}: {exc}')
                continue
            if root != path:
                folders.add(root)
            yield result

    def _ignored(self, text: str, ignore: tuple[str, ...]) -> bool:
        found = {one for one in ignore if one in text}
        self.unused -= found
        return bool(found)

    def _import(self, path: Path) -> tuple[Imported, Path]:
        if detect_format(path) is None:
            return Imported(str(path), 'skipped', reason='not a DAT'), path
        header = read_header(path).fields
        rule, planner = next(((rule, planner) for rule, planner in self.rules if matches(rule, header)), (None, None))
        if rule is None or planner is None:
            return Imported(str(path), 'unknown', reason='no seed rule matches'), path
        found = self._found(path, self._source(planner, rule), rule)
        place = self.datroot.location(found.path)
        if found.source.recursive:
            found = self._in_folder(found, planner, place)
        original = self.datroot.originals(place)
        record = self._placed_here(planner.record(
            planner.name(found), hash_files(original) if original else None, target=place), found, place)
        other = self.store.get(record.seed, record.name)
        if other and other.status in NOT_PLACED:
            return Imported(str(found.path), 'skipped', record.key, f'its record is {other.status}'), found.path
        if other and (taken := self.datroot.path(other.placement)) and taken.exists():
            if taken.samefile(found.path):  # the disk ignores case, and the folder has another one
                return Imported(str(found.path), 'known', record.key), found.path
            return Imported(str(found.path), 'error', record.key, f'the record has another file: {taken}'), found.path
        if not self.dry_run:
            self.store.save(record)
        self.placed.add(found.path)
        return Imported(str(found.path), 'imported', record.key), found.path

    @staticmethod
    def _source(planner: Planner, rule: Mapping[str, Any]) -> Source:
        sources = planner.definition.sources_for(planner.context.settings)
        folder = rule.get('source')
        source = next((one for one in sources if folder is None or one.folder == folder), None)
        if source is None:
            msg = f'{planner.seed}: the import rule {rule.get("name", "")!r} has no source {folder!r}'
            raise SeedProcessError(msg)
        return source

    def _found(self, path: Path, source: Source, rule: Mapping[str, Any]) -> Found:
        if source.kind == 'file':
            return Found(source, path, {'': path})
        root = rule['root'](path) if 'root' in rule else path.parent
        if root == self.work.dat_root or not root.is_relative_to(self.work.dat_root):
            msg = f'{path.name} is in no folder of its own'
            raise SeedProcessError(msg)
        return Found(source, root, folder_files(root, source.folder_files))

    @staticmethod
    def _in_folder(found: Found, planner: Planner, place: Location) -> Found:
        """Return the DAT with the folder of its source that gives the place where it is, if there is one."""
        parts = PurePosixPath(place.path or '').parts
        for start in range(len(parts), -1, -1):
            one = replace(found, folder='/'.join(parts[start:]))
            if planner.record(planner.name(one), None, target=place).calculated.path == place.path:
                return one
        return found

    @staticmethod
    def _placed_here(record: Record, found: Found, place: Location) -> Record:
        """Put the record where the DAT is; a calculated path that differs is kept in ``settings.path``."""
        settings, calculated = replace(record.settings), record.calculated
        if found.source.copy_contents:
            if calculated.path != (path := f'{place.path}/{place.file}'):
                settings.path = path
        else:
            if calculated.path != place.path:
                settings.path = place.path
            if found.is_folder and calculated.file != place.file:
                settings.file = place.file
        source = replace(record.source, file=None)
        return replace(record, settings=settings, source=source, placement=replace(place))
