"""Find the original of a deduped DAT by its marker, and put it back over the DatRoot copy."""
import hashlib
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path

from datoso.configuration import paths
from datoso.helpers.file_utils import atomic_open
from datoso.repositories.dat_file import DatFile
from datoso.repositories.dedupe import Dedupe
from datoso.repositories.marker import fingerprint, read_marker

CHUNK = 1 << 20


@dataclass(frozen=True)
class Marked:
    """A DatRoot DAT file whose roms were removed, and its marker."""

    path: Path
    marker: dict


@dataclass(frozen=True)
class Source:
    """Where an original was found: a file, or a member of a backup zip."""

    path: Path
    member: str | None = None

    def __str__(self) -> str:  # noqa: D105
        return f'{self.path} → {self.member}' if self.member else str(self.path)


def marked_files(new_file: str | Path | None) -> list[Marked]:
    """Return the DAT files of a DatRoot DAT (or folder) that carry a marker with a fingerprint."""
    if not new_file or not Path(new_file).exists():
        return []
    marked = []
    for path in Dedupe.dats_in(new_file):
        dat = DatFile.from_file(path)
        if dat is None:
            continue
        dat.load()
        if (marker := read_marker(dat)).get('sha1'):
            marked.append(Marked(path, marker))
    return marked


def backup_dir(download: str | Path | None) -> Path | None:
    """Return the backup folder of the seed a downloaded DAT belongs to (``<DownloadPath>/<seed>/backup``)."""
    if not download:
        return None
    try:
        relative = Path(download).resolve().relative_to(paths.download_dir().resolve())
    except ValueError:
        return None
    return paths.download_dir() / relative.parts[0] / 'backup' if relative.parts else None


def sha1_of(stream: object) -> str:
    """Return the SHA1 of a binary stream."""
    digest = hashlib.sha1()  # noqa: S324 (a file fingerprint, not security)
    while chunk := stream.read(CHUNK):
        digest.update(chunk)
    return digest.hexdigest()


def find_original(marker: dict, download: str | Path | None) -> Source | None:
    """Look for the original: the downloaded DAT (``download``, a file or folder), then the seed's backup zips.

    A candidate must match the marker's size and CRC32 (zips list both, so nothing is extracted to check) and then
    its SHA1. Backup zips are searched newest first.
    """
    size, crc32, sha1 = int(marker['size']), marker['crc32'], marker['sha1']
    if download and Path(download).exists():
        folder = Path(download)
        candidates = folder.rglob(marker.get('original') or '*') if folder.is_dir() else [folder]
        for candidate in candidates:
            if candidate.is_file() and candidate.stat().st_size == size and fingerprint(candidate)['sha1'] == sha1:
                return Source(candidate)
    backups = backup_dir(download)
    zips = sorted(backups.rglob('*.zip'), key=lambda path: path.stat().st_mtime, reverse=True) \
        if backups and backups.is_dir() else []
    for zip_path in zips:
        try:
            with zipfile.ZipFile(zip_path) as archive:
                for info in archive.infolist():
                    if info.file_size == size and f'{info.CRC:08x}' == crc32:
                        with archive.open(info) as member:
                            if sha1_of(member) == sha1:
                                return Source(zip_path, info.filename)
        except (OSError, zipfile.BadZipFile):
            continue
    return None


def restore(target: Path, source: Source) -> None:
    """Write the original over the deduped DatRoot copy (atomically: a stopped restore leaves the copy as it was)."""
    if source.member is None:
        with source.path.open('rb') as original, atomic_open(target, 'wb') as out:
            shutil.copyfileobj(original, out)
        return
    with zipfile.ZipFile(source.path) as archive, archive.open(source.member) as member, \
            atomic_open(target, 'wb') as out:
        shutil.copyfileobj(member, out)


def plan(dat: dict) -> tuple[list[tuple[Marked, Source]], list[Marked]]:
    """Return the marked DAT files of a DAT record with the original found for each, and those with none found."""
    found, missing = [], []
    for marked in marked_files(dat.get('new_file')):
        source = find_original(marked.marker, dat.get('file'))
        (found.append((marked, source)) if source else missing.append(marked))
    return found, missing
