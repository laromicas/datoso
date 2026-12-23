"""The ``FetchContext`` core gives to a seed's ``fetch`` (O9 i); the interface is in ``datoso.seed.fetch``."""
from __future__ import annotations

import logging
import shutil
import zipfile
import zlib
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from datoso.errors import SeedFetchError
from datoso.fetch.download import Downloader, FetchProgress
from datoso.fetch.staging import Coverage, Staging, clean_folder

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from datoso.seed.api import SeedSettings


class Context:
    """One fetch: everything goes into the staging folder."""

    def __init__(self, seed: str, settings: SeedSettings, staging: Staging, downloader: Downloader) -> None:
        """Use a ``staging`` that has begun."""
        self.settings, self.staging, self.downloader = settings, staging, downloader
        self.work = staging.work
        self.log = logging.getLogger(f'datoso_seed_{seed}')
        self.coverage = Coverage()

    def _inside(self, folder: str) -> Path:
        path = self.staging.new / clean_folder(folder)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def download(self, url: str, name: str | None = None, *, into: str | None = None) -> Path:
        """See ``FetchContext.download``."""
        return self.downloader.get(url, self.work if into is None else self._inside(into), name)

    def extract(self, archive: Path, into: str = '', members: Callable[[str], bool] | Iterable[str] | None = None,
                *, strip: str = '') -> list[Path]:
        """See ``FetchContext.extract``."""
        target, temporary = self._inside(into), self.work / f'extract-{uuid4().hex}'
        prefix = f'{clean_folder(strip)}/' if strip else ''
        accept = members if callable(members) else (lambda name, names=set(members): name in names) \
            if members is not None else (lambda _name: True)
        names = []
        try:
            with zipfile.ZipFile(archive) as opened:
                for info in opened.infolist():
                    name = info.filename.replace('\\', '/')
                    if info.is_dir() or not name.startswith(prefix) or not accept(name.removeprefix(prefix)):
                        continue
                    name = clean_folder(name.removeprefix(prefix))
                    part = temporary / name
                    part.parent.mkdir(parents=True, exist_ok=True)
                    with opened.open(info) as source, part.open('wb') as file:
                        shutil.copyfileobj(source, file)
                    names.append(name)
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, NotImplementedError, RuntimeError) as exc:
            msg = f'{Path(archive).name} cannot be extracted: {exc}'
            raise SeedFetchError(msg) from exc
        if not names:
            msg = f'{Path(archive).name} has no file to extract{f" in {strip}" if strip else ""}'
            raise SeedFetchError(msg)
        return [_move(temporary / name, target / name) for name in dict.fromkeys(names)]

    def folder(self, name: str = '') -> Path:
        """See ``FetchContext.folder``."""
        return self._inside(name)

    def keep(self, path: Path, into: str = '') -> Path:
        """See ``FetchContext.keep``."""
        path = Path(path)
        return _move(path, self._inside(into) / path.name)

    def covered(self, folder: str, names: Iterable[str] | None = None) -> None:
        """See ``FetchContext.covered``."""
        if self.coverage.folders is None:
            self.coverage.folders = {}
        self.coverage.folders[clean_folder(folder)] = None if names is None else sorted(names)

    def failed(self, folder: str, error: BaseException | str) -> None:
        """See ``FetchContext.failed``."""
        folder = clean_folder(folder)
        self.log.error('%s: %s', folder or 'fetch', error)
        before = self.coverage.failed.get(folder)
        self.coverage.failed[folder] = f'{before}; {error}' if before else str(error)

    def progress(self, label: str, done: int, total: int | None = None) -> None:
        """See ``FetchContext.progress``."""
        self.downloader.report(FetchProgress(label, done, total, finished=total is not None and done >= total))


def _move(origin: Path, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    shutil.move(origin, target)
    return target
