# Status

Last updated 2026-12-05. Numbers were measured on the Windows desktop with
MSYS2 MinGW-w64 GCC 16.1 and the USA disc unless a row says Linux.

## Works

| Area | Result |
| --- | --- |
| Build | `build.py` generates 73 C shards (2.67 million lines, 1,333 dispatch entries) in about 10 s. A full runtime build takes tens of minutes; incremental title builds take seconds. The exe is self-contained apart from a staged `zlib1.dll` |
| Boot | OpenBIOS with HLE shell skip; intro FMV, logos, title, main menu |
| Menus | MENUS overlay: car shop, purchase, character select, world and race buttons |
| Racing | RACE overlay: L.A. Track 1, HUD, driving, collisions, AI opponents |
| Speed | **60.0 frames/s** in races with native overlay shards and the OpenGL renderer. With overlays interpreted: 25.8 frames/s. Headless software renderer at 4x: about 30 frames/s |
| Overlays | RACE.BIN / MENUS.BIN compiled ahead of time from the disc into an audited static shard (11,546 variants) linked into the executable (RA02); a fresh cache races at 60 frames/s with no overlay code on the interpreter. Other captured code: gcc DLL cache (`build.py --overlays`) |
| Vanilla | `--vanilla` registers nothing and writes no native report; races normally |
| Linux | Ubuntu 24.04, GCC 13: fresh clone, `build.py` from the disc and the scripted race (30 frames/s, native ports checked) pass (RA05) |
| Coverage | 1,212 of 1,703 decomp-indexed functions reached by the scripted race, the three attract demos and the two menu tours (documentation/11-coverage.md, RA15, RA35) |

## Native ports

| Unit | Address | Port | Host oracle | In-game check | Default |
| --- | --- | --- | --- | --- | --- |
| main | `0x8001448C` | SegIntersectXZ (`main_8001448C.c`) | 200,000 / 200,000 | 6,055 checked, 6,055 match, 0 diverged (180 s soak); plus 2,132 / 2,132 in a 60 s run | on |
| main | `0x8001476C` | SegPlaneIntersect (`main_8001476C.c`) | 200,000 / 200,000 | 391 checked, 0 diverged (attract demos; not called on L.A. Track 1) | on |
| race | `0x800679F4` | MoverPlace (`race_800679F4.c`) | 200,000, 0 failures | 17,983 checked, 0 diverged | on |
| race | `0x800689BC` | SteerAccum (`race_800689BC.c`) | 200,000, 0 failures | 16,947 checked, 0 diverged | on |
| race | `0x80069E44` | AngleDecay (`race_80069E44.c`) | 200,000, 0 failures | 21,681 checked, 0 diverged | on |
| race | `0x80069E88` | VelocityDamp (`race_80069E88.c`) | 200,000, 0 failures | 17,543 checked, 0 diverged | on |
| race | `0x8006D6E0` | ViewQuadrant (`race_8006D6E0.c`) | 200,000, 0 failures | 4,775 checked, 0 diverged | on |
| race | `0x8007E610` | TrackSegNext (`race_8007E610.c`) | 200,000, 0 failures | 14,142 checked, 0 diverged | on |
| race | `0x8007F964` | TrackSegFlags (`race_8007F964.c`) | 200,000, 0 failures | 32,309 checked, 0 diverged | on |

Ports that call guest functions (RA14, on by default since RA41), checked
by callee record / replay (documentation/05-native-ports-and-validation.md):

| Unit | Address | Port | Host oracle | In-game check (every call) | Default |
| --- | --- | --- | --- | --- | --- |
| race | `0x80066B10` | CarMoveStep (`race_80066B10.c`) | 100,000, 0 failures | 37,337 checked, 0 diverged (DEMO0..2, scripted race, both tours) | on |
| race | `0x800688F0` | SteerOscillate (`race_800688F0.c`) | 100,000, 0 failures | 35,560 checked, 0 diverged | on |
| race | `0x80068AA4` | BodyLerp (`race_80068AA4.c`) | 100,000, 0 failures | 34,485 checked, 0 diverged (checked on its own) | on |

Decomp body ports (RA38, on by default since RA40 in builds made with the
decomp checkout; documentation/03-hybrid-decomp-bridge.md): 20 of the
decomp's NON_MATCHING bodies compiled in place, checked in game on every
call by record / replay (RA38) and run with the defaults through the three
attract demos (recorded digests), the scripted race and the menu tours. A
body whose source changed in the checkout since it was accepted stays
opt-in. The four RA13 leaf bodies (memset, strcmp, strlen, matrix scale)
are on by default since RA41 (pinned the same way): 189,965 checked calls,
0 diverged, with the pure-port checker holding interrupts off during the
original's run.

Negative controls: the host oracle tests fail on mutated ports (RA10: 161 and
957 failures out of 20,000; RA12: 5 of 7 mutants, the other 2 differ only in
`$v0`). The in-game fault injection (`--fault`) flags every checked call
(RA12: 25,506 of 25,506 in the scripted race). The RACE ports' in-game counts
are from the RA12 runs (scripted race, every call; DEMO0..2, sampled); with
every port on and no checks, the three demos end in the same states as
without the RACE ports. The measured original cost of SegIntersectXZ is
34..311 cycles, average 50.6-53.8 on L.A. Track 1; its credit is 51.

Checks prove the exercised calls only (L.A. Track 1 and the three attract
demos).

## Not yet

- macOS: CI builds the setup host and passes the host tests; no build from
  the disc or play test on a Mac yet (RA05).
- Freeze-watchdog dumps at frame 1 during BIOS boot (benign so far).

## Decomp coverage (from `recomp/decomp_index.json`)

| Unit | Functions | Matched C | Port C | Assembly only |
| --- | --- | --- | --- | --- |
| main | 975 | 396 | 20 | 559 (mostly Psy-Q SDK) |
| MENUS | 238 | 188 | 9 | 41 |
| RACE | 490 | 415 | 22 | 53 |
