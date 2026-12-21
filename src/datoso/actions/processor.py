"""Process actions."""
from abc import ABC, abstractmethod
from collections.abc import Iterator
from pathlib import Path

from datoso.configuration import config, logger
from datoso.database.models.dat import Dat, parents_of
from datoso.errors import SeedProcessError, report
from datoso.helpers import compare_dates
from datoso.helpers.file_utils import copy_path, get_ext, remove_path
from datoso.mias.mia import mark_mias
from datoso.repositories.dat_file import DatFile
from datoso.repositories.dedupe import Dedupe


class Processor:
    """Process actions."""

    _file_dat = None
    _database_dat = None
    _pending_removal = None
    actions: list = None
    seed = None
    file = None

    def __init__(self, **kwargs) -> None:  # noqa: ANN003
        """Initialize the processor."""
        self._file_data = None
        self.__dict__.update(kwargs)
        if not self.actions:
            self.actions = []

    def process(self) -> Iterator[str]:
        """Process actions."""
        for action in self.actions:
            try:
                action_class = globals()[
                    action['action']](
                        file=self.file, seed=self.seed, previous=self._file_data,
                        _file_dat=self._file_dat, _database_dat=self._database_dat,
                        _pending_removal=self._pending_removal, **action)
                status = action_class.process()
            except Exception as exc:  # noqa: BLE001
                report(exc, f'{Path(str(self.file)).name} ({action["action"]})')
                yield 'Error'
                return
            yield status
            self._file_dat = action_class.file_dat
            self._database_dat = action_class.database_dat
            self._pending_removal = action_class._pending_removal  # noqa: SLF001
            if action_class.stop:
                break


class Process(ABC):
    """Process Base class."""

    _file_dat = None
    _database_dat = None
    _pending_removal = None  # the old DatRoot file DeleteOld replaces: Copy removes it after a good copy
    status = None
    stop = False

    def __init__(self, **kwargs) -> None:  # noqa: ANN003
        """Initialize the process."""
        self.__dict__.update(kwargs)

    @abstractmethod
    def process(self) -> str:
        """Process."""

    def load_file_dat(self) -> dict:
        """Load file."""
        if getattr(self, '_factory', None) and self._factory:
            self._class = self._factory(self.file)
        self._file_dat = self._class(file=self.file, seed=self.seed)
        self._file_dat.load()
        return self._file_dat

    @property
    def file_data(self) -> dict:
        """Get file data."""
        return self.file_dat.dict() if self.file_dat else {}

    @property
    def file_dat(self) -> DatFile:
        """Get file dat."""
        return self._file_dat if self._file_dat else self.load_file_dat()

    def load_database_dat(self) -> Dat:
        """Load database data."""
        self._database_dat = Dat(**self.file_data)
        self._database_dat.load()
        return self._database_dat

    @property
    def database_data(self) -> dict:
        """Get database data."""
        return self.database_dat.to_dict() if self.database_dat else {}

    @property
    def database_dat(self) -> Dat:
        """Get database dat."""
        return self._database_dat if self._database_dat else self.load_database_dat()

    @database_dat.setter
    def database_dat(self, value: Dat | None) -> None:
        self._database_dat = value

    def stored_is_newer(self) -> bool:
        """Tell whether the placed DAT is newer than this file (then it is skipped); the seed's DAT class may decide."""
        decide = getattr(self.file_dat, 'stored_is_newer', None)
        if callable(decide):
            return decide(self.database_dat.date)
        return compare_dates(self.database_dat.date, self.file_dat.date)

    def overwrite(self) -> bool:
        """Copy even an unchanged DAT: PROCESS.Overwrite, or the DAT is marked for reprocessing."""
        return config.getboolean('PROCESS', 'Overwrite', fallback=False) \
            or bool(getattr(self.database_dat, 'reprocess', None))


class LoadDatFile(Process):
    """Load a dat file."""

    def process(self) -> str:
        """Load a dat file."""
        # If there is a factory method, use it to create the class
        if getattr(self, '_factory', None) and self._factory:
            self._class = self._factory(self.file)

        try:
            if not self._file_dat:
                self.load_file_dat()
            if not self._database_dat:
                self.load_database_dat()
        except Exception as e:  # noqa: BLE001
            self.status = 'Error'
            report(e, Path(str(self.file)).name)
            return 'Error'
        return 'Loaded'


def dat_destination(process: Process) -> Path:
    """Where a DAT goes: ``<DatPath>/<path>/<file name>`` (a DAT file) or ``…/<path>/<DAT name>`` (a DAT folder).

    A DAT folder with ``copy_contents`` puts its contents straight into ``<path>``, which then must end with a suffix:
    that folder is deleted when the DAT is replaced, so it must be the DAT's own.
    """
    static_path = process.database_dat.static_path if process.database_dat else None
    path = process.file_dat.path if process.file_dat.path is not None else static_path
    if path.startswith(('/', '~')):
        return Path(path).expanduser()
    if get_ext(process.file_dat.file) in ('.dat', '.xml'):
        return Path(process.folder) / path / process.file_dat.file.name
    if getattr(process.file_dat, 'copy_contents', False):
        if not process.file_dat.get_suffix():
            msg = (f'{process.file_dat.name} copies its contents into its path ({path}), which needs a suffix in the '
                   'systems data (its own folder, deleted when the DAT is replaced)')
            raise SeedProcessError(msg)
        return Path(process.folder) / path
    return Path(process.folder) / path / process.file_dat.name


class DeleteOld(Process):
    """Delete old dat file."""

    def destination(self) -> Path:
        """Parse path."""
        if not getattr(self, 'folder', None):
            static_path = self.database_dat.static_path if self.database_dat else None
            path = self.file_dat.path if self.file_dat.path is not None else static_path
            if not path.startswith(('/', '~')):
                return None
        return dat_destination(self)

    def process(self) -> str:
        """Delete old dat file."""
        try:
            if self.database_data and self.database_data.get('date', None) and self.file_data.get('date', None) \
                and self.stored_is_newer():
                self.stop = True
                return 'No Action Taken, Newer Found'
        except ValueError as e:
            logger.exception(e, self.database_dat.date, self.file_dat.date)
            return 'Error'

        if not self.database_data.get('new_file', None):
            return 'New'

        if getattr(self, 'folder', None) and (self.database_data.get('date') or self.database_data.get('version')):
            old_file = Path(self.database_data.get('new_file', '') or '')
            new_file = self.destination()
            if old_file == new_file \
                and self.database_data.get('date', None) == self.file_data.get('date', None) \
                and self.database_data.get('version', None) == self.file_data.get('version', None) \
                and not self.overwrite() \
                and self.database_dat.is_enabled():
                return 'Exists'

        if not self.database_dat.is_enabled():
            remove_path(Path(self.database_dat.new_file), remove_empty_parent=True)
            self.stop = True
            self.database_dat.new_file = None
            self.database_dat.save()
            self.database_dat.flush()
            return 'Disabled'
        self._pending_removal = Path(self.database_dat.new_file)  # removed by Copy, after the new copy succeeds
        return 'Deleted'


class Copy(Process):
    """Copy files."""

    def destination(self) -> Path:
        """Parse path."""
        return dat_destination(self)

    def process(self) -> str:
        """Copy files."""
        result = None
        origin = self.file if self.file else None
        destination = self.destination()
        if not self.database_dat:
            copy_path(origin, destination)
            return 'Copied'
        if not self.database_dat.is_enabled():
            self.file_dat.new_file = None
            return 'Ignored'
        old_file = Path(self.database_data.get('new_file', '') or '')
        new_file = destination

        if old_file == new_file and destination.exists() \
            and not self.overwrite() and self._pending_removal is None:
            self.stop = True
            return 'Exists'

        result = self.change(old_file, new_file)

        try:
            if self.database_data \
                and self.database_data.get('date', None) \
                and self.file_data.get('date', None) \
                and self.stored_is_newer():
                return 'No Action Taken, Newer Found'

            self.database_dat.new_file = destination
            copy_path(origin, destination)
        except ValueError:
            pass
        else:
            self.remove_replaced(destination)
        return result

    def change(self, old_file: Path, new_file: Path) -> str:
        """Name the change the copy makes: Created, Updated or Overwritten."""
        if old_file.name == '':
            return 'Created'
        if old_file != new_file:
            return 'Updated'
        if self.overwrite():
            return 'Overwritten'
        if not new_file.exists() or self._pending_removal is not None:
            return 'Updated'
        msg = 'Unknown state'
        raise TypeError(msg)

    def remove_replaced(self, destination: Path) -> None:
        """Remove the old DatRoot file that DeleteOld scheduled, now that the new copy is in place."""
        old, self._pending_removal = self._pending_removal, None
        if old is not None and Path(old) != Path(destination):
            remove_path(old, remove_empty_parent=True)


class SaveToDatabase(Process):
    """Save process to database."""

    def process(self) -> str:
        """Save process to database."""
        try:
            data_to_save = {**self.database_data, **self.file_data}
            if isinstance(data_to_save.get('parent'), str):
                data_to_save['parent'] = parents_of(data_to_save['parent'])  # pre-2.0 single parent: now a list
            if data_to_save.get('reprocess'):
                data_to_save['reprocess'] = False  # done: it was copied again (an upsert keeps omitted keys)
            instance = Dat(**data_to_save)
            instance.save()
            instance.flush()
            self._database_dat = instance
        except Exception as e:  # noqa: BLE001
            report(e, Path(str(self.file)).name)
            return 'Error'
        else:
            return 'Saved'


class MarkMias(Process):
    """Mark missing in action."""

    def process(self) -> str:
        """Mark missing in action."""
        if not config.getboolean('PROCESS', 'ProcessMissingInAction', fallback=False):
            return 'Skipped'
        mark_mias(dat_file=self.database_dat.new_file)
        return 'Marked'


class AutoMerge(Process):
    """Save process to database."""

    child_db = None

    def process(self) -> str:
        """Save process to database."""
        if getattr(self.database_dat, 'automerge', None):
            merged = Dedupe(self.database_dat)
        else:
            return 'Skipped'
        if merged.dedupe() > 0:
            merged.save()
            return 'Automerged'
        return 'Skipped'


class Deduplicate(Process):
    """Save process to database."""

    def process(self) -> str:
        """Save process to database."""
        if parents := parents_of(getattr(self.database_dat, 'parent', None)):
            merged = Dedupe(self.database_dat, parents)
        else:
            return 'Skipped'
        if merged.dedupe() > 0:
            merged.save()
            return 'Deduped'
        return 'Skipped'



if __name__ == '__main__':
    procesor = Processor()
    procesor.process()
