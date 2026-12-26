"""The types of the public seed API (overhaul §4, O4a-O4c): plain frozen dataclasses.

A seed module declares one ``SeedDefinition``; its sources say which folders of the download hold DATs and which
namer names them. A namer is ``def name(dat: DatInfo, ctx: NameContext) -> NameParts``: it reads no global config,
does no I/O, and gives the same result for the same DAT. Core does the rest (systems sheet, prefix, path).
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from datoso.seed.fetch import FetchContext
    from datoso.settings import Settings

AUTO = 'AUTO'  # NameParts.prefix: core takes PREFIXES[modifier or system_type]
_EMPTY: Mapping[str, Any] = MappingProxyType({})


@dataclass(frozen=True)
class SeedSettings:
    """The settings a seed may read: its own section, and ``[GENERAL]``."""

    settings: Settings
    seed: str

    def get(self, key: str, default: str | None = None) -> str | None:
        """Return a key of the seed's section."""
        return self.settings.get(self.seed, key, default)

    def boolean(self, key: str, *, default: bool = False) -> bool:
        """Return a true/false key of the seed's section."""
        return self.settings.boolean(self.seed, key, default)

    def general(self, key: str, default: str | None = None) -> str | None:
        """Return a key of ``[GENERAL]`` (e.g. ``UnionCharacter``)."""
        return self.settings.get('GENERAL', key, default)


@dataclass(frozen=True)
class DatInfo:
    """What a namer sees of a DAT."""

    name: str | None
    full_name: str | None = None  # the header's description
    header: Mapping[str, str] = field(default_factory=lambda: _EMPTY)
    file: Path = Path()
    format: str = 'xml'  # xml, clrmamepro, doscenter or folder
    members: tuple[DatInfo, ...] = ()  # folder DATs: the DATs inside
    folder: str = ''  # recursive sources: its folder inside the source


@dataclass(frozen=True)
class NameContext:
    """Where a namer runs: the seed and its settings (read only)."""

    seed: str
    settings: SeedSettings


@dataclass(frozen=True)
class NameParts:
    """What a namer gives; the path is ``prefix/company/system/collection/suffixes…``.

    A suffix from the systems sheet replaces ``suffixes``; with a ``collection`` it goes between the two.
    """

    company: str | None = None
    system: str | None = None
    collection: str | None = None  # a group that covers many systems and keeps its own folder in each
    suffixes: tuple[str, ...] = ()
    modifier: str | None = None
    system_type: str | None = None  # None: from the systems sheet
    prefix: str | None = AUTO  # AUTO, None (no prefix), or a fixed text
    name: str | None = None  # None: the header name; the record's identity, so it must be stable
    full_name: str | None = None  # None: the header description
    date: str | None = None  # raw: core makes the stamp
    version: str | None = None
    tags: tuple[str, ...] | None = None  # words for the sheet's if_suffix rows, never folders; None: the suffixes
    seed: str | None = None  # the seed that owns the record; None: the running seed


Namer = Callable[[DatInfo, NameContext], NameParts]


@dataclass(frozen=True)
class Source:
    """A folder of the download, and how its DATs are named (replaces ``actions.py``)."""

    folder: str
    namer: Namer
    format: str = 'auto'
    kind: Literal['file', 'folder'] = 'file'  # folder: each sub-folder is one DAT
    folder_files: tuple[str, ...] = ('*.dat', '*.xml')
    header: Callable[[Path], Mapping[str, str]] | None = None  # folder DATs: their header
    copy_contents: bool = False
    mia: bool = False
    defaults: Mapping[str, Any] = field(default_factory=lambda: _EMPTY)  # settings of a new record
    systems_key: str | None = None  # key of the sheet's extra_configs; None: the seed name
    resolve: bool = True  # False: skip the systems sheet
    discs: bool = False  # its DATs are discs: with ``AlwaysDiscs`` they always get a ``Discs`` folder
    recursive: bool = False  # also the DAT files of its sub-folders (``DatInfo.folder``)
    process: bool = True  # False: not now (the user did not choose it); its DATs stay and are not missing


@dataclass(frozen=True)
class Export:
    """Files a fetch leaves that the user can send elsewhere (``[<SEED>] Export<Name> = folder``)."""

    name: str
    files: str
    exclude: tuple[str, ...] = ()
    mode: Literal['mirror', 'copy', 'move'] = 'copy'


Sources = Iterable[Source] | Callable[[SeedSettings], Iterable[Source]]


@dataclass(frozen=True)
class SeedDefinition:
    """Everything core needs to know about a seed (the ``datoso.seeds`` entry point)."""

    name: str
    prefix: str
    description: str
    version: str
    fetch: Callable[[FetchContext], None] | None  # None: the user puts the DATs in the download folder
    sources: Sources
    rules: tuple[Mapping[str, Any], ...] = ()
    options: tuple[Any, ...] = ()
    exports: tuple[Export, ...] = ()
    older_policy: Literal['skip', 'replace'] = 'skip'
    folder: str | None = None  # its download folder; None: the name
    programs: tuple[str, ...] = ()  # it needs these programs (``datoso doctor`` looks for them)
    backup: Literal['daily', 'files'] = 'daily'  # 'files' for versioned releases; [DOWNLOAD] BackupMode wins

    def sources_for(self, settings: SeedSettings) -> tuple[Source, ...]:
        """Return the sources (which may depend on the settings)."""
        return tuple(self.sources(settings) if callable(self.sources) else self.sources)
