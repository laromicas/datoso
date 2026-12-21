"""Rules class."""
from pydoc import locate

from datoso.errors import report
from datoso.helpers.plugins import installed_seeds


class Rules:
    """Rules class."""

    _rules: list | None

    def __init__(self) -> None:
        """Initialize Rules: a seed whose rules can't be loaded is skipped with an error, the others still load."""
        self._rules = []
        for seed in installed_seeds():
            try:
                rules = locate(f'{seed}.rules')
                if rules is None:
                    msg = 'no rules module'
                    raise ImportError(msg)  # noqa: TRY301
                self._rules.extend(rules.get_rules())
            except Exception as exc:  # noqa: BLE001
                report(exc, f'{seed}: import rules skipped')
        self._rules.sort(key=lambda x: x['priority'], reverse=True)

    @property
    def rules(self) -> list:
        """Return the rules."""
        return self._rules
