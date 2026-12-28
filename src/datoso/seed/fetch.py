"""What a seed's ``fetch(ctx)`` may use (overhaul §9, O9): the ``FetchContext`` interface; core implements it.

A fetch writes only through ``ctx``: into a staging folder that replaces the seed's ``dats/`` when the fetch ends
well. An error it raises (``SeedFetchError``, ``DownloadError``) leaves ``dats/`` as it was.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import logging
    from collections.abc import Callable, Iterable
    from pathlib import Path

    from datoso.seed.api import SeedSettings


class FetchContext(Protocol):
    """The tools of a fetch. ``download`` may be called from several threads."""

    settings: SeedSettings
    log: logging.Logger
    work: Path  # a temporary folder, removed after the fetch

    @property
    def workers(self) -> int:
        """How many downloads at the same time (``[DOWNLOAD] Workers``, global or of the seed)."""

    def read(self, url: str) -> bytes:
        """Return a page or an API answer (it is not part of the download). Raises ``DownloadError``."""

    def download(self, url: str, name: str | None = None, *, into: str | None = None, group: str = '') -> Path:
        """Download a file and return it: into ``work``, or into the folder ``into`` of the download.

        ``name`` is its file name; without it, the server's name, else the URL's. Raises ``DownloadError``.
        In the backup mode ``files``, ``group`` is its folder in the backup, and a file that is already there and did
        not change on the site is not downloaded again: do not change the file this returns.
        """

    def extract(self, archive: Path, into: str = '', members: Callable[[str], bool] | Iterable[str] | None = None,
                *, strip: str = '') -> list[Path]:
        """Extract a zip into the folder ``into`` of the download: everything or nothing.

        ``strip`` takes only what is under that folder of the zip, without it (e.g. ``repo-main/dats``); ``members``
        (names, or a function that accepts them) sees the names after ``strip``.
        """

    def unchanged(self, files: Iterable[Path], folder: str) -> bool:
        """Whether ``folder`` of the last download was made from exactly these files, and they did not change.

        If true, the old folder stays and there is nothing to extract. Always false in the backup mode ``daily``.
        """

    def folder(self, name: str = '') -> Path:
        """Return a folder of the download, created, for a seed that writes the files itself."""

    def permanent(self, name: str) -> Path:
        """Return a folder of the seed that stays between fetches, created: e.g. a program and its configuration.

        It is not part of the download, and a fetch that fails does not undo what is written there.
        """

    def keep(self, path: Path, into: str = '') -> Path:
        """Move a file the seed got another way into the download."""

    def covered(self, folder: str, names: Iterable[str] | None = None) -> None:
        """Say that this fetch brings all of ``folder`` (or only the DATs ``names``).

        With no call everything is covered; with one, the old files of the other folders are kept.
        """

    def failed(self, folder: str, error: BaseException | str, *, keep_new: bool = False) -> None:
        """Say that ``folder`` is not complete: the old folder stays as it was (the new files, if there is none).

        ``keep_new``: use the files that did come, for a folder with many separate downloads. No DAT of it counts as
        missing.
        """

    def confirm(self, question: str, *, default: bool = True) -> bool:
        """Ask the user something and return the answer; ``default`` if nobody can answer (no terminal)."""

    def progress(self, label: str, done: int, total: int | None = None, *, size: bool = False) -> None:
        """Report a step of the seed's own (downloads report themselves); ``size``: the numbers are bytes."""
