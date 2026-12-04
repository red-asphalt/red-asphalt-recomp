# Hybrid decomp bridge jobs

Background: [documentation/03-hybrid-decomp-bridge.md](../documentation/03-hybrid-decomp-bridge.md)
and [documentation/05-native-ports-and-validation.md](../documentation/05-native-ports-and-validation.md).

## RA10 - Native-port pipeline and first ports

Delivered:
- `src/ra/native_registry.c`: port table (`native/ports.def`), run-time
  selection (`RA_NATIVE`), residency guards, cycle credit, the `ra_native`
  debug command and `ra_native_report.json`.
- `src/ra/diffcheck.c`: snapshot, native run, restore, original run,
  compare. Strict on `$v0`, callee-saved registers, RAM and scratchpad;
  excludes the original's dead stack frame. Includes a negative control
  (`RA_NATIVE_CHECK_FAULT`).
- `src/ra/guest_mem.c/.h`: validated guest access, MIPS arithmetic helpers,
  and the decomp's `psx_mem.h` accessor API.
- First ports, both from the decomp's matched C:
  main `0x8001448C` SegIntersectXZ (`main_8001448C.c`) and main
  `0x8001476C` SegPlaneIntersect (`main_8001476C.c`).
- Host oracle test `ra-native-test`: the port against the decomp source
  compiled for the host, 200,000 randomized and edge cases per port.

Acceptance: oracle test 0 failures; in-game check with nonzero `checked`
and 0 `diverged` for both ports over a race; the fault-injection run is
detected; Vanilla shows 0 registered ports.

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, after testing the v0.1.0 release and the
run.py options.

## RA11 - Hot-function census

Profile a full race and the menus. Rank guest functions by inclusive and
exclusive host time and call count (framework fntrace/frame_perf or a
sampling profiler on the runtime). Join the result with
`recomp/decomp_index.json` (matched / port / asm) to produce a ranked port
queue in `documentation/`.

### Status (2026-12-02)

- `recomp/tools/local/census.py` plays DEMO0 (or a custom demo) and joins
  host time (every host sampler record, named with the executable's
  symbols; RACE shards from `phase_hot`) and guest cycles (`gcp_ring`)
  with `decomp_index.json`. Results and port queue:
  documentation/08-hot-function-census.md.
- The race holds 60 frames/s; recompiled game code is about 3% of host
  time (RACE shards 2.6%), runtime memory access 7.6%, the rest mostly
  driver and waits. Ports would not speed the race up.
- By guest cycles the queue is led by `0x8001B764` (20.8%, flag-0 mesh
  renderer) and `MeshRender` (4.3%); hot code is mostly asm in the decomp.
- Open: the BIOS share of guest cycles (21.9%, OpenBIOS changeThread /
  exception path) is not split further; TCP turbo does not speed up a
  windowed run (framework).

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, after testing the v0.1.0 release and the
run.py options.

## RA12 - RACE collision and physics ports

Port the leaf collision and physics routines RACE calls most often, starting
from matched C. Overlay ports need residency guards (MENUS shares the
addresses). Each port follows the RA10 acceptance bar.


## RA13 - Decomp NON_MATCHING bodies in place

Compile `decomp/src_nonmatching/<unit>/*.c` directly into the runtime with
`PSX_MEM_PORT`, our `psx_mem` implementation, and generated guest-call
thunks for their callees (C prototype -> `func_override_guest_call`).
Research first: the pointer-conversion forms (`PSX_PTR`, `PSX_ADDR`) and
which bodies are callable without changing the decomp.

## RA14 - Impure port validation

Ports that call other guest functions cannot be run twice. Options: record
the callee results from the original run and replay them to the native run;
lockstep comparison at each guest call boundary; or per-callee pure stubs.
Choose and prototype one.

## RA15 - Coverage report

A generated report of every function by unit and address: decomp state,
native-port state, and whether a run reached it. This is the progress
measure for the source-port goal.

### Status (2026-12-04): Review

- Runtime reach, exact rather than sampled: a framework hook (patch:
  `g_psx_dispatch_observer` in `fntrace.c`, called first on every entry the
  dispatcher records, calls and tail entries; NULL by default) and
  `src/ra/coverage.c`. With `RA_COVERAGE=1` (any profile; it only reads)
  the title counts entries per guest address and writes
  `ra_coverage.json` at exit. RACE and MENUS share `0x8005DE90..`; an entry
  there is credited to the overlay whose first function's two instruction
  words are resident (RACE `0x8005E084`, MENUS `0x8005FCDC`).
- `tools/local/coverage.py`: `--collect smoke demo0 demo1 demo2` plays the
  scripted race and the three attract demos headless (DEMO1 / DEMO2 are
  exported from the disc and played as slot-0 files, the only slot the menu
  reaches), then joins the counts with `decomp_index.json` and
  `native/ports.def`: `build/coverage/coverage.md` (summary, decomp state
  of the reached code, native ports, port candidates by calls) and
  `coverage.csv` (every function: unit, address, name, state, port,
  reached, calls, entries, decomp source). Tests:
  `recomp/tests/tools/test_coverage.py` (synthetic data; also checks that
  every `ports.def` entry is in the index).
- Observation does not change the game: with coverage on, DEMO0 ends with
  digest 3489cbcdcb7672d5, the end state recorded in RA02.
- Snapshot: documentation/11-coverage.md.
