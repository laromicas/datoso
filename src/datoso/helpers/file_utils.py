"""File utils."""
import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import IO


@contextmanager
def atomic_open(path: str | Path, mode: str = 'w', **kwargs: object) -> Iterator[IO]:
    """Open ``path`` for writing through a temporary file that replaces it only when complete.

    A write that is interrupted (an error, or the process stopped) leaves the previous file untouched.
    """
    path = Path(path)
    temporary = path.with_name(f'{path.name}.datoso-tmp')
    try:
        with temporary.open(mode, **kwargs) as file:
            yield file
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def copy_path(origin: str | Path, destination: str | Path) -> None:
    """Copy a file or folder to ``destination``, replacing it only when the copy is complete.

    A file copied onto an existing folder goes inside it. An interrupted or failed copy leaves the previous
    ``destination`` untouched.
    """
    origin, destination = Path(origin), Path(destination)
    if destination.is_dir() and not origin.is_dir():  # a file onto a folder goes inside it, as shutil.copy does
        destination /= origin.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f'{destination.name}.datoso-tmp')
    try:
        if origin.resolve() == destination.resolve():
            return
        if origin.is_dir():
            remove_path(temporary)
            shutil.copytree(origin, temporary)
            previous = destination.with_name(f'{destination.name}.datoso-old')
            remove_path(previous)
            if destination.exists():
                destination.replace(previous)
            temporary.replace(destination)
            remove_path(previous)
        else:
            shutil.copy(origin, temporary)
            temporary.replace(destination)
    except FileNotFoundError:
        msg = f'File {origin} not found.'
        raise FileNotFoundError(msg) from None
    finally:
        remove_path(temporary)

def remove_folder(path: str | Path) -> None:
    """Remove folder."""
    with suppress(PermissionError):
        shutil.rmtree(path)

def remove_path(pathstring: str | Path, *, remove_empty_parent: bool = False) -> None:
    """Remove file or folder."""
    path = pathstring if isinstance(pathstring, Path) else parse_path(pathstring)
    if not path.exists():
        return
    if path.is_dir():
        remove_folder(path)
    else:
        path.unlink()
    if remove_empty_parent and not list(path.parent.iterdir()):
        remove_path(path.parent, remove_empty_parent=True)

def remove_empty_folders(path_abs: str | Path) -> None:
    """Remove empty folders."""
    walk = list(os.walk(str(path_abs)))
    for path, _, _ in walk[::-1]:
        if not any(Path(path).iterdir()):
            remove_path(path)

def parse_path(path: str) -> Path:
    """Get folder from config."""
    path = path if path is not None else ''
    if path.startswith('~'):
        return Path(path).expanduser()
    return Path.cwd() / path

def move_path(origin: str | Path, destination: str | Path) -> None:
    """Move file to destination."""
    Path(destination).parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(origin, destination)
    except shutil.Error:
        remove_path(origin)

def get_ext(path: str | Path) -> str:
    """Get extension of file."""
    return Path(path).suffix
