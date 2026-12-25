"""``datoso config``."""
from __future__ import annotations

import json
import re
from enum import StrEnum
from pathlib import Path  # noqa: TC003 - typer reads the annotations
from typing import TYPE_CHECKING, Annotated

import typer

from datoso import ROOT_FOLDER
from datoso.api import QueryError
from datoso.api.app import REFERENCES
from datoso.cli.options import command, exclusive
from datoso.cli.output import logger
from datoso.cli.session import Session  # noqa: TC001 - typer reads the annotations
from datoso.settings import config_files, core_sections, load_settings, unknown_keys

if TYPE_CHECKING:
    from collections.abc import Iterable


class SaveDirectory(StrEnum):
    """Where ``--save`` writes."""

    HOME = '~'
    CWD = '.'


@command
def config(  # noqa: C901, PLR0912, PLR0913 - one branch per flag
    session: Session, *,
    path: Annotated[bool, typer.Option('-p', '--path', help='Show where datoso keeps its files')] = False,
    save: Annotated[bool, typer.Option('-s', '--save', help='Write every setting to the settings file')] = False,
    directory: Annotated[SaveDirectory, typer.Option(
        '-d', '--directory', help='With --save: ~ is the user file, . is ./.datosorc')] = SaveDirectory.HOME,
    rules_update: Annotated[bool, typer.Option('-ru', '--rules-update', help='Update the systems sheet')] = False,
    mia_update: Annotated[bool, typer.Option('-mu', '--mia-update', help='Update the MIA list')] = False,
    set_: Annotated[tuple[str, str] | None, typer.Option(
        '--set', metavar='SECTION.OPTION VALUE', help='Change a setting, e.g. PROCESS.Overwrite false')] = None,
    unset: Annotated[str | None, typer.Option(
        '--unset', metavar='SECTION.OPTION', help='Remove a setting from the file: its default comes back')] = None,
    clean: Annotated[bool, typer.Option('--clean', help=(
        'Remove the settings that datoso does not know, and the sections of seeds that are not installed'))] = False,
    get: Annotated[str | None, typer.Option('--get', metavar='SECTION.OPTION', help='Show a setting')] = None,
    global_: Annotated[bool, typer.Option('-g', '--global', help=(
        '--set, --unset, --clean and --get: the user file (default)'))] = False,
    local: Annotated[bool, typer.Option('-l', '--local', help=(
        '--set, --unset, --clean and --get: ./.datosorc'))] = False,
    package: Annotated[bool, typer.Option('--package', hidden=True)] = False,  # development: the package's copies
    migrate: Annotated[bool, typer.Option('--migrate', help=(
        'Move the default places of 1.x (~/.config/datoso, ~/.datoso/dats) to the XDG folders'))] = False,
    yes: Annotated[bool, typer.Option('-y', '--yes', help='Do not ask')] = False,
) -> None:
    """Show or change the settings."""
    exclusive(set=set_ and set_[0], unset=unset, clean=clean, get=get, save=save, path=path,
              rules_update=rules_update or mia_update, migrate=migrate)
    exclusive(global_=global_, local=local)
    if save:
        save_settings(session, local_file() if directory is SaveDirectory.CWD else user_file())
    elif set_ and set_[0]:
        set_value(session, *set_, file=local_file() if local else user_file(), yes=yes)
    elif unset:
        unset_value(session, unset, local_file() if local else user_file())
    elif clean:
        clean_file(session, local_file() if local else user_file(), yes=yes)
    elif get:
        get_value(session, get, local_file() if local else user_file() if global_ else None)
    elif path:
        show_paths(session)
    elif migrate:
        moves = session.app.move_legacy()
        for old, new in moves:
            logger.info('Moved %s to %s', old, new)
        if not moves:
            logger.info('There is nothing to move')
    elif rules_update or mia_update:
        for name, wanted in (('systems', rules_update), ('mia', mia_update)):
            if wanted:
                target = ROOT_FOLDER / REFERENCES[name][0] if package else None
                logger.info('Updated: %s', session.app.update_reference(name, target=target))
        if rules_update and not package and (moves := session.app.pending_moves()):
            logger.info('%i DATs have another place now: "datoso all --recalculate" moves them, or the next --process',
                        moves)
    else:
        print(json.dumps({name: dict(values) for name, values in session.settings.sections.items()}, indent=4))


def user_file() -> Path:
    """Return the settings file of the user."""
    return config_files()[2]


def local_file() -> Path:
    """Return the settings file of this folder."""
    return config_files()[3]


def _write(file: Path, text: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding='utf-8')


def _split(name: str) -> tuple[str, str]:
    section, dot, option = name.partition('.')
    if not (section and dot and option):
        msg = f'{name} is not SECTION.OPTION'
        raise typer.BadParameter(msg)
    return section.upper(), option


def save_settings(session: Session, file: Path) -> None:
    """Write every setting to a file."""
    sections = ([f'[{name}]', *(f'{key} = {value}' for key, value in values.items()), '']
                for name, values in session.settings.sections.items())
    _write(file, '\n'.join(line for lines in sections for line in lines))
    logger.info('Saved in %s', file)


def set_value(session: Session, name: str, value: str, *, file: Path, yes: bool) -> None:
    """Write one setting."""
    section, option = _split(name)
    if not session.settings.has(section, option):
        logger.warning('%s.%s is not a setting that datoso knows', section, option)
        if not session.confirm('Write it anyway?', yes=yes):
            raise typer.Exit(1)
    text = file.read_text(encoding='utf-8') if file.is_file() else ''
    _write(file, with_value(text, section, option, value))
    logger.info('%s.%s = %s in %s', section, option, value, file)


def with_value(text: str, section: str, option: str, value: str) -> str:
    """Return the text of a settings file with one value changed; every other line stays."""
    lines, current, end = text.splitlines(), '', None
    for number, line in enumerate(lines):
        if header := re.match(r'\[(.+)\]', line.strip()):
            current = header[1].upper()
        elif current == section and re.match(rf'{re.escape(option)}\s*([=:]|$)', line, re.IGNORECASE):
            lines[number] = f'{re.split("[=:]", line)[0].strip()} = {value}'
            return '\n'.join(lines) + '\n'
        if current == section and line.strip():
            end = number + 1
    new = [f'{option} = {value}']
    if end is None:
        end, new = len(lines), [*([''] if lines else []), f'[{section}]', *new]
    return '\n'.join([*lines[:end], *new, *lines[end:]]) + '\n'


def unset_value(session: Session, name: str, file: Path) -> None:
    """Remove one setting from a file."""
    session.show_unknown = False
    now, (section, option) = session.settings, _split(name)
    if not load_settings([file], {}).has(section, option):
        others = [str(one) for one in config_files()[1:]
                  if one != file and load_settings([one], {}).has(section, option)]
        hint = f'; it is in {", ".join(others)}' if others else ''
        msg = f'{section}.{option} is not in {file}{hint}'
        raise QueryError(msg)
    _write(file, without(file.read_text(encoding='utf-8'), {(section, option.lower())}))
    value = load_settings().get(section, option)
    logger.info('%s.%s removed from %s%s', section, option, file,
                f' (it is {value!r} now; it was {now.get(section, option)!r})' if value is not None else '')


def clean_file(session: Session, file: Path, *, yes: bool) -> None:
    """Remove from a file the settings that datoso does not know. The sections of the installed seeds stay."""
    session.show_unknown = False
    app, core = session.app, core_sections()
    installed = {name.upper() for name in (*app.seeds.names(), *(plugin.name for plugin in app.plugins))}
    found = {section: keys for section, keys in unknown_keys(file).items() if section not in installed}
    if not found:
        logger.info('There is nothing to remove in %s', file)
        return
    logger.info('In %s:', file)
    session.show_list([f'{section}.{key}' if section in core else f'[{section}] {key}'.rstrip()
                       for section, keys in found.items() for key in keys or ['']])
    if others := [section for section in found if section not in core]:
        logger.warning('No installed seed has the name of these sections: %s. If you uninstalled a seed for a time, '
                       'its settings are removed too', ', '.join(others))
    if not session.confirm('Remove them?', yes=yes):
        raise typer.Exit(1)
    copy = file.with_name(f'{file.name}.bak')
    text = file.read_text(encoding='utf-8')
    _write(copy, text)
    keys = {(section, key.lower()) for section in found if section in core for key in found[section]}
    _write(file, without(text, keys, others))
    logger.info('Removed. The file as it was: %s', copy)


def without(text: str, keys: set[tuple[str, str]], sections: Iterable[str] = ()) -> str:
    """Return the text of a settings file without some keys and whole sections; every other line stays."""
    lines, current, removing = [], '', False
    for line in text.splitlines():
        if header := re.match(r'\[(.+)\]', line.strip()):
            current, removing = header[1].upper(), False
        elif line.strip() and not line[0].isspace():  # an indented line continues the value before it
            removing = (current, re.split('[=:]', line)[0].strip().lower()) in keys
        elif not line.strip():
            removing = False
        if not removing and current not in sections:
            lines.append(line)
    return '\n'.join(lines) + '\n'


def get_value(session: Session, name: str, file: Path | None) -> None:
    """Print one setting: the active value, or the one in a file."""
    section, option = _split(name)
    if file:
        only = load_settings([file], {})
        value = only.get(section, option)
    else:
        value = session.settings.get(section, option)
    if value is None:
        msg = f'{section}.{option} is not set{f" in {file}" if file else ""}'
        raise QueryError(msg)
    print(value)


def show_paths(session: Session) -> None:
    """Print where the files are."""
    paths = session.app.paths
    for label, path in (
        ('settings', user_file()), ('store', paths.store), ('log', paths.log), ('downloads', paths.downloads),
        ('DatRoot', paths.dat_root), *((name, paths.reference(file)) for name, (file, _, _) in REFERENCES.items()),
    ):
        print(f'{label + ":":<11}{path}')
    for old, new in paths.legacy_moves():
        logger.warning('A place of datoso 1.x is in use: %s ("datoso config --migrate" moves it to %s)', old, new)
