"""A command line option of a seed, without any CLI library."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable


@dataclass(frozen=True, init=False)
class SeedOption:
    """A seed CLI flag whose value is stored in ``config[section][config]``."""

    flags: tuple[str, ...]
    config: str
    kind: type
    choices: tuple[str, ...] | None
    default: Any
    help: str
    section: str | None

    def __init__(  # noqa: PLR0913
        self,
        *flags: str,
        config: str,
        kind: type = str,
        choices: Iterable[str] | None = None,
        default: Any = None,  # noqa: ANN401
        help: str = '',  # noqa: A002
        section: str | None = None,
    ) -> None:
        """Declare a flag, e.g. ``SeedOption('-i', '--include', kind=list, config='include_categories')``."""
        if not flags:
            msg = 'SeedOption needs at least one flag'
            raise ValueError(msg)
        values = {
            'flags': flags, 'config': config, 'kind': kind, 'choices': tuple(choices) if choices else None,
            'default': default, 'help': help, 'section': section,
        }
        for key, value in values.items():
            object.__setattr__(self, key, value)

    @property
    def opts(self) -> list[str]:
        """Every option string, splitting ``--on/--off`` pairs."""
        return [opt for flag in self.flags for opt in flag.split('/')]

    @property
    def name(self) -> str:
        """Python name of the parameter, from the first long flag."""
        long = next((opt for opt in self.opts if opt.startswith('--')), self.opts[0])
        return 'seed_opt_' + long.lstrip('-').replace('-', '_')
