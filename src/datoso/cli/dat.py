"""``datoso dat``: show, export and edit records."""
from __future__ import annotations

import csv
import json
import sys
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any

import typer
from rich.box import ASCII
from rich.markup import escape
from rich.measure import Measurement
from rich.table import Table

from datoso.api import QueryError
from datoso.api.query import FIELDS, changes_from, check_field, value_of
from datoso.cli.options import comma_list, command, exclusive
from datoso.cli.output import logger, silent_console
from datoso.cli.session import Session  # noqa: TC001 - typer reads the annotations

if TYPE_CHECKING:
    from datoso.api import Record

COLUMNS = ['seed', 'name', 'settings.status']
DETAILS = ['seed', 'name', 'source.full_name', 'source.stamp.date', 'settings.status', 'settings.automerge',
           'settings.parent', 'calculated.company', 'calculated.system', 'calculated.system_type',
           'placement.full_path', 'target.path']

WIDEST = 10_000  # a table is never cut


class Output(StrEnum):
    """How to print."""

    TABLE = 'table'
    JSON = 'json'
    CSV = 'csv'


class FollowUp(StrEnum):
    """When to build the edited DATs again."""

    NOW = 'now'
    NEXT = 'next'


@command
def dat(  # noqa: PLR0913
    session: Session, *,
    dat_name: Annotated[str | None, typer.Option(
        '-d', '--dat-name', help='One DAT as "seed:name", or a part of a name')] = None,
    find: Annotated[str | None, typer.Option('-f', '--find', help=escape(
        'DATs that meet "<field><operator><value>;…"; the operators are =, != and ~= (regular expression)'))] = None,
    all_: Annotated[bool, typer.Option('-a', '--all', help='Every DAT (the default)')] = False,
    details: Annotated[bool, typer.Option('-dt', '--details', help='Show more columns')] = False,
    fields: Annotated[list[str] | None, typer.Option(
        '-fi', '--fields', autocompletion=lambda: list(FIELDS),
        help=f'Fields to show, repeat or comma list of: {", ".join(FIELDS)}')] = None,
    only_names: Annotated[bool, typer.Option('-on', '--only-names', help='Only print "seed:name"')] = False,
    output: Annotated[Output | None, typer.Option(
        '-o', '--output', help='Print a table, json or csv (json and csv: every field, unless --fields)')] = None,
    set_: Annotated[list[str] | None, typer.Option(
        '-s', '--set', help='Set a field: "settings.path=X"; repeat it for several, or for several parents. '
                            '"settings.parent[1]=seed:name" changes one parent', rich_help_panel='Edit')] = None,
    unset: Annotated[list[str] | None, typer.Option(
        '-u', '--unset', help='Clear a field ("settings.parent[1]": one parent), repeat it for several',
        rich_help_panel='Edit')] = None,
    delete: Annotated[bool, typer.Option('--delete', help='Remove the records; the DATs stay in the DatRoot',
                                         rich_help_panel='Edit')] = False,
    follow_up: Annotated[FollowUp | None, typer.Option(
        '--follow-up', help='When automerge or the parents change: build the DATs again now, or at the next --process',
        rich_help_panel='Edit')] = None,
    move: Annotated[bool | None, typer.Option(
        '--move/--no-move', help='When the place changes: move the DATs now, or at the next --process',
        rich_help_panel='Edit')] = None,
    yes: Annotated[bool, typer.Option('-y', '--yes', help='Do not ask before an edit of several DATs',
                                      rich_help_panel='Edit')] = False,
) -> None:
    """Show the DATs, or edit them (with datoso_plugin_browser, on a terminal, in the browser)."""
    exclusive(dat_name=dat_name, find=find, all=all_)
    exclusive(set=set_ or unset, delete=delete)
    exclusive(fields=fields, only_names=only_names)
    if (set_ or unset or delete) and (fields or only_names or output or details):
        msg = 'an edit prints no DATs'
        raise typer.BadParameter(msg)
    records = select(session, dat_name, find, edit=bool(set_ or unset or delete))
    if delete:
        if confirm(session, records, 'Remove', yes=yes):
            logger.info('%i records removed', session.app.records.delete(one.key for one in records))
    elif set_ or unset:
        for record in records:  # every record is checked before the question
            changes_from(record, set_ or (), unset or ())
        if confirm(session, records, 'Change', yes=yes):
            edit(session, records, set_ or [], unset or [], follow_up=follow_up, move=move)
    else:
        names = [check_field(name) for name in comma_list(fields) or ()]
        printed = bool(names or output or details or only_names)
        if not printed and session.interactive and browse(session, dat_name, find):
            return
        show(session, records, names, output, details=details, only_names=only_names)
        if not printed and session.interactive:
            logger.info('To browse and edit the DATs here: pip install datoso_plugin_browser')


def browse(session: Session, name: str | None, find: str | None) -> bool:
    """Open the browser of a plugin; return whether there is one."""
    plugin = next((one for one in session.app.plugins if one.browse), None)
    if plugin is None:
        return False
    key = name if name and ':' in name else None
    with silent_console():
        plugin.browse(session.app, find or ('' if key else name or ''), key)
    return True


def select(session: Session, name: str | None, find: str | None, *, edit: bool) -> list[Record]:
    """Return the records that were asked for."""
    records = session.app.records
    if name and ':' in name:
        return [records.get(name)]
    if edit and not find:
        msg = '--set, --unset and --delete need -d seed:name or --find'
        raise typer.BadParameter(msg)
    if name:
        return [one for one in records.all() if name.casefold() in one.name.casefold()]
    return records.find(find) if find else records.all()


def confirm(session: Session, records: list[Record], what: str, *, yes: bool) -> bool:
    """Ask before an edit of several records."""
    if not records:
        msg = 'no DAT meets the filter'
        raise QueryError(msg)
    if len(records) == 1:
        return True
    session.show_list([one.key for one in records])
    if not session.confirm(f'{what} {len(records)} DATs?', yes=yes):
        raise typer.Exit(1)
    return True


def edit(session: Session, records: list[Record], sets: list[str], unsets: list[str], *,  # noqa: PLR0913
         follow_up: FollowUp | None, move: bool | None) -> None:
    """Change the records, and say what happened to each one."""
    report = session.app.records.set(
        records, lambda record: changes_from(record, sets, unsets), follow_up=follow_up.value if follow_up else None,
        move=move, ask=session.ask)
    for one in report.results:
        if not one.saved:
            logger.error('%s: not saved: %s', one.key, one.error)
            continue
        done = f', {one.done}' if one.done else ''
        logger.info('%s: saved%s%s', one.key, done, '; the next --process does the rest' if one.pending else '')
    if not report.results:
        logger.info('Nothing changed')
    if report.marked:
        logger.info('Their next run builds again: %s', ', '.join(report.marked))
    raise typer.Exit(report.exit_code)


# ---------------------------------------------------------------------- printing


def show(session: Session, records: list[Record], fields: list[str], output: Output | None, *, details: bool,  # noqa: PLR0913
         only_names: bool) -> None:
    """Print the records."""
    root = session.app.paths.dat_root

    def values(record: Record, names: list[str]) -> dict[str, Any]:
        return {name: record.status if name == 'settings.status' else value_of(record, name, root) for name in names}
    if only_names:
        for record in records:
            print(record.key)
    elif output is Output.JSON:
        rows = [values(one, fields) if fields else {'seed': one.seed, 'name': one.name, **one.to_json()}
                for one in records]
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    elif output is Output.CSV:
        names = fields or list(FIELDS)
        writer = csv.writer(sys.stdout, lineterminator='\n')
        writer.writerow(names)
        writer.writerows([text(value, '; ') for value in values(one, names).values()] for one in records)
    else:
        names = list(dict.fromkeys(['seed', 'name', *fields])) if fields else DETAILS if details else COLUMNS
        table = Table(*names, box=ASCII, header_style='bold cyan', border_style='dim')
        for one in records:
            table.add_row(*(escape(text(value, ', ')) for value in values(one, names).values()))
        out = session.out
        out.width = WIDEST
        out.width = Measurement.get(out, out.options, table).maximum
        out.print(table)


def text(value: object, separator: str) -> str:
    """Return a value as text."""
    if value is None:
        return ''
    return separator.join(value) if isinstance(value, list) else str(value).lower() if isinstance(value, bool) \
        else str(value)
