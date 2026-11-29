"""Finding the original of a deduped DAT by its marker: the download first, then the seed's backup zips."""
import os
import zipfile

import pytest
from datoso.configuration import config
from datoso.repositories.dedupe import Dedupe
from datoso.repositories.restore import backup_dir, find_original, marked_files, plan, restore

ORIGINAL = ('<?xml version="1.0"?>\n<datafile>\n<header><name>Test</name><description>Test</description></header>\n'
            '<game name="A"><rom name="a" size="4" crc="00000000" sha1="{a}"/><rom name="s" size="4" crc="00000000" '
            'sha1="{c}"/></game>\n<game name="B"><rom name="s" size="4" crc="00000000" sha1="{c}"/></game>\n'
            '</datafile>\n').format(a='a' * 40, c='c' * 40)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """A download of a seed, its backup folder, and the DatRoot copy automerged (so it carries a marker)."""
    downloads = tmp_path / 'downloads'
    monkeypatch.setitem(config['PATHS'], 'DownloadPath', str(downloads))
    download = downloads / 'myseed' / 'dats' / 'Test (2026-11-27).xml'
    download.parent.mkdir(parents=True)
    download.write_text(ORIGINAL, encoding='utf-8')
    (downloads / 'myseed' / 'backup').mkdir()
    placed = tmp_path / 'DatRoot' / 'Test (2026-11-27).xml'
    placed.parent.mkdir()
    placed.write_bytes(download.read_bytes())
    merged = Dedupe(str(placed))
    assert merged.dedupe() == 1
    merged.save()
    return {'file': str(download), 'new_file': str(placed)}


def test_backup_dir(setup, tmp_path):
    assert backup_dir(setup['file']) == tmp_path / 'downloads' / 'myseed' / 'backup'
    assert backup_dir(str(tmp_path / 'elsewhere.xml')) is None


def test_found_at_the_download(setup):
    [marked] = marked_files(setup['new_file'])
    source = find_original(marked.marker, setup['file'])
    assert (str(source.path), source.member) == (setup['file'], None)


def test_found_in_a_backup_zip_when_the_download_changed(setup, tmp_path):
    backup = tmp_path / 'downloads' / 'myseed' / 'backup'
    with zipfile.ZipFile(backup / 'old.zip', 'w') as archive:
        archive.writestr('other.xml', 'not it')
        archive.writestr('dats/Test (2026-11-27).xml', ORIGINAL)
    with zipfile.ZipFile(backup / 'newer.zip', 'w') as archive:
        archive.writestr('renamed.xml', ORIGINAL)  # found by contents, whatever its name
    os.utime(backup / 'old.zip', (1, 1))
    with open(setup['file'], 'a', encoding='utf-8') as file:
        file.write('<!-- a newer download -->\n')
    found, missing = plan(setup)
    assert missing == []
    [(marked, source)] = found
    assert (source.path.name, source.member) == ('newer.zip', 'renamed.xml')  # newest first
    restore(marked.path, source)
    assert marked.path.read_text(encoding='utf-8') == ORIGINAL
    assert marked_files(setup['new_file']) == []  # the original has no marker


def test_not_found_anywhere(setup):
    with open(setup['file'], 'a', encoding='utf-8') as file:
        file.write('<!-- a newer download -->\n')
    found, missing = plan(setup)
    assert found == []
    assert [marked.path.name for marked in missing] == ['Test (2026-11-27).xml']
