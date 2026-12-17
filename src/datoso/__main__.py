"""Main entry point for datoso."""
from datoso.commands.cli import app, initial_setup
from datoso.database.seeds.dat_rules import detect_first_run

__all__ = ['initial_setup', 'main']


def main() -> None:
    """Execute the main function."""
    detect_first_run()
    app(prog_name='datoso')


if __name__ == '__main__':
    main()
