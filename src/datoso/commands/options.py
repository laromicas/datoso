"""CLI option helpers shared by the datoso CLI and seeds' ``args.py``."""
import inspect
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import Annotated, Any

import typer

from datoso.configuration import config


def comma_list(values: Iterable[str] | None, choices: Iterable[str] | None = None) -> list[str] | None:
    """Flatten repeated and comma-separated values (``-i a,b -i c`` -> ``['a', 'b', 'c']``)."""
    if values is None:
        return None
    items = [part.strip() for value in values for part in value.split(',') if part.strip()]
    if choices is not None:
        allowed = list(choices)
        invalid = [item for item in items if item not in allowed]
        if invalid:
            msg = f'{", ".join(invalid)} not in: {", ".join(allowed)}'
            raise typer.BadParameter(msg)
    return items


def exclusive(*, required: bool = False, **values: Any) -> None:  # noqa: ANN401
    """Fail unless at most one (or, with ``required``, exactly one) of the given options is set."""
    names = [name.replace('_', '-') for name in values]
    given = [name for name, value in zip(names, values.values(), strict=True) if value not in (None, False, [], ())]
    if len(given) > 1:
        msg = f'{" and ".join(f"--{name}" for name in given)} cannot be used together'
        raise typer.BadParameter(msg)
    if required and not given:
        msg = f'one of {", ".join(f"--{name}" for name in names)} is required'
        raise typer.BadParameter(msg)


def list_callback(choices: Sequence[str] | None = None) -> Callable[[list[str] | None], list[str] | None]:
    """Typer callback that flattens a list option and validates its choices."""
    return lambda values: comma_list(values, choices)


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

    def _help(self) -> str:
        if self.choices and self.kind is list:
            return f'{self.help} (comma list of: {", ".join(self.choices)})'.strip()
        return self.help

    def param(self) -> inspect.Parameter:
        """Typer parameter for this flag."""
        option = {'help': self._help(), 'rich_help_panel': 'Seed options'}
        if self.kind is bool:
            annotation = bool | None
        elif self.kind is list:
            annotation = list[str] | None
            option['callback'] = list_callback(self.choices)
            if self.choices:
                option['autocompletion'] = lambda: list(self.choices)
        elif self.choices:
            annotation = StrEnum(self.name, {choice: choice for choice in self.choices}) | None
        else:
            annotation = self.kind | None
        return inspect.Parameter(
            self.name, inspect.Parameter.KEYWORD_ONLY, default=self.default,
            annotation=Annotated[annotation, typer.Option(*self.flags, **option)],
        )

    def store(self, seed: str, value: Any) -> None:  # noqa: ANN401
        """Write a given value to config (``None`` means the flag wasn't used)."""
        if value is None:
            return
        if isinstance(value, Enum):
            value = value.value
        elif isinstance(value, list | tuple):
            value = ','.join(value)
        section = self.section or seed.upper()
        if not config.has_section(section):
            config.add_section(section)
        config.set(section, self.config, str(value))
