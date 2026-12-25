"""Downloads for the 2.0 fetch (decision 3b): ``requests`` by default; wget, curl or aria2c on request.

Every failure is a ``DownloadError`` and leaves no file. A file appears under its name only when it is complete.
"""
from __future__ import annotations

import contextlib
import itertools
import logging
import shutil
import subprocess
import time
from dataclasses import dataclass
from email.message import Message
from typing import TYPE_CHECKING, Self, TypeVar
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import requests

from datoso import __version__
from datoso.errors import DownloadError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

T = TypeVar('T')

logger = logging.getLogger(__name__)

CHUNK = 256 * 1024
DOWNLOADING = 'Downloading'
MAX_WAIT = 60  # seconds, the longest wait between two tries
RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}
COMMANDS: dict[str, Callable[[str, Path], list[str]]] = {
    'wget': lambda url, file: ['wget', '-nv', '-O', str(file), url],
    'curl': lambda url, file: ['curl', '-fsSL', '-o', str(file), url],
    'aria2c': lambda url, file: ['aria2c', '-q', '-x', '16', '--allow-overwrite=true', '--file-allocation=none',
                                 '-d', str(file.parent), '-o', file.name, url],
}


@dataclass(frozen=True)
class FetchProgress:
    """How far a download, or a step of the seed's own, is."""

    label: str
    done: int
    total: int | None = None
    is_file: bool = False  # done and total are bytes of one file
    finished: bool = False
    state: str = ''  # Downloading, Extracting; at the end Done or Not changed; '': a step of the seed's own


@dataclass(frozen=True)
class SiteFile:
    """What a server says about a file, to know later if it changed."""

    etag: str | None = None
    modified: str | None = None
    size: int | None = None

    @classmethod
    def of(cls, response: requests.Response) -> Self:
        """Read the headers."""
        size = response.headers.get('Content-Length', '')
        return cls(response.headers.get('ETag'), response.headers.get('Last-Modified'),
                   int(size) if size.isdigit() and 'Content-Encoding' not in response.headers else None)

    def same_as(self, before: SiteFile) -> bool:
        """Whether it is still the file ``before`` (its size is the size of the kept file)."""
        if self.size is not None and self.size != before.size:
            return False
        for now, then in ((self.etag, before.etag), (self.modified, before.modified)):
            if now and then:
                return now == then
        return self.size is not None


class _RetryableError(Exception):
    """A try failed in a way that may pass (the network, a busy server)."""

    def __init__(self, reason: object, wait: float | None = None) -> None:
        super().__init__(str(reason))
        self.wait = wait


def header_name(headers: Mapping[str, str]) -> str | None:
    """Return the file name of a ``Content-Disposition`` header, without any folder."""
    value = headers.get('Content-Disposition')
    if not value:
        return None
    with contextlib.suppress(UnicodeError):  # headers are read as latin-1, but servers send UTF-8 names
        value = value.encode('latin-1').decode('utf-8')
    message = Message()
    message['Content-Disposition'] = value
    return base_name(message.get_filename() or '')


def base_name(name: str) -> str | None:
    """Return the last part of a name that may hold folders (of Linux or Windows), or ``None``."""
    name = name.replace('\\', '/').rsplit('/', 1)[-1].strip()
    return None if name in ('', '.', '..') else name


def downloaded(path: Path, state: str) -> FetchProgress:
    """Return the last report of a file: ``Done`` or ``Not changed``."""
    size = path.stat().st_size
    return FetchProgress(path.name, size, size, is_file=True, finished=True, state=state)


class Downloader:
    """One run's downloads: one session (cookies), retries, timeouts. ``get`` may run in several threads."""

    def __init__(self, tool: str = 'requests', *, retries: int = 3, timeout: float = 60, pause: float = 1,
                 report: Callable[[FetchProgress], None] | None = None) -> None:
        """``tool`` is wget, curl, aria2c, or anything else for requests; ``pause`` doubles at each retry."""
        self.tool = tool if tool in COMMANDS else 'requests'
        self.retries, self.timeout, self.pause = retries, timeout, pause
        self.report = report or (lambda _progress: None)
        self.session = requests.Session()
        self.session.headers.update({'User-Agent': f'datoso/{__version__}', 'Accept-Encoding': 'identity'})
        self.answers: dict[str, SiteFile] = {}  # of the files this run downloaded

    def get(self, url: str, folder: Path, name: str | None = None) -> Path:
        """Download ``url`` into ``folder`` and return the file; ``name`` wins over the server's and the URL's."""
        folder.mkdir(parents=True, exist_ok=True)
        partial = folder / f'.{uuid4().hex}.datoso-part'
        try:
            found = self._retry(url, lambda: self._try(url, partial, name))
            if not partial.is_file() or not partial.stat().st_size:
                msg = f'{url}: the file is empty'
                raise DownloadError(msg)
            target = folder / found
            if target.exists():
                logger.warning('Two downloads have the same name, the last one stays: %s', target.name)
            partial.replace(target)
            self.report(downloaded(target, 'Done'))
        except OSError as exc:
            msg = f'{url}: {exc}'
            raise DownloadError(msg) from exc
        finally:
            for leftover in (partial, partial.with_name(f'{partial.name}.aria2')):
                leftover.unlink(missing_ok=True)
        return target

    def read(self, url: str) -> bytes:
        """Return what ``url`` answers."""
        def read() -> bytes:
            with self._open(url) as response:
                try:
                    return response.content
                except requests.RequestException as exc:
                    raise _RetryableError(exc) from exc
        return self._retry(url, read)

    def state(self, url: str) -> SiteFile:
        """Return what the server says about ``url`` now, without its content."""
        def state() -> SiteFile:
            with self._open(url) as response:
                return SiteFile.of(response)
        return self._retry(url, state)

    def _retry(self, url: str, action: Callable[[], T]) -> T:
        """Do ``action``, again after a failure that may pass."""
        if urlsplit(url).scheme not in ('http', 'https'):
            msg = f'{url}: not an http or https address'
            raise DownloadError(msg)
        for attempt in itertools.count():
            try:
                return action()
            except _RetryableError as exc:
                if attempt >= self.retries:
                    msg = f'{url}: {exc}'
                    raise DownloadError(msg) from exc
                wait = min(exc.wait if exc.wait is not None else self.pause * 2 ** attempt, MAX_WAIT)
                logger.info('Download failed, trying again in %.0f s: %s: %s', wait, url, exc)
                time.sleep(wait)
        raise AssertionError  # pragma: no cover - the loop does not end

    def _try(self, url: str, partial: Path, name: str | None) -> str:
        """Download once into ``partial``; return the file name."""
        if self.tool == 'requests':
            return self._requests(url, partial, name)
        if name is None:  # the tools do not say the name in a way that is safe to read
            with self._open(url) as response:
                name = self._name(url, response)
        self._command(url, partial, name)
        return name

    def _open(self, url: str) -> requests.Response:
        try:
            response = self.session.get(url, stream=True, timeout=self.timeout)
        except (requests.ConnectionError, requests.Timeout) as exc:
            raise _RetryableError(exc) from exc
        except requests.RequestException as exc:
            msg = f'{url}: {exc}'
            raise DownloadError(msg) from exc
        if response.ok:
            return response
        response.close()
        reason = f'HTTP {response.status_code} {response.reason or ""}'.rstrip()
        if response.status_code in RETRY_STATUS:
            after = response.headers.get('Retry-After', '')
            raise _RetryableError(reason, float(after) if after.isdigit() else None)
        msg = f'{url}: {reason}'
        raise DownloadError(msg)

    @staticmethod
    def _name(url: str, response: requests.Response) -> str:
        name = header_name(response.headers) or base_name(unquote(urlsplit(url).path)) \
            or base_name(unquote(urlsplit(response.url).path))
        if name is None:
            msg = f'{url}: the server gives no file name'
            raise DownloadError(msg)
        return name

    def _requests(self, url: str, partial: Path, name: str | None) -> str:
        with self._open(url) as response:
            name = name or self._name(url, response)
            self.answers[url] = SiteFile.of(response)
            total, done = self.answers[url].size, 0
            self.report(FetchProgress(name, 0, total, is_file=True, state=DOWNLOADING))
            try:
                with partial.open('wb') as file:
                    for chunk in response.iter_content(CHUNK):
                        file.write(chunk)
                        done += len(chunk)
                        self.report(FetchProgress(name, done, total, is_file=True, state=DOWNLOADING))
            except requests.RequestException as exc:  # the connection broke, or the body is shorter than announced
                raise _RetryableError(exc) from exc
            finally:
                self.report(FetchProgress(name, done, total, is_file=True, finished=True, state=DOWNLOADING))
        return name

    def _command(self, url: str, partial: Path, name: str) -> None:
        if shutil.which(self.tool) is None:
            msg = f'{self.tool} is not installed ([DOWNLOAD] PrefferDownloadUtility)'
            raise DownloadError(msg)
        self.report(FetchProgress(name, 0, is_file=True, state=DOWNLOADING))
        try:
            done = subprocess.run(COMMANDS[self.tool](url, partial), capture_output=True, text=True,  # noqa: S603
                                  errors='replace', check=False)
        finally:
            self.report(FetchProgress(name, 0, is_file=True, finished=True, state=DOWNLOADING))
        if done.returncode:
            lines = [line for line in f'{done.stdout}\n{done.stderr}'.splitlines() if line.strip()]
            msg = f'{self.tool} ended with code {done.returncode}: {lines[-1] if lines else ""}'
            raise _RetryableError(msg)
