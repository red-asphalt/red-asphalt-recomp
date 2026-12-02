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

## RA11 - Hot-function census

Profile a full race and the menus. Rank guest functions by inclusive and
exclusive host time and call count (framework fntrace/frame_perf or a
sampling profiler on the runtime). Join the result with
`recomp/decomp_index.json` (matched / port / asm) to produce a ranked port
queue in `documentation/`.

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
