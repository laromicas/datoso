"""The program on a small workspace, with the seeds ``x`` and ``broken``."""
from dataclasses import replace

import pytest
from typer.testing import CliRunner

from datoso.api import discovery
from datoso.cli import app
from datoso.cli import session as session_module
from datoso.seed import SeedOption
from tests.datoso.pipeline.conftest import dat_text, work  # noqa: F401 - a fixture

RULE = {'name': 'x', 'rules': [{'key': 'homepage', 'operator': 'contains', 'value': 'x.org'}]}
OPTIONS = (
    SeedOption('-i', '--include', kind=list, choices=('a', 'b'), config='Include', help='Which'),
    SeedOption('--headless/--visible', kind=bool, config='Headless'),
    SeedOption('-dl', '--downloader', choices=('wget', 'curl'), config='Tool', section='DOWNLOAD'))


class Point:
    """An entry point."""

    def __init__(self, name, value):
        self.name, self.value = name, value

    def load(self):
        """Return its object."""
        if isinstance(self.value, Exception):
            raise self.value
        return self.value() if callable(self.value) else self.value


@pytest.fixture
def cli(work, tmp_path, monkeypatch):  # noqa: F811
    """Return a function that runs datoso: ``(exit code, stdout, stderr)``."""
    for name in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME'):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    folder = tmp_path / 'cwd'
    folder.mkdir()
    monkeypatch.chdir(folder)
    monkeypatch.setenv('COLUMNS', '200')
    for key, value in {'DATOSOPATH': work.store.root, 'DOWNLOADPATH': work.downloads, 'DATPATH': work.root}.items():
        monkeypatch.setenv(f'DATOSO_PATHS__{key}', str(value))
    changes = {'rules': (RULE,), 'options': OPTIONS}
    points = {discovery.SEEDS: [Point('x', lambda: replace(work.definition(), **changes)),
                                Point('broken', ImportError('gone'))], discovery.PLUGINS: []}
    monkeypatch.setattr(discovery, 'entry_points', lambda group: points[group])

    def run(*args, answer=None):
        result = CliRunner().invoke(app, [str(arg) for arg in args], input=answer)
        if result.exception and not isinstance(result.exception, SystemExit):
            raise result.exception
        return result.exit_code, result.stdout, result.stderr
    run.changes, run.points = changes, points
    return run


@pytest.fixture
def terminal(monkeypatch):
    """Act as if a person is there."""
    monkeypatch.setattr(session_module.Session, 'terminal', property(lambda _self: True))


@pytest.fixture
def placed(work, cli):  # noqa: F811
    """Run the seed ``x`` one time, with the DATs Child, Parent and Top."""
    work.dats(child=dat_text('Child', 'ab'), parent=dat_text('Parent', 'a'), top=dat_text('Top', 'c'))
    code, _, _ = cli('x', '-p')
    if code:
        pytest.fail('the first run failed')
    return cli
