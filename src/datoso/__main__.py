"""The program ``datoso``."""
from datoso.cli import app


def main() -> None:
    """Run the command line."""
    app(prog_name='datoso')


if __name__ == '__main__':
    main()
