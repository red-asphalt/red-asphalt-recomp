# Project jobs

## RA01 - Windows bootstrap

Goal: a fresh clone builds and boots Red Asphalt natively on Windows from the
player's own disc with two commands.

Delivered:
- Repository layout modeled on the Duke Nukem: Time to Kill recompilation.
  Top-level docs, job board and agent rules; title project under `recomp/`;
  `recomp/psxrecomp` and `recomp/recomp-ui` pinned as submodules.
- Framework pinned at upstream `c6d850a1` (RetroPortingToolKit/psxrecomp).
  One framework patch: two upstream test files are excused from the
  configure-time registration check, which otherwise fails at that commit.
- `build.py`: MinGW detection, patch application, disc discovery and
  boot-EXE hash check, decomp import, generation, CMake/Ninja build.
- `run.py`: profiles (Modernized / `--vanilla`), native-port selection,
  differential check, debug server.
- `game.toml` from the framework's disc probe (identity, digests, TOC
  fingerprint), with overlay notes carried over from the July 2026 experiment.

Acceptance:
- `python recomp/tools/local/build.py` completes on a clean clone with only
  the disc in `game/`.
- The game boots to the attract demo and menus in both profiles.

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, after testing the v0.1.0 release and the
run.py options.

## RA02 - Native RACE/MENUS from first visit

RACE.BIN and MENUS.BIN are whole, unrelocated images loaded at `0x8005DE90`
by the main-EXE loader at `0x8001F8AC`. RACE.SDA and MENUS.SDA (data) load
at `0x80054AA8`. Declare them in `recomp/aot/overlays.json` with
`fixed_address_files` and the decomp's function entries (MENUS 238, RACE 490).
Add a `words` check on the loader. Then build the static overlay shard during
`generate`, so the first race does not fall back to the interpreter.

Acceptance: `aot_overlay_pipeline.py` audit passes. A first race on a fresh
cache shows no overlay interpreter time in the run report.

### Status (2026-12-02): Review

- `recomp/aot/overlays.json`, written by `tools/local/aot_profile.py` from
  the disc and the decomp: RACE.BIN / MENUS.BIN as `fixed_address_files` at
  0x8005DE90, the decomp's 490 / 238 function entries, its 29 / 45
  jump-table labels as `dispatch_entries` (a RACE case label inside the race
  state machine, 0x8007BF48, was the only overlay code left interpreted
  without them), a `words` check on OverlayLoad (0x8001F8AC: code, the two
  load-address words, "OVRL" / ".BIN" / ".SDA"), disc SHA-256, strict
  bounds, `static_output` `generated/overlays_static.c`.
- Generate builds the static shard (11,546 audited variants, 4 files;
  AOT_STATIC_AUDIT.json: all pairs valid, every guard matches the disc
  bytes); CMake links it (`GAME_OVERLAY_STATIC_C`); build.py reruns
  generate when the shard is missing or older than the profile.
- Evidence: with the DLL cache and captures moved aside, DEMO0 (menus and a
  full race) ran at 60 frames/s with 0 overlay addresses interpreted.
  Custom demo and DEMO0 end states are identical with the static shard and
  with `PSX_OVERLAY_NATIVE_OFF=1` (interpreter only): d565c3dcd9d90e28,
  3489cbcdcb7672d5. Smoke race diffcheck 4,035 / 4,035.
- Left: two OpenBIOS routines the BIOS installs in low RAM (0x27B4,
  0x281C; interrupt / event handling) stay interpreted, about 1.2% of host
  time; the framework's BIOS resident recipe covers SCPH-1001 only.

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, after testing the v0.1.0 release and the
run.py options.

## RA03 - Boot and soak matrix

Exercise attract mode, every menu, each track and car, a full championship
save and load (test card copies), and two-player split-screen. Record any
unknown dispatches in `recomp/seeds/extra_seeds.txt` with evidence.

### Status (2026-12-02): In progress

- Track matrix through custom demo files (world / track set in the demo's
  record image, `hold Cross`, 12 s each, headless): every track on the
  disc loads and races: worlds 0..3 x tracks 0..5 (T1..T6.TK in `LA123` /
  `LA456`, `HELL...`, `NEO...`, `CLOUD...`) and the arena (world 4, track
  0; `ARENA123` has T1 only, so arena tracks 1..3 are not in the game).
  Racing began 584..724 frames after the demo started; screenshots show
  each world's scenery; `unknown_dispatch_log` total 0 after every boot
  (menus, loads and races included), so `extra_seeds.txt` stays empty.
- World names from the files each race loaded: 0 Los Angeles, 1 Hell,
  2 Neo, 3 Cloud, 4 Arena (TRINITY / POD).
- Save and load on a test card (`--memcard-dir`): new career, profile set
  to cash 777 / EXP 42, OPTIONS > SAVE (card slot 1, empty block, name
  entry, SAVE: "SAVING FILE..."; the card then holds `BASLUS-00282`);
  fresh boot, title LOAD GAME, card slot 1, the file: the record came back
  with cash 777, EXP 42, driver 0, and the world menu opened (phase 4).
  The name-entry grid needs held presses (about 15 frames) to move.
- Attract mode: the three demos play in order (RA30 demo pass).
- Open: two-player (the title keeps TWO PLAYER unavailable with a port-2
  pad injected through the debug server; to be looked at with RA28), each
  car (the matrix used DEMO0's car), a full championship run.

### Status (2026-12-02): part 2

- Cars (record +0x2C, demo files on L.A. track 1, one boot each where an
  earlier failure could cascade): cars 0..5 and 7..10 race, each with its
  own armour maximum (1280..2240), engine maximum (288..407) and weapon
  pair (car 0 = BOMBACK, kinds 5 / 13). Cars 6, 11, 12, 13 do not start a
  race there; 11 and 13 load `POD.CDF` (arena material), so they look like
  arena or special vehicles rather than a fault. No unknown dispatches.
- Championship progression: with 2,000,000 chaos points (written to the
  profile) the world menu's NEXT WORLD moved the career from world 0 to 1
  ("VARKON 7", Hell's name in the menus): globe transition, the new world
  menu, the first track's loading screen ("Varkon I", boss "BoneDaddie")
  and a race there. TRIAL from the same column runs a solo race (phase 10).
  No unknown dispatches. A full championship (every race won) is not
  automated.
- Two-player: see RA28 (the mode is a link-cable game, which the framework
  does not emulate).

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03 (all items in the matrix play). Two-player
stays with RA28 (link cable, parked).

## RA04 - CI

GitHub Actions on Windows and Linux: Python tool tests, `import_decomp.py
--check` against tracked outputs (no decomp in CI, so compare stored files),
`export_framework_patch.py --check`, and a configure-only CMake smoke test
without generated C. No disc and no retail data in CI.

### Status (2026-12-03): Review

`.github/workflows/ci.yml`, on every push to `main`, every pull request and
by hand:

- **Tool checks** (Ubuntu): `build.py --patches-only`,
  `export_framework_patch.py --check`, `import_decomp.py --check-stored`,
  the tool unit tests and a compile of every tool.
- **Windows** (MSYS2 MinGW-w64) and **Linux** (Ubuntu 24.04 GCC): configure,
  build and host tests. Without generated C, PSXRecomp builds its setup host
  (the launcher plus every title source), so this goes past the planned
  configure-only smoke test. The decomp oracle test (`ra_native_geometry`)
  needs the decomp checkout and is not registered in CI; `ra_input` runs.

New for CI:

- `build.py --patches-only`: check the submodules, apply `recomp/patches/`,
  stop. Needs only git.
- `import_decomp.py --check-stored`: without the decomp, checks that
  `decomp_funcs.txt` lists exactly `decomp_index.json`'s main-EXE entries
  and that `ghidra_funcs.txt` is their merge with the probe and extra seeds.
  Negative control: a seed added to `extra_seeds.txt` without a re-import is
  reported stale.

Fixed on the way:

- `export_framework_patch.py` read `git diff HEAD`, which skips untracked
  files. A file the patch adds was exported only if it happened to be
  staged, and `--check` failed on every fresh checkout. It now stages
  everything into a throwaway index (the real one is untouched). Re-exported:
  the framework patch now carries `runtime/tests/test_ws_wide_copy_rows.c`
  (RA20's test, missing from the tracked patch until now). Release manifests
  record a new patch hash from here on.
- `build.py --test` without the decomp no longer asks for `ra-native-test`,
  a target CMake does not define then.

Verified locally on a fresh checkout without `recomp/generated/` or the
decomp: the tool checks pass; Windows (MSYS2 GCC, 12 jobs) builds the setup
host in about 5 minutes and `ra_input` passes; Linux (an Ubuntu 24.04
container, the workflow's apt packages) configures, builds the setup host and
passes `ra_input`. At 6 parallel jobs in a 2 GB container the Linux compiler
ran out of memory; at 2 jobs it built. GitHub runners have 16 GB.

On GitHub (run 47150642162, commit 3c4a561): tool checks 12 s, Linux
4 min, Windows 8 min, all green. The first run had failed the patch check
(abbreviated blob ids differ in a shallow clone); patches now use
`--full-index`.

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, after the green GitHub run.

## RA05 - Linux and macOS

Validate `build.py`/`run.py` on Linux (GCC/Clang) and macOS (Apple Clang).
Fix path, toolchain and case-sensitivity issues.

### Status (2026-12-04): Review

Linux, validated end to end in an Ubuntu 24.04 container (GCC 13, Python
3.12, 2 GB memory): a fresh clone from GitHub with the disc under
`game/disc/`, then `build.py --jobs 2`: patches, generate (the same
11,546 audited static overlay variants as on Windows), configure, build,
staging. Then `smoke_race.py` headless: intro, title, car shop, driver
select, a 30 s race on L.A. Track 1 at the game's 30 frames/s, the main
native port handled (1,669 calls); the race screenshot shows the 16:9
Modernized picture with the HUD at the wide edges.

macOS: no Mac here. CI gains a macOS job (`macos-latest`, Apple Clang, Homebrew
SDL3 / MoltenVK, as PSXRecomp's own release workflow): setup-host build and
host tests, green on GitHub (run 47286724608, Apple Clang 21, 3.5 min).
It first needed two fixes: the `macos-14` runner image is no longer offered,
and the runtime target compiles recompiler sources against the vendored
fmt 9.1.0, whose consteval format-string check Apple Clang 21 rejects
(framework patch: `FMT_CONSTEVAL=` for AppleClang, as the framework already
sets on its fmt library). A build from the disc and a play test on a Mac
are open.

Fixed (all platforms unless noted):

- `build.py` configured with its own default (RelWithDebInfo) while its last
  step, the framework's `rebuild`, reconfigures the same directory as
  Release with debug tools off: every fresh build compiled the runtime twice
  (on Linux 844 steps, then 570 again). The first configure now uses
  `rebuild`'s options, plus the ccache launcher the framework only adopts on
  a second configure; a scratch configure followed by `rebuild`'s leaves all
  4,320 compile and link commands unchanged. `--build-type` is gone (the
  build is Release).
- `--jobs` did not reach the framework's builds (`CMAKE_BUILD_PARALLEL_LEVEL`),
  which then used every core: in the 2 GB container the compiler exhausted
  memory and Docker stopped responding.
- `-DPSX_STATIC_RUNTIME=ON` is Windows-only: elsewhere it asks CMake for a
  static zlib, which macOS does not ship.
- Cue sheets whose `FILE` name differs from the image only in case (dumps
  made on Windows): the framework's `prepare_disc.py` (framework patch) and
  `build.py` now take the one same-named file ignoring case. Checked on Linux
  with an upper-case `FILE` line; the unpatched framework stops with "cue
  references missing bin".
- `census.py` looked only for `Red_Asphalt_Recompiled.exe`; `census.py` and
  `demo_run.py` ignored `RA_BUILD_DIR`.
- A moved checkout (2026-12-05: found when the repository had moved into a
  parent folder): CMake refuses a `build/` configured at the old path, and
  so do FetchContent's sub-builds under `build/_deps`. `build.py` now drops
  the moved sub-builds (generated; their sources stay), configures the top
  cache again with `--fresh`, and also configures again after a configure
  that failed (cache newer than `build.ninja`). Checked on the moved
  Windows checkout: the old `build/` rebuilt and runs.

Not changed: the `launch/*.bat` double-click launchers stay Windows-only
(`run.py` and `build.py` are the cross-platform entry points).

### Status (2026-12-05): Done

User accepted. The macOS build is checked by CI only;
no one has played it on a Mac yet.

## RA06 - Player release

Bundled release zip per platform: compiled runtime, recomp-ui first-run disc
picker, OpenBIOS, licenses; no generated C, no disc data. Decide the
`generated/` policy first: upstream commits generated C for CI builds, while
this project keeps it local.

### Status (2026-12-03): Done

- Accepted 2026-12-03: the owner unzipped the clean public v0.1.0 package
  (source 0e8d469, SHA-256 e68d69a9...), picked the disc, played; Modernized
  and the Original launcher work.
- Owner decision: local release zips; `generated/` stays uncommitted, no CI.
- `packaging/release.toml` (static AOT, overlay toolchain shipped),
  `packaging/release/{VERSION, START_HERE.txt, Red Asphalt (Original).bat}`,
  `tools/local/package_release.py` (verifies committed title + pins +
  tracked patches, then runs `psxrecomp/tools/package_title_release.py` with
  that provenance, UTF-8 mode, a fresh `build-pkg/<time>` work directory).
- Title changes: Modernized widescreen defaults to 16:9 without
  `RA_WIDESCREEN` (a release starts the exe directly); the framework's
  `psx.enhancement.cd-speed` / `fast-loading` are excluded (public packages
  refuse them; RA26 is the title's own package).
- Framework patch item 7: static zlib selected before the persistence
  core's `find_package(ZLIB)`; the Release exe imported zlib1.dll before.
- Evidence (test package, dirty source): packager verified the zip
  (system-DLL imports only, static AOT receipt, 9 mod packages, no disc data
  or game C; no local paths in its config, manifest or exe). The extracted
  release booted headless to frame 1800 and exited normally: Modernized with
  16:9, x8 loads, input, restart, draw distance; overlay code native
  (+16,274 native, 0 interpreted); with the .bat's variables, Vanilla.
- Open (follow-ups, not RA06): an in-launcher Vanilla / Modernized switch
  (features would move to activation plugins); the Linux AppImage (WSL).

## RA74 - Reverse engineering progress indicator

Status: Done (2026-12-20). User accepted.

How far the reverse engineering is, and at the current pace when it is
done. The owner chose three stages, each with its own finish line, shown
by a script and a committed snapshot.

Acceptance: one command prints each stage's progress, pace and projected
finish; `PROGRESS.md` holds the same, refreshed at acceptances.

### Change

- `recomp/tools/local/progress.py`: three stages, counted by function
  (unit and address):
  1. game functions with C in the decomp (matching C, or a NON_MATCHING
     port body in any `src_nonmatching` folder), of every function the
     decomp knows (assembly labels and C files);
  2. the decomp's port bodies accepted (pinned in `decomp_calls.toml`), of
     every port body the decomp has;
  3. game functions with a port on by default (`ports.def`, not opt-in:
     decomp bodies and hand-written ports), of every known function.
  The pace is a straight-line fit over the last 14 days (`--window`):
  stage 1 from the decomp repository's log (C files added and removed;
  read only), stages 2 and 3 from this repository's log of
  `decomp_calls.toml` and `ports.def`. The finish date is the remaining
  count at that pace; stage 2 also shows the date when keeping up with the
  decomp's own additions. `--write` writes `PROGRESS.md`, `--json` the
  numbers.
- `decomp_index.json` (import_decomp.py) does not look in
  `src_nonmatching/models`, which holds 60 main bodies; the script scans
  every folder.
- AGENTS.md: refresh `PROGRESS.md` with each acceptance commit. README,
  CLAUDE.md and documentation/04 list the command.

### Results (2026-12-20)

| Stage | Done | Pace | Finish at this pace |
| --- | --- | --- | --- |
| 1 decomp | 1,088 / 1,704 (63.8%) | +2.5/day | 2027-08-26 |
| 2 bridge | 101 / 124 (81.5%) | +5.7/day (the decomp adds +4.2/day) | 2026-12-24 for today's 124; 2027-01-05 keeping up |
| 3 native | 110 / 1,704 (6.5%) | +5.6/day | 2027-10-03 |

Stage 3's pace comes from stage 2: past the decomp's port bodies it needs
native versions of the matched C, which nothing provides yet. Tool tests:
`test_progress.py` (5).
