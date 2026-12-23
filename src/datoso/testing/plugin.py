"""``pytest --update-golden``: a seed's ``conftest.py`` turns it on with ``pytest_plugins``."""
import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add the option."""
    parser.addoption('--update-golden', action='store_true', help='save the new paths in the golden files')


@pytest.fixture
def update_golden(request: pytest.FixtureRequest) -> bool:
    """Whether the golden files are updated."""
    return request.config.getoption('--update-golden')
