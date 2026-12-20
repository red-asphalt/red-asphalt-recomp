# Red Asphalt Recompiled

[![CI](https://github.com/red-asphalt/red-asphalt-recomp/actions/workflows/ci.yml/badge.svg)](https://github.com/red-asphalt/red-asphalt-recomp/actions/workflows/ci.yml)

A native PC version of **Red Asphalt** (PlayStation, 1997, USA SLUS-00282),
built by static recompilation with
[PSXRecomp](https://github.com/RetroPortingToolKit/psxrecomp). Windows is
the primary platform; Linux and macOS are planned.

It plays the original game faithfully (`--vanilla`), and a Modernized
profile is the default. **No game data is included.** You need your own USA
disc.

## The hybrid approach

This project works alongside a separate **matching decompilation** of Red
Asphalt, which reconstructs C that recompiles to the original PS1 bytes. The
two meet function by function:

```mermaid
flowchart LR
    disc["Original disc"] --> psxrecomp["PSXRecomp"]
    psxrecomp --> generated["Generated C<br/>all of the game, unreadable, never edited"]
    decomp["Matching decomp<br/>readable C"] --> ports["Native ports<br/>src/ra/native"]
    ports -- "runs instead of the generated function,<br/>checked against the original as it runs" --> generated
```

- The whole game runs from day one, from generated C.
- Each function the decomp has reconstructed can move to a readable native
  port. Every port is verified twice: against the decomp's own C on the host
  (oracle test), and against the original machine code in game (differential
  check). Then it can be changed, optimized or extended.
- The decomp's function boundaries also feed the recompiler (seeds), and its
  memory-access API is implemented here, so its port bodies compile into
  this runtime.

See [architecture and roadmap](documentation/01-architecture-and-roadmap.md)
and [the hybrid bridge](documentation/03-hybrid-decomp-bridge.md).

## Build and play (Windows)

```powershell
git clone --recurse-submodules <this repository> red-asphalt-recomp
cd red-asphalt-recomp
```

Install MSYS2 MinGW-w64 and Python 3.11+, and set LF checkouts
([build notes](documentation/04-build-and-run.md)). Put your own Red Asphalt
(USA) dump in `game/`. Then:

```powershell
python recomp/tools/local/build.py --jobs 12
python recomp/tools/local/run.py              # Modernized
python recomp/tools/local/run.py --vanilla    # the original game
```

On Windows you can also double-click `launch/Menu.bat` (or one of the
`launch/Play*.bat` files).

## Controls (Modernized)

| Action | Gamepad | Keyboard (default keys) |
| --- | --- | --- |
| Steer | Left stick (proportional) or D-pad | Left / Right |
| Accelerate | Right trigger or A (Cross) | Up or X |
| Brake / reverse | Left trigger or RB (R1) | Down or W |
| Weapon 1 / weapon 2 | X (Square) / Y (Triangle) | Z / A |
| Nitro | B (Circle) | S |
| Camera view | Back (Select) | Right Shift |
| Pause | Start | Return |
| Restart the race | hold Back, press Start | hold Right Shift, press Return |

Damage and wrecks rumble on a gamepad. Keys can be rebound in the launcher's
Controls page. `run.py --analog-steering off`, `--rumble off` and
`--quick-restart off` turn the extras off; Vanilla keeps the original pad.

## Documentation

- [Documentation index](documentation/README.md)
- [Current status](documentation/00-status.md)
- [Modernization jobs](MODERNIZATION_JOBS.md), the backlog; details in [`jobs/`](jobs/)
- [Reverse engineering progress](PROGRESS.md): decomp, bridge and native
  coverage, with the pace and a projected finish
- [Agent rules](AGENTS.md)

## Credits

- **[PSXRecomp](https://github.com/RetroPortingToolKit/psxrecomp)**, the PS1
  static recompiler and runtime, by Matthew Stanley (mstan) and the
  RetroPortingToolkit team (PolyForm Noncommercial 1.0.0, with the
  permissions in its PERMISSIONS.md). Framework changes for this title are in
  `recomp/patches/`. Third-party components it bundles (including PCSX-Redux's
  OpenBIOS, MIT) are listed in its THIRD_PARTY_ATTRIBUTION.md.
- **[recomp-ui](https://github.com/RetroPortingToolKit/recomp-ui)** (MIT), the
  launcher and in-game UI.
- **[Duke Nukem: Time to Kill Recompiled](https://github.com/MusicMonsterMod/duke-nukem-time-to-kill-recomp)**
  by MusicMonsterMod, whose project structure, job board and
  differential-testing practice this project follows.
- **[Dedok179](https://www.youtube.com/@Dedok179/videos)**, whose Red Asphalt
  mods (a two-player mode, a multiplayer project, playable LA car, switchable
  slots) and work on other PS1 games inspired this project. Dedok179 also
  runs the [Red Asphalt fan community](https://vk.ru/red__asphalt), which
  shares footage of the game's earlier versions and other material about it,
  and publishes PS1 tools on [GitHub](https://github.com/Dedok179). See
  [references](documentation/10-references.md).

## License

This repository's own code and documentation are under the
[MIT License](LICENSE). Third-party licenses remain applicable:
[PSXRecomp](https://github.com/RetroPortingToolKit/psxrecomp) (PolyForm
Noncommercial 1.0.0) and
[recomp-ui](https://github.com/RetroPortingToolKit/recomp-ui) (MIT) keep their
own licenses, and the framework changes in `recomp/patches/` modify PSXRecomp
and are subject to its license. The root MIT notice does not relicense those
dependencies, and it grants nothing in the original game.

Red Asphalt is a trademark of its owners. This project is not affiliated with
them and distributes none of their data.
