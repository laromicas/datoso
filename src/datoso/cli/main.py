"""The program: the commands of datoso, one for each installed seed, and the exit codes (O5).

0: good. 1: a DAT or a part of a fetch failed. 2: the fetch failed. 3: another datoso holds a lock. 4: wrong usage or
settings.
"""
from __future__ import annotations

import contextlib
from pathlib import Path  # noqa: TC003 - typer reads the annotations
from typing import TYPE_CHECKING, Annotated, Any

import typer
from typer.core import TyperGroup

from datoso import __app_name__, __version__
from datoso.api import (
    Datoso,
    DatosoError,
    FollowUpNeededError,
    LockedError,
    MigrationError,
    QueryError,
    SeedLoadError,
    Seeds,
    SettingsError,
    StoreError,
)
from datoso.api.discovery import installed_plugins
from datoso.api.report import say
from datoso.cli.config import config
from datoso.cli.dat import dat
from datoso.cli.options import CONTEXT, GLOBALS, command, exclusive, list_callback, param, session_of, with_params
from datoso.cli.output import logger, show_migration, silent_console
from datoso.cli.seeds import SKIPPED, all_command, broken_command, named, seed_app, seed_command
from datoso.cli.session import Session  # noqa: TC001 - typer reads the annotations
from datoso.errors import SeedError
from datoso.settings import load_settings

if TYPE_CHECKING:
    from collections.abc import Sequence

UsageError = typer.BadParameter.__bases__[0]
FAILED, FETCH, LOCKED, USAGE = 1, 2, 3, 4
CODES = ((LockedError, LOCKED), ((SettingsError, SeedLoadError, QueryError, FollowUpNeededError), USAGE),
         (SeedError, FETCH), ((DatosoError, StoreError, OSError), FAILED))


class DatosoGroup(TyperGroup):
    """The commands of datoso, the plugins, and the seeds (a seed is loaded only when it is used)."""

    skipped: Sequence[str] = ()  # known only while the help is shown

    def _others(self) -> dict[str, Any]:
        own = set(super().list_commands(None))  # type: ignore[arg-type]
        plugins = {plugin.name: named(plugin.commands, plugin.name) for plugin in installed_plugins()[0]
                   if plugin.commands and plugin.name not in own}
        return dict.fromkeys(name for name in Seeds().names() if name not in own) | plugins

    def list_commands(self, ctx: typer.Context) -> list[str]:
        """Return the commands of datoso, then the others, then ``all``."""
        own = [name for name in super().list_commands(ctx) if name != 'all']
        return [*own, *self._others(), 'all']

    def get_command(self, ctx: typer.Context, cmd_name: str) -> Any:  # noqa: ANN401
        """Return a command, or make the one of a seed."""
        found = super().get_command(ctx, cmd_name)
        if found is not None:
            return found
        others = self._others()
        if others.get(cmd_name) or cmd_name not in others:
            return others.get(cmd_name)
        try:
            found = seed_command(Seeds().load(cmd_name))
        except SeedLoadError as exc:
            found = broken_command(cmd_name, exc)
        if cmd_name in self.skipped:
            text, style = SKIPPED
            found.short_help = f'[{style}]{text}[/{style}]{found.help}'
        return found

    def format_help(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        """Show the help, with a mark on the seeds that ``datoso all`` skips."""
        with contextlib.suppress(DatosoError, SettingsError, OSError):  # the help also works with wrong settings
            self.skipped = Datoso(load_settings()).skipped()
        super().format_help(*args, **kwargs)

    def make_context(self, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        """Read the arguments; wrong usage has its own exit code."""
        try:
            return super().make_context(*args, **kwargs)
        except UsageError as exc:
            exc.exit_code = USAGE
            raise

    def invoke(self, ctx: typer.Context) -> Any:  # noqa: ANN401
        """Run a command; an expected error is a message and an exit code."""
        try:
            return super().invoke(ctx)
        except UsageError as exc:
            exc.exit_code = USAGE
            raise
        except tuple(kind for kinds, _ in CODES for kind in (kinds if isinstance(kinds, tuple) else (kinds,))) as exc:
            if isinstance(exc, MigrationError) and exc.migration:
                show_migration(exc.migration)
            if not logger.hasHandlers():  # the settings themselves are wrong
                typer.echo(str(exc), err=True)
            logger.error('%s%s', exc, _hint(exc))
            logger.debug('Traceback:', exc_info=exc)
            raise typer.Exit(next(code for kinds, code in CODES if isinstance(exc, kinds))) from None


def _hint(exc: Exception) -> str:
    if not isinstance(exc, FollowUpNeededError):
        return ''
    keys = ', '.join(exc.keys[:3]) + (', …' if len(exc.keys) > 3 else '')  # noqa: PLR2004
    return f' ({keys}): --follow-up now, or --follow-up next for the next --process. Nothing was saved'


app = typer.Typer(cls=DatosoGroup, name=__app_name__, invoke_without_command=True, context_settings=CONTEXT,
                  rich_markup_mode='rich')


def show_version(value: bool) -> None:  # noqa: FBT001 - a typer callback
    """Print the version."""
    if value:
        print(__version__)
        raise typer.Exit


def _main(ctx: typer.Context, **values: Any) -> None:  # noqa: ANN401
    """Download ROM DAT files and organize them for ROMVault."""
    values.pop('version')
    session = session_of(ctx, values)
    if ctx.invoked_subcommand is None:
        home(ctx, session)


def home(ctx: typer.Context, session: Session) -> None:
    """Open the full-screen program of a plugin; without one, or without a terminal, show the help."""
    if session.interactive:
        plugin = next((one for one in session.app.plugins if one.home), None)
        if plugin:
            session.app.store  # noqa: B018 - a migration says what it did before the screen opens
            with silent_console():
                plugin.home(session.app, session.reporter)
            return
    typer.echo(ctx.get_help())
    if session.interactive:
        logger.info('To see and run the seeds here: pip install datoso_plugin_browser')
    raise typer.Exit(USAGE)


app.callback()(with_params([
    param('ctx', typer.Context),
    param('version', Annotated[bool, typer.Option('--version', help='Show the version', callback=show_version,
                                                  is_eager=True)], default=False), *GLOBALS], _main))
app.command('dat')(dat)
app.command('config')(config)
app.add_typer(seed_app, name='seed')
app.command('all', help='Run every installed seed, but not the ones that PROCESS.SkipSeeds names',
            rich_help_panel='Seeds')(all_command)


@app.command('import')
@command
def import_command(
    session: Session, *,
    ignore: Annotated[list[str] | None, typer.Option(
        '-i', '--ignore', callback=list_callback(),
        help='Skip the paths with this text, repeat or comma list')] = None,
    dry_run: Annotated[bool, typer.Option('-dr', '--dry-run', help='Only show what would be done')] = False,
) -> None:
    """Make the records of the DATs that are in the DatRoot; no file moves."""
    results = session.app.import_dats(ignore=ignore or (), dry_run=dry_run)
    for one in results:
        text = f'{one.result}: {one.place}' + (f' ({one.key})' if one.key else '') + (
            f': {one.reason}' if one.reason else '')
        {'error': logger.error, 'unknown': logger.warning, 'imported': logger.info}.get(
            one.result, logger.debug)('%s', text)
    counts = {kind: sum(one.result == kind for one in results) for kind in
              ('imported', 'known', 'unknown', 'skipped', 'error')}
    text = ', '.join(f'{number} {kind}' for kind, number in counts.items())
    logger.info('%s%s', 'Dry run: ' if dry_run else '', text)
    raise typer.Exit(FAILED if counts['error'] else 0)


@app.command('deduper')
@command
def deduper_command(  # noqa: PLR0913
    session: Session, *,
    input_: Annotated[str, typer.Option('-i', '--input', help='A DAT file, a folder, or "seed:name"')],
    parent: Annotated[list[str] | None, typer.Option(
        '-p', '--parent', help='Remove the roms of this DAT (file, folder or "seed:name"), repeat for several')] = None,
    auto_merge: Annotated[bool, typer.Option('-au', '--auto-merge', help='Remove its own repeated roms')] = False,
    output: Annotated[Path | None, typer.Option(
        '-o', '--output', help='Write here, and do not change the input')] = None,
    dry_run: Annotated[bool, typer.Option('-dr', '--dry-run', help='Only show what would be removed')] = False,
    crc_only: Annotated[bool, typer.Option('--crc-only', help=(
        'Also remove the roms that match only by CRC32 and size: different files can have the same '
        '(default: PROCESS.DedupeCrcOnly)'))] = False,
) -> None:
    """Remove from a DAT the roms that another DAT has."""
    exclusive(required=True, parent=parent, auto_merge=auto_merge)
    merged = session.app.dedupe(input_, parent or (), output=output.expanduser() if output else None,
                                automerge=auto_merge, crc_only=crc_only or None, dry_run=dry_run)
    if dry_run:
        session.show_list(merged.removed)
    logger.info('%s%i roms and %i games removed%s', 'Dry run: ' if dry_run else '', len(merged.removed), merged.games,
                '' if dry_run else f': {output or input_}')
    if merged.crc_only and not (crc_only or session.settings.boolean('PROCESS', 'DedupeCrcOnly')):
        logger.warning('%i roms match only by CRC32 and size, and stay (--crc-only removes them)', len(merged.crc_only))


@app.command('migrate')
@command
def migrate_command(
    session: Session, *,
    dry_run: Annotated[bool, typer.Option('-dr', '--dry-run', help='Only show what would be done')] = False,
) -> None:
    """Migrate the database of datoso 1.x (the first command that needs it does it too)."""
    done = session.app.migrate()
    if done is None:
        logger.info('There is no database of datoso 1.x to migrate')
    elif dry_run:
        show_migration(done)
        raise typer.Exit(FAILED if done.of('error') else 0)
    else:
        _ = session.app.store  # the first use migrates


@app.command('doctor')
@command
def doctor_command(
    session: Session, seed: Annotated[str | None, typer.Argument(help='Only this seed')] = None, *,
    backups: Annotated[bool, typer.Option('--backups', help='Also check every kept file (slow)')] = False,
) -> None:
    """Look for problems; nothing is changed."""
    errors = found = 0
    for problem in session.app.examine(seed, backups=backups):
        found += 1
        errors += problem.error
        (logger.error if problem.error else logger.warning)(
            '%s%s', f'{problem.seed}: ' if problem.seed else '', problem.text)
    say((f'{found} problems, {errors} of them errors', 'red' if errors else 'yellow' if found else 'green'))
    raise typer.Exit(FAILED if errors else 0)


@app.command('log')
@command
def log_command(session: Session) -> None:
    """Print the log file."""
    file = session.app.paths.log
    if not file.is_file():
        msg = f'there is no log file {file} (--logging writes it)'
        raise QueryError(msg)
    with file.open(encoding='utf-8', errors='replace') as lines:
        for line in lines:
            print(line, end='')
