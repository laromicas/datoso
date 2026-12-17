"""Helper functions for dat command."""
import csv
import json
import logging
import re
import sys
from argparse import Namespace
from pathlib import Path

from tabulate import tabulate
from tinydb.table import Document

from datoso.database.models.dat import Dat, parents_of
from datoso.helpers import Bcolors

logger = logging.getLogger(__name__)

FIND_OPERATORS = ('!=', '~=', '=')


def parse_find(text: str) -> list[tuple[str, str, str]]:
    """Parse ``field=value;field!=value;field~=regex`` into (field, operator, value) conditions."""
    conditions = []
    for raw in text.split(';'):
        part = raw.strip()
        if not part:
            continue
        found = [(part.find(operator), operator) for operator in FIND_OPERATORS if part.find(operator) > 0]
        if not found:
            msg = f'invalid filter "{part}": expected <field><operator><value>, operators are =, != and ~='
            raise ValueError(msg)
        index, operator = min(found)
        value = part[index + len(operator):].strip()
        if operator == '~=':
            try:
                re.compile(value)
            except re.error as exc:
                msg = f'invalid regex in "{part}": {exc}'
                raise ValueError(msg) from exc
        conditions.append((part[:index].strip(), operator, value))
    if not conditions:
        msg = 'empty filter'
        raise ValueError(msg)
    return conditions


def matches_find(dat: dict, conditions: list[tuple[str, str, str]]) -> bool:
    """Whether a dat record meets every condition (values are compared as text; a missing field is empty)."""
    for field, operator, value in conditions:
        stored = dat.get(field)
        texts = [str(item) for item in stored] or [''] if isinstance(stored, list) else \
            ['' if stored is None else str(stored)]  # a list field matches when any entry does
        if operator == '=' and value not in texts:
            return False
        if operator == '!=' and value in texts:
            return False
        if operator == '~=' and not any(re.search(value, text, re.IGNORECASE) for text in texts):
            return False
    return True


TABLE_FIELDS = ['seed', 'name', 'status']
DETAIL_FIELDS = ['seed', 'name', 'full_name', 'modifier', 'company', 'system', 'system_type', 'date', 'path',
                 'automerge', 'parent']
OUTPUTS = ('table', 'json', 'csv')
ACTIONS = ('set', 'unset', 'delete', 'mark_mias')


def wants_interactive(args: Namespace, *, terminal: bool) -> bool:
    """Whether ``datoso dat`` opens the browser: unless an action or printed output is asked for, on a terminal.

    ``args.interactive`` is ``True``/``False`` from --interactive/--no-interactive, ``None`` when not given.
    """
    if args.interactive is not None:
        return args.interactive
    prints = args.only_names or args.fields or args.output or any(getattr(args, name) for name in ACTIONS)
    return terminal and not prints


def dat_fields(args: Namespace, dats: list) -> list[str]:
    """Return the columns to print: json/csv export every stored field, a table only the short list (unless asked)."""
    if args.fields:
        return list(dict.fromkeys(['seed', 'name', *args.fields])) if args.output in (None, 'table') \
            else list(args.fields)
    if args.output in ('json', 'csv'):
        return list(dict.fromkeys(['seed', 'name', *(key for dat in dats for key in dat)]))
    return DETAIL_FIELDS if args.details else TABLE_FIELDS


def cell(value: object, separator: str) -> object:
    """Return a printable value: a list joined with ``separator``, ``None`` as empty."""
    if value is None:
        return ''
    return separator.join(str(item) for item in value) if isinstance(value, list) else value


def print_dats(args: Namespace, dats: list) -> None:
    """Print dats as names (-on), a table (default), JSON or CSV (--output)."""
    if getattr(args, 'only_names', False):
        for dat in dats:
            print(f"{dat['seed']}:{dat['name']}")
        return
    fields = dat_fields(args, dats)
    output = getattr(args, 'output', None) or 'table'
    if output == 'json':
        print(json.dumps([{key: dat.get(key) for key in fields} for dat in dats], indent=2, ensure_ascii=False,
                         default=str))
        return
    if output == 'csv':
        writer = csv.DictWriter(sys.stdout, fieldnames=fields, extrasaction='ignore', lineterminator='\n')
        writer.writeheader()
        writer.writerows({key: cell(dat.get(key), '; ') for key in fields} for dat in dats)
        return
    rows = []
    for dat in dats:
        row = {key: cell(dat[key], ', ') for key in fields if dat.get(key) is not None}
        if 'status' in fields:
            row['status'] = dat.get('status') or 'enabled'
        rows.append(row)
    print(tabulate(rows, headers='keys', tablefmt='psql'))

def command_dat_name_search(args: Namespace) -> None:
    """Search for a dat by name."""
    from tinydb import Query
    query = Query()

    logger.info('No "seed:name" given; showing results for filter: %sname~=%s%s',
                Bcolors.OKCYAN, args.dat_name, Bcolors.ENDC)
    name = args.dat_name
    result = Dat.search(query.name.matches(r'^.*' + name + r'.*', flags=re.IGNORECASE))
    print_dats(args, result)

def dat_key(dat: dict) -> str:
    """``seed:name`` of a DAT."""
    return f"{dat.get('seed')}:{dat.get('name')}"


def check_parent(value: str | None, dat: dict, dats: dict) -> str | None:
    """Return why ``value`` can't be a parent: ``seed:name`` of another DAT, or a .dat/.xml file or DAT folder."""
    if value is None:
        return None
    if ':' in value:
        if value == dat_key(dat):
            return 'a DAT cannot be its own parent'
        if value.count(':') != 1 or value not in {dat_key(other) for other in dats.values()}:
            return f'no DAT {value} in the database (pick one, or give a .dat/.xml file or folder)'
        return None
    path = Path(value).expanduser()
    if (path.is_file() and path.suffix.lower() in ('.dat', '.xml')) or path.is_dir():
        return None
    return f'{value} is not a .dat/.xml file or a folder'


def check_parents(values: list, dat: dict, dats: dict) -> str | None:
    """Return why one of ``values`` can't be a parent (see ``check_parent``), or ``None``."""
    return next((f'{value}: {error}' for value in values if (error := check_parent(value, dat, dats))), None)


LIST_FIELDS = ('parent',)  # set with repeated --set field=…, one entry with --set field[i]=…
ASSIGNMENT = re.compile(r'^(\w+)(?:\[(\d+)\])?=(.*)$', re.DOTALL)
UNASSIGNMENT = re.compile(r'^(\w+)(?:\[(\d+)\])?$')


def parse_sets(items: list[str]) -> tuple[dict, dict]:
    """Split ``--set`` items into ``{field: [values]}`` and ``{list field: [(index, value)]}``."""
    plain, indexed = {}, {}
    for item in items:
        if not (match := ASSIGNMENT.match(item)):
            msg = f'invalid --set {item!r}: use "field=value" or "field[index]=value"'
            raise ValueError(msg)
        key, index, value = match.groups()
        if index is None:
            plain.setdefault(key, []).append(value)
            continue
        if key not in LIST_FIELDS:
            msg = f'{key} is not a list: only {", ".join(LIST_FIELDS)} take [index]'
            raise ValueError(msg)
        indexed.setdefault(key, []).append((int(index), value))
    return plain, indexed


def set_changes(record: dict, items: list[str]) -> dict:
    """Return the fields ``--set`` changes (raise ``ValueError`` on a bad one).

    ``field=value`` sets a field (repeated for a list field: ``parent=a`` ``parent=b``); ``field[i]=value`` replaces
    entry ``i`` of a list field (``i`` equal to its length appends).
    """
    plain, indexed = parse_sets(items)
    if mixed := plain.keys() & indexed.keys():
        msg = f'--set {", ".join(mixed)}=… and …[index]=… cannot be mixed'
        raise ValueError(msg)
    changes = {}
    for key, values in plain.items():
        if key in LIST_FIELDS:
            changes[key] = values
        elif len(values) > 1:
            msg = f'--set {key} given more than once'
            raise ValueError(msg)
        else:
            changes[key] = parse_value(values[0])
    for key, entries in indexed.items():
        current = parents_of(record.get(key))
        for index, value in entries:
            if index > len(current):
                msg = f'{key}[{index}] is out of range ({key} has {len(current)})'
                raise ValueError(msg)
            current[index:index + 1] = [value]
        changes[key] = current
    return changes


def unset_changes(record: dict, items: list[str]) -> dict:
    """Return the fields ``--unset`` clears: ``field`` (a list field becomes empty), or ``field[i]`` (that entry)."""
    changes, removed = {}, {}
    for item in items:
        if not (match := UNASSIGNMENT.match(item)):
            msg = f'invalid --unset {item!r}: use "field" or "field[index]"'
            raise ValueError(msg)
        key, index = match.groups()
        if index is None:
            changes[key] = [] if key in LIST_FIELDS else None
        elif key not in LIST_FIELDS:
            msg = f'{key} is not a list: only {", ".join(LIST_FIELDS)} take [index]'
            raise ValueError(msg)
        else:
            removed.setdefault(key, set()).add(int(index))
    for key, indexes in removed.items():
        current = parents_of(record.get(key))
        if bad := sorted(index for index in indexes if index >= len(current)):
            msg = f'{key}[{bad[0]}] is out of range ({key} has {len(current)})'
            raise ValueError(msg)
        changes[key] = [value for index, value in enumerate(current) if index not in indexes]
    return changes


def parse_value(value: str) -> int | bool | str | None:
    """Parse the value."""
    if value.isdigit():
        value = int(value)
    elif value.lower() == 'true':
        value = True
    elif value.lower() == 'false':
        value = False
    elif value.lower() in ('none', 'null'):
        value = None
    return value

def command_dat_name_set(args: Namespace, dat: Dat, seed: str, name: str, result: Document) -> None:
    """Set (--set) or clear (--unset) fields of a dat; parents are checked first."""
    try:
        changes = set_changes(result, args.set or []) if args.set else unset_changes(result, args.unset or [])
    except ValueError as exc:
        logger.error('%s', exc)  # noqa: TRY400 (a bad argument, not a crash)
        sys.exit(1)
    if 'parent' in changes and (error := check_parents(changes['parent'], result,
                                                       {str(doc.doc_id): doc for doc in Dat.all()})):
        logger.error('%s', error)
        sys.exit(1)
    dat.update(changes, doc_ids=[result.doc_id])
    dat.flush()
    for key, value in changes.items():
        logger.info('Dat %s:%s %s set to %s', seed, name, key, value)
    sys.exit(0)

def command_dat_name(args: Namespace) -> None:
    """Show a dat by name."""
    splitted = args.dat_name.split(':')
    expected_dat_array_len = 2
    if len(splitted) != expected_dat_array_len:
        command_dat_name_search(args)
        return
    seed, name = splitted
    dat = Dat(seed=seed, name=name)
    result = dat.get_one()
    if not result:
        logger.error('Dat %s:%s not found', seed, name)
        sys.exit(1)
    if args.set or args.unset:
        command_dat_name_set(args, dat, seed, name, result)
    if args.delete:
        dat.remove(doc_ids=[result.doc_id])
        dat.flush()
        logger.info('Dat %s:%s removed', seed, name)
        sys.exit(0)
    if args.mark_mias:
        from datoso.mias.mia import mark_mias
        mark_mias(dat_file=result['new_file'])
        logger.info('Dat %s:%s: MIAs marked', seed, name)
        sys.exit(0)
    print_dats(args, [result])

def helper_command_dat(args: Namespace) -> None:
    """Make changes in dat config."""
    if args.dat_name:
        # Show dat by name
        command_dat_name(args)
    elif args.all or not args.find:
        # Show all dats
        print_dats(args, Dat.all())

    elif args.find:
        try:
            conditions = parse_find(args.find)
        except ValueError as exc:
            logger.error('%s', exc)  # noqa: TRY400 (a bad filter, not a crash)
            sys.exit(1)
        logger.info('Showing results for filter: %s%s%s', Bcolors.OKCYAN, args.find, Bcolors.ENDC)
        print_dats(args, [dat for dat in Dat.all() if matches_find(dat, conditions)])
