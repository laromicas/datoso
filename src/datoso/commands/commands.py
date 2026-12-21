"""Commands for datoso after parsing arguments."""
import configparser
import json
import logging
import os
import re
import sys
from argparse import Namespace
from pathlib import Path

from datoso import __app_name__
from datoso.commands.doctor import check_module, check_seed
from datoso.commands.helpers.dat import helper_command_dat
from datoso.commands.helpers.seed import command_seed_all, command_seed_parse_actions
from datoso.commands.seed import Seed
from datoso.configuration import config, paths
from datoso.database.models.dat import Dat
from datoso.errors import report
from datoso.helpers import Bcolors
from datoso.helpers.file_utils import parse_path
from datoso.helpers.plugins import installed_seeds, seed_description
from datoso.repositories.dat_file import DatFile, DirMultiDatFile
from datoso.repositories.dedupe import Dedupe
from datoso.seeds.rules import Rules
from datoso.seeds.unknown_seed import detect_seed

logger = logging.getLogger(__name__)


def command_deduper(args: Namespace) -> None:
    """Deduplicate dats, removes duplicates from input dat existing in parent dat."""
    if not args.parent and args.input.endswith(('.dat', '.xml')) and not args.auto_merge:
        logger.error('Parent dat is required when input is a dat file')
        sys.exit(1)
        return
    crc_only = getattr(args, 'crc_only', False) or None  # None: use PROCESS.DedupeCrcOnly
    try:
        merged = Dedupe(args.input, args.parent, crc_only=crc_only) if args.parent else Dedupe(args.input)
    except (LookupError, ValueError) as exc:
        report(exc.args[1] if len(exc.args) > 1 else exc, f'Cannot load {args.input} / {args.parent}')
        sys.exit(1)
    removed = merged.dedupe()
    if not removed:
        logger.info('Nothing to remove; %s left unchanged', args.input)
        return
    if args.dry_run:
        print(f'Dry run: {removed} roms would be removed from {args.input} (nothing saved)')
        print_removed_roms(merged)
        return
    merged.save(args.output)
    logger.info('Saved %s (%i roms removed)', args.output or args.input, removed)


DRY_RUN_LISTED = 20


def print_removed_roms(merged: Dedupe) -> None:
    """List the roms a dedupe removed (the first DRY_RUN_LISTED, or all of them with -v)."""
    datfiles = [datfile for datfile in merged.child.datfiles if datfile.merged_roms]
    roms = [(datfile, rom) for datfile in datfiles for rom in datfile.merged_roms]
    limit = None if config.getboolean('COMMAND', 'Verbose', fallback=False) else DRY_RUN_LISTED
    for datfile, rom in roms[:limit]:
        prefix = f'{Path(str(datfile.file)).name}: ' if len(datfiles) > 1 else ''
        print(f'  {prefix}{rom.get("name")}')
    if limit and len(roms) > limit:
        print(f'  … and {len(roms) - limit} more (use -v to list all)')


DAT_SUFFIXES = ('.dat', '.xml')


def find_dat_files(root: Path) -> list[Path]:
    """Every .dat/.xml file under root (any case), sorted."""
    return sorted(path for path in root.rglob('*') if path.is_file() and path.suffix.lower() in DAT_SUFFIXES)


def registered_dir_dats() -> set[Path]:
    """Folders the database already holds as directory DATs."""
    return {Path(dat['new_file']) for dat in Dat.all() if dat.get('new_file') and Path(dat['new_file']).is_dir()}


def command_import(args: Namespace) -> None:  # noqa: C901
    """Import the DATs in DatRoot into the database (a directory DAT is imported once, as its folder)."""
    dat_root = config.get('PATHS', 'DatPath', fallback='')
    dat_root_path = parse_path(dat_root) if dat_root else None

    if not dat_root_path or not dat_root_path.exists():
        logger.error('Dat root path not set or does not exist')
        sys.exit(1)
        return

    rules = Rules().rules
    ignore_regex = re.compile(config.get('IMPORT', 'IgnoreRegEx')) if config.get('IMPORT', 'IgnoreRegEx') else None
    dir_dats = registered_dir_dats()
    counts = dict.fromkeys(('imported', 'unknown', 'skipped', 'errors'), 0)

    for path in find_dat_files(dat_root_path):
        dat_name = str(path)
        if ignore_regex and ignore_regex.match(dat_name):
            continue
        if args.ignore and any(x in dat_name for x in args.ignore):
            logger.info('Ignoring %s', dat_name)
            continue
        if any(folder in path.parents for folder in dir_dats):
            counts['skipped'] += 1  # inside a directory DAT
            continue
        try:
            if DatFile.class_from_file(path) is None:
                logger.info('%s - skipped, not a DAT', dat_name)
                counts['skipped'] += 1
                continue
            seed, _class = detect_seed(dat_name, rules)
            target = _class.root_of(path) if issubclass(_class, DirMultiDatFile) else path
            dat = _class(file=str(target))
            dat.load()
            database = Dat(**{**dat.dict(), 'seed': seed, 'new_file': str(target)})
            database.save()
            database.flush()
        except LookupError:
            logger.warning('%s - no seed rule matches', dat_name)
            counts['unknown'] += 1
            continue
        except Exception as exc:  # noqa: BLE001
            report(exc, dat_name)
            counts['errors'] += 1
            continue
        if target != path:
            dir_dats.add(target)
        logger.info('%s - %s - %s', target, seed, _class.__name__)
        counts['imported'] += 1

    logger.info('Imported %i, no matching seed %i, skipped %i (not a DAT / inside a directory DAT), errors %i',
                counts['imported'], counts['unknown'], counts['skipped'], counts['errors'])
    if counts['errors']:
        sys.exit(1)


def command_dat(args: Namespace) -> None:
    """Make changes in dat config."""
    helper_command_dat(args)


def command_dat_interactive(args: Namespace) -> None:
    """Browse and edit the DATs in a full-screen view (needs a terminal); -d/-f set the starting filter.

    ``-d seed:name`` highlights that DAT; ``--details`` opens its edit form when exactly one DAT matches.
    """
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        logger.error('Interactive mode needs a terminal; use --no-interactive or --output')
        sys.exit(1)
    from datoso.commands.dat_browser import browse  # noqa: PLC0415  textual is loaded only here
    browse(args.find or args.dat_name or '', select=args.dat_name, open_form=bool(args.details))


def command_seed_installed(_) -> None:  # noqa: ANN001
    """List available seeds."""
    print('Installed seeds:')
    description_len = 60
    for seed, seed_module in installed_seeds().items():
        description = seed_description(seed_module)
        description = {description[0:description_len]+'...' if len(description) > description_len else description}
        seed_name = seed[12:]
        print(f'* {Bcolors.OKGREEN}{seed_name}{Bcolors.ENDC} - {description}')


def command_seed_details(args: Namespace) -> None:
    """Show details of a seed."""
    module = None
    for seed, seed_module in installed_seeds().items():
        if seed == f'{__app_name__}_seed_{args.seed}':
            module = seed_module
            break
    if not module:
        logger.error('Seed %s not installed', args.seed)
        sys.exit(1)
        return
    print(f'Seed {Bcolors.OKGREEN}{args.seed}{Bcolors.ENDC} details:')
    print(f'  * Name: {module.__name__}')
    print(f'  * Version: {module.__version__}')
    print(f'  * Author: {module.__author__}')
    print(f'  * Description: {module.__description__}')


ERROR_HINT = 'Use -v (or --logging) for more information'


def print_banner(action: str, seed: str) -> None:
    """Log the header of a seed action."""
    width = len(f'{action} seed {seed}')
    logger.info('%s\n%s%s seed %s%s%s\n%s', '=' * width, Bcolors.OKCYAN, action, Bcolors.OKGREEN, seed, Bcolors.ENDC,
                '-' * width)


def run_seed(args: Namespace) -> bool:
    """Fetch and/or process one seed; return False if anything failed."""
    try:
        seed = Seed(name=args.seed)
    except Exception as exc:  # noqa: BLE001
        report(exc, f'Errors loading seed {args.seed}')
        return False
    ok = True
    if getattr(args, 'fetch', False):
        print_banner('Fetching', args.seed)
        try:
            failed = seed.fetch()
        except Exception as exc:  # noqa: BLE001
            report(exc, f'Errors fetching {args.seed}')
            logger.info('%s; checking the seed:', ERROR_HINT)
            command_doctor(Namespace(seed=args.seed, repair=False))
            return False
        logger.info('%sFinished fetching %s%s%s', Bcolors.OKBLUE, Bcolors.OKGREEN, args.seed, Bcolors.ENDC)
        if failed:
            logger.error('%s: %i download(s) failed (see above); the downloaded files are still processed',
                         args.seed, failed)
            ok = False
    if getattr(args, 'process', False):
        print_banner('Processing', args.seed)
        errors = seed.process_dats(fltr=getattr(args, 'filter', None), actions_to_execute=args.actions)
        logger.info('%sFinished processing %s%s%s', Bcolors.OKBLUE, Bcolors.OKGREEN, args.seed, Bcolors.ENDC)
        if errors:
            logger.error('Errors processing %s: %i dats failed (see the lines marked Error). %s',
                         args.seed, errors, ERROR_HINT)
            return False
    return ok


def command_seed(args: Namespace) -> None:
    """Commands with the seed (must be installed)."""
    command_seed_parse_actions(args)
    if args.seed == 'all':
        failed = command_seed_all(args, run_seed)
        if failed:
            logger.error('Seeds with errors: %s', ', '.join(failed))
        sys.exit(1 if failed else 0)
    if getattr(args, 'details', False):
        command_seed_details(args)
    elif not run_seed(args):
        sys.exit(1)


def target_config_file(args: Namespace) -> Path:
    """``./.datosorc`` with -l/--local, else the user config file."""
    return Path.cwd() / '.datosorc' if getattr(args, 'local', False) else paths.config_file()


def command_config_save(args: Namespace) -> None:
    """Save config to file."""
    config_file = paths.config_file() \
        if args.directory == '~' \
        else Path.cwd() / '.datosorc'
    with open(config_file, 'w', encoding='utf-8') as file:
        config.write(file)
    logger.info('Config saved to %s', config_file)


def command_config_set(args: Namespace) -> None:
    """Set config value, if global is set, it will be set in datoso.ini file."""
    myconfig = args.set[0].split('.')
    expected_config_array_len = 2
    if len(myconfig) != expected_config_array_len:
        logger.error('Invalid config key %s, must be in <SECTION>.<Option> format', args.set[0])
        sys.exit(1)
    if myconfig[1] not in config[myconfig[0]]:
        logger.warning('Config option not found in current config file.')
        print('Do you want to continue?')
        if input('y/n: ').lower() != 'y':
            sys.exit(1)

    newconfig = configparser.ConfigParser(comment_prefixes='/', allow_no_value=True)
    newconfig.optionxform = lambda option: option
    file = target_config_file(args)
    newconfig.read(file)
    if not newconfig.has_section(myconfig[0]):
        newconfig.add_section(myconfig[0])
    newconfig[myconfig[0]][myconfig[1]] = args.set[1]
    with open(file, 'w', encoding='utf-8') as file:
        newconfig.write(file)
    if getattr(args, 'global', False):
        logger.info('Global config %s.%s set to %s', myconfig[0], myconfig[1], args.set[1])
    else:
        logger.info('Local Config %s.%s set to %s', myconfig[0], myconfig[1], args.set[1])


def command_config_get(args: Namespace) -> None:
    """Get active config value."""
    myconfig = args.get.split('.')
    expected_config_array_len = 2
    if len(myconfig) != expected_config_array_len:
        logger.error('Invalid config key %s, must be in <SECTION>.<Option> format', args.get)
        sys.exit(1)

    newconfig = None
    if getattr(args, 'local', False) or getattr(args, 'global', False):
        newconfig = configparser.ConfigParser(comment_prefixes='/', allow_no_value=True)
        newconfig.optionxform = lambda option: option
        file = target_config_file(args)
        newconfig.read(file)

        if newconfig and myconfig[0] in newconfig and myconfig[1] in newconfig[myconfig[0]]:
            logger.info('Configuration found in %s', file)
            print(f'{Bcolors.OKGREEN}{myconfig[0]}.{myconfig[1]}{Bcolors.ENDC} = ', end='')
            print(newconfig[myconfig[0]][myconfig[1]])
            return

    if myconfig[1] not in config[myconfig[0]]:
        logger.error('Invalid config option %s', args.get)
        sys.exit(1)

    if getattr(args, 'local', False) or getattr(args, 'global', False):
        logger.warning('Configuration not found in %s', file)
        logger.info('Showing current configuration')
    print(f'{Bcolors.OKGREEN}{myconfig[0]}.{myconfig[1]}{Bcolors.ENDC} = ', end='')
    print(config[myconfig[0]][myconfig[1]])


def command_config_rules_update(args: Namespace) -> None:
    """Update rules from google sheet."""
    from datoso.database.seeds import dat_rules
    logger.info('Updating rules')
    try:
        target = dat_rules.import_dats(bundled=getattr(args, 'bundled', False))
        logger.info('Rules updated: %s', target)
    except Exception as exc:  # noqa: BLE001
        report(exc, 'Error updating rules')
        logger.info(ERROR_HINT)
        command_doctor(args)


def command_config_mia_update(args: Namespace) -> None:
    """Update rules from google sheet."""
    from datoso.database.seeds import mia
    logger.info('Updating MIA')
    try:
        target = mia.import_mias(bundled=getattr(args, 'bundled', False))
        logger.info('MIA updated: %s', target)
    except Exception as exc:  # noqa: BLE001
        report(exc, 'Error updating MIA')
        logger.info(ERROR_HINT)
        command_doctor(args)

def command_config_path(_: Namespace) -> None:
    """Print where datoso keeps its files."""
    locations = [('config', paths.config_file()), ('database', paths.database_file()), ('log', paths.log_file()),
                 ('downloads', paths.download_dir()),
                 *((name, paths.reference_file(name)) for name in ('systems.json', 'mia.json'))]
    for label, path in locations:
        print(f'{label + ":":<14}{path}')
    for old, new in paths.legacy_moves():
        logger.warning('pre-2.0 location in use: %s (move it to %s with datoso config --migrate)', old, new)


def command_config_migrate(_: Namespace) -> None:
    """Move the pre-2.0 default database and downloads to the XDG locations."""
    moved = paths.migrate_legacy()
    for old, new in moved:
        logger.info('Moved %s to %s', old, new)
    if not moved:
        logger.info('Nothing to move: no pre-2.0 default location is in use')


def command_config(args: Namespace) -> None:
    """Config commands."""
    if args.save:
        command_config_save(args)
    elif args.set:
        command_config_set(args)
    elif args.get:
        command_config_get(args)
    elif args.rules_update:
        command_config_rules_update(args)
    elif args.mia_update:
        command_config_mia_update(args)
    elif args.path:
        command_config_path(args)
    elif getattr(args, 'migrate', False):
        command_config_migrate(args)
    else:
        config_dict = {s:dict(config.items(s)) for s in config.sections()}
        print(json.dumps(config_dict, indent=4))


def command_list(_) -> None:  # noqa: ANN001
    """List installed seeds."""
    description_len = 60
    for seed, seed_class in installed_seeds().items():
        description = seed_class.description()
        print(f'* {Bcolors.OKCYAN}{seed}{Bcolors.ENDC} - '
              f'{description[0:description_len] if len(description) > description_len else description}...')

def command_doctor(args: Namespace) -> None:
    """Doctor installed seeds."""
    if getattr(args, 'seed', False):
        seed = check_seed(args.seed)
        if not seed:
            logger.error('Seed module %s not found', args.seed)
            sys.exit(1)
        seed = seed if args.seed.startswith('datoso_seed_') else f'datoso_seed_{args.seed}'
        seeds = {seed: None}
    else:
        seeds = installed_seeds()
    for seed, module in seeds.items():
        logger.info('Checking seed %s%s%s', Bcolors.OKCYAN, seed, Bcolors.ENDC)
        check_module(seed, module, repair=args.repair)

def command_log(_) -> None:  # noqa: ANN001
    """Display the contents of the log file."""
    logfile = paths.log_file()
    os.system(f'cat {logfile}') # noqa: S605
