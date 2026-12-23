"""The import rules of the seeds: which seed (and which of its sources) a DAT of the DatRoot comes from.

A rule: ``{'name', 'priority' (50), 'source' (a source folder; the first one if it is missing), 'rules': [...]}``. Each
condition is ``{'key', 'operator' ('eq'), 'value', 'case_sensitive' (True)}`` on a header field, and all must be true.
A rule with one condition can hold it directly. The highest priority is tried first.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping


def matches(rule: Mapping[str, Any], header: Mapping[str, Any]) -> bool:
    """Whether a header meets every condition of a rule (a rule with no condition matches nothing)."""
    conditions = rule.get('rules') or ([rule] if 'key' in rule else [])
    return bool(conditions) and all(
        comparator(header.get(one['key']), one.get('value'), one.get('operator', 'eq'),
                   case_sensitive=one.get('case_sensitive', True)) for one in conditions)


def _fold(value: Any) -> Any:  # noqa: ANN401
    """Casefold a string, or the strings in a list/tuple; anything else is returned unchanged."""
    if isinstance(value, str):
        return value.casefold()
    if isinstance(value, list | tuple):
        return type(value)(_fold(item) for item in value)
    return value


def comparator(  # noqa: C901, PLR0911, PLR0912
    key: Any, value: Any, operator: str = 'eq', *, case_sensitive: bool = True,  # noqa: ANN401
) -> bool:
    """Return a boolean based on the comparison of the key and value."""
    pattern, flags = value, 0 if case_sensitive else re.IGNORECASE
    if not case_sensitive:
        key, value = _fold(key), _fold(value)
    match operator:
        case 'eq' | 'equals' | '==':
            return key == value
        case 'ne' | 'not_equals' | '!=':
            return key != value
        case 'gt' | 'greater_than' | '>':
            return key > value
        case 'lt' | 'less_than' | '<':
            return key < value
        case 'ge' | 'greater_than_or_equals' | '>=':
            return key >= value
        case 'le' | 'less_than_or_equals' | '<=':
            return key <= value
        case 'in' | 'is_contained_in' | 'has':
            return key in value if value else False
        case 'ni' | 'not_in' | 'is_not_contained_in' | 'hasnt' | 'has_not':
            return key not in value if value else True
        case 're' | 'regex' | 'matches' | 'match' | 'matches_regex' | 'match_regex':
            return isinstance(key, str) and bool(re.search(pattern, key, flags))
        case 'nr' | 'not_regex' | 'not_matches' | 'not_match' | 'not_matches_regex' | 'not_match_regex':
            return not (isinstance(key, str) and re.search(pattern, key, flags))
        case 'sw' | 'starts_with':
            return key.startswith(value) if key else False
        case 'ew' | 'ends_with':
            return key.endswith(value) if key else False
        case 'ns' | 'not_starts_with':
            return not key.startswith(value) if key else True
        case 'nw' | 'not_ends_with':
            return not key.endswith(value) if key else True
        case 'co' | 'contains':
            return value in key if key else False
        case 'nc' | 'not_contains':
            return value not in key if key else True
        case 'ex' | 'exists':
            return bool(key)
        case 'nx' | 'not_exists' | 'not_exist' | 'not_exits' | 'not_exits':
            return not bool(key)
        case 'bt' | 'between' | 'in_range' | 'in_between':
            return value[0] <= key <= value[1] if value else False
        case 'nb' | 'not_between' | 'not_in_range' | 'not_in_between':
            return not (value[0] <= key <= value[1]) if value else True
        case 'is':
            return key is value
        case 'isnt' | 'is_not':
            return key is not value
    return False
