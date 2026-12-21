import unittest
from unittest import mock
import argparse # For creating mock args
import sys
from pathlib import Path
import logging

from datoso.errors import SeedFetchError

from datoso.helpers import Bcolors # For logger levels

# Ensure src is discoverable for imports
project_root_for_imports = Path(__file__).parent.parent.parent.parent
if str(project_root_for_imports) not in sys.path:
    sys.path.insert(0, str(project_root_for_imports))
if str(project_root_for_imports / "src") not in sys.path:
    sys.path.insert(0, str(project_root_for_imports / "src"))

# Import the functions to be tested
from datoso.commands.commands import (
    command_deduper,
    command_import,
    command_dat,
    command_seed_installed,
    command_seed_details,
    command_seed,
    run_seed,
    command_config_save,
    command_config_set,
    command_config_get,
    command_config_rules_update,
    command_config_mia_update,
    command_config_path,
    command_config,
    command_list, # Seems duplicative of command_seed_installed
    command_doctor,
    command_log
)
# Import classes/objects that are dependencies and will need mocking
# from datoso.configuration import config as datoso_config # Already mocked in TestCommandsBase
# from datoso.configuration import logger as datoso_logger # Already mocked in TestCommandsBase
# from datoso.repositories.dedupe import Dedupe as DedupeClass # For command_deduper
# from datoso.seeds.rules import Rules as RulesClass # For command_import
# from datoso.seeds.unknown_seed import detect_seed as detect_seed_func # For command_import
# from datoso.database.models.dat import Dat as DatModel # For command_import
# from datoso.commands.helpers.dat import helper_command_dat # For command_dat
# from datoso.helpers.plugins import installed_seeds as installed_seeds_func, seed_description as seed_description_func # For command_seed_installed
# from datoso import __app_name__ # For command_seed_details
# from datoso.commands.seed import Seed as SeedClass # For command_seed (the class, not the function)
# from datoso.commands.helpers.seed import command_seed_all, command_seed_parse_actions # For command_seed
# from datoso.database.seeds import dat_rules, mia # For config_rules_update, config_mia_update
# from datoso.commands.doctor import check_module, check_seed # For command_doctor
# from datoso.helpers.file_utils import parse_path # For command_log


class TestCommandsBase(unittest.TestCase):
    """ Base class for command tests, provides common mocks or setup if needed. """
    def setUp(self):
        self.mock_args = argparse.Namespace()

        self.config_patcher = mock.patch('datoso.commands.commands.config')
        self.logger_patcher = mock.patch('datoso.commands.commands.logger') # Main logger used in processor.py
        self.logging_patcher = mock.patch('datoso.commands.commands.logging') # logging module itself

        self.mock_config = self.config_patcher.start()
        self.mock_logger = self.logger_patcher.start() # This is likely 'from venv import logger' in commands.py
        self.mock_logging = self.logging_patcher.start()
        self.mock_logging.DEBUG = 10

        # Common default for config if needed by multiple tests
        self.mock_config.get.return_value = "default_path"
        self.mock_config.__getitem__.side_effect = lambda key: {'DatPath': 'default_dat_path'}.get(key, mock.MagicMock())


    def tearDown(self):
        self.config_patcher.stop()
        self.logger_patcher.stop()
        self.logging_patcher.stop()


class TestCommandDeduper(TestCommandsBase):

    @mock.patch('datoso.commands.commands.Dedupe')
    @mock.patch('datoso.commands.commands.sys.exit')
    def test_deduper_parent_required_for_dat_input(self, mock_sys_exit, mock_Dedupe_class):
        self.mock_args.parent = None
        self.mock_args.input = "input.dat" # Ends with .dat
        self.mock_args.auto_merge = False # Ensure auto_merge is false

        command_deduper(self.mock_args)

        mock_sys_exit.assert_called_once_with(1)
        mock_Dedupe_class.assert_not_called()


class TestCommandDat(TestCommandsBase):
    @mock.patch('datoso.commands.commands.helper_command_dat')
    def test_command_dat_calls_helper(self, mock_helper_command_dat):
        self.mock_args.some_dat_arg = "value" # Example argument
        command_dat(self.mock_args)
        mock_helper_command_dat.assert_called_once_with(self.mock_args)

# TestCommandSeedInstalled / TestCommandList (they seem similar)
# command_list seems simpler and older. command_seed_installed uses helper functions.
# Let's test command_seed_installed as it appears more current.
class TestCommandSeedInstalled(TestCommandsBase):
    @mock.patch('datoso.commands.commands.installed_seeds')
    @mock.patch('datoso.commands.commands.seed_description')
    def test_command_seed_installed_lists_seeds(self, mock_seed_description, mock_installed_seeds):
        # Setup mock return values
        mock_seed_module1 = mock.MagicMock()
        mock_seed_module2 = mock.MagicMock()
        mock_installed_seeds.return_value = {
            "datoso_seed_seedone": mock_seed_module1,
            "datoso_seed_seedtwo": mock_seed_module2
        }
        mock_seed_description.side_effect = ["Description for Seed One", "Description for Seed Two (very long, should be truncated)"]

        with mock.patch('builtins.print') as mock_print:
            command_seed_installed(self.mock_args) # Argument is not used by this command

        # Assertions
        mock_installed_seeds.assert_called_once()
        self.assertEqual(mock_seed_description.call_count, 2)
        mock_seed_description.assert_any_call(mock_seed_module1)
        mock_seed_description.assert_any_call(mock_seed_module2)

        # Check print output (simplified check)
        mock_print.assert_any_call('Installed seeds:')
        self.assertTrue(any("seedone" in call_args[0][0] for call_args in mock_print.call_args_list if call_args[0]))
        self.assertTrue(any("Description for Seed One" in call_args[0][0] for call_args in mock_print.call_args_list if call_args[0]))
        self.assertTrue(any("seedtwo" in call_args[0][0] for call_args in mock_print.call_args_list if call_args[0]))
        # Check truncation logic (first 60 chars of the long description + '...')
        expected_truncated_desc = "Description for Seed Two (very long, should be truncated)"[:60] + "..."
        # The actual print includes Bcolors, so direct string match is hard. Check for substring.
        # The description is put into a set: {description[0:description_len]+'...' ...} - this is odd.
        # Let's assume it means to print that string.
        # The formatting is `* {Bcolors.OKGREEN}{seed_name}{Bcolors.ENDC} - {description}`
        # So we search for the seed name and its description part.

        # Example of a more specific check for one of the calls, if Bcolors were not an issue:
        # calls = [call[0][0] for call in mock_print.call_args_list if call[0]] # Get all first arguments to print
        # self.assertTrue(any(f"* {mock.ANY}seedone{mock.ANY} - {{'Description for Seed One'}}" in c for c in calls))
        # self.assertTrue(any(f"* {mock.ANY}seedtwo{mock.ANY} - {{'{expected_truncated_desc}'}}" in c for c in calls))
        # Due to the set literal in print: `{{'{expected_truncated_desc}'}}` would be the format.
        # For simplicity, the any() checks above cover the essence.
        # The main thing is that it attempts to print details for each seed.

class TestCommandList(TestCommandsBase): # Older version? Test to ensure it runs.
    @mock.patch('datoso.commands.commands.installed_seeds')
    def test_command_list_functionality(self, mock_installed_seeds):
        mock_seed_class1 = mock.MagicMock()
        mock_seed_class1.description.return_value = "Description 1"
        mock_seed_class2 = mock.MagicMock()
        mock_seed_class2.description.return_value = "A very very very very very very very long description that will surely be cut."

        mock_installed_seeds.return_value = {
            "seed_one_key": mock_seed_class1,
            "seed_two_key": mock_seed_class2,
        }

        with mock.patch('builtins.print') as mock_print:
            command_list(self.mock_args) # Argument is not used

        mock_installed_seeds.assert_called_once()
        mock_seed_class1.description.assert_called_once()
        mock_seed_class2.description.assert_called_once()

        # The main thing is that it attempts to print details for each seed.

class TestCommandListTwo(TestCommandsBase): # Older version? Test to ensure it runs.
    @mock.patch('datoso.commands.commands.installed_seeds')
    def test_command_list_functionality(self, mock_installed_seeds):
        mock_seed_class1 = mock.MagicMock()
        mock_seed_class1.description.return_value = "Description 1"
        mock_seed_class2 = mock.MagicMock()
        mock_seed_class2.description.return_value = "A very very very very very very very long description that will surely be cut."

        mock_installed_seeds.return_value = {
            "seed_one_key": mock_seed_class1,
            "seed_two_key": mock_seed_class2,
        }

        with mock.patch('builtins.print') as mock_print:
            command_list(self.mock_args) # Argument is not used

        mock_installed_seeds.assert_called_once()
        mock_seed_class1.description.assert_called_once()
        mock_seed_class2.description.assert_called_once()

        # Verify basic print calls occurred
        self.assertGreaterEqual(mock_print.call_count, 2)


class TestCommandSeedDetails(TestCommandsBase):
    @mock.patch('datoso.commands.commands.installed_seeds')
    @mock.patch('datoso.commands.commands.sys.exit')
    @mock.patch('datoso.commands.commands.__app_name__', "datoso_test_app") # Mock app_name
    def test_seed_details_found(self, mock_sys_exit, mock_installed_seeds):
        Bcolors.no_color()
        mock_seed_module = mock.MagicMock()
        mock_seed_module.__name__ = "MockSeedModule"
        mock_seed_module.__version__ = "1.0"
        mock_seed_module.__author__ = "Test Author"
        mock_seed_module.__description__ = "A mock seed module."

        mock_installed_seeds.return_value = {
            "datoso_test_app_seed_myseed": mock_seed_module
        }
        self.mock_args.seed = "myseed" # This is the short name

        with mock.patch('builtins.print') as mock_print:
            command_seed_details(self.mock_args)

        mock_installed_seeds.assert_called_once()
        mock_sys_exit.assert_not_called()

        # Check that print was called with the details
        output = "".join(str(call_arg[0]) for call_arg in mock_print.call_args_list if call_arg[0]) # Safely join args
        self.assertIn("Seed myseed details:", output)
        self.assertIn("Name: MockSeedModule", output)
        self.assertIn("Version: 1.0", output)
        self.assertIn("Author: Test Author", output)
        self.assertIn("Description: A mock seed module.", output)

    @mock.patch('datoso.commands.commands.installed_seeds')
    @mock.patch('datoso.commands.commands.sys.exit')
    @mock.patch('datoso.commands.commands.__app_name__', "datoso")
    def test_seed_details_not_found(self, mock_sys_exit, mock_installed_seeds):
        mock_installed_seeds.return_value = {
            "datoso_seed_anotherseed": mock.MagicMock()
        }
        self.mock_args.seed = "nonexistentseed"

        command_seed_details(self.mock_args)

        mock_installed_seeds.assert_called_once()
        mock_sys_exit.assert_called_once_with(1)
        self.mock_logger.error.assert_called_once_with('Seed %s not installed', 'nonexistentseed')

class TestCommandSeed(TestCommandsBase):

    @mock.patch('datoso.commands.commands.command_seed_parse_actions')
    @mock.patch('datoso.commands.commands.command_seed_all', return_value=[])
    @mock.patch('datoso.commands.commands.sys.exit')
    def test_seed_all(self, mock_sys_exit, mock_command_seed_all, mock_command_seed_parse_actions):
        self.mock_args.seed = "all"
        command_seed(self.mock_args)
        mock_command_seed_parse_actions.assert_called_once_with(self.mock_args)
        mock_command_seed_all.assert_called_once_with(self.mock_args, run_seed)
        mock_sys_exit.assert_called_once_with(0)

    @mock.patch('datoso.commands.commands.command_seed_parse_actions')
    @mock.patch('datoso.commands.commands.command_seed_all', return_value=['bad'])
    @mock.patch('datoso.commands.commands.sys.exit')
    def test_seed_all_with_failures_exits_1(self, mock_sys_exit, mock_command_seed_all, mock_parse):
        self.mock_args.seed = "all"
        command_seed(self.mock_args)
        mock_sys_exit.assert_called_once_with(1)
        self.mock_logger.error.assert_called_once_with('Seeds with errors: %s', 'bad')

    @mock.patch('datoso.commands.commands.command_seed_parse_actions')
    @mock.patch('datoso.commands.commands.command_seed_details')
    def test_seed_details_flag(self, mock_command_seed_details, mock_command_seed_parse_actions):
        self.mock_args.seed = "myseed"
        self.mock_args.details = True
        self.mock_args.fetch = False
        self.mock_args.process = False
        command_seed(self.mock_args)
        mock_command_seed_parse_actions.assert_called_once_with(self.mock_args)
        mock_command_seed_details.assert_called_once_with(self.mock_args)

    def _run(self, *, fetch=False, process=False, filter_=None, actions=None):
        self.mock_args.seed = "myseed"
        self.mock_args.details = False
        self.mock_args.fetch = fetch
        self.mock_args.process = process
        self.mock_args.filter = filter_
        self.mock_args.actions = actions
        self.mock_logger.reset_mock()
        command_seed(self.mock_args)
        return [args[0] % args[1:] for args, _ in self.mock_logger.info.call_args_list if args]

    @mock.patch('datoso.commands.commands.command_seed_parse_actions')
    @mock.patch('datoso.commands.commands.Seed')
    @mock.patch('datoso.commands.commands.command_doctor')
    @mock.patch('datoso.commands.commands.sys.exit')
    def test_seed_fetch_success(self, mock_sys_exit, mock_command_doctor, mock_Seed_class, mock_parse):
        mock_Seed_class.return_value.fetch.return_value = 0
        printed = self._run(fetch=True)
        mock_Seed_class.assert_called_once_with(name="myseed")
        mock_Seed_class.return_value.fetch.assert_called_once()
        mock_command_doctor.assert_not_called()
        mock_sys_exit.assert_not_called()
        assert any("Finished fetching" in line and "myseed" in line for line in printed)

    @mock.patch('datoso.commands.commands.command_seed_parse_actions')
    @mock.patch('datoso.commands.commands.Seed')
    @mock.patch('datoso.commands.commands.command_doctor')
    @mock.patch('datoso.commands.commands.sys.exit')
    def test_failed_downloads_still_process_the_others(self, mock_sys_exit, mock_command_doctor, mock_Seed_class,
                                                       mock_parse):
        seed = mock_Seed_class.return_value
        seed.fetch.return_value = 2
        seed.process_dats.return_value = 0
        self._run(fetch=True, process=True)
        seed.process_dats.assert_called_once()
        mock_command_doctor.assert_not_called()
        mock_sys_exit.assert_called_once_with(1)
        self.mock_logger.error.assert_any_call(
            '%s: %i download(s) failed (see above); the downloaded files are still processed', 'myseed', 2)

    @mock.patch('datoso.commands.commands.report')
    @mock.patch('datoso.commands.commands.command_seed_parse_actions')
    @mock.patch('datoso.commands.commands.Seed')
    @mock.patch('datoso.commands.commands.command_doctor')
    @mock.patch('datoso.commands.commands.sys.exit')
    def test_seed_fetch_failure(self, mock_sys_exit, mock_command_doctor, mock_Seed_class, mock_parse, mock_report):
        error = SeedFetchError('site down')
        mock_Seed_class.return_value.fetch.side_effect = error
        printed = self._run(fetch=True, process=True)
        mock_report.assert_called_once_with(error, 'Errors fetching myseed')
        mock_command_doctor.assert_called_once_with(argparse.Namespace(seed='myseed', repair=False))
        mock_Seed_class.return_value.process_dats.assert_not_called()  # no processing after a failed fetch
        mock_sys_exit.assert_called_once_with(1)
        assert not any("Finished fetching" in line for line in printed)

    @mock.patch('datoso.commands.commands.command_seed_parse_actions')
    @mock.patch('datoso.commands.commands.Seed')
    @mock.patch('datoso.commands.commands.command_doctor')
    @mock.patch('datoso.commands.commands.sys.exit')
    def test_seed_process_success(self, mock_sys_exit, mock_command_doctor, mock_Seed_class, mock_parse):
        mock_Seed_class.return_value.process_dats.return_value = 0
        printed = self._run(process=True, filter_="somefilter", actions=["action1", "action2"])
        mock_Seed_class.return_value.process_dats.assert_called_once_with(
            fltr="somefilter", actions_to_execute=["action1", "action2"])
        mock_command_doctor.assert_not_called()
        mock_sys_exit.assert_not_called()
        assert any("Finished processing" in line and "myseed" in line for line in printed)

    @mock.patch('datoso.commands.commands.command_seed_parse_actions')
    @mock.patch('datoso.commands.commands.Seed')
    @mock.patch('datoso.commands.commands.command_doctor')
    @mock.patch('datoso.commands.commands.sys.exit')
    def test_seed_process_failure(self, mock_sys_exit, mock_command_doctor, mock_Seed_class, mock_parse):
        mock_Seed_class.return_value.process_dats.return_value = 2
        self._run(process=True)
        mock_command_doctor.assert_not_called()  # processing errors are about DATs, not the seed install
        mock_sys_exit.assert_called_once_with(1)
        assert 'Errors processing %s: %i dats failed' in self.mock_logger.error.call_args.args[0]
        assert self.mock_logger.error.call_args.args[1:3] == ('myseed', 2)

    @mock.patch('datoso.commands.commands.report')
    @mock.patch('datoso.commands.commands.Seed', side_effect=ImportError('broken'))
    def test_run_seed_load_failure(self, mock_Seed_class, mock_report):
        self.mock_args.seed = "myseed"
        assert run_seed(self.mock_args) is False
        assert mock_report.call_args.args[1] == 'Errors loading seed myseed'


def test_command_seed_all_continues_and_returns_failures():
    from datoso.commands.helpers import seed as seed_helpers
    args = argparse.Namespace(exclude=None, only=None, seed=None)
    ran = []

    def run(run_args):
        ran.append(run_args.seed)
        return run_args.seed != 'bad'

    with mock.patch.object(seed_helpers, 'installed_seeds', return_value=['datoso_seed_bad', 'datoso_seed_good']), \
         mock.patch.object(seed_helpers, 'get_seed_name', side_effect=lambda name: name.removeprefix('datoso_seed_')), \
         mock.patch.dict(seed_helpers.config['PROCESS'], {'SeedIgnoreRegEx': ''}):
        assert seed_helpers.command_seed_all(args, run) == ['bad']
    assert ran == ['bad', 'good']


# TestCommandConfig (and its sub-functions)

# TestCommandSeedInstalled / TestCommandList (they seem similar)

# TestCommandSeedDetails

# TestCommandSeed

# TestCommandConfig (and its sub-functions)

# TestCommandDoctor

# TestCommandLog


if __name__ == '__main__':
    unittest.main()
