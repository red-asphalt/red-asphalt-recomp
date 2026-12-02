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

## RA02 - Native RACE/MENUS from first visit

RACE.BIN and MENUS.BIN are whole, unrelocated images loaded at `0x8005DE90`
by the main-EXE loader at `0x8001F8AC`. RACE.SDA and MENUS.SDA (data) load
at `0x80054AA8`. Declare them in `recomp/aot/overlays.json` with
`fixed_address_files` and the decomp's function entries (MENUS 238, RACE 490).
Add a `words` check on the loader. Then build the static overlay shard during
`generate`, so the first race does not fall back to the interpreter.

Acceptance: `aot_overlay_pipeline.py` audit passes. A first race on a fresh
cache shows no overlay interpreter time in the run report.

## RA03 - Boot and soak matrix

Exercise attract mode, every menu, each track and car, a full championship
save and load (test card copies), and two-player split-screen. Record any
unknown dispatches in `recomp/seeds/extra_seeds.txt` with evidence.

## RA04 - CI

GitHub Actions on Windows and Linux: Python tool tests, `import_decomp.py
--check` against tracked outputs (no decomp in CI, so compare stored files),
`export_framework_patch.py --check`, and a configure-only CMake smoke test
without generated C. No disc and no retail data in CI.

## RA05 - Linux and macOS

Validate `build.py`/`run.py` on Linux (GCC/Clang) and macOS (Apple Clang).
Fix path, toolchain and case-sensitivity issues.

## RA06 - Player release

Bundled release zip per platform: compiled runtime, recomp-ui first-run disc
picker, OpenBIOS, licenses; no generated C, no disc data. Decide the
`generated/` policy first: upstream commits generated C for CI builds, while
this project keeps it local.
