"""The layer rules of 2.0 (O2, O3): the domain and the seed API types do no I/O."""
import ast
from pathlib import Path

import pytest

import datoso

ROOT = Path(datoso.__file__).parent
ALLOWED = ('datoso.domain', 'datoso.seed', 'datoso.store.records', 'datoso.errors', 'datoso.checker')
IO_MODULES = {'os', 'io', 'shutil', 'subprocess', 'socket', 'urllib', 'requests', 'sqlite3', 'tempfile', 'tinydb'}


def runtime_imports(path):
    """Yield the modules a file imports at run time (not under TYPE_CHECKING)."""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    typing_only = {id(child) for node in ast.walk(tree) if isinstance(node, ast.If)
                   and isinstance(node.test, ast.Name) and node.test.id == 'TYPE_CHECKING' for child in ast.walk(node)}
    for node in ast.walk(tree):
        if id(node) in typing_only:
            continue
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield node.module or ''


@pytest.mark.parametrize('path', sorted([*(ROOT / 'domain').glob('*.py'), *(ROOT / 'seed').glob('*.py')]),
                         ids=lambda path: f'{path.parent.name}/{path.name}')
def test_no_io_in_the_domain_and_the_seed_api(path):
    for module in runtime_imports(path):
        assert module.split('.')[0] not in IO_MODULES, f'{path.name} imports {module}'
        if module.startswith('datoso'):
            assert module.startswith(ALLOWED), f'{path.name} imports {module}'


@pytest.mark.parametrize('path', sorted((ROOT / 'cli').glob('*.py')), ids=lambda path: path.name)
def test_the_cli_only_uses_the_api(path):
    allowed = ('datoso', 'datoso.api', 'datoso.cli', 'datoso.errors', 'datoso.settings')
    for module in runtime_imports(path):
        if module.split('.')[0] == 'datoso':
            assert module == 'datoso' or module.startswith(allowed[1:]), f'{path.name} imports {module}'
