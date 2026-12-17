"""Tests for datoso.commands.options."""
import pytest
import typer

from datoso.commands.options import SeedOption, comma_list, exclusive
from datoso.configuration import config


@pytest.mark.parametrize(('values', 'expected'), [
    (None, None),
    ([], []),
    (['a'], ['a']),
    (['a,b', 'c'], ['a', 'b', 'c']),
    (['a, b,', ' c '], ['a', 'b', 'c']),
])
def test_comma_list(values, expected):
    assert comma_list(values) == expected


def test_comma_list_rejects_invalid_choices():
    with pytest.raises(typer.BadParameter, match='x, y not in: a, b'):
        comma_list(['a,x', 'y'], ['a', 'b'])


def test_exclusive():
    exclusive(a=None, b=False, c=[])
    exclusive(a='x', b=False)
    with pytest.raises(typer.BadParameter, match='--a and --mark-mias cannot be used together'):
        exclusive(a='x', mark_mias=True)
    with pytest.raises(typer.BadParameter, match='one of --a, --b is required'):
        exclusive(required=True, a=None, b=False)


def test_seed_option_name_and_opts():
    option = SeedOption('--headless/--visible', '-hl/-vi', kind=bool, config='headless')
    assert option.name == 'seed_opt_headless'
    assert option.opts == ['--headless', '--visible', '-hl', '-vi']
    assert SeedOption('-dl', '--down-loader', config='x').name == 'seed_opt_down_loader'
    with pytest.raises(ValueError, match='at least one flag'):
        SeedOption(config='x')


@pytest.mark.parametrize(('option', 'value', 'expected'), [
    (SeedOption('--x', kind=list, config='opt'), ['a', 'b'], 'a,b'),
    (SeedOption('--x/--no-x', kind=bool, config='opt'), False, 'False'),
    (SeedOption('--x', config='opt'), 'wget', 'wget'),
])
def test_seed_option_store(option, value, expected):
    option.store('optionstest', value)
    assert config['OPTIONSTEST']['opt'] == expected
    config.remove_section('OPTIONSTEST')


def test_seed_option_store_skips_unset_and_uses_section():
    SeedOption('--x', config='opt', section='OTHER_SECTION').store('optionstest', 'v')
    assert config['OTHER_SECTION']['opt'] == 'v'
    assert not config.has_section('OPTIONSTEST')
    SeedOption('--x', config='none').store('optionstest', None)
    assert not config.has_section('OPTIONSTEST')
    config.remove_section('OTHER_SECTION')


def test_seed_option_choice_param_is_enum():
    param = SeedOption('--src', choices=['a', 'b'], config='src').param()
    enum_type = param.annotation.__origin__.__args__[0]
    assert [member.value for member in enum_type] == ['a', 'b']
    assert param.default is None
