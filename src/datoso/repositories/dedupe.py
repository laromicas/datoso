"""Dedupe module."""
import logging
from pathlib import Path

from datoso.configuration import config
from datoso.database.models.dat import Dat, parents_of
from datoso.repositories.dat_file import ClrMameProDatFile, DatFile
from datoso.repositories.marker import mark_deduped

logger = logging.getLogger(__name__)

MAX_LISTED = 10


class DatDedupe:
    """Dat Dedupe class."""

    _datdb: Dat
    _datfile: DatFile
    _file: str | Path
    datfiles: list[DatFile]

    @property
    def datdb(self) -> Dat:
        """Return the dat database."""
        return self._db

    @datdb.setter
    def datdb(self, value: Dat) -> None:
        """Set the dat database."""
        self._db = value

    @property
    def datfile(self) -> DatFile:
        """Return the dat file."""
        return self._datfile

    @datfile.setter
    def datfile(self, value: DatFile) -> None:
        """Set the dat file."""
        self._datfile = value

    @property
    def file(self) -> str | Path:
        """Return the file."""
        return self._file

    @file.setter
    def file(self, value: str | Path) -> None:
        """Set the file."""
        self._file = value


def parent_label(parent: object) -> str | None:
    """Return how the marker names a parent: ``seed:name`` for a DAT in the database, else what was given."""
    if parent is None:
        return None
    if isinstance(parent, Dat):
        return f'{parent.seed}:{parent.name}'
    return str(getattr(parent, 'file', parent))


def as_parents(parent: object) -> list:
    """Return the parents given to Dedupe as a list (one value, a list, or a pre-2.0 string field)."""
    if isinstance(parent, list | tuple):
        return [item for item in parent if item]
    return parents_of(parent) if isinstance(parent, str) else ([parent] if parent else [])


class Dedupe:
    """Merge two dat files."""

    child: DatDedupe
    parent: DatDedupe | None

    def __init__(self, child: str | Dat | DatFile, parent: str | Dat | DatFile | list | None = None, *,
                 crc_only: bool | None = None) -> None:
        """Initialize Dedupe against one parent or several (a list).

        ``crc_only`` (default ``PROCESS.DedupeCrcOnly``) also removes CRC32 + size only matches.
        """
        self.crc_only = config.getboolean('PROCESS', 'DedupeCrcOnly', fallback=False) if crc_only is None else crc_only
        self.child = DatDedupe()
        parents = as_parents(parent)
        self.parent = DatDedupe() if parents else None

        def load_metadata(var: str | Dat | DatFile, obj: DatDedupe) -> None:
            if isinstance(var, str):
                if ':' in var:
                    seed, name = var.split(':', 1)
                    obj.datdb = Dat(name=name, seed=seed)
                    obj.datdb.load()
                    var = obj.datdb
                elif var.endswith(('.dat', '.xml')) or Path(var).is_dir():
                    obj.file = var
                else:
                    msg = 'Invalid dat file'
                    raise LookupError(msg)
            if isinstance(var, Dat):
                obj.datdb = var
                obj.file = getattr(var, 'new_file', None) or var.file
            obj.datfiles = [var] if isinstance(var, DatFile) else \
                [self.get_dat_file(file) for file in self.dats_in(obj.file)]
            obj.datfile = obj.datfiles[0] if obj.datfiles else None

        load_metadata(child, self.child)
        datfiles = []
        for one in parents:  # every parent's DAT files: the child is merged against all of them
            loaded = DatDedupe()
            load_metadata(one, loaded)
            datfiles.extend(loaded.datfiles)
            self.parent = self.parent if getattr(self.parent, 'datfiles', None) else loaded
        if parents:
            self.parent.datfiles = datfiles
            self.parent.datfile = datfiles[0] if datfiles else None
        self.parent_label = ' | '.join(parent_label(one) for one in parents) or None

    @staticmethod
    def dats_in(file: str | Path) -> list[Path]:
        """Every .dat/.xml under a directory DAT (recursively), or just the file itself."""
        if not Path(file).is_dir():
            return [Path(file)]
        return sorted(path for path in Path(file).rglob('*')
                      if path.is_file() and path.suffix.lower() in ('.dat', '.xml'))

    def get_dat_file(self, file: str | Path) -> DatFile:
        """Return a DatFile from a file."""
        try:
            dat = DatFile.from_file(file=file)
            if isinstance(dat, ClrMameProDatFile):
                dat.load(load_games=True)
            else:
                dat.load(load_games=True)
        except Exception as e:  # noqa: BLE001
            msg = 'Invalid dat file'
            raise ValueError(msg, e) from None
        return dat

    def dedupe(self) -> int:
        """Dedupe each child DAT (against every parent DAT, if any); return the ROMs removed."""
        for datfile in self.child.datfiles:
            if self.parent:
                for parent in self.parent.datfiles:
                    datfile.merge_with(parent, crc_only=self.crc_only)
            else:
                datfile.dedupe()
        merged = sum(len(datfile.merged_roms or []) for datfile in self.child.datfiles)
        for datfile in self.child.datfiles:
            if datfile.merged_roms:  # only a DAT whose roms were removed gets (or updates) its marker
                mark_deduped(datfile, automerged=self.parent is None, parent=self.parent_label)
        logger.info('Deduped %i roms', merged)
        self.warn_crc_only()
        return merged

    def warn_crc_only(self) -> None:
        """Warn about roms that match the parent only by CRC32 + size (different files can share them)."""
        for datfile in self.child.datfiles:
            roms = getattr(datfile, 'crc_only_roms', None) or []
            if not roms:
                continue
            names = ', '.join(str(rom.get('name')) for rom in roms[:MAX_LISTED])
            more = f' and {len(roms) - MAX_LISTED} more' if len(roms) > MAX_LISTED else ''
            action = 'removed' if self.crc_only else \
                'kept (use deduper --crc-only or PROCESS.DedupeCrcOnly=true to remove them)'
            logger.warning('%s: %i roms match the parent only by CRC32 + size (no SHA1/MD5 to confirm; '
                           'different files can share them), %s: %s%s',
                           datfile.name or datfile.file, len(roms), action, names, more)

    def save(self, file: str | Path | None = None) -> None:
        """Save the dat file; for a directory DAT, every DAT that changed (in place)."""
        if len(self.child.datfiles) == 1:
            datfile = self.child.datfile
            if file and len(datfile.merged_roms) > 0:
                datfile.file = file
            datfile.save()
            return
        if file:
            msg = 'An output file only works with a single DAT, not a directory of DATs'
            raise ValueError(msg)
        for datfile in self.child.datfiles:
            if datfile.merged_roms:
                datfile.save()
