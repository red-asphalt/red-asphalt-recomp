# Status

Last updated 2026-11-30. All numbers were measured on the Windows desktop with
MSYS2 MinGW-w64 GCC 16.1 and the USA disc.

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

## Native ports

| Unit | Address | Port | Host oracle | In-game check | Default |
| --- | --- | --- | --- | --- | --- |
| main | `0x8001448C` | SegIntersectXZ (`main_8001448C.c`) | 200,000 / 200,000 | 6,055 checked, 6,055 match, 0 diverged (180 s soak); plus 2,132 / 2,132 in a 60 s run | on |
| main | `0x8001476C` | SegPlaneIntersect (`main_8001476C.c`) | 200,000 / 200,000 | not reached on L.A. Track 1 (0 calls) | opt-in |

Negative controls: the host oracle test fails on mutated ports (161 and 957
failures out of 20,000). The in-game fault injection (`--fault`) flagged
1,408 of 1,408 and 1,162 of 1,162 checked calls. The measured original cost of
SegIntersectXZ is 34..311 cycles, average 50.6-53.8; its credit is 51.

Checks prove the exercised calls only (L.A. Track 1, one driving route).

## Not yet

- Widescreen, input, presentation and other Modernized features (RA20+).
- Linux/macOS validation (RA05), CI (RA04), releases (RA06).
- Freeze-watchdog dumps at frame 1 during BIOS boot (benign so far).

## Decomp coverage (from `recomp/decomp_index.json`)

| Unit | Functions | Matched C | Port C | Assembly only |
| --- | --- | --- | --- | --- |
| main | 975 | 396 | 17 | 562 (mostly Psy-Q SDK) |
| MENUS | 238 | 188 | 4 | 46 |
| RACE | 490 | 415 | 12 | 63 |
