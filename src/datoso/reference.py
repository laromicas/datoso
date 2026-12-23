"""The reference files of 2.0: the systems sheet (tab ``SystemsV2``), which datoso never edits."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from datoso import ROOT_FOLDER
from datoso.domain.resolve import Systems

if TYPE_CHECKING:
    from pathlib import Path

SYSTEMS = 'systems-v2.json'  # https://laromicas.github.io/data/v2/systems.json


def load_systems(path: Path | None = None) -> Systems:
    """Read the systems sheet: ``path``, or the copy in the package."""
    return Systems(json.loads((path or ROOT_FOLDER / SYSTEMS).read_text(encoding='utf-8')))
