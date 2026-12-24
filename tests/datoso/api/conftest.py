"""An application on a small workspace, with the seed ``x``."""
from dataclasses import replace

import pytest

from datoso import ROOT_FOLDER
from datoso.api import Datoso, Seeds
from datoso.settings import load_settings
from tests.datoso.pipeline.conftest import dat_text, work  # noqa: F401 - a fixture


@pytest.fixture
def make(work, tmp_path):  # noqa: F811
    """Return a function that makes the application (``cli``: settings as section.key)."""
    def make(cli=None, plugins=(), fetch=None, seeds=None, **more):
        values = {'PATHS.DatosoPath': work.store.root, 'PATHS.DownloadPath': work.downloads,
                  'PATHS.DatPath': work.root, 'PROCESS.DatIgnoreRegEx': '', **(cli or {})}
        settings = load_settings(files=[ROOT_FOLDER / 'datoso.ini'], environ={}, base=tmp_path,
                                 cli={tuple(key.split('.', 1)): str(value) for key, value in values.items()})
        if fetch:
            more['fetch'] = fetch
        work.more = {'exports': more.pop('exports', ()), 'rules': more.pop('rules', ())}

        def definition():
            return replace(work.definition(), **more)
        app = Datoso(settings, seeds=Seeds({'x': definition, **(seeds or {})}), plugins=plugins)
        app.seen = []
        return app
    return make


@pytest.fixture
def placed(work, make):  # noqa: F811
    """Return an application with the DATs Child (roms a, b), Parent (a) and Other (c) in the DatRoot."""
    work.dats(child=dat_text('Child', 'ab'), parent=dat_text('Parent', 'a'), top=dat_text('Top', 'c'))
    app = make()
    assert app.run('x', process=True).exit_code == 0
    return app
