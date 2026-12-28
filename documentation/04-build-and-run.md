# Build and run

## Windows (primary)

Prerequisites:

- **MSYS2 MinGW-w64** (`mingw-w64-x86_64` toolchain, CMake, Ninja). In an
  MSYS2 shell:

  ```sh
  pacman -S --needed mingw-w64-x86_64-toolchain mingw-w64-x86_64-cmake \
                     mingw-w64-x86_64-ninja mingw-w64-x86_64-ccache
  ```

  `build.py` finds it at `$RA_MINGW`, `D:/Tools/msys64/mingw64` or
  `C:/msys64/mingw64` and puts its `bin` **first** on `PATH` for every step.
  A different `libstdc++-6.dll` earlier on `PATH` makes the recompiler exit
  silently (psxrecomp/docs/WINDOWS_TOOLCHAIN_TRAPS.md).
- **Python 3.11+** (the framework's overlay tools need 3.11), with
  `pycparser` (`pip install pycparser`) for the matched C bodies (RA79;
  without it the build leaves only those out).
- **Git** with LF checkouts in this repository:

  ```sh
  git clone --recurse-submodules <url> red-asphalt-recomp
  cd red-asphalt-recomp
  git config core.autocrlf false
  git submodule foreach --recursive "git config core.autocrlf false"
  git submodule foreach --recursive "git rm -q --cached -r . && git reset -q --hard"
  ```

  A global `core.autocrlf=true` converts framework scripts to CRLF. That
  breaks the bash tools and changes the framework's source hashes.

- Network on the first configure: CMake downloads SDL 3.4.10 (pinned
  SHA-256) unless it is vendored.

Build:

```powershell
python recomp/tools/local/build.py --jobs 12
```

First build: generating the C takes about 10 s. Compiling the runtime
(2.7 million lines of generated C at `-O3`) takes tens of minutes.
Incremental title-code builds take seconds.

Run:

```powershell
python recomp/tools/local/run.py              # Modernized
python recomp/tools/local/run.py --vanilla    # the original, this launch only
python recomp/tools/local/run.py --widescreen 21:9   # 16:9 (default) | 16:10 | 21:9 | auto | off
python recomp/tools/local/run.py --resolution 1080p  # Modernized: native | 2x..8x | 720p | 1080p | 4k | display (default 4x)
python recomp/tools/local/run.py --texture-filter nearest  # Modernized: xbr (default) | nearest (original) | bilinear
python recomp/tools/local/run.py --camera-distance 120 --camera-height 110 --camera-fov 75  # chase camera (RA31)
python recomp/tools/local/run.py --tweak   # + debug server, live camera, tweak panel window
python recomp/tools/local/run.py --fast-loads off   # authentic CD loading (Modernized default: 8x reads)
```

On Windows the `launch/` folder has double-click launchers for the same
modes (`Menu.bat` lists them all, plus build and the scripted test race).
They need Python 3 on PATH.

## What build.py does

| Step | Output |
| --- | --- |
| check submodules, apply `recomp/patches/*.patch` | patched framework checkout |
| find the disc in `game/` | `.cue` path |
| `import_decomp.py` (when the decomp checkout exists) | seeds, `decomp_index.json` |
| `psxrecomp_cli.py generate` | `recomp/disc/` (staged dump), `recomp/generated/`, and the audited static RACE / MENUS shard `generated/overlays_static*.c` from `recomp/aot/overlays.json` (RA02); rerun when the shard is missing or older than the profile |
| CMake configure + Ninja build | `recomp/build/Red_Asphalt_Recompiled.exe` (no `.exe` on Linux / macOS) |
| `psxrecomp_cli.py rebuild` (staging only) | `build/overlay_toolchain/` with `compiler.txt` naming MinGW gcc, so overlays the runtime meets are compiled in the background |
| `--overlays` | compiles every captured overlay (`build/overlay_captures.json`) into gcc shards under `build/cache/` now |
| `--test` | host tests: the oracle tests (`ra-native-test`, `ra-native-race-test`, `ra-native-calls-test`, with the decomp checkout) and `ra-input-test` (ctest `ra_*`) |

The first configure uses the options `psxrecomp_cli.py rebuild` configures
with (Release, debug tools off, the same compiler launcher), so the rebuild
step finds nothing to recompile. `--jobs N` also bounds the framework's own
builds (`CMAKE_BUILD_PARALLEL_LEVEL`): on a machine with little memory, use
a small N (2 for 2 GB). A cue sheet whose `FILE` name differs from the image
file only in case is accepted (common for dumps made on Windows). After the
checkout is moved or copied, `build.py` configures `build/` again for the
new path (CMake refuses the old cache) and recompiles everything once.

Use `--regen` after changing seeds, `game.toml` recompiler settings or the
framework pin.

## Debugging

- `run.py --debug` enables the TCP debug server on `127.0.0.1:4470`
  (`[runtime] debug_port`). `tools/local/rdbg.py` sends one command:
  `ping`, `screenshot path=x.png`, `press ...`, `mod_cmd name=ra_native`,
  `quit`. The full protocol is in psxrecomp/docs/TCP_COMMANDS.md.
- Headless: `run.py --debug -- --headless`. Headless uses the software
  renderer at the player's internal resolution (4x), so races run at about
  half speed. For timing, use a hidden OpenGL window: `-- --hidden-window`.
- Scripted race: `smoke_race.py [--hidden-window] [--check N] [--fault]
  [--vanilla] [--race-secs S]`. It boots, buys a car, picks a driver,
  races L.A. Track 1 and prints the frame rate and the native-port report.
  Its waits are in guest frames, so the route does not depend on host speed.
- Menu tour (RA35): `menu_tour.py [--vanilla] [--route menus|ending|ending2|arena|cards|pause|restart|equip|codes]`
  drives the menu screens headless with a scratch memory-card directory
  (never the player's cards): the card screen, the hidden TOTAL CHAOS
  screen and its race, controller configuration, the career menus, a TRIAL
  and a RACE with results. `--route ending` writes the record for Cloud
  City's last track on Sissy Boy and plays through the ending.
  `--route arena` (RA46) writes the record for the fifth world, ARENA (a
  deathmatch: the next opponent is placed when one is destroyed), and
  knocks the opponents out one at a time (armor to 0) until the last is
  placed. `--route cards` (RA47) opens OPTIONS > SAVE > card slot 1 and
  moves the cursor over the empty test card's block grid in every
  direction, then backs out without saving. `--route pause` (RA48)
  pauses a career race and opens the pause menu's VOLUME page (MUSIC /
  SOUND FX), moves over both lines, then races on. `--route ending2`
  (RA50) plays the ending on the third difficulty, where it first shows
  an item screen (menus `0x80070ADC`): the career on that difficulty ends
  by winning ARENA, so the route writes the ARENA record, knocks the
  player's car out to end the race and writes first place on the results
  screen. `--route equip` (RA53) opens a career's EQUIPMENT screen and
  presses Cross there (menus `0x800624C4`): two ARMOR levels bought until
  the cash runs out, two refused, CANCEL, one bought again, MAIN.
  `--route codes` (RA72) enters the title's other two codes: the movie
  player (hold L1 + R1: Down, Up, Cross, Triangle, Up, Right, Down, Left,
  Triangle, Circle, Cross, Square), whose entry is menus `0x8006C994`'s
  resume point, and the hidden car display (hold L2 + R1; Cross shows the
  car in Modernized, skipped with `--vanilla` and in check runs, where the
  RA68 fix is off and it freezes).
  Screenshots and `tour.json` (phase changes, the writes) go to
  `build/menu_tour/`.
- Decomp body ports (RA38): `thunk_gen.py report [file...]` analyses the
  decomp's NON_MATCHING bodies (call sites, argument registers, callee
  reads) and says which can be wired and why not; `thunk_gen.py write`
  regenerates the ports listed in `recomp/src/ra/native/decomp_calls.toml`;
  `thunk_gen.py check` fails when the generated files are stale. Accepted
  ports (`thunk_gen.py accept NAME`, RA40) are on by default in Modernized
  while their decomp source matches its pin; others are opt-in
  (`RA_NATIVE=<name>`). `RA_NATIVE=0` turns every port off. Tests:
  `python recomp/tests/tools/test_thunk_gen.py`.
- Progress (RA74): `progress.py` prints how far the reverse engineering
  is, in three stages (game functions with C in the decomp; the decomp's
  port bodies accepted; game functions native by default), each with its
  pace over the last 14 days (`--window`) and the finish date at that
  pace, from the decomp's and this repository's git history; `--write`
  also writes `PROGRESS.md`.
- Controls (Modernized, RA23): a gamepad steers proportionally in races
  (presented to the game as its supported NeGcon), RT / LT are gas /
  brake, Up / Down drive on a keyboard, damage rumbles. `--analog-steering
  off`, `--rumble off`. To test with a virtual gamepad run headless:
  `set_input layer=host lx=.. lt=.. rt=..` drives the pad transform only
  in headless runs of this build.
- Longer view (Modernized, RA24): the scenery of the next 15 track segments
  is drawn too; `--draw-distance N` (0 = the original lists).
- Quick restart (Modernized): hold Select and press Start in a race. It runs
  the pause menu's own RESTART; `run.py --quick-restart off` disables it.
- Hidden car display (Modernized, RA68): on the title hold L2 + R1 and
  press Triangle Triangle Up Up Left Right Down Down Cross Cross; Cross
  shows the named car. The original freezes there (RA59); the car's file
  gets the garage's 48 KB block. `--car-display-fix off` keeps the
  original.
- AI catch-up (Modernized, RA29): `run.py --catch-up off` keeps every AI car
  at its own pace instead of slowing when ahead of the player and speeding
  up behind. The default is the original catch-up. Demos are unchanged.
- Repeatable races: custom demo files. `demo_scr.py build drive.txt -o
  drive.scr` builds one from a timeline script (`demo_scr.py --help` has
  the format; `tools/local/demos/example_drive.txt` is an example);
  `run.py --demo-file 0=drive.scr` plays it as OPTIONS > DEMO;
  `demo_run.py drive.txt --runs 2 [--turbo] [--shot]` builds, plays and
  compares the end state of two runs. Built files hold a retail demo's
  record image: keep them in `recomp/build/`, out of the repository.
  Tests: `python recomp/tests/tools/test_demo_scr.py`. `--turbo` speeds up
  headless runs only; a window stays at 60 frames/s.
- Disc files (RA33): `disc_files.py list | table | info | check | extract |
  decode` reads the prepared image (never writes it) and documents what is
  on it (documentation/12-file-formats.md); `decode FONT` writes PNGs and
  WAVs under `build/extract/`.
- HD texture packs (RA61): `texture_pack.py extract | link | enhance |
  status` writes the disc's textures once each under readable names into
  the mod's pack folder and aliases replacements with those names
  (documentation/13-texture-packs.md).
- Hot-function census: `census.py` plays DEMO0 and ranks guest functions
  by host time and guest cycles with their decomp state
  (documentation/08-hot-function-census.md).
- Coverage report (RA15): `coverage.py --collect smoke demo0 demo1 demo2
  menus ending arena cards pause` plays the scripted race, the three attract
  demos and the menu tour routes with `RA_COVERAGE=1`
  (any profile; it only observes) and writes `build/coverage/coverage.md` and
  `.csv`: every function by unit and address with its decomp state, native
  port and call count in the runs (documentation/11-coverage.md).
- RACE / MENUS are native from the first visit: Generate builds them from
  the disc into a static shard linked into the executable (RA02). After the
  decomp gains functions, `tools/local/aot_profile.py` rewrites
  `recomp/aot/overlays.json` (`--check` reports whether it is current); the
  next build regenerates the shard. `build.py --overlays` still compiles
  anything else the runtime captured.
- Crash and freeze reports: `psx_crash.txt`, `psx_last_run_report.json` in
  `recomp/build/`.

## Player releases (RA06)

Releases are built locally from your own disc (`recomp/generated/` is never
committed) with the framework packager, through a wrapper:

```text
python recomp/tools/local/package_release.py                    # public Windows zip
python recomp/tools/local/package_release.py --channel playtest
```

It refuses unless the title repository is committed and both submodules are
their pins plus `recomp/patches/` (`export_framework_patch.py --check`), and
records each framework as `<pin>+<patch>@<sha256>` in the zip's
`RELEASE_MANIFEST.json`. `--allow-dirty` makes a test package marked dirty,
not for sharing. Config: `recomp/packaging/release.toml` (version in
`packaging/release/VERSION`, player notes in `START_HERE.txt`). Output:
`recomp/dist/<name>-v<version>-windows-x64.zip` and `.sha256`; each run builds
in a fresh `recomp/build-pkg/<time>/` (delete old ones).

The zip holds the Release executable (static RACE / MENUS shard, statically
linked, system DLL imports only), OpenBIOS, the mod catalog, the overlay
toolchain, notices, `START_HERE.txt` and `Red Asphalt (Original).bat`. The
executable alone runs Modernized (16:9 by default); the .bat sets the same
variables as `run.py --vanilla`. Players pick their disc on first run. There
is no in-launcher Vanilla / Modernized switch yet.

## Continuous integration (RA04)

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs on every push
to `main` and every pull request, with no disc, no retail data and no decomp
checkout. The same checks locally:

```text
python recomp/tools/local/build.py --patches-only            # apply recomp/patches/ (git only)
python recomp/tools/local/export_framework_patch.py --check  # patches current, apply to the pins
python recomp/tools/local/import_decomp.py --check-stored    # tracked seed files agree
python -m unittest discover -s recomp/tests/tools -p "test_*.py"
```

The Windows, Linux and macOS jobs configure without `recomp/generated/`, so
PSXRecomp builds its setup host (`psx-runtime`: the launcher with every
title source compiled in) and the host tests (`ctest -R "^ra_"`).

The macOS job builds the same setup host with Apple Clang and Homebrew
(SDL3, MoltenVK).

## Linux (RA05)

Validated on Ubuntu 24.04 with GCC 13 and Python 3.12: a fresh clone, the
disc under `game/`, `build.py` (generate, configure, build, staging) and
`smoke_race.py` (boot, menus, car shop, a race at the game's 30 frames/s,
native ports) all work.

```sh
sudo apt-get install build-essential cmake ninja-build pkg-config python3 git   libgl1-mesa-dev libxtst-dev libx11-dev libxext-dev libxrandr-dev libxcursor-dev   libxfixes-dev libxi-dev libxss-dev libxkbcommon-dev libasound2-dev libpulse-dev   libudev-dev libvulkan-dev glslc
git clone --recurse-submodules https://github.com/red-asphalt/red-asphalt-recomp
cd red-asphalt-recomp
python3 recomp/tools/local/build.py --jobs 4     # disc under game/
python3 recomp/tools/local/run.py
```

The first configure downloads SDL 3.4.10. Compiling the generated C needs
about 1 GB of memory per job; `--jobs` bounds every build step.

## macOS

CI builds the setup host and runs the host tests on `macos-latest` (Apple
Silicon) with Homebrew's `ninja pkg-config sdl3 vulkan-headers shaderc
molten-vk`. A full build from the disc and a play test on a Mac have not
been done.
