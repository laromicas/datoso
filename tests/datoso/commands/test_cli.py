"""Tests for the typer CLI (datoso.commands.cli)."""
import importlib
import sys
import textwrap
from argparse import Namespace
from unittest import mock

import pytest
from typer.testing import CliRunner

from datoso import __version__
from datoso.commands import cli
from datoso.configuration import config

runner = CliRunner()
REAL_SETUP = cli.initial_setup
REAL_INIT_ALL = cli.init_all_seeds
GLOBALS_OFF = {'verbose': False, 'quiet': False, 'no_color': False, 'logging': False, 'debug': False}


@pytest.fixture(autouse=True)
def no_setup(monkeypatch):
    """Keep global flags from changing config; record what they were."""
    setup = mock.Mock()
    monkeypatch.setattr(cli, 'initial_setup', setup)
    monkeypatch.setattr(cli, 'init_all_seeds', mock.Mock())
    return setup


def invoke(argv):
    return runner.invoke(cli.app, argv, catch_exceptions=False)


def called_with(handler_name, argv, monkeypatch):
    handler = mock.Mock()
    monkeypatch.setattr(cli, handler_name, handler)
    result = invoke(argv)
    assert result.exit_code == 0, result.output
    handler.assert_called_once()
    return vars(handler.call_args.args[0])


DAT = {'command': None, 'dat_name': None, 'find': None, 'all': False, 'details': False, 'fields': None,
       'set': None, 'unset': None, 'delete': False, 'mark_mias': False, 'only_names': False, 'output': None,
       'interactive': None}
CONFIG = {'path': False, 'save': False, 'directory': '~', 'rules_update': False, 'mia_update': False, 'set': None,
          'get': None, 'local': False, 'global': False, 'migrate': False, 'bundled': False}
DEDUPER = {'input': 'redump:psx', 'parent': None, 'auto_merge': False, 'output': None, 'dry_run': False,
           'crc_only': False}
SEED_ALL = {'seed': 'all', 'details': False, 'fetch': False, 'process': False, 'actions': None, 'filter': None,
            'exclude': None, 'only': None}

# Old argparse command lines that must parse to the same handler arguments.
PARITY = [
    (['log'], 'command_log', {}),
    (['config'], 'command_config', CONFIG),
    (['config', '-p'], 'command_config', {**CONFIG, 'path': True}),
    (['config', '--migrate'], 'command_config', {**CONFIG, 'migrate': True}),
    (['config', '-ru', '--package'], 'command_config', {**CONFIG, 'rules_update': True, 'bundled': True}),
    (['config', '-s', '-d', '.'], 'command_config', {**CONFIG, 'save': True, 'directory': '.'}),
    (['config', '-ru'], 'command_config', {**CONFIG, 'rules_update': True}),
    (['config', '--rules-update'], 'command_config', {**CONFIG, 'rules_update': True}),
    (['config', '-mu'], 'command_config', {**CONFIG, 'mia_update': True}),
    (['config', '--set', 'PROCESS.Overwrite', 'true', '-l'], 'command_config',
     {**CONFIG, 'set': ['PROCESS.Overwrite', 'true'], 'local': True}),
    (['config', '--get', 'PROCESS.Overwrite', '-g'], 'command_config',
     {**CONFIG, 'get': 'PROCESS.Overwrite', 'global': True}),
    (['doctor'], 'command_doctor', {'seed': None, 'repair': False}),
    (['doctor', 'nointro', '-r'], 'command_doctor', {'seed': 'nointro', 'repair': True}),
    (['dat', '-a'], 'command_dat', {**DAT, 'all': True}),
    (['dat', '-a', '-on'], 'command_dat', {**DAT, 'all': True, 'only_names': True}),
    (['dat', '-d', 'redump:psx', '-dt'], 'command_dat', {**DAT, 'dat_name': 'redump:psx', 'details': True}),
    (['dat', '-f', 'seed=redump', '-fi', 'name', '-fi', 'system'], 'command_dat',
     {**DAT, 'find': 'seed=redump', 'fields': ['name', 'system']}),
    (['dat', '-d', 'x:y', '-s', 'status=disabled'], 'command_dat', {**DAT, 'dat_name': 'x:y', 'set': ['status=disabled']}),
    (['dat', '-d', 'x:y', '-s', 'parent=a:b', '-s', 'parent[1]=c:d'], 'command_dat',
     {**DAT, 'dat_name': 'x:y', 'set': ['parent=a:b', 'parent[1]=c:d']}),
    (['dat', '-d', 'x:y', '-u', 'parent'], 'command_dat', {**DAT, 'dat_name': 'x:y', 'unset': ['parent']}),
    (['dat', '-d', 'x:y', '--delete'], 'command_dat', {**DAT, 'dat_name': 'x:y', 'delete': True}),
    (['dat', '-d', 'x:y', '--mark-mias'], 'command_dat', {**DAT, 'dat_name': 'x:y', 'mark_mias': True}),
    (['dat', 'cmd', '-a'], 'command_dat', {**DAT, 'command': 'cmd', 'all': True}),
    (['seed', 'installed'], 'command_seed_installed', {}),
    (['seed', 'details', 'redump'], 'command_seed_details', {'seed': 'redump'}),
    (['import'], 'command_import', {'ignore': []}),
    (['import', '-i', 'a'], 'command_import', {'ignore': ['a']}),
    (['deduper', '-i', 'redump:psx', '-au'], 'command_deduper', {**DEDUPER, 'auto_merge': True}),
    (['deduper', '-i', 'redump:psx', '-p', 'redump:p', '--crc-only'], 'command_deduper',
     {**DEDUPER, 'parent': ['redump:p'], 'crc_only': True}),
    (['deduper', '-i', 'redump:psx', '-p', 'redump:a', '-p', 'nointro:b'], 'command_deduper',
     {**DEDUPER, 'parent': ['redump:a', 'nointro:b']}),
    (['deduper', '-i', 'redump:psx', '-p', 'redump:p', '-o', 'out.dat', '-dr'], 'command_deduper',
     {**DEDUPER, 'parent': ['redump:p'], 'output': 'out.dat', 'dry_run': True}),
    (['all', '-f', '-p'], 'command_seed', {**SEED_ALL, 'fetch': True, 'process': True}),
    (['all', '-p', '-a', 'Copy', '-fd', 'PSX', '-e', 'redump', '-o', 'nointro'], 'command_seed',
     {**SEED_ALL, 'process': True, 'actions': ['Copy'], 'filter': 'PSX', 'exclude': ['redump'], 'only': ['nointro']}),
    (['all', '-e', 'redump', '-e', 'tdc'], 'command_seed', {**SEED_ALL, 'exclude': ['redump', 'tdc']}),
]

# Intentional changes from the argparse CLI.
CHANGES = [
    (['dat', '-a', '-fi', 'name,system'], 'command_dat', {**DAT, 'all': True, 'fields': ['name', 'system']}),
    (['import', '-i', 'a,b', '-i', 'c'], 'command_import', {'ignore': ['a', 'b', 'c']}),
    (['all', '-p', '-a', 'LoadDatFile,Copy'], 'command_seed',
     {**SEED_ALL, 'process': True, 'actions': ['LoadDatFile', 'Copy']}),
    (['all', '-o', 'redump,nointro'], 'command_seed', {**SEED_ALL, 'only': ['redump', 'nointro']}),
    (['dat', '-a', '-o', 'json'], 'command_dat', {**DAT, 'all': True, 'output': 'json'}),
    (['dat', '--no-interactive'], 'command_dat', {**DAT, 'interactive': False}),
]


@pytest.mark.parametrize(('argv', 'handler', 'expected'), PARITY + CHANGES)
def test_argv_parity(argv, handler, expected, monkeypatch):
    assert called_with(handler, argv, monkeypatch) == expected


@pytest.mark.parametrize('argv', [
    ['dat', '--interactive', '-on'],
    ['dat', '--interactive', '-o', 'csv'],
    ['dat', '-a', '-f', 'x=y'],
    ['dat', '-a', '-s', 'status=disabled'],
    ['dat', '-d', 'nointro', '--delete'],
    ['dat', '-o', 'xml'],
    ['dat', '-a', '-d', 'x:y'],
    ['dat', '-a', '-dt', '--delete'],
    ['dat', '-a', '-fi', 'nope'],
    ['config', '--set', 'A.b', 'c', '--get', 'A.b'],
    ['config', '-g', '-l'],
    ['config', '-d', 'elsewhere'],
    ['deduper', '-i', 'x'],
    ['deduper', '-i', 'x', '-p', 'y', '-au'],
    ['deduper'],
    ['--proc'],
])
def test_usage_errors(argv, monkeypatch):
    for name in ('command_dat', 'command_config', 'command_deduper'):
        monkeypatch.setattr(cli, name, mock.Mock())
    result = invoke(argv)
    assert result.exit_code == 2, result.output


def test_abbreviations_are_not_accepted(monkeypatch):
    monkeypatch.setattr(cli, 'command_seed', mock.Mock())
    assert invoke(['all', '--proc']).exit_code == 2


def test_version_and_help():
    assert invoke(['--version']).output.strip() == __version__
    assert 'Commands' in invoke(['-h']).output
    assert 'Usage' in invoke([]).output
    assert '--install-completion' in invoke(['--help']).output
    assert '--dat-name' in invoke(['dat', '-h']).output


@pytest.mark.parametrize(('argv', 'flags'), [
    (['-v', 'log'], {'verbose': True}),
    (['log', '-v'], {'verbose': True}),
    (['dat', '-a', '-q', '--no-color', '--logging'], {'quiet': True, 'no_color': True, 'logging': True}),
    (['--debug', 'log'], {'debug': True}),
    (['log', '--debug'], {'debug': True}),
])
def test_global_flags_before_or_after_command(argv, flags, no_setup, monkeypatch):
    monkeypatch.setattr(cli, 'command_log', mock.Mock())
    monkeypatch.setattr(cli, 'command_dat', mock.Mock())
    assert invoke(argv).exit_code == 0
    assert any(vars(call.args[0]) == {**GLOBALS_OFF, **flags} for call in no_setup.call_args_list)


def test_initial_setup_applies_flags(monkeypatch):
    verbosity, logging_on, no_color = mock.Mock(), mock.Mock(), mock.Mock()
    monkeypatch.setattr(cli, 'set_verbosity', verbosity)
    monkeypatch.setattr(cli, 'enable_logging', logging_on)
    monkeypatch.setattr(cli.Bcolors, 'no_color', no_color)
    monkeypatch.setitem(config['COMMAND'], 'Quiet', 'false')
    monkeypatch.setitem(config['COMMAND'], 'Verbose', 'false')
    monkeypatch.setitem(config['PROCESS'], 'Overwrite', 'false')
    monkeypatch.setitem(config['COMMAND'], 'Debug', 'false')
    REAL_SETUP(Namespace(quiet=True, verbose=True, no_color=True, logging=True, overwrite=True, debug=True))
    assert config['COMMAND']['Debug'] == 'true'
    assert config['COMMAND']['Quiet'] == 'true'
    assert config['COMMAND']['Verbose'] == 'true'
    assert config['PROCESS']['Overwrite'] == 'true'
    assert verbosity.call_count == 2
    logging_on.assert_called_once()
    no_color.assert_called_once()


# Fake seeds: real packages on sys.path, found by pkgutil like installed seeds.
FAKES = {
    'clilayer': '''
        from typing import Annotated
        import typer
        from datoso.commands.options import SeedOption
        OPTIONS = [
            SeedOption('-i', '--include', kind=list, choices=['a', 'b'], config='include'),
            SeedOption('--headless/--visible', '-hl/-vi', kind=bool, config='headless'),
            SeedOption('-dl', '--downloader', choices=['wget', 'curl'], config='DownloadUtility'),
        ]
        calls = []
        def seed_options(*, mode: Annotated[str | None, typer.Option('--mode')] = None) -> None:
            calls.append(mode)
        def init_config():
            from datoso.configuration import config
            if not config.has_section('CLILAYER'):
                config['CLILAYER'] = {'include': '', 'headless': 'True'}
    ''',
    'clicmd': '''
        import typer
        commands = typer.Typer()
        ran = []
        @commands.command('hello')
        def hello(name: str = 'x') -> None:
            ran.append(name)
    ''',
    'clinoargs': None,
    'clilegacy': '''
        def seed_args(parser):
            return parser
        def post_parser(args):
            pass
    ''',
    'clibroken': 'raise ImportError("boom")',
    'cliclash': '''
        from datoso.commands.options import SeedOption
        OPTIONS = [SeedOption('-p', '--pages', config='pages')]
    ''',
}


@pytest.fixture
def fake_seeds(tmp_path, monkeypatch):
    for name, args in FAKES.items():
        package = tmp_path / f'datoso_seed_{name}'
        package.mkdir()
        (package / '__init__.py').write_text(f'__description__ = "fake {name}"\n__prefix__ = "{name}"\n')
        if args is not None:
            (package / 'args.py').write_text(textwrap.dedent(args))
    monkeypatch.syspath_prepend(str(tmp_path))
    importlib.invalidate_caches()
    yield
    for module in [m for m in sys.modules if m.startswith('datoso_seed_cli')]:
        del sys.modules[module]
    for section in ('CLILAYER', 'CLICMD', 'CLINOARGS'):
        config.remove_section(section)


@pytest.fixture
def seed_handler(monkeypatch):
    handler = mock.Mock()
    monkeypatch.setattr(cli, 'command_seed', handler)
    return handler


SEED = {'details': False, 'fetch': False, 'process': False, 'actions': None, 'filter': None}


@pytest.mark.usefixtures('fake_seeds')
def test_seed_layers(seed_handler, no_setup):
    result = invoke(['clilayer', '-p', '-a', 'Copy,Dedupe', '-o', '-i', 'a,b', '-vi', '-dl', 'curl', '--mode', 'm'])
    assert result.exit_code == 0, result.output
    assert vars(seed_handler.call_args.args[0]) == {
        **SEED, 'seed': 'clilayer', 'process': True, 'actions': ['Copy', 'Dedupe']}
    assert vars(no_setup.call_args.args[0]) == {**GLOBALS_OFF, 'overwrite': True}
    assert dict(config['CLILAYER']) == {'include': 'a,b', 'headless': 'False', 'DownloadUtility': 'curl'}
    assert sys.modules['datoso_seed_clilayer.args'].calls == ['m']


@pytest.mark.usefixtures('fake_seeds')
def test_seed_options_untouched_when_not_given(seed_handler):
    assert invoke(['clilayer', '-f']).exit_code == 0
    assert dict(config['CLILAYER']) == {'include': '', 'headless': 'True'}
    assert sys.modules['datoso_seed_clilayer.args'].calls == [None]


@pytest.mark.usefixtures('fake_seeds')
def test_seed_help_and_choices(seed_handler):
    help_text = invoke(['clilayer', '-h']).output
    assert '--include' in help_text
    assert '--mode' in help_text
    assert 'fake clilayer' in help_text
    assert invoke(['clilayer', '-i', 'zzz']).exit_code == 2
    assert invoke(['clilayer', '-dl', 'zzz']).exit_code == 2
    seed_handler.assert_not_called()


@pytest.mark.usefixtures('fake_seeds')
def test_seed_commands_layer(seed_handler):
    assert invoke(['clicmd', 'hello', '--name', 'y']).exit_code == 0
    assert sys.modules['datoso_seed_clicmd.args'].ran == ['y']
    seed_handler.assert_not_called()
    assert invoke(['clicmd', '-p']).exit_code == 0
    assert vars(seed_handler.call_args.args[0]) == {**SEED, 'seed': 'clicmd', 'process': True}


@pytest.mark.usefixtures('fake_seeds')
def test_seed_without_args(seed_handler):
    assert invoke(['clinoargs', '-d']).exit_code == 0
    assert vars(seed_handler.call_args.args[0]) == {**SEED, 'seed': 'clinoargs', 'details': True}


@pytest.mark.usefixtures('fake_seeds')
@pytest.mark.parametrize(('name', 'message'), [
    ('clilegacy', 'argparse args contract'),
    ('clibroken', 'boom'),
    ('cliclash', 'redefines core option -p'),
])
def test_broken_seeds_are_isolated(name, message, seed_handler, monkeypatch):
    result = runner.invoke(cli.app, [name, '-p'])
    assert result.exit_code == 1
    assert message in result.output
    seed_handler.assert_not_called()
    listing = invoke(['-h']).output
    assert '(broken)' in listing
    assert 'clilayer' in listing
    monkeypatch.setattr(cli, 'command_log', mock.Mock())
    assert invoke(['log']).exit_code == 0


@pytest.mark.usefixtures('fake_seeds')
def test_only_the_invoked_seed_is_imported(seed_handler):
    assert invoke(['clinoargs', '-p']).exit_code == 0
    assert 'datoso_seed_clinoargs' in sys.modules
    assert 'datoso_seed_clilayer' not in sys.modules
    assert 'datoso_seed_clibroken' not in sys.modules


@pytest.mark.usefixtures('fake_seeds')
def test_init_all_seeds_runs_every_init_config_and_survives_broken(monkeypatch, capsys):
    monkeypatch.setattr(cli, 'seed_names', lambda: ['clilayer', 'clibroken'])
    REAL_INIT_ALL()
    assert config.has_section('CLILAYER')
    assert 'seed clibroken failed to load: boom' in capsys.readouterr().err


@pytest.mark.usefixtures('fake_seeds')
def test_config_initializes_all_seeds(monkeypatch):
    monkeypatch.setattr(cli, 'command_config', mock.Mock())
    assert invoke(['config']).exit_code == 0
    cli.init_all_seeds.assert_called_once()


@pytest.mark.usefixtures('fake_seeds')
def test_doctor_reports_legacy_args(capsys):
    from datoso.commands.doctor import check_cli_hooks
    check_cli_hooks('datoso_seed_clilayer')
    assert capsys.readouterr().err == ''
    check_cli_hooks('datoso_seed_clilegacy')
    assert 'argparse args contract' in capsys.readouterr().err  # findings are logged (stderr)


@pytest.mark.parametrize(('argv', 'terminal', 'handler'), [
    (['dat'], True, 'command_dat_interactive'),
    (['dat', '-a'], True, 'command_dat_interactive'),
    (['dat', '-f', 'seed=redump'], True, 'command_dat_interactive'),
    (['dat', '-d', 'x:y', '-dt'], True, 'command_dat_interactive'),
    (['dat', '--interactive'], False, 'command_dat_interactive'),
    (['dat', '-a'], False, 'command_dat'),  # piped or scripted: printed
    (['dat', '-a', '-dt'], False, 'command_dat'),
    (['dat', '-on'], True, 'command_dat'),
    (['dat', '-a', '-fi', 'name'], True, 'command_dat'),
    (['dat', '-dt', '-o', 'table'], True, 'command_dat'),
    (['dat', '-d', 'x:y', '-s', 'status=disabled'], True, 'command_dat'),
    (['dat', '-d', 'x:y', '--mark-mias'], True, 'command_dat'),
    (['dat', '--no-interactive'], True, 'command_dat'),
])
def test_dat_is_interactive_unless_printing_or_acting(argv, terminal, handler, monkeypatch):
    monkeypatch.setattr(cli, 'on_terminal', lambda: terminal)
    args = called_with(handler, argv, monkeypatch)
    assert args['find'] == ('seed=redump' if '-f' in argv else None)
