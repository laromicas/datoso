[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/laromicas/datoso)
[![PyPI version](https://badge.fury.io/py/datoso.svg)](https://badge.fury.io/py/datoso)
[![Downloads](https://pepy.tech/badge/datoso)](https://pepy.tech/project/datoso)
[![License](https://img.shields.io/pypi/l/datoso.svg)](https://pypi.org/project/datoso/)
[![Python Version](https://img.shields.io/pypi/pyversions/datoso.svg)](https://pypi.org/project/datoso/)

![Datoso](/bearlogo.svg)

# Datoso

Datoso (DAT Organizer and SOrter) is a Python command line tool to download and organize your DAT files.
Each source of DATs (No-Intro, Redump, PleasureDome, FinalBurn Neo...) is a [seed](#seeds-available), a package of its own.
It merges all the dats in a tree folder structure thought to use with Emulators rather than dats.
The dat file format must be compatible with [ROMVault](https://www.romvault.com/).

# Features

- It can download updated dats from [many sources](#seeds-available), [several at the same time](#several-seeds-at-the-same-time)
- It can process dats to generate a folder structure compatible with emulators
- It can deduplicate dats
- It can import dats from existing RomVault
- It can mark MIA roms
- It has a full-screen program for the terminal, with [datoso_plugin_browser](https://github.com/laromicas/datoso_plugin_browser)


## Installation

Datoso requires python 3.11+.

Use pip (recommended to use a virtual environment):

``` bash
# Optional (create a virtual environment)
python3 -m venv venv
source venv/bin/activate

# Install datoso base (doesn't do much without plugins)
pip install datoso

# Install datoso with all official plugins (private is installed on its own: datoso[private])
pip install datoso[all]

# The 2.0 beta: say its version, because pip prefers the last stable one (1.4)
pip install "datoso[all]>=2.0.0b8"

# Install datoso with only one of the plugins
pip install datoso[SEED_NAME]
# e.g.
pip install datoso[fbneo]

# or install the plugins separately
# Install datoso plugins after installing datoso
pip install datoso_seed_SEED_NAME
# e.g.
pip install datoso_seed_nointro

```
### Seeds available

| Seed | DATs |
|---|---|
| `nointro` | No-Intro, the daily pack of Datomatic |
| `redump` | Redump: discs, BIOS, cue, gdi and sbi files |
| `pleasuredome` | PleasureDome: MAME, HBMAME, fruit machines and more |
| `fbneo` | FinalBurn Neo |
| `eggman` | Eggman's collections: TeknoParrot, Arcade Repository, eXo, GoodTools and more |
| `lostlevel` | Lost Level Archive: homebrew, hacks, translations, prototypes |
| `mameredump` | MAME Redump: Redump discs as NKit RVZ and CHD |
| `tdc` | Total DOS Collection |
| `vpinmame` | Visual PinMAME |
| `enhanced` | Enhanced ROMs: MSU-1, MD+, enhanced colors, speed hacks |
| `translatedenglish` | Translated-English |
| `private` | No-Intro private DATs (not in `datoso[all]`) |


## Usage

``` bash
# Help: works on every command, and lists the installed seeds
$ datoso --help

# Download and organize
$ datoso {<seed> | all} {--fetch | --process | --dry-run} [--filter TEXT]
# Examples:
$ datoso redump --fetch                    # Download the DATs of redump, and show what --process will do
$ datoso redump --process --filter IBM     # Put the downloaded DATs with IBM in their path in the DatRoot
$ datoso redump -f -p                      # Both. If the fetch fails, nothing is processed (--process-anyway does it)
$ datoso all -f -p --exclude nointro       # Every installed seed but nointro (--only: only these)
$ datoso redump --process --overwrite      # Build every DAT again
$ datoso redump --process --allow-older    # Also take a DAT that is older than the one in the DatRoot
$ datoso redump --process --rename-mode auto   # A DAT with a new name keeps its settings and place, without asking
$ datoso all -f -p --workers 2             # Run 2 seeds at the same time
$ datoso all --recalculate                 # Only move the DATs whose place changed (systems sheet, your settings)

# The backups of the downloads
$ datoso redump --restore-backup 2026-12-01           # Put the download of a day back (--lower / --upper: the nearest day)
$ datoso redump --backup-export 2026-12-01 dats.zip   # One zip with the download of a day
$ datoso redump --fetch --redownload                  # Download again what the backup already has

# Seeds
$ datoso seed installed                        # (not in "all"): datoso all skips it
$ datoso seed details <seed>
$ datoso seed forget <seed> [--remove-files]   # Remove its records (and its DATs from the DatRoot)

# Show DATs: a table, json or csv
$ datoso dat                                   # Every DAT (seed, name, status; --details or --fields for more)
$ pip install datoso_plugin_browser           # Then datoso dat opens a full-screen browser and editor
$ datoso dat -d "game boy"                     # A part of the name
$ datoso dat -d "redump:Sony - PlayStation" --details
$ datoso dat -f 'seed=nointro;name~=game boy'  # A filter: <field><operator><value>;… (=, !=, ~=); all must match
$ datoso dat -f 'seed=redump' -o json          # Every field, or only --fields a,b
$ datoso dat -d "game boy" -on                 # Only print seed:name

# Edit DATs: one with -d seed:name, or several with -f (datoso shows the list and asks; --yes answers)
$ datoso dat -d <seed>:<name> --set settings.status=disabled       # It leaves the DatRoot at the next --process
$ datoso dat -d <seed>:<name> --set settings.path=Consoles/Mine    # Your folder; --move moves it now, --no-move later
$ datoso dat -d <seed>:<name> --set settings.automerge=true --follow-up now
$ datoso dat -d <seed>:<name> --set settings.parent=<a> --set settings.parent=<b> --follow-up next
$ datoso dat -d <seed>:<name> --unset settings.parent
$ datoso dat -f 'seed=tdc' --delete                                # Remove the records; the DATs stay

# Other commands
$ datoso import [--dry-run]                    # Make the records of the DATs that are already in the DatRoot
$ datoso deduper -i <dat> -p <parent> [-o <output>]   # Remove the roms of the parent (repeat -p); --dry-run shows them
$ datoso deduper -i <dat> -au                  # Remove its own repeated roms
$ datoso doctor [<seed>] [--backups]           # Look for problems; nothing is changed
$ datoso config [--path | --get A.b | --set A.b value | --unset A.b | --clean | --rules-update | --mia-update]
$ datoso migrate --dry-run                     # What the migration of a 1.x database will do
```

The flags `-v/--verbose`, `-q/--quiet`, `--no-color`, `--logging` (write the log file) and `--debug` (show where an error
comes from) work before or after every command. `--install-completion` installs the shell completion.

**Follow-up:** when `settings.automerge` or `settings.parent` change, the DAT must be built again: `--follow-up now` does
it, `--follow-up next` leaves it for the next `--process`. A DAT that is in the DatRoot needs one of them.

**Ctrl-C** stops after the current DAT; a second one stops at once. During a fetch it stops the fetch, and the last download
stays.

### Several seeds at the same time

`datoso all` runs one seed after another. With `--workers N` (`-w N`) it runs N of them at the same time, with a line for
each one:

```
 fbneo      Done                                 1 s
 nointro    Downloading ━━━━━━━━━╺━━━━━━━━━━━━━━ 10 files, 40.0 MB
 redump     Processing  ━━━━━━━━━━━━━━━━╺━━━━━━━ 74 / 108
 tdc        Waiting
```

To do it always (also in the full-screen program): `datoso config --set PROCESS.SeedWorkers 2`.

- The result is the same as one after another, and a seed that fails does not stop the others.
- It helps most with slow sites and slow disks. The total time can not be less than the time of the slowest seed.
- Each seed also downloads several files at the same time (`DOWNLOAD.Workers`), so 4 seeds can be 40 downloads.

### Run your own commands

datoso can run a command of yours after each seed. None is active until you set it:

| Setting | When | `DATOSO_RESULT` |
|---|---|---|
| `HookAfterFetch` | after each fetch, also a failed one | `ok`, `partial` or `failed` |
| `HookAfterProcess` | after each process | `ok` or `errors` |

```bash
datoso config --set PROCESS.HookAfterProcess /home/me/after.sh   # for every seed
datoso config --set REDUMP.HookAfterFetch /home/me/redump.sh     # only for redump; it runs before the one of PROCESS
```

The command also gets `DATOSO_SEED` (the name of the seed) and `DATOSO_DOWNLOAD` (the folder with its DATs):

```bash
#!/bin/bash
[ "$DATOSO_RESULT" = ok ] || exit 0
echo "$DATOSO_SEED: the DATs are in $DATOSO_DOWNLOAD"
```

If the command fails, datoso shows a warning and continues. With several seeds at the same time, two commands can run at
the same time.

To copy the extra files of a seed you do not need a command: `datoso config --set REDUMP.ExportCues /my/folder` copies the
cue files after each good fetch. That folder must be only for them: old zips that are not in the download any more are
removed from it. `EGGMAN.ExportExtras` copies the readmes of eggman, and removes nothing.

### Seeds that `datoso all` skips

`datoso config --set PROCESS.SkipSeeds vpinmame,tdc` leaves these seeds out of `datoso all`. `datoso --help` and
`datoso seed installed` mark them with `(not in "all")`. They still run with `datoso <seed>` and `datoso all --only <seed>`.

| Exit code | Meaning |
|---|---|
| 0 | good |
| 1 | a DAT, or a part of the fetch, failed; the others are done |
| 2 | the fetch failed: the last download stays |
| 3 | another datoso works on the seed (`--no-wait`, `--wait-timeout SECONDS`) |
| 4 | wrong usage or settings |

## Coming from datoso 1.x

The first command migrates the database, and says what it did. No DAT moves; `datoso migrate --dry-run` shows it before.
If a record can not be migrated, nothing is written. The old database stays next to the new one: to go back, install
datoso 1.4, rename `datoso.json.schema1.bak` to `datoso.json` and remove the folder `records/`.

- The fields have their full name: `status` → `settings.status`, `static_path` → `settings.path`, `parent` →
  `settings.parent`, `automerge` → `settings.automerge`. The error of an old name says the new one.
- `--set` and `--unset` of automerge or parents need `--follow-up now` or `--follow-up next`.
- `datoso deduper` does not change a `seed:name` in place: use `settings.parent`, or `--output`.
- `--actions` and `dat --mark-mias` do not exist any more, and `datoso dat` prints a table (the screen to browse and
  edit is now the package `datoso_plugin_browser`).
- Environment variables are `DATOSO_SECTION__OPTION` (`DATOSO_PATHS__DATPATH`). The old form still works, with a warning.

## Where datoso keeps its files

Datoso follows the XDG base directories; `datoso config -p` prints the actual locations.

| | Default | Setting to change it |
|---|---|---|
| config | `~/.config/datoso/datoso.config` (`$XDG_CONFIG_HOME`) | — |
| database | `~/.local/share/datoso/`: `datoso.json` and `records/<seed>.json` (`$XDG_DATA_HOME`) | `PATHS.DatosoPath` |
| log | `~/.local/state/datoso/datoso.log` (`$XDG_STATE_HOME`) | `PATHS.LogPath` |
| downloads | `~/.local/share/datoso/dats` | `PATHS.DownloadPath` |

The old default locations (`~/.config/datoso/datoso.json`, `~/.datoso/dats`) keep working.
Move them to the new ones with `datoso config --migrate`.

## Missing in Action (MIA) roms

A MIA is a rom listed in a dat that nobody has dumped. Datoso can mark them with `mia="yes"` in XML dats, so
ROMVault shows them as unavailable. The MIA list is bundled with datoso; refresh it with `datoso config --mia-update`.

MIAs are marked while processing only when this is enabled (it is off by default):

```bash
$ datoso config --set PROCESS.ProcessMissingInAction true
$ datoso config --set PROCESS.MarkAllRomsInSet false   # mark only the MIA rom, not every rom of its set (default true)
```

Marking reads the whole dat, so processing is slower with it enabled. Today the redump seed uses it.

## Developing a seed

Check [Writing a new seed](https://github.com/laromicas/datoso_dev/blob/master/docs/seeds/writing-a-seed.md)

## Posible Issues

Be careful when updating dats from datomatic, sometimes they put a
captcha, and you may be banned if the captcha fails.

## TODO (without priority)
-   Firmwares  https://gbatemp.net/download/nintendo-switch-firmware-datfile.36558/
-   Better rules update process
-   Tests
-   More dat repositories
-   Mega.nz download support (<https://pypi.org/project/mega.py/>)
-   Zippyshare download support (<https://pypi.org/project/zippyshare-downloader/>)
-   OneFichier download support (<https://pypi.org/project/pyOneFichierClient/>)
-   Templating for folder structure (opinionated, per seed, custom)
    - currently is opinionated and can be customized with static paths


## WISHLIST (without priority)

-   Web interface
-   Download from central repositories (an S3 or something like that to prevent overload main sites)
    -   Lambda to download dats and upload to S3
    -   Downloading from S3
-   Auto-Import MIA Lists (for redump)
-   .cue Generator for Non-Redump Dats

## Contributing

Pull requests are welcome. For major changes, please open an issue first to discuss what you would like to change.
Please make sure to update tests as appropriate.

## License

[MIT](https://choosealicense.com/licenses/mit/)
