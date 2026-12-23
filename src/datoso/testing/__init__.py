"""The test kit for seeds (O4d): no network, no database, no user settings. Its checks return what is wrong.

- ``check_definition(SEED)``: the definition is complete.
- ``name_dat(SEED, path)``: where a DAT goes. ``check_namer_stable(SEED, path)``: the same each time.
- ``golden(SEED, folder)``: every DAT of ``tests/golden/<source>.json`` goes where the file says.
- ``run_offline(SEED, fixtures, root)``: a fetch from recorded answers, then the process into a DatRoot.
"""
from datoso.testing.golden import golden
from datoso.testing.kit import check_definition, check_namer_stable, name_dat, name_info, test_settings
from datoso.testing.offline import OfflineRun, recorded, run_offline

__all__ = ['OfflineRun', 'check_definition', 'check_namer_stable', 'golden', 'name_dat', 'name_info', 'recorded',
           'run_offline', 'test_settings']
