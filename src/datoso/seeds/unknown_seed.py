"""Unknown seed, detects version and type of dat already in DatRoot."""
import logging

from datoso.domain.rules import comparator
from datoso.repositories.dat_file import DatFile, DatFileTypes

logger = logging.getLogger(__name__)


def detect_from_rules(dat: DatFile, rules: list) -> tuple[str, DatFile]:
    """Detect the seed for a dat file."""
    for rule_details in rules:
        if rule_details.get('type', False) in [e.value for e in DatFileTypes] \
            and not isinstance(dat, DatFileTypes(rule_details['type']).cls):
            continue
        found = True
        for rule in rule_details['rules']:
            if not comparator(dat.header.get(rule['key']), rule['value'], rule.get('operator', 'eq'),
                              case_sensitive=rule.get('case_sensitive', True)):
                found = False
                break
        if found:
            return rule_details['seed'], rule_details['_class']
    return None, None

def detect_seed(dat_file: str, rules: list) -> tuple[str, DatFile]:
    """Detect the seed for a dat file."""
    try:
        dat = DatFile.from_file(file=dat_file)
        seed, _class = detect_from_rules(dat, rules)
        if _class:
            return seed, _class
    except Exception:
        logger.debug('Error detecting the seed of %s', dat_file, exc_info=True)
        raise
    msg = f'Unknown seed type {dat_file}'
    raise LookupError(msg)
