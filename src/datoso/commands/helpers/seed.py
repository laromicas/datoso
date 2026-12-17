"""Helper functions for the seed command."""
import logging
import re
import sys
from argparse import Namespace
from collections.abc import Callable

from datoso.configuration import config
from datoso.configuration.configuration import get_seed_name
from datoso.helpers.plugins import installed_seeds

logger = logging.getLogger(__name__)


def command_seed_parse_actions(args: Namespace) -> None:
    """Parse the actions."""
    if args.actions and len(args.actions) == 1:
            args.actions = args.actions[0].split(',')
    if not any([getattr(args, 'fetch', False), getattr(args, 'process', False), getattr(args, 'details', False)]):
        logger.error('No action specified (fetch, process, details)')
        sys.exit(1)

def command_seed_all(args: Namespace, run_seed: Callable[[Namespace], bool]) -> list[str]:
    """Run every seed (a failing seed doesn't stop the others); return the seeds that failed."""
    failed = []
    for seed in installed_seeds():
        seed_name = get_seed_name(seed)
        if (args.exclude and seed_name in args.exclude) or \
            (args.only and seed_name not in args.only):
            continue
        if config['PROCESS'].get('SeedIgnoreRegEx'):
            ignore_regex = re.compile(config['PROCESS']['SeedIgnoreRegEx'])
            if ignore_regex.match(seed_name):
                continue
        args.seed = seed_name
        if not run_seed(args):
            failed.append(seed_name)
    return failed
