# Hot-function census (RA11)

Where the time goes in a race, by guest function, joined with the decomp's
state. Measured 2026-12-02 with `recomp/tools/local/census.py` on the
original DEMO0 (L.A. track 1, a full race with combat, 2,544 racing frames),
Modernized, hardware renderer in a hidden window at real time.

```text
python recomp/tools/local/census.py                      # DEMO0, as in play
python recomp/tools/local/census.py --json build/census.json --raw build/census_raw.json
python recomp/tools/local/census.py --from-raw build/census_raw.json --top 60
```

## Method

| Measure | Source | Notes |
| --- | --- | --- |
| Host time by phase | `phase_profile` (1 ms sampler) | static = main-EXE code, native = RACE overlay shards, interp = dirty-RAM interpreter, gpu = GPU command processing |
| Host time per function | every host sampler record in the racing window (`hr_profile_dump`), named with the executable's symbols (`nm`) | exclusive; recompiled main-EXE code is `func_XXXXXXXX` / `psx_alias_body_XXXXXXXX` |
| Host time per RACE function | `phase_hot` (native set), scaled to the native phase share | RACE code runs in shard DLLs outside the executable |
| Guest cycles per function | `gcp_ring` samples (CSV): the RACE function when the sample ran in a shard, else the main-EXE or BIOS function | deterministic for a given demo; the port queue is ranked by it |

TCP turbo does not lift a window's 60 frames/s, so the default run is
real time; `--headless` uses the software renderer with turbo, which is
not representative (its rasterizer takes about 90% of host time).

## Results

**The race is not host-CPU bound.** It holds 59-60 frames/s; a run on a
loaded machine dropped to 49.

| Host time (whole process) | Share |
| --- | --- |
| Outside the executable: graphics driver, presentation and pacing waits, RACE shards | 65.3% |
| Runtime memory access (`psx_write_word*`, `psx_read_word*`, `psx_native_span_word`) | 7.6% |
| Debug server trace checks (`--debug` builds only) | 3.2% |
| Recompiled main-EXE game code (`func_*`) | 2.9% |
| RACE overlay code (shards) | 2.6% |
| GTE | 2.2% |
| Widescreen / HUD (`ws_*`) | 2.0% |
| Interrupt checks (`psx_check_interrupts*`) | 2.5% |
| GPU front end (`gpu_*`) | 1.7% |
| SPU (`spu_catch_up`) | 1.4% |

No single game function reaches 1% of host time; the largest is
`func_8001B764` at 0.62%. Porting game functions to native C would not make
the race measurably faster. Runtime services (memory access, interrupt
checks) cost more than all game code together.

| Guest cycles | Share |
| --- | --- |
| libetc VSync wait (`0x8003194C`, `v_wait`), idle | 26.7% |
| BIOS (OpenBIOS `0xBFC06924`, see below) | 21.9% |
| Main-EXE game code | 46.7% |
| RACE overlay | 4.7% |

Game code (main + RACE, not idle) by decomp state: asm 44.4%, matched 5.5%,
port 0.5%, unknown 1.1% of guest cycles. The hot code is mostly not yet
decompiled.

### Port queue (guest cycles, game code, not idle, not ported)

| # | Function | Unit | Decomp | Cycles | Host | What it is |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `0x8001B764` | main | asm | 20.8% | 0.62% | mesh renderer for the flag-0 model groups (Race_RenderFrame's second renderer, RA24) |
| 2 | `0x8001D8F8` | main | asm | 4.3% | 0.09% | `MeshRender` (flag-1 groups, cars, props) |
| 3 | `0x8003BCC8` | main | asm | 4.2% | 0.01% | |
| 4 | `0x80047BEC` | main | asm | 2.9% | 0.01% | |
| 5 | `0x8003C150` | main | asm | 2.8% | 0.06% | |
| 6 | `0x80035EE4` | main | asm | 1.3% | 0.00% | |
| 7 | `0x80039970` | main | asm | 0.7% | 0.02% | `(m, v, out)` helper (decomp header prototype) |
| 8 | `0x8003D94C` | main | asm | 0.5% | 0.02% | `__mulsf3` (soft float) |
| 9 | `0x80041618` | main | asm | 0.4% | 0.03% | |
| 10 | `0x800334F4` | main | asm | 0.4% | 0.00% | |

Soft float (`__mulsf3`, `__floatsisf`, `__fixsfsi`) together is about 1.1%
of guest cycles. RACE functions are all at or below 0.25% of guest cycles
each; the largest are `0x80066124`, `0x80077110`, `Race_CarUpdate`
(`0x80065870`) and `0x80066654`. By host time the top RACE functions are
`0x80071B40`, `0x8006FA3C`, `0x80075224`, `0x80073B14` (0.13-0.19% each).

## What this means

- Native ports (RA12 onwards) are for understanding, validation and mods,
  not speed. If one is wanted for speed, the only candidates with weight
  are the two mesh renderers (25% of guest cycles, under 1% of host time).
- Guest cycles matter where the game's own timing does: the race logic
  runs at 30 frames/s and waits out about half of each 60 Hz frame (VSync
  wait plus the BIOS share is 48.6%). A higher frame rate (RA22, parked)
  would have that headroom.
- Host overhead worth a look upstream: `debug_server_trace_write_check`
  (3.2%, debug builds) and the memory access helpers (7.6%).

## Open

- The BIOS share: 21.9% of guest cycles are stamped with OpenBIOS
  `0xBFC06924` (`changeThread`, just before `exceptionVector`), with no
  return address in 99% of samples. It is likely interrupt handling plus
  the VSync wait resumed after an interrupt (the function stamp does not
  change when an exception returns into a loop), but the sampler cannot
  tell; the cycle ring's block column is empty in this build.
- TCP turbo in a window: the run stays at 60 frames/s although turbo skips
  presentation and pacing (framework).
- Menus were not profiled (not a performance concern so far).
