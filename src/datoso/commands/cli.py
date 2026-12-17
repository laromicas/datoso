"""Typer CLI for datoso: built-in commands plus one lazily built command per installed seed."""
# ruff: noqa: FBT001, FBT002, PLR0913, PLR0917, ARG001
import functools
import inspect
import logging
import os
import sys
from argparse import Namespace
from collections.abc import Callable
from enum import StrEnum
from typing import Annotated, Any

import typer
from rich.markup import escape
from typer.core import TyperGroup

from datoso import __app_name__, __version__
from datoso.commands.commands import (
    command_config,
    command_dat,
    command_dat_interactive,
    command_deduper,
    command_doctor,
    command_import,
    command_log,
    command_seed,
    command_seed_details,
    command_seed_installed,
)
from datoso.commands.helpers.dat import wants_interactive
from datoso.commands.options import SeedOption, exclusive, list_callback
from datoso.commands.seed import CliHooks, Seed
from datoso.configuration import config
from datoso.configuration.logger import enable_logging, set_verbosity
from datoso.helpers import Bcolors
from datoso.helpers.plugins import seed_names

CONTEXT = {'help_option_names': ['-h', '--help']}
DAT_FIELDS = [
    'name', 'modifier', 'company', 'system', 'seed', 'date', 'path', 'system_type', 'full_name', 'automerge',
    'parent', 'version', 'prefix', 'suffix', 'status', 'new_file', 'file', 'mias', 'static_path',
]

DEBUG_HELP = 'Debug mode, seeds decide what it does (e.g. nointro pauses on fetch errors)'


def initial_setup(args: Namespace) -> None:
    """Apply the global flags that were given."""
    if getattr(args, 'no_color', False) or os.name == 'nt':
        Bcolors.no_color()
    if getattr(args, 'quiet', False):
        set_verbosity(logging.WARNING)
        config['COMMAND']['Quiet'] = 'true'
    if getattr(args, 'verbose', False):
        set_verbosity(logging.DEBUG)
        config['COMMAND']['Verbose'] = 'true'
    if getattr(args, 'debug', False):
        config['COMMAND']['Debug'] = 'true'
    if getattr(args, 'overwrite', False):
        config['PROCESS']['Overwrite'] = 'true'
    if getattr(args, 'logging', False):
        enable_logging()


def _param(name: str, annotation: Any, default: Any = inspect.Parameter.empty) -> inspect.Parameter:  # noqa: ANN401
    return inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=default, annotation=annotation)


GLOBAL_PARAMS = [
    _param('verbose', Annotated[bool, typer.Option('-v', '--verbose', help='Verbose output',
                                                   rich_help_panel='Global')], default=False),
    _param('quiet', Annotated[bool, typer.Option('-q', '--quiet', help='Only show warnings and errors',
                                                 rich_help_panel='Global')], default=False),
    _param('no_color', Annotated[bool, typer.Option('--no-color', help='Disable colors', rich_help_panel='Global')],
           default=False),
    _param('logging', Annotated[bool, typer.Option('--logging', help='Also log to the log file',
                                                   rich_help_panel='Global')], default=False),
    _param('debug', Annotated[bool, typer.Option('--debug', help=DEBUG_HELP, rich_help_panel='Global')],
           default=False),
]
GLOBAL_NAMES = [param.name for param in GLOBAL_PARAMS]


def with_params(params: list[inspect.Parameter], body: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap ``body`` in a function whose signature typer reads as ``params``."""
    def run(**values: Any) -> Any:  # noqa: ANN401
        return body(**values)
    run.__signature__ = inspect.Signature(params)
    run.__annotations__ = {param.name: param.annotation for param in params}
    run.__doc__ = body.__doc__
    return run


def global_options(func: Callable[..., Any]) -> Callable[..., Any]:
    """Also accept the global flags after the command (``datoso dat -a -v``)."""
    own = list(inspect.signature(func, eval_str=True).parameters.values())

    @functools.wraps(func)
    def body(**values: Any) -> Any:  # noqa: ANN401
        initial_setup(Namespace(**{name: values.pop(name) for name in GLOBAL_NAMES}))
        return func(**values)
    return with_params([*own, *GLOBAL_PARAMS], body)


class SeedGroup(TyperGroup):
    """Root group: built-in commands, then one command per installed seed, built only when used."""

    def list_commands(self, ctx: typer.Context) -> list[str]:
        """Built-in commands, the installed seeds, then ``all``."""
        builtin = [name for name in super().list_commands(ctx) if name != 'all']
        return [*builtin, *(name for name in seed_names() if name not in builtin), 'all']

    def get_command(self, ctx: typer.Context, cmd_name: str) -> Any:  # noqa: ANN401
        """Return a built-in command, or build the seed command (importing only that seed)."""
        command = super().get_command(ctx, cmd_name)
        if command is not None or cmd_name not in seed_names():
            return command
        try:
            return seed_command(cmd_name)
        except Exception as exc:  # noqa: BLE001
            return broken_command(cmd_name, exc)


app = typer.Typer(
    cls=SeedGroup, name=__app_name__, help='Update dats from different sources.', no_args_is_help=True,
    context_settings=CONTEXT, rich_markup_mode='rich',
)


def show_version(value: bool) -> None:
    """Print the version and exit."""
    if value:
        print(__version__)
        raise typer.Exit


@app.callback()
def main_callback(
    version: Annotated[bool, typer.Option('--version', help='Show version', callback=show_version,
                                          is_eager=True)] = False,
    verbose: Annotated[bool, typer.Option('-v', '--verbose', help='Verbose output')] = False,
    quiet: Annotated[bool, typer.Option('-q', '--quiet', help='Only show warnings and errors')] = False,
    no_color: Annotated[bool, typer.Option('--no-color', help='Disable colors')] = False,
    logging: Annotated[bool, typer.Option('--logging', help='Also log to the log file')] = False,
    debug: Annotated[bool, typer.Option('--debug', help=DEBUG_HELP)] = False,
) -> None:
    """Update dats from different sources."""
    initial_setup(Namespace(verbose=verbose, quiet=quiet, no_color=no_color, logging=logging, debug=debug))


@app.command('log', help='Show log')
@global_options
def log_command() -> None:
    """Show log."""
    command_log(Namespace())


class SaveDirectory(StrEnum):
    """Where ``config --save`` writes."""

    HOME = '~'
    CWD = '.'


def init_all_seeds() -> None:
    """Run every seed's ``init_config()`` so config shows their sections."""
    for name in seed_names():
        try:
            Seed(name=name)
        except Exception as exc:  # noqa: BLE001
            typer.secho(f'seed {name} failed to load: {exc}; run datoso doctor {name}', fg='yellow', err=True)


@app.command('config', help='Show configuration')
@global_options
def config_command(
    path: Annotated[bool, typer.Option('-p', '--path', help='Show where datoso keeps its files')] = False,
    save: Annotated[bool, typer.Option('-s', '--save', help='Save configuration to .datosorc')] = False,
    directory: Annotated[SaveDirectory, typer.Option('-d', '--directory',
                                                     help='Directory to save .datosorc')] = SaveDirectory.HOME,
    rules_update: Annotated[bool, typer.Option('-ru', '--rules-update',
                                               help='Update system rules from GoogleSheets Url')] = False,
    mia_update: Annotated[bool, typer.Option('-mu', '--mia-update', help='Update MIA from GoogleSheets Url')] = False,
    set_: Annotated[tuple[str, str] | None, typer.Option(
        '--set', metavar='CONFIGURATION VALUE',
        help=escape('Set Configuration Option separated by point with new value e.g. <PROCESS.Overwrite> <false>'),
    )] = None,
    get: Annotated[str | None, typer.Option('--get', metavar='CONFIGURATION',
                                            help='Get value of Configuration Option.')] = None,
    global_: Annotated[bool, typer.Option('-g', '--global',
                                          help='When set, saves to global config, enabled by default')] = False,
    local: Annotated[bool, typer.Option('-l', '--local', help=escape(
        'When set, saves to `.datosorc` in current directory, disabled by default'))] = False,
    package: Annotated[bool, typer.Option('--package', hidden=True)] = False,  # dev: update the package's copies
    migrate: Annotated[bool, typer.Option('--migrate', help=(
        'Move the pre-2.0 default database (~/.config/datoso) and downloads (~/.datoso/dats) to the XDG folders'
    ))] = False,
) -> None:
    """Show configuration."""
    exclusive(set=set_, get=get)
    exclusive(**{'global': global_, 'local': local})
    init_all_seeds()
    command_config(Namespace(
        path=path, save=save, directory=directory.value, rules_update=rules_update, mia_update=mia_update,
        set=list(set_) if set_ else None, get=get, local=local, migrate=migrate, bundled=package,
        **{'global': global_},
    ))


@app.command('doctor', help='Doctor installed seeds')
@global_options
def doctor_command(
    seed: Annotated[str | None, typer.Argument(help='Seed to doctor')] = None,
    repair: Annotated[bool, typer.Option('-r', '--repair', help='Try to repair seed(s)')] = False,
) -> None:
    """Doctor installed seeds."""
    command_doctor(Namespace(seed=seed, repair=repair))


class DatOutput(StrEnum):
    """Printed formats of ``datoso dat``."""

    TABLE = 'table'
    JSON = 'json'
    CSV = 'csv'


def on_terminal() -> bool:
    """Whether stdin and stdout are a terminal (the dat browser needs one)."""
    return sys.stdin.isatty() and sys.stdout.isatty()


@app.command('dat', help='Browse and edit dats (or print them, or change one)')
@global_options
def dat_command(
    command: Annotated[str | None, typer.Argument(help='Command to execute')] = None,
    dat_name: Annotated[str | None, typer.Option(
        '-d', '--dat-name', help='Select dat to update/check, must be in format "seed:name"')] = None,
    find: Annotated[str | None, typer.Option('-f', '--find', help=escape(
        'Select dats based on filter, they are "<field><operator><value>;...", '
        'valid operators are: =, !=, and ~='))] = None,
    all_: Annotated[bool, typer.Option('-a', '--all', help='Show all dats')] = False,
    details: Annotated[bool, typer.Option('-dt', '--details', help='Show details of dat')] = False,
    fields: Annotated[list[str] | None, typer.Option(
        '-fi', '--fields', callback=list_callback(DAT_FIELDS), autocompletion=lambda: DAT_FIELDS,
        help=f'Fields to show, repeat or comma list of: {", ".join(DAT_FIELDS)}')] = None,
    set_: Annotated[list[str] | None, typer.Option(
        '-s', '--set', help='Set a field: "field=value"; repeat it for several (or several parents), '
                            '"parent[1]=seed:name" replaces one parent')] = None,
    unset: Annotated[list[str] | None, typer.Option(
        '-u', '--unset', help='Clear a field ("parent[1]" removes one parent); repeatable')] = None,
    delete: Annotated[bool, typer.Option('--delete', help='Delete Dat')] = False,
    mark_mias: Annotated[bool, typer.Option('--mark-mias', help='Mark Dat MIAs')] = False,
    only_names: Annotated[bool, typer.Option('-on', '--only-names', help='Only show names (printed)')] = False,
    output: Annotated[DatOutput | None, typer.Option(
        '-o', '--output', help='Print as table, json or csv (json/csv: every field unless --fields)')] = None,
    interactive: Annotated[bool | None, typer.Option(
        '--interactive/--no-interactive',
        help='Browse and edit dats in a full-screen view (default on a terminal, unless an action or printed '
             'output is asked for)')] = None,
) -> None:
    """Change configuration in current dats."""
    exclusive(dat_name=dat_name, find=find, all=all_)
    exclusive(fields=fields, set=set_, unset=unset, delete=delete, mark_mias=mark_mias)
    if (set_ or unset or delete or mark_mias) and not (dat_name and ':' in dat_name):
        msg = '--set, --unset, --delete and --mark-mias need -d seed:name'
        raise typer.BadParameter(msg)
    args = Namespace(
        command=command, dat_name=dat_name, find=find, all=all_, details=details, fields=fields, set=set_,
        unset=unset, delete=delete, mark_mias=mark_mias, only_names=only_names,
        output=output.value if output else None, interactive=interactive,
    )
    if not wants_interactive(args, terminal=on_terminal()):
        command_dat(args)
        return
    if used := [name for name in ('fields', 'set', 'unset', 'delete', 'mark_mias', 'only_names', 'output')
                if getattr(args, name)]:
        msg = f'--interactive cannot be combined with {", ".join(used)}'
        raise typer.BadParameter(msg)
    command_dat_interactive(args)


seed_app = typer.Typer(help='Seed admin commands', no_args_is_help=True, context_settings=CONTEXT)
app.add_typer(seed_app, name='seed')


@seed_app.command('installed', help='List installed seeds')
@global_options
def seed_installed_command() -> None:
    """List installed seeds."""
    command_seed_installed(Namespace())


@seed_app.command('details', help='Show details of seed')
@global_options
def seed_details_command(seed: Annotated[str, typer.Argument(help='Seed to show details of')]) -> None:
    """Show details of seed."""
    command_seed_details(Namespace(seed=seed))


@app.command('import', help='Import dats from existing romvault')
@global_options
def import_command(
    ignore: Annotated[list[str] | None, typer.Option(
        '-i', '--ignore', callback=list_callback(), help='Ignore dats, repeat or comma list')] = None,
) -> None:
    """Import dats from existing romvault."""
    command_import(Namespace(ignore=ignore or []))


@app.command('deduper', help='Deduplicate dats, removes duplicates from input dat existing in parent dat')
@global_options
def deduper_command(
    input_: Annotated[str, typer.Option(
        '-i', '--input', help='Input dat file e.g. "redump:psx_child" or "/mnt/roms/redump_psx_child.dat"')],
    parent: Annotated[list[str] | None, typer.Option('-p', '--parent', help=(
        'Parent dat e.g. "redump:psx" or "/mnt/roms/redump_psx.dat"; repeat it for several parents'))] = None,
    auto_merge: Annotated[bool, typer.Option('-au', '--auto-merge',
                                             help='Auto merge dats, removes duplicates from input dat')] = False,
    output: Annotated[str | None, typer.Option('-o', '--output', help=(
        'If different from input.dat, must be a file path e.g. "/mnt/roms/redump_psx_child_deduped.dat"'))] = None,
    dry_run: Annotated[bool, typer.Option('-dr', '--dry-run',
                                          help='Do not write output file, just show actions')] = False,
    crc_only: Annotated[bool, typer.Option('--crc-only', help=(
        'Also remove roms that match the parent only by CRC32 + size (different files can share them); '
        'default: PROCESS.DedupeCrcOnly'))] = False,
) -> None:
    """Deduplicate dats."""
    exclusive(required=True, parent=parent, auto_merge=auto_merge)
    command_deduper(Namespace(input=input_, parent=parent, auto_merge=auto_merge, output=output, dry_run=dry_run,
                              crc_only=crc_only))


ACTIONS = Annotated[list[str] | None, typer.Option(
    '-a', '--actions', callback=list_callback(), help='Actions to execute, repeat or comma list',
    rich_help_panel='Process')]
SEED_PARAMS = [
    _param('details', Annotated[bool, typer.Option('-d', '--details', help='Show details of seed')], default=False),
    _param('fetch', Annotated[bool, typer.Option('-f', '--fetch', help='Fetch seed')], default=False),
    _param('process', Annotated[bool, typer.Option('-p', '--process', help='Process dats from seed',
                                                   rich_help_panel='Process')], default=False),
    _param('actions', ACTIONS, default=None),
    _param('filter', Annotated[str | None, typer.Option('-fd', '--filter', help='Filter dats to process',
                                                        rich_help_panel='Process')], default=None),
]
OVERWRITE = _param('overwrite', Annotated[bool, typer.Option('-o', '--overwrite', help='Force overwrite dats',
                                                             rich_help_panel='Process')], default=False)
CORE_PARAMS = [*SEED_PARAMS, OVERWRITE, *GLOBAL_PARAMS]
def option_strings(param: inspect.Parameter) -> set[str]:
    """Option strings a typer param declares (``Annotated`` keeps the first one in ``default``)."""
    opts = set()
    for info in getattr(param.annotation, '__metadata__', ()):
        decls = [info.default, *(getattr(info, 'param_decls', None) or ())]
        opts |= {opt for decl in decls if isinstance(decl, str) and decl.startswith('-') for opt in decl.split('/')}
    return opts


CORE_OPTS = {opt for param in CORE_PARAMS for opt in option_strings(param)} | set(CONTEXT['help_option_names'])


def run_seed(name: str, hooks: CliHooks, values: dict[str, Any], ctx: typer.Context | None = None) -> None:
    """Apply flags in order (globals, seed's init_config, seed options), then run the seed."""
    initial_setup(Namespace(overwrite=values.pop('overwrite'), **{key: values.pop(key) for key in GLOBAL_NAMES}))
    Seed(name=name)
    for option in hooks.options:
        option.store(name, values.pop(option.name))
    if hooks.seed_options:
        hooks.seed_options(**{key: values.pop(key) for key in seed_params(hooks)})
    if ctx is not None and ctx.invoked_subcommand:
        return
    command_seed(Namespace(seed=name, **values))


def seed_params(hooks: CliHooks) -> list[str]:
    """Names of the params of the seed's own ``seed_options()``."""
    return list(inspect.signature(hooks.seed_options, eval_str=True).parameters) if hooks.seed_options else []


def check_clashes(name: str, params: list[inspect.Parameter]) -> None:
    """Reject seed flags that reuse a core flag or parameter name."""
    core_names = {param.name for param in CORE_PARAMS} | {'ctx'}
    for param in params:
        clash = sorted(option_strings(param) & CORE_OPTS)
        if clash or param.name in core_names:
            msg = f'seed {name} redefines core option {", ".join(clash) or param.name}'
            raise ValueError(msg)


def seed_command(name: str) -> Any:  # noqa: ANN401
    """Click command for one seed: core flags, the seed's ``OPTIONS`` and ``seed_options()``, its ``commands``."""
    seed = Seed(name=name)
    hooks = seed.cli_hooks()
    own = [option.param() for option in hooks.options]
    if hooks.seed_options:
        own += [param.replace(kind=inspect.Parameter.KEYWORD_ONLY)
                for param in inspect.signature(hooks.seed_options, eval_str=True).parameters.values()]
    check_clashes(name, own)
    help_text = escape(seed.description())
    sub = typer.Typer(add_completion=False, context_settings=CONTEXT, rich_markup_mode='rich')
    if hooks.commands is None:
        sub.command(name=name, help=help_text, rich_help_panel='Seeds')(with_params(
            [*CORE_PARAMS, *own], lambda **values: run_seed(name, hooks, values)))
    else:
        ctx_param = _param('ctx', typer.Context)
        sub.callback(invoke_without_command=True, help=help_text, rich_help_panel='Seeds')(with_params(
            [ctx_param, *CORE_PARAMS, *own], lambda ctx, **values: run_seed(name, hooks, values, ctx)))
        sub.add_typer(hooks.commands)
    command = typer.main.get_command(sub)
    command.name = name
    return command


def broken_command(name: str, exc: Exception) -> Any:  # noqa: ANN401
    """Stand-in for a seed that failed to load: listed as broken, exits 1 when run."""
    message = f'seed {name} failed to load: {exc}; run datoso doctor {name}'

    def broken() -> None:
        typer.secho(message, fg='red', err=True)
        raise typer.Exit(1)
    sub = typer.Typer(add_completion=False)
    settings = {**CONTEXT, 'ignore_unknown_options': True, 'allow_extra_args': True}
    sub.command(name=name, help=escape(f'(broken) {exc}'), context_settings=settings, rich_help_panel='Seeds')(broken)
    command = typer.main.get_command(sub)
    command.name = name
    return command


@app.command('all', help='All installed seeds', rich_help_panel='Seeds')
def all_command(**values: Any) -> None:  # noqa: ANN401
    initial_setup(Namespace(**{key: values.pop(key) for key in GLOBAL_NAMES}))
    command_seed(Namespace(seed='all', **values))


_ALL_PARAMS = [
    *SEED_PARAMS,
    _param('exclude', Annotated[list[str] | None, typer.Option(
        '-e', '--exclude', callback=list_callback(), help='Exclude seed or seeds, repeat or comma list')],
        default=None),
    _param('only', Annotated[list[str] | None, typer.Option(
        '-o', '--only', callback=list_callback(), help='Only seed or seeds, repeat or comma list')], default=None),
    *GLOBAL_PARAMS,
]
all_command.__signature__ = inspect.Signature(_ALL_PARAMS)
all_command.__annotations__ = {param.name: param.annotation for param in _ALL_PARAMS}

__all__ = ['SeedOption', 'app']
