"""New names, ``--recalculate`` and missing DATs on the command line."""
import pytest

from tests.datoso.pipeline.conftest import dat_text


@pytest.fixture
def renamed(work, placed):
    """Return the program after Top got a new name."""
    work.store.load().update_run('x', 'fetched', {'result': 'ok'})
    work.dats(child=dat_text('Child', 'ab'), parent=dat_text('Parent', 'a'), top=dat_text('Best', 'c', '2024-02-01'))
    return placed


def test_a_new_name_with_nobody_to_ask(work, renamed):
    """A warning; --rename-mode auto does it."""
    code, _, err = renamed('x', '-dr')
    assert (code, 'x:Best: may be the new name of x:Top (100%' in err, '1 missing' in err) == (0, True, True)
    code, _, err = renamed('x', '-p', '--rename-mode', 'auto')
    assert (code, 'Renamed    Best  it was Top\n               Top\n             → Best\n' in err) == (0, True)
    assert 'Top/top.dat' not in work.tree()


@pytest.mark.parametrize(('answer', 'places'), [('y', {'Best'}), ('n', {'Best', 'Top'})])
def test_a_new_name_is_a_question(work, renamed, terminal, answer, places):  # noqa: ARG001
    """The answer decides."""
    code, _, err = renamed('x', '-p', answer=f'{answer}\n')
    assert (code, 'Is it the same DAT with a new name?' in err) == (0, True)
    assert {path.split('/')[0] for path in work.tree()} == places | {'Child', 'Parent'}


def test_a_wrong_setting(renamed, monkeypatch):
    """It is an error of the settings."""
    monkeypatch.setenv('DATOSO_PROCESS__RENAMEMODE', 'maybe')
    code, _, err = renamed('x', '-p')
    assert (code, 'PROCESS.RenameMode' in err) == (4, True)


@pytest.mark.parametrize('command', [('x',), ('all', '-e', 'broken')])
def test_recalculate(work, placed, command):
    """It lists, and moves only with an answer or --yes."""
    placed('dat', '-d', 'x:Top', '--set', 'settings.path=Mine', '--no-move')
    for flags in (('-dr',), ()):
        code, _, err = placed(*command, '--recalculate', *flags)
        assert (code, 'nothing was moved' in err, 'Top\n               Top\n             → Mine\n' in err) == (0, True, True)
    code, _, err = placed(*command, '--recalculate', '--yes')
    assert (code, '1 DATs moved' in err, 'Mine/top.dat' in work.tree()) == (0, True, True)
    assert placed(*command, '--recalculate', '-p')[0] == 4


def test_recalculate_asks(work, placed, terminal):  # noqa: ARG001
    """On a terminal."""
    placed('dat', '-d', 'x:Top', '--set', 'settings.path=Mine', '--no-move')
    assert 'nothing was moved' in placed('x', '--recalculate', answer='n\n')[2]
    placed('x', '--recalculate', answer='y\n')
    assert 'Mine/top.dat' in work.tree()


def test_a_new_sheet_says_how_many_dats_move(placed, monkeypatch, tmp_path):
    """``config --rules-update`` counts them."""
    placed('dat', '-d', 'x:Top', '--set', 'settings.path=Mine', '--no-move')
    monkeypatch.setattr('datoso.api.Datoso.update_reference', lambda _self, name, target: tmp_path / name)  # noqa: ARG005
    assert '1 DATs have another place now' in placed('config', '-ru')[2]
