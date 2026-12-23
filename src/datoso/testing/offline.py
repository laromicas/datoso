"""Run a seed with no network: recorded answers instead of the sites, temporary folders instead of the user's."""
from __future__ import annotations

import contextlib
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import requests

from datoso.fetch import run_fetch
from datoso.pipeline import Workspace, process_seed
from datoso.reference import load_systems
from datoso.store import Store
from datoso.testing.kit import test_settings

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from datoso.fetch import FetchResult
    from datoso.pipeline import RunReport
    from datoso.seed.api import SeedDefinition


class RecordedSite(requests.adapters.BaseAdapter):
    """Answers with what ``responses.json`` has; any other URL is a connection error."""

    def __init__(self, folder: Path) -> None:
        """Read the answers of a fixture folder."""
        super().__init__()
        self.folder, self.asked = folder, []
        data = json.loads((folder / 'responses.json').read_text(encoding='utf-8'))
        self.answers = {answer['url']: answer for answer in data['responses']}

    def send(self, request: requests.PreparedRequest, **_kwargs: Any) -> requests.Response:  # noqa: ANN401
        """Return the recorded answer."""
        self.asked.append(request.url)
        answer = self.answers.get(request.url)
        if answer is None:
            msg = f'not recorded: {request.url}'
            raise requests.ConnectionError(msg)
        response = requests.Response()
        response.status_code, response.url, response.request = answer['status'], request.url, request
        response.headers.update(answer.get('headers') or {})
        response.raw = io.BytesIO((self.folder / answer['body']).read_bytes() if answer.get('body') else b'')
        return response

    def close(self) -> None:
        """Nothing is open."""


@contextlib.contextmanager
def recorded(folder: str | Path) -> Iterator[RecordedSite]:
    """Answer every ``requests`` call from a fixture folder."""
    site = RecordedSite(Path(folder))
    with patch.object(requests.Session, 'get_adapter', lambda _self, url: site):  # noqa: ARG005
        yield site


@dataclass(frozen=True)
class OfflineRun:
    """What a run gave."""

    fetched: FetchResult
    processed: RunReport | None
    downloaded: list[str]  # the files of the download
    placed: list[str]  # the files of the DatRoot


def _files(folder: Path) -> list[str]:
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob('*') if path.is_file())


def run_offline(seed: SeedDefinition, fixtures: str | Path, root: Path,
                settings: Mapping[tuple[str, str], str] | None = None) -> OfflineRun:
    """Fetch from the answers of ``fixtures`` and process into ``root``/datroot, with the default settings."""
    values = {('DOWNLOAD', 'Retries'): '0', ('DOWNLOAD', 'PrefferDownloadUtility'): 'requests', **(settings or {})}
    store = Store(root / 'store').load()  # a second run knows the first one
    downloads, dat_root = root / 'downloads', root / 'datroot'
    dat_root.mkdir(parents=True, exist_ok=True)
    options = test_settings(values)
    with recorded(fixtures):
        fetched = run_fetch(seed, options, store, downloads)
    processed = None
    if fetched.result != 'failed':
        processed = process_seed(seed, Workspace(options, store, downloads, dat_root, load_systems()))
    return OfflineRun(fetched, processed, _files(downloads / (seed.folder or seed.name) / 'dats'), _files(dat_root))
