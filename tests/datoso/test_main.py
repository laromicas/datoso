"""The program ``datoso``."""
import runpy

import pytest

from datoso import __version__


def test_it_runs(monkeypatch, capsys):
    monkeypatch.setattr('sys.argv', ['datoso', '--version'])
    with pytest.raises(SystemExit) as end:
        runpy.run_module('datoso', run_name='__main__')
    assert (end.value.code, capsys.readouterr().out) == (0, f'{__version__}\n')
