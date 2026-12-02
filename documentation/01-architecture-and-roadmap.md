# Architecture and roadmap

## Two projects, one game

| Project | Repository | Produces | Proves |
| --- | --- | --- | --- |
| Matching decompilation | `RED-ASPHALT-PSX-decomp` (separate) | C that recompiles to the original PS1 bytes | The C means exactly what the game does |
| Native recompilation | this repository | A native PC executable | The game runs, and each replaced function behaves like the original |

The decompilation stays a PS1 project with byte-exact gates. This repository
uses its results. Nothing flows back except findings. The decomp has its own
rules (AGENTS.md there), and this repository never edits it.

## Execution model

```text
 owned disc (game/)
      |
      v
 PSXRecomp recompiler  --->  recomp/generated/*.c   (MIPS -> C, local, never edited)
      |                          |
      |                          v
      |                 native runtime (PSXRecomp): GPU, GTE, SPU, CD-ROM, DMA,
      |                 interrupts, OpenBIOS kernel, overlay cache + interpreter
      |                          |
      v                          v
 seeds from the decomp   dispatcher ---> function-override tier (title code)
 (import_decomp.py)                         |
                                            +--> native port (src/ra/native)  [Modernized]
                                            |      optional differential check
                                            +--> enhancement hooks            [Modernized]
```

Each guest function call passes through the dispatcher. PSXRecomp consults
its function-override tier before every code backend: static EXE, captured
overlay DLLs, and the interpreter. So one registration keyed by address
covers a function however it is reached. Title code registers there.

### Profiles

- **Vanilla** (`run.py --vanilla`): the title layer registers nothing, so the
  game is exactly the recompiled original.
- **Modernized** (default): native ports, plus enhancements as they land.

### Overlays

The main executable `SLUS_002.82` (text `0x80010000..0x80054800`) streams one
of two code overlays into `0x8005DE90`: `OVRL/MENUS.BIN` or `OVRL/RACE.BIN`.
Their small-data companions `MENUS.SDA` / `RACE.SDA` load at `0x80054AA8`.
Both overlays are whole, unrelocated file images. Generate compiles them
ahead of time from the disc (RA02): `recomp/aot/overlays.json` (written by
`tools/local/aot_profile.py`) declares both files at that address with the
decomp's function entries and jump-table labels and pins the loader's words;
the framework's AOT pipeline builds and audits a static shard
(`generated/overlays_static*.c`) that is linked into the executable, so races
and menus run native from the first visit. Code outside it still goes to the
runtime's capture-and-compile DLL cache, and the interpreter runs it until
then.

Because both overlays share one address range, everything about overlay
code is keyed by unit **and** address. A native port of a RACE function
carries residency guard words, so it declines whenever MENUS is resident.

## The hybrid bridge

The decomp currently holds matched C for 999 of 1,703 known functions
(main 396, MENUS 188, RACE 415) and NON_MATCHING port bodies for 33 more
(`recomp/decomp_index.json`). Most of the main-EXE remainder is Psy-Q SDK
code. The path from there to a readable native game:

1. **Generated** - everything runs from PSXRecomp's translation (today).
2. **Native ports** - one function at a time, ported from the decomp's C and
   verified against the original by the host oracle test and the in-game
   differential checker (documentation/05).
3. **Subsystems** - once a subsystem's functions are all ported (for example
   race physics), it becomes ordinary C that can be read, profiled and
   changed. Enhancements then build on readable code rather than hooks.
4. **Source port** - with enough coverage, the remaining generated code
   shrinks to the SDK/hardware layer, which the PSXRecomp runtime already
   replaces.

## Roadmap

| Phase | Outcome | Jobs |
| --- | --- | --- |
| 0 | Builds and boots on Windows from the owned disc | RA01 |
| 1 | Native overlays, soak-tested campaign, CI | RA02-RA05 |
| 2 | Native-port pipeline at scale: hot-function census, RACE physics ports, NON_MATCHING bodies in place | RA10-RA15 |
| 3 | Modernized profile: resolution, widescreen, input, presentation | RA20-RA27 |
| 4 | Releases, multiplayer | RA06, RA28 |

Phases overlap: ports and enhancements can proceed once phase 0 is done.
