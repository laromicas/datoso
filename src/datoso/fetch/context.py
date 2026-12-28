"""The ``FetchContext`` core gives to a seed's ``fetch`` (O9 i); the interface is in ``datoso.seed.fetch``."""
from __future__ import annotations

import hashlib
import logging
import shutil
import zipfile
import zlib
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from datoso.errors import SeedFetchError
from datoso.fetch.download import Downloader, FetchProgress, base_name, downloaded
from datoso.fetch.kept import KeptFiles, Published
from datoso.fetch.staging import Coverage, Origin, Staging, clean_folder, file_sha1

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from datoso.seed.api import SeedSettings


class Context:
    """One fetch: everything goes into the staging folder."""

    def __init__(self, seed: str, settings: SeedSettings, staging: Staging, downloader: Downloader, *,  # noqa: PLR0913
                 kept: KeptFiles | None = None, made: dict | None = None, redownload: bool = False,
                 confirm: Callable[[str, bool], bool] | None = None) -> None:
        """Use a ``staging`` that has begun.

        ``kept``: the files of the backup mode ``files``; ``made``: its last snapshot, if ``dats/`` is still that one;
        ``redownload``: download everything, whatever is kept; ``confirm`` asks the user (``None``: nobody is there).
        """
        self.settings, self.staging, self.downloader = settings, staging, downloader
        self.work = staging.work
        self.log = logging.getLogger(f'datoso_seed_{seed}')
        self.coverage = Coverage()
        self.kept, self.made, self.redownload, self.answer = kept, made, redownload, confirm
        self.origins: dict[str, Origin] = {}  # by path in the download
        self.published: dict[Path, Published] = {}

    def _inside(self, folder: str) -> Path:
        path = self.staging.new / clean_folder(folder)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def workers(self) -> int:
        """See ``FetchContext.workers``."""
        return max(1, self.settings.settings.integer('DOWNLOAD', 'Workers', 10, seed=self.settings.seed))

    def read(self, url: str) -> bytes:
        """See ``FetchContext.read``."""
        return self.downloader.read(url)

    def download(self, url: str, name: str | None = None, *, into: str | None = None, group: str = '') -> Path:
        """See ``FetchContext.download``."""
        if self.kept is None:
            return self.downloader.get(url, self.work if into is None else self._inside(into), name)
        group = clean_folder(group)
        path = None if self.redownload else self._reuse(url, name, group)
        if path is None:
            path = self.downloader.get(url, self.work / 'files' / group, name)
            self.published[path] = Published(f'{group}/{path.name}'.lstrip('/'), url, self.downloader.answers.get(url))
        if into is None:
            return path
        target = self._inside(into) / path.name
        shutil.copyfile(path, target)
        self._from(target, path, None, file_sha1(target))
        return target

    def _reuse(self, url: str, name: str | None, group: str) -> Path | None:
        """Return the kept file of ``url`` if the site has not changed it."""
        name = name or base_name(unquote(urlsplit(url).path))
        found = self.kept.find(url, f'{group}/{name}'.lstrip('/') if name else None)
        if found is None:
            return None
        path, place, before = found
        now = self.downloader.state(url)
        if not now.same_as(before):
            return None
        self.log.debug('Not changed, the kept file is used: %s', place)
        self.published[path] = Published(place, url, now)
        self.downloader.report(downloaded(path, 'Not changed'))
        return path

    def unchanged(self, files: Iterable[Path], folder: str) -> bool:
        """See ``FetchContext.unchanged``."""
        folder = clean_folder(folder)
        if self.kept is None or self.made is None or self.redownload:
            return False
        places = {self.published[path].place if path in self.published and path.is_relative_to(self.kept.folder)
                  else None for path in map(Path, files)}
        inside = {name: entry['in'] for name, entry in self.made['files'].items()
                  if not folder or name.startswith(f'{folder}/')}
        if not inside or not places <= set(self.made['kept']) or not set(inside.values()) <= places:
            return False
        if not all((self.staging.current / name).is_file() for name in inside):
            return False
        self.log.debug('%s: nothing new', folder or 'fetch')
        self.coverage.same.add(folder)
        return True

    def _from(self, target: Path, archive: Path, member: str | None, sha1: str) -> None:
        self.origins[target.relative_to(self.staging.new).as_posix()] = Origin(archive, member, sha1)

    def extract(self, archive: Path, into: str = '', members: Callable[[str], bool] | Iterable[str] | None = None,
                *, strip: str = '') -> list[Path]:
        """See ``FetchContext.extract``."""
        archive = Path(archive)
        if self.kept and archive not in self.published and archive.is_relative_to(self.work):
            self.published[archive] = Published(archive.name)  # downloaded in the seed's own way
        target, temporary = self._inside(into), self.work / f'extract-{uuid4().hex}'
        prefix = f'{clean_folder(strip)}/' if strip else ''
        accept = members if callable(members) else (lambda name, names=set(members): name in names) \
            if members is not None else (lambda _name: True)
        names: dict[str, tuple[str, str]] = {}  # name: (member, SHA-1)
        try:
            with zipfile.ZipFile(archive) as opened:
                members_of = opened.infolist()
                for number, info in enumerate(members_of):
                    self._extracting(archive, number, len(members_of))
                    name = info.filename.replace('\\', '/')
                    if info.is_dir() or not name.startswith(prefix) or not accept(name.removeprefix(prefix)):
                        continue
                    name = clean_folder(name.removeprefix(prefix))
                    part = temporary / name
                    part.parent.mkdir(parents=True, exist_ok=True)
                    digest = hashlib.sha1()  # noqa: S324 - an identity, not security
                    with opened.open(info) as source, part.open('wb') as file:
                        while data := source.read(1024 * 1024):
                            digest.update(data)
                            file.write(data)
                    names[name] = (info.filename, digest.hexdigest())
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, NotImplementedError, RuntimeError) as exc:
            msg = f'{Path(archive).name} cannot be extracted: {exc}'
            raise SeedFetchError(msg) from exc
        finally:
            self._extracting(archive, 1, 1)
        if not names:
            msg = f'{Path(archive).name} has no file to extract{f" in {strip}" if strip else ""}'
            raise SeedFetchError(msg)
        for name, (member, sha1) in names.items():
            self._from(_move(temporary / name, target / name), archive, member, sha1)
        return [target / name for name in names]

    def _extracting(self, archive: Path, done: int, total: int) -> None:
        self.downloader.report(FetchProgress(archive.name, done, total, finished=done == total, state='Extracting'))

    def folder(self, name: str = '') -> Path:
        """See ``FetchContext.folder``."""
        return self._inside(name)

    def permanent(self, name: str) -> Path:
        """See ``FetchContext.permanent``."""
        path = self.staging.current.parent / clean_folder(name)
        own = self.staging.current, self.staging.new, self.staging.old, self.work, path.parent / 'backup'
        if path in (self.staging.current.parent, *own) or path.parent != self.staging.current.parent:
            msg = f'{name!r} can not be a permanent folder'
            raise SeedFetchError(msg)
        path.mkdir(exist_ok=True)
        return path

    def keep(self, path: Path, into: str = '') -> Path:
        """See ``FetchContext.keep``."""
        path, target = Path(path), self._inside(into) / Path(path).name
        if path in self.published:  # the backup needs it too
            shutil.copyfile(path, target)
            self._from(target, path, None, file_sha1(target))
            return target
        return _move(path, target)

    def covered(self, folder: str, names: Iterable[str] | None = None) -> None:
        """See ``FetchContext.covered``."""
        if self.coverage.folders is None:
            self.coverage.folders = {}
        self.coverage.folders[clean_folder(folder)] = None if names is None else sorted(names)

    def failed(self, folder: str, error: BaseException | str, *, keep_new: bool = False) -> None:
        """See ``FetchContext.failed``."""
        folder = clean_folder(folder)
        self.log.debug('%s: %s', folder or 'fetch', error)  # the end of the fetch shows it
        before = self.coverage.failed.get(folder)
        if keep_new and (before is None or folder in self.coverage.partial):
            self.coverage.partial.add(folder)
        else:
            self.coverage.partial.discard(folder)
        self.coverage.failed[folder] = f'{before}; {error}' if before else str(error)

    def confirm(self, question: str, *, default: bool = True) -> bool:
        """See ``FetchContext.confirm``."""
        return self.answer(question, default) if self.answer else default

    def progress(self, label: str, done: int, total: int | None = None, *, size: bool = False) -> None:
        """See ``FetchContext.progress``."""
        self.downloader.report(FetchProgress(label, done, total, size, total is not None and done >= total))


def _move(origin: Path, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    shutil.move(origin, target)
    return target
