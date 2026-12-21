"""Rules: one broken seed must not break `datoso import` (B8)."""
import logging
from types import SimpleNamespace
from unittest import mock

from datoso.seeds.rules import Rules


def fake_locate(modules):
    def locate(name):
        module = modules[name]
        if isinstance(module, Exception):
            raise module
        return module
    return locate


def test_a_broken_seed_is_skipped_and_the_others_load(caplog):
    good = SimpleNamespace(get_rules=lambda: [{'name': 'low', 'priority': 1}, {'name': 'high', 'priority': 9}])
    failing = SimpleNamespace(get_rules=mock.Mock(side_effect=KeyError('seed')))
    modules = {'good.rules': good, 'broken.rules': RuntimeError('import failed'),
               'missing.rules': None, 'failing.rules': failing}
    seeds = {'good': None, 'broken': None, 'missing': None, 'failing': None}
    with mock.patch('datoso.seeds.rules.installed_seeds', return_value=seeds), \
         mock.patch('datoso.seeds.rules.locate', side_effect=fake_locate(modules)), \
         caplog.at_level(logging.ERROR, logger='datoso.errors'):
        rules = Rules().rules
    assert [rule['name'] for rule in rules] == ['high', 'low']
    for seed in ('broken', 'missing', 'failing'):
        assert f'{seed}: import rules skipped' in caplog.text
