[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/laromicas/datoso)
[![PyPI version](https://badge.fury.io/py/datoso.svg)](https://badge.fury.io/py/datoso)
[![Downloads](https://pepy.tech/badge/datoso)](https://pepy.tech/project/datoso)
[![License](https://img.shields.io/pypi/l/datoso.svg)](https://pypi.org/project/datoso/)
[![Python Version](https://img.shields.io/pypi/pyversions/datoso.svg)](https://pypi.org/project/datoso/)

![Datoso](/bearlogo.svg)

# Datoso

Datoso (DAT Organizer and SOrter) is a WIP Python command line tool to download and organize your Dat Roms.
As today the tool supports dat-omatic, redump, and pleasuredome dats.
It merges all the dats in a tree folder structure thought to use with Emulators rather than dats.
The dat file format must be compatible with [ROMVault](https://www.romvault.com/).

# Features

- It can download updated dats from different sources (dat-omatic, redump, and pleasuredome)
- It can process dats to generate a folder structure compatible with emulators
- It can deduplicate dats
- It can import dats from existing RomVault
- It can mark MIA roms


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
### Seeds available:
- fbneo (Final Burn Neo)
- nointro (No-Intro Datomatic)
- redump (Redump)
- pleasuredome (Pleasuredome)
- tdc (Total DOS Collection)
- vpinmame (Visual Pinball)
- whdload (WHDLoad)
- eggman (Eggman Teknoparrot, ALLs.net)
- md_enhanced (Mega Drive Enhanced) (deprecated)
- sfc_enhancedcolors (Super Famicom Enhanced Colors) (deprecated)
- sfc_msu1 (Super Famicom MSU1) (deprecated)
- sfc_speedhacks (Super Famicom Speed Hacks) (deprecated)
- translatedenglish (Translated English) (deprecated)


## Usage

``` bash
# Show help
$ datoso --help

usage: datoso [-h] [-v] {config,doctor,dat,seed,import,deduper,all} ...

Update dats from different sources.

positional arguments:
  {config,doctor,dat,seed,import,deduper,base,fbneo,nointro,pleasuredome,private,redump,translatedenglish,all}
                        sub-command help
    config              Show configuration
    doctor              Doctor installed seeds
    dat                 Changes configuration in current dats
    seed                Seed admin commands
    import              Import dats from existing romvault
    deduper             Deduplicate dats, removes duplicates from input dat existing in parent dat
    all                 Update seed all

options:
  -h, --help            show this help message and exit
  -v, --version         show version



# Seed commands
$ datoso seed [installed,details]

# Seed commands
$ datoso {<seed> | all} {--fetch | --process} [--filter FILTER] [-a ACTION,...]
#e.g.
$ datoso redump --fetch                    # Downloads all dats from redump
$ datoso redump --process --filter IBM     # Process all dats downloaded in the step before that has IBM in its name

# Dat management (on a terminal these open the browser, see "Browsing dats"; piped or with --no-interactive,
# --output, --fields or --only-names they print)
$ datoso dat                               # Browse and edit all dats
$ datoso dat -f 'seed=nointro'             # Browse, starting with a filter (-d <name> too; -d seed:name highlights it)
$ datoso dat -d <seed>:<dat_name> --details  # Open that dat's edit form directly
$ datoso dat -a --no-interactive           # Print a table (seed, name, status; --details or --fields for more)
$ datoso dat -f 'seed=redump' -o json      # Print as json or csv: every stored field (or only --fields)
$ datoso dat -d <dat_name>                 # Finds a dat by partial name (cannot set/modify properties)
$ datoso dat -d <seed>:<dat_name>          # Finds a dat by partial name in a seed (can set/modify properties)
$ datoso dat -d <dat_name> --fields <field1>,<field2>     # Shows only the fields specified (or repeat --fields)
$ datoso dat -d <seed>:<dat_name> --fields <field1>,<field2>  # Shows only the fields specified
$ datoso dat -d <dat_name> -on             # Finds a dat by partial name in a seed and shows the full name (for setting properties)
$ datoso dat -f 'seed=nointro;name~=game boy'  # Finds dats by filter: <field><op><value> joined by ';' (all must match)
                                           # = equals, != not equals, ~= regex (case-insensitive), values compared as text
$ datoso dat -d <seed>:<dat_name> --set <property>=<value>   # Sets a property of a dat (repeat --set for several)
$ datoso dat -d <seed>:<dat_name> --set parent=<a> --set parent=<b>  # Several parents; --set parent[1]=<c> changes one
$ datoso dat -d <seed>:<dat_name> --unset <property>         # Unsets a property of a dat
$ datoso dat -d <seed>:<dat_name> --mark-mias                # Marks the MIA roms of a dat (see below)


# Doctor
$ datoso doctor [seed]        # Validates if all requirements for all seeds are OK

# Deduper
$ datoso deduper -i <input_dat> -p <parent_dat> [-o <output_dat>]   # If output dat is not especified, input dat will be overwritten (repeat -p for several parents).
$ datoso deduper -i <input_dat> -p <parent_dat> --crc-only          # Also remove roms matching the parent only by CRC32 + size

global options (before or after any command):
   -h, --help            show the help message and exit, works on every command
   -v, --verbose         verbose output
   -q, --quiet           quiet output
   --no-color            disable colors
   --logging             also log to the log file
   --version             show the version
   --install-completion  install shell completion (seed names, flags and choices)

Options that take several values accept a comma list or a repeated flag: `-i a,b` or `-i a -i b`.
```

## Browsing dats

On a terminal, `datoso dat` opens a full-screen list of the dats in the database (`-f`/`-d` give the starting filter),
unless you ask for an action (`--set`, `--unset`, `--delete`, `--mark-mias`) or printed output (`--no-interactive`,
`--output table|json|csv`, `--fields`, `--only-names`). Piped or in a script it always prints.

| Key | Action |
|---|---|
| ↑ ↓ PgUp PgDn | Move; the panel below shows the selected dat's details |
| `/` | Filter: plain text matches `seed:name`, or use the `--find` syntax (`status=disabled`, `seed=eggman;name~=parrot`); Enter or Esc goes back to the list |
| `e` or Enter | Edit the selected dat (see below) |
| `q` / Esc | Quit (Esc in the filter first goes back to the list) |

The list itself never changes anything. The edit form shows all the dat's fields, then the ones you can change:
**status** (enabled/disabled; a disabled dat is removed from the DatRoot on the next `--process`), **automerge**
(removes the dat's duplicate roms when it is processed), **parents** (one or more: `seed:name` of another dat, or a
`.dat`/`.xml` file or dat folder) and **static path** (where the dat goes in the DatRoot when its seed sets no path).

| Key (form) | Action |
|---|---|
| ↑ ↓ | Choose a field (changed ones are marked ●) |
| ← → space | Change status / automerge |
| Enter | Status / automerge: next value · static path: type it · parents: pick dats (type to filter, ↑ ↓, **space** checks, Enter saves the checked ones) |
| `e` | Type the value (parents: `seed:name` or file/folder paths separated by `;`); Enter keeps it, Esc reverts |
| Delete / Backspace | Clear the field |
| `ctrl+s` | Save |
| `ctrl+↓` / `ctrl+↑` (PgDn / PgUp) | Save, then edit the next / previous dat of the list |
| Esc | Cancel (with unsaved changes, press it twice) |
| ↓ to the last row, ← → , Enter | **Save** / **Cancel** (Cancel discards without asking) |

Saving writes the changed fields at once; a parent that doesn't exist keeps the form open with an error.

Changing **automerge** or **parent** of a dat that was already processed asks what to do with its copy in the DatRoot
before saving: turning them on can **dedupe it now**; turning them off (or changing the parent) needs the roms that were
removed, so datoso looks for the original dat (the download, then the seed's backup zips, by the fingerprint it wrote in
the deduped dat's header) and offers to **restore it now**. If the original isn't found, it warns and marks the dat to
be copied again on the next `--process` (after a `--fetch`).

That work runs in the background: the title bar shows `⏳ working: <dat>` until it is done (a notification says what
changed). Quitting while it runs asks you to press `q` again; quitting stops it, but the dat is never left half
written (it keeps its last complete state) and it is marked to be processed again on the next `--process`. It needs a terminal; in scripts use `datoso dat -d seed:name --set status=disabled`.

## Where datoso keeps its files

Datoso follows the XDG base directories; `datoso config -p` prints the actual locations.

| | Default | Setting to change it |
|---|---|---|
| config | `~/.config/datoso/datoso.config` (`$XDG_CONFIG_HOME`) | — |
| database | `~/.local/share/datoso/datoso.json` (`$XDG_DATA_HOME`) | `PATHS.DatosoPath` |
| log | `~/.local/state/datoso/datoso.log` (`$XDG_STATE_HOME`) | `PATHS.LogPath` |
| downloads | `~/.local/share/datoso/dats` | `PATHS.DownloadPath` |

Upgrading from datoso < 2.0: the old default locations (`~/.config/datoso/datoso.json`, `~/.datoso/dats`) keep working.
Move them to the new ones with `datoso config --migrate`.

## Missing in Action (MIA) roms

A MIA is a rom listed in a dat that nobody has dumped. Datoso can mark them with `mia="yes"` in XML dats, so
ROMVault shows them as unavailable. The MIA list is bundled with datoso; refresh it with `datoso config --mia-update`.

MIAs are marked while processing only when this is enabled (it is off by default):

```bash
$ datoso config --set PROCESS.ProcessMissingInAction true
$ datoso config --set PROCESS.MarkAllRomsInSet false   # mark only the MIA rom, not every rom of its set (default true)
```

Marking reads the whole dat (normally only its header is read), so processing is slower with it enabled. Today the
redump seed uses it. `datoso dat -d <seed>:<dat_name> --mark-mias` marks one dat on demand, whatever the setting.

## Developing a seed

Check [datoso_seed_base](https://github.com/laromicas/datoso_seed_base)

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
