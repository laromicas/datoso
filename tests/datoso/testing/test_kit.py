"""The test kit for seeds."""
import json

import pytest

from datoso.domain.resolve import Systems
from datoso.seed import NameParts, SeedDefinition, Source
from datoso.testing import check_definition, check_namer_stable, golden, name_dat, run_offline
from tests.datoso.pipeline.conftest import dat_text


def namer(info, _ctx):
    if info.name == 'Bad':
        raise ValueError('bad name')
    return NameParts(company='Acorn', system=info.name, prefix=None)


def fetch(ctx):
    ctx.download('https://x.org/a.dat', into='')


SEED = SeedDefinition('x', 'x', 'X', '1', fetch=fetch, sources=(Source('', namer),))


def test_name_dat(tmp_path):
    path = tmp_path / 'one.dat'
    path.write_text(dat_text('Archimedes'))
    assert name_dat(SEED, path).path == 'Acorn/Archimedes'
    sheet = Systems([{'company': 'Acorn', 'system': 'Archimedes', 'system_type': 'Computer',
                      'override': {'system': 'Arc'}}])
    assert name_dat(SEED, path, systems=sheet).path == 'Acorn/Arc'
    assert check_namer_stable(SEED, path) == []
    numbers = iter('12')
    moody = SeedDefinition('x', 'x', 'X', '1', fetch=fetch,
                           sources=(Source('', lambda *_: NameParts(system=next(numbers), prefix=None)),))
    assert len(check_namer_stable(moody, path)) == 1
    with pytest.raises(LookupError, match='say which source'):
        name_dat(SEED, path, 'no')


def test_check_definition():
    assert check_definition(SEED) == []
    assert check_definition('x') == ['SEED must be a SeedDefinition, not str']
    bad = SeedDefinition('x', 'x', '', '1', fetch='no', sources=(Source('a', namer), Source('a', namer)), rules=(
        {'name': 'one'}, {'rules': [{'value': 1}], 'source': 'b'}))
    assert check_definition(bad) == [
        'description is empty', 'fetch is not a function', "two sources have the folder 'a'",
        'rule one: it has no condition', 'rule number 2: a condition has no key',
        "rule number 2: no source has the folder 'b'"]
    assert check_definition(SeedDefinition('x', 'x', 'X', '1', fetch=None, sources=())) == ['it has no source']
    both = Source('a', namer, kind='folder', recursive=True)
    assert check_definition(SeedDefinition('x', 'x', 'X', '1', fetch=None, sources=(both,))) == [
        "the source 'a' has folder DATs, so it can not be recursive"]


def test_golden(tmp_path):
    def entry(name, path, **more):
        return {'file': f'{name}.dat', 'kind': 'file', 'header': {'name': name}, 'name': name, 'seed': 'x',
                'expected': {'path': path, 'target': f'{path}/{name}.dat'}, **more}
    file = tmp_path / 'root.json'
    file.write_text(json.dumps({'source': '', 'dats': [
        entry('One', 'Acorn/One'), entry('Two', 'Old/Two'), entry('Bad', 'x'),
        entry('Set', 'Acorn/Set', kind='folder', file='Set', members=[{'file': 'a.dat', 'header': {'name': 'A'}}]),
        {'file': 'no expected path'}]}))
    problems = golden(SEED, tmp_path)
    assert [problem.split(': ', 2)[1:] for problem in problems] == [
        ['Two.dat', "path 'Old/Two' → 'Acorn/Two' (company='Acorn', system='Two')"], ['Bad.dat', 'ValueError: bad name']]
    assert len(golden(SEED, tmp_path, update=True)) == len(golden(SEED, tmp_path)) == 1
    assert json.loads(file.read_text())['dats'][1]['expected'] == {'path': 'Acorn/Two', 'target': 'Acorn/Two/Two.dat'}


def test_run_offline(tmp_path):
    site = tmp_path / 'site'
    site.mkdir()
    (site / 'a.dat').write_text(dat_text('One'))
    answers = {'responses': [{'url': 'https://x.org/a.dat', 'status': 200, 'body': 'a.dat'}]}
    (site / 'responses.json').write_text(json.dumps(answers))
    run = run_offline(SEED, site, tmp_path)
    assert (run.fetched.result, run.processed.exit_code) == ('ok', 0)
    assert (run.downloaded, run.placed) == (['a.dat'], ['Acorn/One/a.dat'])
    assert not run_offline(SEED, site, tmp_path).fetched.changed  # the second run knows the first one
    (site / 'responses.json').write_text('{"responses": []}')
    run = run_offline(SEED, site, tmp_path / 'other')
    assert (run.fetched.result, run.processed) == ('failed', None)
    assert 'not recorded' in run.fetched.error
