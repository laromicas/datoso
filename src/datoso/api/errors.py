"""The errors of the application API; only the interfaces turn them into exit codes."""
from datoso.checker import CheckError
from datoso.errors import SeedError
from datoso.features.migration import MigrationError
from datoso.store import EditConflictError, LockHeld, StoreError


class DatosoError(Exception):
    """An error of a request: its message is for the user."""


class SeedLoadError(DatosoError):
    """A seed is not installed, or it can not be loaded."""


class QueryError(DatosoError):
    """A filter, a field name or a value is not valid."""


class FollowUpNeededError(DatosoError):
    """An edit changes how placed DATs are built: say if they are built again now or at the next run."""

    def __init__(self, keys: list[str]) -> None:
        """``keys``: the ``seed:name`` of those DATs."""
        self.keys = keys
        super().__init__(f'{len(keys)} placed DATs must be built again: choose now or next')


LockedError, SettingsError = LockHeld, CheckError
__all__ = ['DatosoError', 'EditConflictError', 'FollowUpNeededError', 'LockedError', 'MigrationError', 'QueryError',
           'SeedError', 'SeedLoadError', 'SettingsError', 'StoreError']
