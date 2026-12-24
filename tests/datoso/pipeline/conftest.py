"""A small workspace: a download folder, a DatRoot, a store, and a seed whose DATs say where they go."""
from types import MappingProxyType, SimpleNamespace

import pytest
from datoso.pipeline import Workspace, process_seed
from datoso.seed import NameParts, SeedDefinition, Source
from datoso.settings import Settings
from datoso.store import Store

SHA = {letter: letter * 40 for letter in 'abcdef'}


def dat_text(name, roms='a', version='2024-01-01', system=None):
    """Return a DAT with one game for each letter of ``roms``."""
    games = ''.join(f'\t<game name="g{one}">\n\t\t<rom name="{one}" size="1" sha1="{SHA[one]}"/>\n\t</game>\n'
                    for one in roms)
    return ('<?xml version="1.0"?>\n<datafile>\n\t<header>\n'
            f'\t\t<name>{name}</name>\n\t\t<version>{version}</version>\n'
            f'\t\t<homepage>x.org</homepage>\n\t\t<system>{system or name}</system>\n\t</header>\n{games}</datafile>\n')


def namer(info, _ctx):
    """Name a DAT by its header."""
    header = info.members[0].header if info.members else info.header
    if header.get('version') == 'crash':
        raise KeyError('namer')
    return NameParts(system=header['system'], prefix=None, date=header['version'],
                     seed='other' if header['name'].startswith('Other') else None)


@pytest.fixture
def work(tmp_path):
    """Return the workspace and its helpers."""
    downloads, root = tmp_path / 'down', tmp_path / 'root'
    root.mkdir()
    self = SimpleNamespace(settings={}, root=root, downloads=downloads, source=Source('', namer), more={}, stop=None,
                           mias=None)
    self.store = Store(tmp_path / 'store')

    def dats(seed='x', **files):
        folder = downloads / seed / 'dats'
        for path in folder.rglob('*') if folder.exists() else ():
            if path.is_file():
                path.unlink()
        for name, text in files.items():
            path = folder / (name.replace('__', '/') + '.dat')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def definition(seed='x'):
        return SeedDefinition(seed, seed, seed, '1', fetch=lambda _ctx: None, sources=(self.source,), **self.more)

    def workspace():
        settings = {section: MappingProxyType(values) for section, values in self.settings.items()}
        return Workspace(Settings(MappingProxyType(settings)), Store(self.store.root), downloads, root, mias=self.mias)

    def run(seed='x', **options):
        report = process_seed(definition(seed), workspace(), **options)
        self.store.load()
        self.report = report
        return {result.key.split(':', 1)[1]: str(result.action) for result in report.results}

    def tree():
        return {str(path.relative_to(root)): path.read_text() for path in sorted(root.rglob('*')) if path.is_file()}

    def change(key, **settings):
        record = self.store.load().get(*key.split(':', 1))
        for name, value in settings.items():
            setattr(record.settings, name, value)
        self.store.save(record)
    self.__dict__.update(dats=dats, run=run, tree=tree, change=change, definition=definition, workspace=workspace)
    return self
