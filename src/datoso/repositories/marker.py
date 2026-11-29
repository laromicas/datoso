"""Marks a deduped DAT in its header, so datoso knows its roms were removed and can find the original to restore it.

XML: ``<automerged>yes</automerged>`` (only after an automerge) and ``<datoso parent=… original=… size=… crc32=…
sha1=…/>``. ClrMamePro/DOSCenter readers reject unknown header keys, so there the same data is a ``datoso: k=v; …``
segment appended to the header comment (``comment "… | datoso: …"`` / ``Comment: … | datoso: …``).
"""
import hashlib
import re
import zlib
from pathlib import Path

from datoso.repositories.dat_file import ClrMameProDatFile, DatFile, DOSCenterDatFile, XMLDatFile

FIELDS = ('automerged', 'parent', 'original', 'size', 'crc32', 'sha1')
SEGMENT = re.compile(r'\s*(?:\|\s*)?datoso:.*$')
CHUNK = 1 << 20


def fingerprint(path: str | Path) -> dict:
    """Return the original's name, size, CRC32 and SHA1 (what backup zips can be searched by)."""
    path, crc, sha1 = Path(path), 0, hashlib.sha1()  # noqa: S324 (a file fingerprint, not security)
    with path.open('rb') as file:
        while chunk := file.read(CHUNK):
            crc = zlib.crc32(chunk, crc)
            sha1.update(chunk)
    return {'original': path.name, 'size': str(path.stat().st_size), 'crc32': f'{crc:08x}', 'sha1': sha1.hexdigest()}


def read_marker(dat: DatFile) -> dict:
    """Return the marker of a loaded DAT (empty if it has none)."""
    header = getattr(dat, 'header', None) or {}
    if isinstance(dat, XMLDatFile):
        fields = {key.removeprefix('@'): value for key, value in (header.get('datoso') or {}).items()} \
            if isinstance(header.get('datoso'), dict) else {}
        if header.get('automerged'):
            fields['automerged'] = header['automerged']
        return fields
    comment = header.get('comment') or ''
    _, found, segment = comment.partition('datoso:')
    if not found:
        return {}
    pairs = (pair.split('=', 1) for pair in segment.split(';') if '=' in pair)
    return {key.strip(): value.strip() for key, value in pairs}


def write_marker(dat: DatFile, fields: dict) -> None:
    """Set the marker of a loaded DAT (written when it is saved)."""
    fields = {key: str(fields[key]) for key in FIELDS if fields.get(key)}
    if isinstance(dat, XMLDatFile):
        header = dat.data[dat.main_key].setdefault('header', {})
        if fields.get('automerged'):
            header['automerged'] = fields['automerged']
        header['datoso'] = {f'@{key}': value for key, value in fields.items() if key != 'automerged'}
        dat.header = header
    elif isinstance(dat, ClrMameProDatFile):
        write_comment(dat, fields)
    else:
        msg = f'Cannot mark a {type(dat).__name__}'
        raise TypeError(msg)


def segment_text(fields: dict) -> str:
    """Return ``datoso: k=v; …`` with values that can't break the header line."""
    pairs = (f'{key}={clean(value)}' for key, value in fields.items())
    return 'datoso: ' + '; '.join(pairs)


def clean(value: str) -> str:
    """Return ``value`` without the characters that would end the comment or a pair."""
    return value.replace('"', "'").replace(';', ',')


def write_comment(dat: ClrMameProDatFile, fields: dict) -> None:
    """Replace (or add) the datoso segment of a ClrMamePro/DOSCenter header comment, in its raw header lines."""
    dos = isinstance(dat, DOSCenterDatFile)
    lines = dat.header_raw
    pattern = re.compile(r'^(\s*)comment\s*:' if dos else r'^(\s*)comment\s', re.IGNORECASE)
    index = next((i for i, line in enumerate(lines) if pattern.match(line)), None)
    kept = SEGMENT.sub('', (dat.header or {}).get('comment') or '').strip()
    text = f'{kept} | {segment_text(fields)}' if kept else segment_text(fields)
    if index is not None:
        indent, ending = pattern.match(lines[index]).group(1), lines[index][len(lines[index].rstrip('\r\n')):]
    else:
        closing = max(i for i, line in enumerate(lines) if line.strip() == ')')
        sample = lines[closing - 1] if closing > 0 else '\t)\n'
        indent = re.match(r'\s*', sample).group(0) or '\t'
        ending = sample[len(sample.rstrip('\r\n')):] or '\n'
        index = closing
        lines.insert(index, '')
    lines[index] = f'{indent}Comment: {text}{ending}' if dos else f'{indent}comment "{text}"{ending}'
    dat.header['comment'] = text


def mark_deduped(dat: DatFile, *, automerged: bool, parent: str | None) -> None:
    """Mark a DAT whose roms were just removed; an already-marked one keeps its original's fingerprint."""
    fields = read_marker(dat)
    if automerged:
        fields['automerged'] = 'yes'
    if parent:  # keep the parents it was already deduped against too
        known = [item for item in (fields.get('parent') or '').split(' | ') if item]
        fields['parent'] = ' | '.join(dict.fromkeys([*known, *parent.split(' | ')]))
    if not fields.get('sha1'):
        fields.update(fingerprint(dat.file))
    write_marker(dat, fields)
