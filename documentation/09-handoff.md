# Handoff

## State at the end of the 2026-11-30 session

- RA01 and RA10 are in `Review`: implemented and measured, awaiting acceptance.
- Nothing is committed yet. The repository was initialized with `git init`
  and the submodules were added, but no commit was made.
- The working copy of the disc is linked, not copied: `game/local-disc` is a
  directory junction to the July 2026 experiment's `red_asphalt/` folder.
  Replace it with your own copy or a different junction at any time.

## Next steps, in order

1. Review and accept RA01/RA10; make the first commit (AGENTS.md: only when asked).
2. **RA02**: the AOT overlay profile, so a fresh build has native RACE/MENUS
   without a play-and-compile pass. Today `build.py --overlays` compiles
   whatever the runtime captured; a fresh clone runs the overlays
   interpreted (about 43% speed in races) until the background compiler
   catches up.
3. **RA11**: hot-function census to choose the next ports by measured cost.
4. Exercise `SegPlaneIntersect` (main `0x8001476C`): its callers did not
   run on L.A. Track 1 in any session run (0 calls). It passes the host oracle
   test (200,000 cases) but has no in-game check yet. Find a route that
   reaches it (other tracks, weapons, terrain) before relying on it.
5. Diagnose the boot-time freeze-watchdog dumps (`psx_freeze_dump_*_0/1.json`
   at frame 1, during BIOS boot). The game continues normally after them.

## Gotchas found this session

- Upstream psxrecomp `c6d850a1` fails to configure without our patch
  (unregistered tests), and current recomp-ui fails to compile against it
  in C++20 without our patch. Both patches are in `recomp/patches/`.
- `core.autocrlf=true` (Git for Windows default) corrupts the framework
  checkout. Set `false` in the repository and every submodule.
- The runtime must be self-contained on Windows (`PSX_STATIC_RUNTIME=ON`).
  Otherwise Git's `mingw64/bin` shadows `libstdc++-6.dll` and the exe exits 127
  silently.
- Headless runs use the software renderer at the player's internal
  resolution (4x by default): races run at about half speed. Use
  `smoke_race.py --hidden-window` (OpenGL) for timing measurements.
- The debug server answers `ping` with `id: 0`, can drop the connection
  during boot, and closes on `quit` without replying. `rdbg.py` handles all
  three.
- Runtime stderr is not captured when `smoke_race.py` starts the game, so
  divergence details are written into `ra_native_report.json`
  (`divergences`).
