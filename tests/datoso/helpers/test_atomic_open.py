"""atomic_open: the file is replaced only by a complete write."""
import pytest
from datoso.helpers.file_utils import atomic_open


def test_complete_write_replaces_the_file(tmp_path):
    path = tmp_path / 'x.dat'
    path.write_text('old')
    with atomic_open(path, 'w', encoding='utf-8') as file:
        file.write('new')
    assert path.read_text() == 'new'
    assert list(tmp_path.iterdir()) == [path]


def test_interrupted_write_keeps_the_old_file(tmp_path):
    path = tmp_path / 'x.dat'
    path.write_text('old')
    with pytest.raises(KeyboardInterrupt), atomic_open(path, 'w', encoding='utf-8') as file:
        file.write('half')
        raise KeyboardInterrupt
    assert path.read_text() == 'old'
    assert list(tmp_path.iterdir()) == [path]  # no temporary file left
