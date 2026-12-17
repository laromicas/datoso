"""Hashes index module."""

HASHES = ('sha256', 'sha1', 'md5', 'crc')  # strongest first


class HashesIndex:
    """Index of roms by hash, used to find duplicates."""

    valid_hashes: list
    sha256: dict
    sha1: dict
    md5: dict
    crc: dict
    sizes: dict

    def __init__(self) -> None:
        """Initialize the index."""
        self.sha256 = {}
        self.sha1 = {}
        self.md5 = {}
        self.crc = {}
        self.sizes = {}
        self.valid_hashes = list(HASHES)

    @staticmethod
    def normalize(rom: dict) -> dict:
        """Hashes and size of a rom: ``@`` prefixes stripped, empty values dropped, hashes lowercased."""
        values = {}
        for key, value in rom.items():
            name = key.removeprefix('@')
            if value in (None, '') or name not in (*HASHES, 'size'):
                continue
            values[name] = str(value) if name == 'size' else str(value).lower()
        return values

    @staticmethod
    def same(rom: dict, other: dict) -> bool:
        """Whether two normalized roms agree on size and on every hash both have."""
        return all(rom[key] == other[key] for key in (*HASHES, 'size') if key in rom and key in other)

    def add_rom(self, rom: dict) -> None:
        """Add a rom to the index."""
        values = self.normalize(rom)
        for rom_hash in HASHES:
            if rom_hash in values:
                getattr(self, rom_hash).setdefault(values[rom_hash], values)

    def match(self, rom: dict, rom_hash: str | None = None) -> str | None:
        """Return the strongest hash that matches an indexed rom, or None if it isn't indexed."""
        values = self.normalize(rom)
        for name in (rom_hash,) if rom_hash else HASHES:
            candidate = getattr(self, name).get(values[name]) if name in values else None
            if candidate and self.same(values, candidate):
                return name
        return None

    def has_rom(self, rom: dict, rom_hash: str | None = None) -> bool:
        """Check if a rom exists in the index."""
        return self.match(rom, rom_hash) is not None

    def get_sha256s(self) -> list:
        """Get the sha256s."""
        return self.sha256.keys()

    def get_sha1s(self) -> list:
        """Get the sha1s."""
        return self.sha1.keys()

    def get_md5s(self) -> list:
        """Get the md5s."""
        return self.md5.keys()

    def get_crcs(self) -> list:
        """Get the crcs."""
        return self.crc.keys()
