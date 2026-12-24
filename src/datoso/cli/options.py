"""Helpers for typer options."""
from __future__ import annotations

import functools
import inspect
from enum import Enum, StrEnum
from typing import TYPE_CHECKING, Annotated, Any

import typer

from datoso.cli.session import Session

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from datoso.seed import SeedOption

CONTEXT = {'help_option_names': ['-h', '--help']}


def comma_list(values: Iterable[str] | None, choices: Iterable[str] | None = None) -> list[str] | None:
    """Flatten repeated and comma-separated values (``-i a,b -i c`` → ``['a', 'b', 'c']``)."""
    if values is None:
        return None
    items = [part.strip() for value in values for part in value.split(',') if part.strip()]
    allowed = list(choices or items)
    if invalid := [item for item in items if item not in allowed]:
        msg = f'{", ".join(invalid)} not in: {", ".join(allowed)}'
        raise typer.BadParameter(msg)
    return items


def list_callback(choices: Sequence[str] | None = None) -> Callable[[list[str] | None], list[str] | None]:
    """Return a callback that flattens a list option and checks its values."""
    return lambda values: comma_list(values, choices)


def exclusive(*, required: bool = False, **values: Any) -> None:  # noqa: ANN401
    """Fail unless at most one (``required``: exactly one) of the options is given."""
    names = [f'--{name.strip("_").replace("_", "-")}' for name in values]
    given = [name for name, value in zip(names, values.values(), strict=True) if value not in (None, False, [], ())]
    if len(given) > 1:
        msg = f'{" and ".join(given)} can not be used together'
        raise typer.BadParameter(msg)
    if required and not given:
        msg = f'one of {", ".join(names)} is needed'
        raise typer.BadParameter(msg)


def param(name: str, annotation: Any, default: Any = inspect.Parameter.empty) -> inspect.Parameter:  # noqa: ANN401
    """Return a keyword parameter."""
    return inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=default, annotation=annotation)


def flag(name: str, *names: str, text: str, panel: str | None = None) -> inspect.Parameter:
    """Return an on/off option."""
    return param(name, Annotated[bool, typer.Option(*names, help=text, rich_help_panel=panel)], default=False)


GLOBALS = [
    flag('verbose', '-v', '--verbose', text='Show more', panel='Global'),
    flag('quiet', '-q', '--quiet', text='Only show warnings and errors', panel='Global'),
    flag('no_color', '--no-color', text='No colors', panel='Global'),
    flag('logging', '--logging', text='Also write the log file', panel='Global'),
    flag('debug', '--debug', text='Show where an error comes from', panel='Global'),
]
GLOBAL_NAMES = [one.name for one in GLOBALS]


def with_params(params: list[inspect.Parameter], body: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap ``body`` in a function whose signature typer reads as ``params``."""
    def run(**values: Any) -> Any:  # noqa: ANN401
        return body(**values)
    run.__signature__ = inspect.Signature(params)  # type: ignore[attr-defined]
    run.__annotations__ = {one.name: one.annotation for one in params}
    run.__doc__ = body.__doc__
    return run


def session_of(ctx: typer.Context, values: dict[str, Any]) -> Session:
    """Return the session of this use, with the global flags in ``values`` (they are taken out)."""
    session = ctx.find_root().ensure_object(Session)
    session.add({name: values.pop(name) for name in GLOBAL_NAMES if name in values})
    return session


def command(func: Callable[..., Any]) -> Callable[..., Any]:
    """Make a command: its first parameter is the ``Session``, and it takes the global flags too."""
    own = [one.replace(kind=inspect.Parameter.KEYWORD_ONLY)
           for one in list(inspect.signature(func, eval_str=True).parameters.values())[1:]]

    @functools.wraps(func)
    def body(ctx: typer.Context, **values: Any) -> Any:  # noqa: ANN401
        session = session_of(ctx, values)
        return func(session, **values)
    return with_params([param('ctx', typer.Context), *own, *GLOBALS], body)


# ---------------------------------------------------------------------- options of a seed


def option_param(option: SeedOption) -> inspect.Parameter:
    """Return the typer parameter of a seed's option."""
    text, extra = option.help, {}
    annotation: Any = option.kind | None
    if option.kind is list:
        annotation, extra = list[str] | None, {'callback': list_callback(option.choices)}
        if option.choices:
            text = f'{text} (comma list of: {", ".join(option.choices)})'.strip()
            extra['autocompletion'] = lambda: list(option.choices or ())
    elif option.choices:
        annotation = StrEnum(option.name, {choice: choice for choice in option.choices}) | None
    return param(option.name, Annotated[annotation, typer.Option(
        *option.flags, help=text, rich_help_panel='Seed options', **extra)], default=option.default)


def option_setting(option: SeedOption, seed: str, value: Any) -> dict[tuple[str, str], str]:  # noqa: ANN401
    """Return the setting that a given option changes (``None``: it was not given)."""
    if value is None:
        return {}
    if isinstance(value, Enum):
        value = value.value
    elif isinstance(value, list | tuple):
        value = ','.join(value)
    return {((option.section or seed).upper(), option.config): str(value)}


def option_strings(one: inspect.Parameter) -> set[str]:
    """Return the flags of a typer parameter (``Annotated`` keeps the first one in ``default``)."""
    found: set[str] = set()
    for info in getattr(one.annotation, '__metadata__', ()):
        names = [getattr(info, 'default', None), *(getattr(info, 'param_decls', None) or ())]
        found |= {text for name in names if isinstance(name, str) and name.startswith('-') for text in name.split('/')}
    return found
