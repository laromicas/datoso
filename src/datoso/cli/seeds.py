"""``datoso <seed>``, ``datoso all`` and ``datoso seed``."""
from __future__ import annotations

import inspect
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

import typer
from rich.markup import escape
from rich.text import Text

from datoso.api import Action, LockedError, SeedLoadError
from datoso.api.report import SEED as SEED_STYLE
from datoso.cli.options import (
    CONTEXT,
    GLOBALS,
    command,
    flag,
    list_callback,
    option_param,
    option_setting,
    option_strings,
    param,
    session_of,
    with_params,
)
from datoso.cli.output import logger
from datoso.cli.session import Session  # noqa: TC001 - typer reads the annotations

if TYPE_CHECKING:
    from collections.abc import Callable

    from datoso.seed import SeedDefinition

RUN = [
    flag('fetch', '-f', '--fetch', text='Download, and show what --process will do'),
    flag('process', '-p', '--process', text='Put the DATs of the download in the DatRoot'),
    flag('dry_run', '-dr', '--dry-run', text='Only show what --process will do', panel='Process'),
    param('dat_filter', Annotated[str | None, typer.Option(
        '-fd', '--filter', help='Only the DATs with this text in their path', rich_help_panel='Process')], None),
    flag('allow_older', '--allow-older', text='Also take a DAT that is older than the one in the DatRoot',
         panel='Process'),
    param('rename_mode', Annotated[Literal['confirm', 'auto', 'off'] | None, typer.Option(
        '--rename-mode', help='What to do with a DAT that seems to have a new name (PROCESS.RenameMode)',
        rich_help_panel='Process')], None),
    flag('process_anyway', '--process-anyway', text='Process also if the fetch fails', panel='Process'),
    flag('redownload', '--redownload', text='Download again the files that the backup already has', panel='Fetch'),
    flag('no_wait', '--no-wait', text='Stop if another datoso works on the seed', panel='Locks'),
    param('wait_timeout', Annotated[float | None, typer.Option(
        '--wait-timeout', help='How many seconds to wait for another datoso', rich_help_panel='Locks')], None),
]
RECALCULATE = [
    flag('recalculate', '--recalculate', text='Only move the DATs whose place changed (systems sheet, settings)',
         panel='Process'),
    flag('yes', '-y', '--yes', text='Answer yes: to the questions of a seed that fetches, and to --recalculate'),
    flag('no', '--no', text='Answer no to the questions of a seed that fetches'),
]
OVERWRITE = '--overwrite'
SKIPPED = ('(not in "all") ', 'yellow')  # before the description of a seed that ``datoso all`` skips
OVERWRITE_TEXT = 'Build again also the DATs that did not change'
SEED = [
    *RUN, *RECALCULATE, flag('overwrite', '-o', OVERWRITE, text=OVERWRITE_TEXT, panel='Process'),
    flag('details', '-d', '--details', text='Show the details of the seed'),
    param('restore_backup', Annotated[datetime | None, typer.Option(
        '--restore-backup', formats=['%Y-%m-%d'], help='Put the download of a day back (then use --process)',
        rich_help_panel='Backups')], None),
    param('backup_export', Annotated[tuple[datetime, Path] | None, typer.Option(
        '--backup-export', formats=['%Y-%m-%d'], metavar='DATE FILE', help='Write one zip with the download of a day',
        rich_help_panel='Backups')], None),
    flag('lower', '--lower', text='If that day has no backup, use the one before it', panel='Backups'),
    flag('upper', '--upper', text='If that day has no backup, use the one after it', panel='Backups'),
]
ALL = [
    *RUN, *RECALCULATE, flag('overwrite', OVERWRITE, text=OVERWRITE_TEXT, panel='Process'),
    param('workers', Annotated[int | None, typer.Option(
        '-w', '--workers', min=1, help='How many seeds to run at the same time (PROCESS.SeedWorkers)')], None),
    param('exclude', Annotated[list[str] | None, typer.Option(
        '-e', '--exclude', callback=list_callback(), help='Not these seeds, repeat or comma list')], None),
    param('only', Annotated[list[str] | None, typer.Option(
        '-o', '--only', callback=list_callback(), help='Only these seeds, repeat or comma list')], None),
]


def run_options(session: Session, values: dict[str, Any]) -> dict[str, Any]:
    """Return the options of ``Datoso.run`` for the flags."""
    if values.pop('overwrite'):
        session.values['PROCESS', 'Overwrite'] = 'true'
    options = {one.name: values.pop(one.name) for one in RUN}
    if mode := options.pop('rename_mode'):
        session.values['PROCESS', 'RenameMode'] = mode
    options['wait'], options['timeout'] = not options.pop('no_wait'), options.pop('wait_timeout')
    if not (options['fetch'] or options['process'] or options['dry_run']):
        msg = 'say what to do: --fetch, --process or --dry-run'
        raise typer.BadParameter(msg)
    yes, no = values.pop('yes'), values.pop('no')
    if yes and no:
        msg = '--yes and --no can not be used together'
        raise typer.BadParameter(msg)
    options['ask'], options['answer'] = session.ask, True if yes else False if no else None
    return options


def recalculate(session: Session, seeds: Callable[[], list[str]], values: dict[str, Any]) -> None:
    """Do ``--recalculate`` and exit, if it was given."""
    wanted, yes = values.pop('recalculate'), values['yes']
    if not wanted:
        return
    if values['fetch'] or values['process']:
        msg = '--recalculate can not be used with --fetch or --process (which also moves the DATs)'
        raise typer.BadParameter(msg)
    apply = False if values['dry_run'] else True if yes else None
    reports = session.app.recalculate(seeds(), apply=apply, ask=session.ask)
    moves = sum(report.count(Action.MOVE) for report in reports)
    planned = all(report.planned_only for report in reports)
    logger.info('%i DATs %s', moves, 'moved' if not planned else 'have another place; nothing was moved')
    raise typer.Exit(max((report.exit_code for report in reports), default=0))


# ---------------------------------------------------------------------- one seed


def seed_command(definition: SeedDefinition) -> Any:  # noqa: ANN401
    """Return the command of a seed: the flags of datoso and the seed's own."""
    own = [option_param(option) for option in definition.options]
    core = [*SEED, *GLOBALS]
    taken = {text for one in core for text in option_strings(one)} | set(CONTEXT['help_option_names'])
    for one in own:
        if clash := sorted(option_strings(one) & taken):
            msg = f'the seed {definition.name} uses a flag of datoso: {", ".join(clash)}'
            raise SeedLoadError(msg)

    def body(ctx: typer.Context, **values: Any) -> None:  # noqa: ANN401
        session = session_of(ctx, values)
        for option in definition.options:
            session.values |= option_setting(option, definition.name, values.pop(option.name))
        run_seed(session, definition, values)
    sub = typer.Typer(add_completion=False, context_settings=CONTEXT, rich_markup_mode='rich')
    sub.command(name=definition.name, help=escape(definition.description), rich_help_panel='Seeds')(
        with_params([param('ctx', typer.Context), *core, *own], body))
    return named(sub, definition.name)


def run_seed(session: Session, definition: SeedDefinition, values: dict[str, Any]) -> None:
    """Do what the flags say."""
    name = definition.name
    if values.pop('details'):
        show_details(session, definition)
        return
    restore, export = values.pop('restore_backup'), values.pop('backup_export')
    lower, upper = values.pop('lower'), values.pop('upper')
    if lower and upper:
        msg = '--lower and --upper can not be used together'
        raise typer.BadParameter(msg)
    pick: Literal['lower', 'upper'] | None = 'lower' if lower else 'upper' if upper else None
    if export and export[0]:
        day = session.app.export_backup(name, export[0].date(), export[1].expanduser(), pick)
        logger.info('%s: the download of %s is in %s', name, day, export[1])
        return
    if restore:
        restore_backup(session, name, restore.date(), pick)
        return
    recalculate(session, lambda: [name], values)
    options = run_options(session, values)  # before the application: it can change the settings
    run = session.run(name, **options)
    raise typer.Exit(max(run.exit_code, int(session.stopped)))


def restore_backup(session: Session, name: str, day: date, pick: Literal['lower', 'upper'] | None) -> None:
    """Put a download back, and say what to do next."""
    result = session.app.restore_backup(name, day, pick)
    logger.info('%s: the download of %s is back; "datoso %s --process --allow-older" also takes its older DATs',
                name, result.restored, name)


def broken_command(name: str, error: Exception) -> Any:  # noqa: ANN401
    """Return a command that only says why the seed can not be loaded."""
    def broken() -> None:
        raise error
    sub = typer.Typer(add_completion=False)
    settings = {**CONTEXT, 'ignore_unknown_options': True, 'allow_extra_args': True}
    sub.command(name=name, help=escape(f'(broken) {error}'), context_settings=settings, rich_help_panel='Seeds')(broken)
    return named(sub, name)


def named(sub: typer.Typer, name: str) -> Any:  # noqa: ANN401
    """Return the command of a typer app."""
    found = typer.main.get_command(sub)
    found.name = name
    return found


# ---------------------------------------------------------------------- all


def run_all(ctx: typer.Context, **values: Any) -> None:  # noqa: ANN401
    """Run every installed seed; one that fails does not stop the others."""
    session = session_of(ctx, values)
    only, exclude = values.pop('only') or (), values.pop('exclude') or ()
    recalculate(session, lambda: session.app.chosen(only, exclude), values)
    if workers := values.pop('workers'):
        session.values['PROCESS', 'SeedWorkers'] = str(workers)
    options = run_options(session, values)
    if not only and (skipped := session.app.skipped()):
        logger.info('Skipped by the settings: %s', ', '.join(skipped))
    code, failed, ran = 0, [], []
    names = session.app.chosen(only, exclude)
    for name, outcome in session.run_many(names, **options):
        ran.append(name)
        if isinstance(outcome, LockedError | SeedLoadError):
            logger.error('%s: %s', name, outcome)
            result = 3 if isinstance(outcome, LockedError) else 1
        elif isinstance(outcome, Exception):
            raise outcome
        else:
            result = outcome.exit_code
        if result:
            failed.append(name)
        code = max(code, result)
    code = max(code, int(session.stopped))
    session.reporter.totals([name for name in names if name in ran])
    if failed:
        logger.error('Seeds with errors: %s', ', '.join(failed))
    raise typer.Exit(code)


all_command = with_params([param('ctx', typer.Context), *ALL, *GLOBALS], run_all)
all_command.__signature__ = inspect.Signature([param('ctx', typer.Context), *ALL, *GLOBALS])  # type: ignore[attr-defined]


# ---------------------------------------------------------------------- datoso seed


seed_app = typer.Typer(help='The installed seeds', no_args_is_help=True, context_settings=CONTEXT)


def show_details(session: Session, definition: SeedDefinition) -> None:
    """Print what a seed is."""
    for label, value in (('Name', definition.name), ('Version', definition.version),
                         ('Description', definition.description),
                         ('Download', session.app.paths.downloads / (definition.folder or definition.name)),
                         ('Records', len(session.app.records.all(definition.name))),
                         ('In "all"', 'no' if definition.name in session.app.skipped() else 'yes')):
        session.out.print(Text.assemble((f'{label + ":":<13}', SEED_STYLE), str(value)), soft_wrap=True)


@seed_app.command('installed')
@command
def installed(session: Session) -> None:
    """List the installed seeds."""
    skipped = session.app.skipped()
    for name in session.app.seeds.names():
        try:
            text = Text(session.app.seeds.load(name).description)
        except SeedLoadError as exc:
            text = Text(f'(broken) {exc}', 'red')
        if name in skipped:
            text = Text.assemble(SKIPPED, text)
        session.out.print(Text.assemble((f'{name:<20}', SEED_STYLE), text), no_wrap=True, overflow='ellipsis')


@seed_app.command('details')
@command
def details(session: Session, seed: Annotated[str, typer.Argument(help='The seed')]) -> None:
    """Show the details of a seed."""
    show_details(session, session.app.seeds.load(seed))


@seed_app.command('forget')
@command
def forget(
    session: Session, seed: Annotated[str, typer.Argument(help='The seed, installed or not')], *,
    remove_files: Annotated[bool, typer.Option('--remove-files', help='Also remove its DATs from the DatRoot')] = False,
    yes: Annotated[bool, typer.Option('-y', '--yes', help='Do not ask')] = False,
) -> None:
    """Remove the records of a seed."""
    records = session.app.records.all(seed)
    if remove_files:
        session.show_list([f'{one.placement.path}/{one.placement.file}' for one in records if one.placement.file])
    what = 'records and their DATs in the DatRoot' if remove_files else 'records (the DATs stay)'
    if not session.confirm(f'Remove {len(records)} {what}?', yes=yes):
        raise typer.Exit(1)
    logger.info('%s: %i records removed', seed, session.app.forget(seed, remove_files=remove_files))
