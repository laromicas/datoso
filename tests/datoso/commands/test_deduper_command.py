"""``datoso deduper`` on real DAT files: what is written, and what a dry run shows."""
from argparse import Namespace

import pytest

from datoso.commands.commands import command_deduper

HEADER = '<?xml version="1.0"?>\n<datafile>\n<header><name>{name}</name><description>{name}</description></header>\n'


def rom(name: str, sha1: str) -> str:
    return f'<rom name="{name}" size="4" crc="00000000" sha1="{sha1}"/>'


def write_dat(path, name, games):
    body = ''.join(f'<game name="{game}"><description>{game}</description>{"".join(roms)}</game>\n'
                   for game, roms in games.items())
    path.write_text(HEADER.format(name=name) + body + '</datafile>\n', encoding='utf-8')
    return path


@pytest.fixture
def pair(tmp_path):
    child = write_dat(tmp_path / 'child.dat', 'Child', {
        'Shared': [rom('shared.bin', 'c' * 40)], 'Own': [rom('own.bin', 'd' * 40)]})
    parent = write_dat(tmp_path / 'parent.dat', 'Parent', {'Shared': [rom('shared.bin', 'c' * 40)]})
    return child, parent


def args(**values):
    return Namespace(**{'parent': None, 'auto_merge': False, 'output': None, 'dry_run': False, 'crc_only': False,
                        **values})


def test_saves_to_output_only(pair, tmp_path, caplog):
    child, parent = pair
    before = child.read_text()
    command_deduper(args(input=str(child), parent=str(parent), output=str(tmp_path / 'out.dat')))
    assert child.read_text() == before
    out = (tmp_path / 'out.dat').read_text()
    assert 'shared.bin' not in out and 'own.bin' in out
    assert f'Saved {tmp_path / "out.dat"} (1 roms removed)' in caplog.text


def test_saves_in_place_without_output(pair, caplog):
    child, parent = pair
    command_deduper(args(input=str(child), parent=str(parent)))
    assert 'shared.bin' not in child.read_text()
    assert 'Saved' in caplog.text


def test_dry_run_writes_nothing_and_lists_roms(pair, tmp_path, capsys, caplog):
    child, parent = pair
    before = child.read_text()
    command_deduper(args(input=str(child), parent=str(parent), output=str(tmp_path / 'out.dat'), dry_run=True))
    assert child.read_text() == before
    assert not (tmp_path / 'out.dat').exists()
    out = capsys.readouterr().out
    assert f'Dry run: 1 roms would be removed from {child} (nothing saved)' in out
    assert '  shared.bin' in out
    assert 'Saved' not in caplog.text


def test_nothing_to_remove_touches_no_file(tmp_path, caplog):
    child = write_dat(tmp_path / 'child.dat', 'Child', {'Own': [rom('own.bin', 'd' * 40)]})
    parent = write_dat(tmp_path / 'parent.dat', 'Parent', {'Other': [rom('other.bin', 'e' * 40)]})
    before, mtime = child.read_bytes(), child.stat().st_mtime_ns
    command_deduper(args(input=str(child), parent=str(parent), output=str(tmp_path / 'out.dat')))
    assert child.read_bytes() == before
    assert child.stat().st_mtime_ns == mtime
    assert not (tmp_path / 'out.dat').exists()
    assert f'Nothing to remove; {child} left unchanged' in caplog.text


def test_auto_merge_in_place(tmp_path):
    dat = write_dat(tmp_path / 'one.dat', 'One', {
        'A': [rom('a.bin', 'a' * 40), rom('shared.bin', 'c' * 40)],
        'B': [rom('b.bin', 'b' * 40), rom('shared.bin', 'c' * 40)]})
    command_deduper(args(input=str(dat), auto_merge=True))
    assert dat.read_text().count('shared.bin') == 1


def test_dry_run_list_is_capped(tmp_path, capsys, monkeypatch):
    from datoso.commands import commands
    monkeypatch.setattr(commands, 'DRY_RUN_LISTED', 2)
    shared = {f'G{i}': [rom(f'r{i}.bin', f'{i:040d}')] for i in range(5)}
    child = write_dat(tmp_path / 'child.dat', 'Child', {**shared, 'Own': [rom('own.bin', 'd' * 40)]})
    parent = write_dat(tmp_path / 'parent.dat', 'Parent', shared)
    command_deduper(args(input=str(child), parent=str(parent), dry_run=True))
    out = capsys.readouterr().out
    assert '… and 3 more (use -v to list all)' in out


def test_missing_input_is_a_clean_error(tmp_path, caplog):
    with pytest.raises(SystemExit) as exc:
        command_deduper(args(input=str(tmp_path / 'missing.dat'), parent=str(tmp_path / 'p.dat')))
    assert exc.value.code == 1
    assert 'FileNotFoundError' in caplog.text
