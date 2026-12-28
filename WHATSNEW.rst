release 2.0.0b9
- datoso[all] installs mameredump too; it also has its own extra, datoso[mameredump]
- Fixed: config --set said that the options, hooks and exports of a seed are not known settings
- New: a seed can ask while it fetches (ctx.confirm). --yes and --no answer; without a terminal, the default answer is used
- README: how to run your own commands (hooks) and copy extra files (exports)

release 2.0.0b8
- New: datoso all --workers N (PROCESS.SeedWorkers, default 1) runs several seeds at the same time, with a line for each
  one
- New: the help and seed installed mark the seeds that datoso all skips; seed details says it too
- Fixed: two datoso that ran at the same time could put two DATs in the same place, miss the records of a new seed, or
  undo the mark of a DAT that must be built again
- Fixed: a DAT whose date changed its format between two releases could be taken for an older one; all the common formats
  are read, and a date that can not be compared updates the DAT with a warning
- Fixed: import gave a DAT of the DatRoot to a disabled record, and the next process removed the file
- Fixed: a wrong PROCESS.SeedIgnoreRegEx is a clear error
- Changed: Switch goes to Nintendo Switch, as in 1.x
- Seeds: Source(recursive=True) reads the DATs in sub-folders, Source(process=False) leaves its DATs alone
- API: Datoso.run_many

release 2.0.0b7
- Colors on a terminal, one meaning each; a move shows its two places
- Dates with the day first are read; of two files with the same date the placed one stays
- Systems sheet: the folder Discs only for Audio CD, not for 3DO, Sega Nu, PC Engine CD and CD-i

release 2.0.0b6
- datoso alone opens the full-screen program, if datoso_plugin_browser is installed
- Seeds: ctx.permanent, a folder of the seed that stays between fetches

release 2.0.0b5
- The output of a fetch and a process is like the one of docker pull
- New: PROCESS.SkipSeeds, the seeds that datoso all skips

release 2.0.0b4
- Fixed: the extras (datoso[all], datoso[redump]...) of 2.0.0b3 could not be installed
- New: config --unset SECTION.OPTION removes a setting from the file; config --clean removes the ones that datoso does
  not know and the sections of seeds that are not installed (it asks first and keeps a copy)
- The warning about an unknown setting says in which file it is and how to remove it

release 2.0.0b3
- The core is new: a fetch goes to a staging folder and replaces the download only when it is good; the process plans
  first and then writes; a DAT is changed byte by byte, so what datoso does not change stays the same
- The database is plain json, one file per seed. The first command migrates the one of 1.x and keeps it as
  datoso.json.schema1.bak (datoso migrate --dry-run shows what it will do)
- New: --dry-run, --allow-older, --process-anyway, --restore-backup, --backup-export, --redownload, --no-wait,
  --wait-timeout, dat --follow-up, dat --move, edits of several DATs with dat --find, seed forget, migrate,
  doctor --backups, exports (Export<Name>), hooks (HookAfterFetch, HookAfterProcess), AlwaysDiscs
- New: a DAT that changed its name keeps its settings and its place (RenameMode, --rename-mode); a DAT that is not in the
  downloads any more is counted, and gets the status vanished if it is nowhere (VanishedAfter, VanishedAfterDays);
  --recalculate moves the DATs whose place changed with the systems sheet or the settings
- Changed: --fetch alone also shows what --process will do; after a failed fetch nothing is processed; exit codes 0 to 4;
  the fields of dat have their full name (settings.status); deduper does not change seed:name in place; an option of
  a seed is a setting for that run
- The full-screen browser of datoso dat is a package of its own: pip install datoso_plugin_browser
- Removed: --actions, dat --mark-mias, dat --interactive, doctor --repair, the modules of 1.x (datoso.actions,
  commands, configuration, database, helpers, mias, repositories, seeds)
- Seeds and plugins are found by the entry points datoso.seeds and datoso.plugins; a seed is one SeedDefinition

release 1.4.1
- Fixed: copying a file onto a folder puts it inside the folder again (1.4.0 failed, e.g. eggman's backup of its
  text files, so its fetch ended in an error and nothing was processed)

release 1.4.0 (also published as 2.0.0b2; the last release compatible with 1.x, the 2.0 overhaul comes next)
- Fixed: a download that fails in wget/curl/aria2c is an error (it used to leave a partial file that was processed);
  the other files of the seed are still downloaded and processed, and the run exits 1. curl treats HTTP errors as
  failures
- Fixed: an updated DAT replaces the placed copy only after the new copy is in place (a failed copy used to leave
  the DAT missing from the DatRoot); copies are atomic
- Fixed: date comparison never crashes; times written with dashes (2026-11-14 21-05-33) compare correctly;
  release numbers (#3325 + ...) are not compared; unreadable dates are logged
- Fixed: import skips a seed whose rules fail to load instead of failing
- Fixed: saving a DAT twice no longer creates a duplicate record
- Seeds can decide which DAT is newer (stored_is_newer); private uses it for PRIVATE.Prefer (dated or release)
- Seed and plugin dependencies are capped: datoso>=1.4.0,<2
- CLI moved from argparse to typer: rich help, -h on every command, shell completion (--install-completion)
- Seed args.py contract changed: seed_args(parser)/post_parser(args) removed; seeds declare OPTIONS (SeedOption),
  and may add typer options (seed_options) and sub-commands (commands). Old seeds are listed as broken until upgraded
- Multi-value options take a comma list or a repeated flag (-i a,b or -i a -i b); space-separated values no longer work
- Abbreviated long options (--proc for --process) are no longer accepted
- Global flags work before or after the command; new -q/--quiet, --no-color and --logging
- Seeds are imported only when used, and a broken seed no longer breaks the whole CLI
- Seed flags only change config when given (fbneo --fetch-full/--source used to always overwrite it)
- Fixed: ~ in PATHS.DatPath is now expanded (processing used to copy into a literal ./~ folder under the current
  directory, and import refused it); delete any stray ./~ folder and re-run --process to fix stored paths
- Fixed: marking MIAs (ProcessMissingInAction, dat --mark-mias) crashed with KeyError: 'game'
- Fixed: seed rules honour case_sensitive; the short operator ne is only not-equals (not_ends_with is now nw);
  re/nr no longer crash on a missing header key
- Dedupe matches on sha256, sha1, md5 or crc (strongest shared hash; all shared hashes and size must agree), so
  CRC/MD5-only DATs are deduped too; CRC-only matches against a parent are kept with a warning unless enabled
  (deduper --crc-only or PROCESS.DedupeCrcOnly = true)
- dat --find works as documented: several conditions joined by ';', operators =, != and ~= (regex, case-insensitive)
- Seed errors: seeds raise SeedFetchError / SeedProcessError (datoso.errors); a failed fetch shows the message, runs
  doctor and exits 1; failed DATs are counted and exit 1; datoso all continues past a failing seed
- import: also .xml DATs; non-DAT files are skipped; a directory DAT is imported once as its folder; a failing
  file no longer stops the import, which ends with a summary (exit 1 on errors)
- Files follow XDG by default: database and downloads in $XDG_DATA_HOME/datoso, log in $XDG_STATE_HOME/datoso,
  config in $XDG_CONFIG_HOME/datoso (config --save/--set now honour it). PATHS.DatosoPath/LogPath/DownloadPath still
  win. Pre-2.0 default locations (~/.config/datoso, ~/.datoso/dats) keep working; datoso config --migrate moves them,
  and datoso config -p shows where everything is
- config --rules-update / --mia-update write a user copy (DatosoPath or $XDG_DATA_HOME/datoso) instead of the
  installed package; datoso reads it when present, else the bundled copy
- deduper: --dry-run lists the roms it would remove and writes nothing; when nothing is removed no file is touched
  (it used to rewrite the input even with -o); unloadable files give a one-line error
- Packaging: setuptools 84, automatic package discovery (setup.cfg removed), SPDX license metadata
- New extras: datoso[eggman] and datoso[lostlevel] (both also in datoso[all]), and datoso[private] (not in all)
- Docker: compose sets PATHS.* (the DATOSO.* variables had no effect), the venv moved to /opt/venv so the
  /datoso mount no longer hides it, and stale settings (FBNEO, old Google Sheets URL, default PREFIXES) were removed
- Messages are logged, program output is printed: status, warnings and errors go to stderr (and the log file with
  --logging), data (dat tables, config dump/--get, seed listings) stays on stdout, so redirecting a command keeps only
  the data. -q now hides status lines and shows only warnings, errors and program output; warnings are yellow and
  errors red; a log line during processing starts on its own line
- Dedupe (deduper, AutoMerge, Deduplicate) works for ClrMamePro and DOSCenter DATs as child or parent, in any mix with
  XML; the result is written back in the DAT's own format (unchanged lines kept byte for byte). Their parser is now
  line based: DOSCenter file entries are read (they were ignored), names with spaces, parentheses or quotes work, and
  header values lose stray leading spaces (TDC's date changes once, so its next process copies it again). Games without
  ROMs (disk-only) are no longer dropped when a DAT is deduped
- datoso dat opens a full-screen browser of the dats on a terminal (-f/-d set its filter, --details opens the
  form), unless an action or printed output is asked for: --no-interactive, -o/--output table|json|csv (json/csv
  export every field unless --fields), --fields or --only-names; piped, it prints. Browser: filter by text or --find
  syntax, see a dat's details, and edit it in a keyboard-driven form (e or Enter): status, automerge, parent
  (another dat picked from the list, or a .dat/.xml file or folder; checked before saving) and static path.
  ctrl+s saves, ctrl+down/up save and edit the next/previous dat, Esc cancels. New dependency: textual
- A dedupe that removes roms marks the DAT: <automerged>/<datoso> in XML headers, a "datoso:" segment in the
  ClrMamePro/DOSCenter comment, with the original's size/CRC32/SHA1. The dat browser uses it: turning automerge off or
  changing a parent offers to restore the original (found in the download or the seed's backup zips), or warns and
  marks the DAT to be copied again (new reprocess field) on the next --process; turning them on offers to dedupe now
- import: a directory DAT class can name its root folder (DirMultiDatFile.root_of), for DATs nested in sub-folders
- A directory DAT class can set copy_contents to put its contents straight into its path (which must end with a
  suffix from the systems data, since that folder is replaced on updates)
- A DAT can have several parents: parent is a list (a pre-2.0 string is still read as one parent and saved back as a
  list). dat --set/--unset are repeatable (--set parent=a --set parent=b), --set parent[1]=c / --unset parent[1] change
  one entry, deduper -p can be repeated, and the browser's parent picker checks several DATs with space
- DATs are saved atomically (a stopped save keeps the previous file). The dat browser shows restores/dedupes running in
  the background in its title bar (now visible: the filter no longer covers it), and quitting while one runs warns
  first; quitting anyway stops it and marks the DAT to be processed again
- New global --debug flag (COMMAND.Debug): core only sets it, each seed decides what it does (nointro pauses on fetch
  errors and asks to continue, retry or stop)
- Fixed: AutoMergeEnabled / ParentMergeEnabled add AutoMerge / Deduplicate to every pipeline of a seed, not only
  while the first one lacked them

release 1.3.0
- Processing skips sub-folders unless the loader takes directories
- DownloadProgress bars for fetches
- System rules and dedupe for directory DATs (e.g. TeknoParrot)
- Updated dependencies

release 1.2.0
- Deduper works with directory DATs and with non-game DATs
- More tolerant reading of non-standard XML DATs found in the wild
- Updated systems

release 1.1.1
- Unit tests, run on every PR; README badges
- import: -i/--ignore option; config: -p/--path option
- Process shows the Overwritten status
- Better XML vs ClrMamePro detection in rules; expanded DatFileTypes
- DatFile to CSV conversion
- Replaced pkg_resources with packaging.version
- Fixed a requirements regression; updated MIA and systems

release 1.1.0
- Extracted FileUtils to a separate module (breaking change)
- Production Stable (forgot to change this a long time ago)
- Updated dependencies
- Now datoso means DAT Organizer and SOrter
- Updated mia and systems
- Several fixes to dedupe and automerge
- Request helper
- Removed pydantic for dataclasses

release 1.0.1
- Updated systems.json
- Bump internetarchive library

release 1.0.0 (breaking change)
- Changed logo
- Bumped needed python version to 3.11
- Refactored processor
- Enhanced dats import detector
- A lot of refactoring and code cleanup

release 0.3.13
- Added MIAs for redump!!!
- Some code refactor.

release 0.3.12
- Updated systems.json

release 0.3.11
- Updated systems.json
- Override actions (In progress)
- Config wrapper allows to get configuration from environment variable
- Dockerfile and compose.yaml (In progress)

release 0.3.10
- Some fixes for clrmame dat reader
- Some changes to directory handling to work better with windowsW

release 0.3.9
- Created custom urljoin multi os safe.

release 0.3.8
- Fixed pydantic version to v1 as v2 is incompatible
- Some dedupe fixes

release 0.3.7
- Updated Systems
- Added details to dat

relsease 0.3.6
- Fix bug when date day is 20

relsease 0.3.5
- New option to configure downloader
  - urllib
  - wget
  - curl
  - aria2c
- Little bug fix

release 0.3.4
- Better fuzzy dates handling

release 0.3.3
- Fixed regression

release 0.3.2
- Patched (ugly) to prevent deleting when newer found
- Added showprogress that can be shared with plugins

release 0.3.1
- Added command log
- Added action filter when process
- Enhancing Detecting file through header
- Updated Libraries

release 0.3.0
- Added log on error and continue
- Left alpha and now is beta.


release 0.2.9
- Prevents updating when newer dat is already processed.

release 0.2.8.1
- Fixed regresion

release 0.2.8
- Support for non-standard "datafile" key in dats XMLs
- Enhanced outputs

release 0.2.7
- Fixed regression

release 0.2.6
- Dat deletion from command line

release 0.2.5
- Added non-faling move to FileUtils

release 0.2.4
- Fixed regresion

release 0.2.3
- Standarized minimum version of all dependencies
- Fixed a bug where internetarchive seeds where not being processed
- Minimum recommended version

release 0.2.2
Skipped

release 0.2.1
- Autoinitialize database on first run
- Seeds are now plugins
- Removed seed installator/manager
- Added factory support for actions
- Internetarchive is now a plugin
- Cleaned up the code
- Reorganized the code
- Dat import of current datdir
- Added some File and folder helpers
- Datoso now has a logo (To be changed)


release 0.2.0
- Added --developer to install with git repository instead of zip release
- Cleaned up the code a bit
- Reorganized the code a bit
- Started to add current dat imports
- Added ruff as linter