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

### Status (2026-12-04): Review

Seven RACE ports in `src/ra/native/race_physics.c`, chosen with RA15's
coverage runs: the most-called matched RACE functions that are leaves (no
`jal` / `jalr` in the decomp's assembly; 126 such functions, 83 of them
reached) and do collision or physics work. None touches the GTE or a
device register. Each is ported from the decomp's matched C, keyed to unit
`race` with RACE.BIN's first two instruction words as guard (MENUS.BIN holds
different words at every one of these addresses).

| Address | Port | Decomp | What it does |
| --- | --- | --- | --- |
| `0x800679F4` | MoverPlace | `race_800679F4.c` | position = base + dir * scale >> 12 (+ offset) |
| `0x800689BC` | SteerAccum | `race_800689BC.c` | steering accumulator clamped to half the limit |
| `0x80069E44` | AngleDecay | `race_80069E44.c` | spin angle decays toward 0, sign kept |
| `0x80069E88` | VelocityDamp | `race_80069E88.c` | velocity * 3482 / 4096; stops and clears the moving flag below 11 |
| `0x8006D6E0` | ViewQuadrant | `race_8006D6E0.c` | camera heading vs the followed car: 0 ahead, 3 behind, 1 / 2 sideways (named HitSide until RA30 found its one caller, the frame renderer) |
| `0x8007E610` | TrackSegNext | `race_8007E610.c` | next track segment or -1 |
| `0x8007F964` | TrackSegFlags | `race_8007F964.c` | a track segment's flag bits |

The four void routines also leave the original's final `$v0` (traced from
its instructions), which the checker compares.

Evidence:

- Host oracle (`ra-native-race-test`, the decomp's own C compiled for the
  host): 200,000 randomized and edge cases per port (the track pair shares
  a run), 0 failures; declines leave registers and memory untouched. Exact
  threshold cases for ViewQuadrant. Mutation check: 5 of 7 single-operator
  mutants fail (79,765 / 1,753 / 380,498 / 159,510 / 8,385 failures); the 2
  that pass write the same memory and differ only in `$v0`, which the oracle
  cannot see and the in-game check compares.
- In-game check, every call (`RA_NATIVE_CHECK=1`, scripted race, 60 s) and
  sampled soak (`RA_NATIVE_CHECK=8` after 4,096 warm-up calls, DEMO0..2):
  0 diverged for every port. Checked: MoverPlace 17,983, SteerAccum
  16,947, AngleDecay 21,681, VelocityDamp 17,543, ViewQuadrant 4,775,
  TrackSegNext 14,142, TrackSegFlags 32,309. On Linux (GCC 13), a 30 s
  scripted race with every call checked: 0 diverged.
- Negative control (`--fault`): scripted race 25,506 of 25,506 checked
  calls diverged; DEMO1 every checked call of all nine ports.
- Default configuration (all ports on, no checks): DEMO0, DEMO1 and DEMO2
  end with the same digests as without the RACE ports (3489cbcdcb7672d5,
  0e31774f701d0776, dc6abae2060af438). Vanilla registers nothing.
- Credits are the original's average cycles over these runs.

Also:

- SegPlaneIntersect (main `0x8001476C`, RA10, opt-in until now because L.A.
  Track 1 never calls it) is reached by the attract demos: 391 checked,
  0 diverged, detected by the fault run (310 / 310). It is now on by default
  with its measured credit (206 cycles; the old estimate was 104).
- Checker fix (`diffcheck.c`): RACE runs on a scratchpad stack (`$sp` near
  `0x1F800358`). The dead-frame exclusion assumed a RAM stack, so a port
  whose original keeps locals below `$sp` (MoverPlace) was reported as
  diverging on every call while a stray 16 bytes of low RAM went unchecked.
  The frame is now excluded wherever `$sp` points; a decline is also
  checked against the scratchpad, and scratchpad differences are recorded.
- The checks prove the exercised calls only: the scripted race on L.A.
  Track 1 and the three attract demos.

### Status (2026-12-05): Done

User accepted.

## RA13 - Decomp NON_MATCHING bodies in place

Compile `decomp/src_nonmatching/<unit>/*.c` directly into the runtime with
`PSX_MEM_PORT`, our `psx_mem` implementation, and generated guest-call
thunks for their callees (C prototype -> `func_override_guest_call`).
Research first: the pointer-conversion forms (`PSX_PTR`, `PSX_ADDR`) and
which bodies are callable without changing the decomp.

### Status (2026-12-05): Review

Research and a working pilot, documented in
documentation/03-hybrid-decomp-bridge.md section 3 and
documentation/05-native-ports-and-validation.md:

- The decomp's port-only accessor API (`psx_mem.h`) was already implemented
  in `guest_mem.c`. New: CMake compiles chosen NON_MATCHING files straight
  from `RA_DECOMP_ROOT` (nothing copied), `native/decomp_bodies.c` wraps
  them as ports, and a write journal in `guest_mem.c` lets a body that hits
  an unmapped address roll its stores back and decline.
- Census of the 69 files: 12 value-returning leaf bodies compile in place
  as they are; 6 void leaves need their `$v0` traced; 4 call callee models;
  2 need frame records; 32 need guest-call thunks (pointer conversion
  `PSX_PTR` / `PSX_ADDR` back to guest addresses, calls through `ra_call`);
  13 are plain C on host pointers and cannot be used this way.
- Pilot (opt-in): main memset, strcmp, strlen and the matrix scale from the
  callee models. Smoke race, every call checked: 968 / 968, 4,972 / 4,972,
  4,469 / 4,469 and memset 11,693 / 11,698 (the 5 others are a thread's
  saved registers in the BIOS TCB at `0x8000EB88`, written by an interrupt
  at another moment, not memset's output); the fault run diverged on every
  call. Credits from the measured averages (73, 32, 25, 163 cycles).
- Host test `ra_journal` (journal rollback; the models on stub RAM).
- Open: guest-call thunks (32 bodies), frame records, `$v0` for void
  bodies; whether the checker should ignore TCB register-save bytes.

### Status (2026-12-08): Done

User accepted.

## RA37 - Guest-call thunks for decomp bodies

Follow-up to RA13: compile decomp NON_MATCHING bodies that call other
guest functions, through thunks that make the original's calls via
`ra_call` and are checked by callee record / replay.

### Status (2026-12-05): Review

- Pointer conversions (`PSX_PTR`, `PSX_ADDR`, result forms) and the modeled
  divisions in `guest_mem.c`; a conversion is remembered so a thunk passes
  the exact guest address back. A stop after a guest call aborts (the
  callee's effects cannot be rolled back); before it, it declines.
- Finding: a thunk cannot be generated from the C prototype alone. The
  checker compares `$a0`-`$a3` at each call, and the original leaves values
  from earlier loads in argument registers the C call does not name; each
  call site's registers are traced from its instructions.
- Pilot (opt-in `DecompAiPace`): RACE `0x80077C40` compiled unchanged with
  three per-site thunks. 4-minute race, every call checked: 10,418 /
  10,418 matched, 10,612 calls compared (all three sites reached); fault
  run 2,014 / 2,014 diverged. Credit 134 cycles (the original's own).
- Open: the other 31 bodies that call out (per-site tracing each); a
  generator that reads the sites and argument registers from the assembly.
  (RA38 is that generator; DecompAiPace's thunks are generated since.)

### Status (2026-12-08): Done

User accepted.

## RA38 - Thunk generator for decomp bodies

Follow-up to RA37: derive each thunk's call site and argument registers
from the decomp's assembly listings instead of tracing them by hand, and
wire every body that can be proven.

### Status (2026-12-06): Review

- `tools/local/decomp_asm.py` (listings, MIPS I register use, control
  flow, callee live-in analysis, site graph, register origins) and
  `tools/local/thunk_gen.py` (`report`, `write`, `check`;
  documentation/03-hybrid-decomp-bridge.md "Generated thunks"). Bodies to
  wire: `src/ra/native/decomp_calls.toml`; outputs `decomp_calls.gen.c`,
  `decomp_calls.gen.cmake`, the marked regions of `ports.def` and
  `callees.def`. RA37's hand-written thunks are gone; the generator
  produces the same ones.
- Runtime and checker: `ra_call_masked` (an argument register is left out
  only if the thunk cannot reproduce it and the callee never reads it),
  `RA_PORT_V0_DEAD` (a void body's `$v0` proven unread by every caller;
  fault injection flips `$s0` for it), nested journal levels, caller-frame
  records (`psx_frame_record`: the original's own frame slot), pointer
  results and `float` arguments, callee recorders up to 256, and the last
  differing address in the divergence log.
- Analysis: 28 of 73 bodies accepted. Rejected: no modeled memory (13),
  two sites of one callee indistinguishable by order (for example
  race_8007DAF4, six calls of one function with a condition between),
  registers a callee reads that the body sets in a way a thunk cannot
  replay, a void `$v0` a caller may read, a body passing its own local
  array to a callee (found when DecompMain80014400 declined on every
  call), a callee with no listing, a callee that can raise an exception
  (below).
- Wired: 24 bodies at first, 20 after the exception rule (every accepted
  body the coverage scenarios reach, except the four RA13 leaves wired by
  hand), all opt-in. Checked in game, every
  call unless noted: scripted race, menu tour, DEMO0..2, and the two text
  ports on their own (otherwise only reached inside another port's check).
  Every port matched on every checked call (for example DecompAiTrackCars
  14,308, DecompWheelSpinSteer 3,294, DecompAiPace 3,870 in the tour,
  DecompMain80018B58 1,568, DecompRace80064A30 231) except for bytes an
  interrupt writes: kernel RAM, the BIOS thread table and the CD library's
  callback state word 0x8004E944 (DecompMain8001AFB0 6 of about 1,100 per
  run, DecompRace80060584 1 to 3, DecompMain800194C8 4 of 11,851,
  DecompMain80023264 2 of 211,202 sampled checks over 20 million calls).
  The port takes no guest cycles, so an interrupt inside the original's
  run is missing from it (as RA13 found); reported, not masked.
- Found by the checker: the generator replayed a register set in a call's
  delay slot at the next call, where it is the callee's leftover
  (DecompRace80064A30, 77 of 77 diverged in DEMO2 with "call arguments").
  Fixed in `decomp_asm.origins`, regression test; then 231 of 231.
- Negative controls (race, 23 ports): fault 1 diverged on every checked
  call of every port; fault 2 (a corrupted `$a1` at the first call)
  diverged on every call that reaches a call comparing `$a1`
  (DecompAiTrackCars: exactly its 1,615 calls that call out) and not where
  the callee never reads it (DecompEffectStart's first site).
- Credits: the original's own cycles weighted over the check runs.
- Ports on, checks off: with all 24, DEMO0 and DEMO1 ended in their recorded
  digests but DEMO2 never ended. Bisection: DecompMain8001FE40 alone (a
  sound-voice helper, 2 to 5 calls a race, every checked call matched).
  Its credit made no difference (0, 25, 60); with the original's result
  kept the game still hung: the port was entered twice and returned once.
  Its callees enter and leave a critical section by `syscall`; a guest call
  from the port into that code did not return. Checks replay callees and
  cannot see it. Rule added: no callee that can raise an exception
  (`syscall`, `rfe`, COP0 write, or unknown code via `jalr`; `break`
  error traps excluded). It also drops DecompMain8001947C, 800194C8 (which
  passed every check) and DecompEffectStart. The framework cause is open.
- With the 20: DEMO0, DEMO1 and DEMO2 end in their recorded digests
  (3489cbcdcb7672d5, 0e31774f701d0776, dc6abae2060af438) with the ports on
  and checks off: about 8.5 million port calls a demo, none declined.
- Tests: `tests/tools/test_thunk_gen.py` (synthetic listings: liveness,
  site graph, origins, `$v0` proof, host locals; with the checkout: the
  RA37 pilot's registers and the outputs being current);
  `test_guards.py` also reads library code listed without a `glabel`.
- Open: why a guest call from a port into critical-section code does not
  return (framework, `psx_dispatch_call`; needs a framework patch); then
  the exception rule can be relaxed. (RA39: it is a thread switch, not the
  critical section; no framework change.)
- Open: telling apart two sites of one callee that follow the same call
  (needs each C call's identity, for example a build-time rewrite into the
  build directory, a step past compiling in place: an owner decision);
  enabling any of these ports by default (an owner decision; RA40).

### Status (2026-12-08): Done

User accepted.

## RA39 - Guest calls that switch threads (RA38 follow-up)

Status: Done (2026-12-08). User accepted.

- Cause of the RA38 hang, found with the body wired again and its guest
  calls logged: DecompMain8001FE40's third call (0x80025248, an unlock)
  never came back. In the hung game the CPU was in a second guest thread's
  idle loop (0x800257D4, waiting on 0x8004C294). 0x80025248 calls
  0x8002536C, which calls ChangeThread through the BIOS stub at 0x800282BC
  (`li $t2, 0xB0; jr $t2; li $t1, 0x10`). The framework's HLE scheduler
  (`psx_request_thread_switch`, traps.c) saves the thread in its TCB and
  long-jumps to `psx_scheduler_run`, dropping every host frame; the port's
  went with them, and the thread later resumed in the original function's
  code with a frame the port never built. The critical-section syscalls
  (1 and 2, 0x800282CC / 0x800282DC) returned normally.
- No framework patch: keeping thread context out of host stacks is the
  scheduler's design (it replaced host fibers). The fix is on our side.
- Rule made exact: `decomp_asm.thread_hazard` (replaces
  `raises_exception`) walks every callee reachable through direct calls
  and rejects ChangeThread (B0:10h) and ReturnFromException (B0:17h), now
  also in the BIOS stub form the old rule did not follow, a syscall other
  than 1 / 2, `rfe`, and code it cannot follow (`jalr`, a `jr` through a
  register that is not a jump table, no listing). The walk replaces a
  recursive cache that could store a member of a call cycle as safe. The
  error names the path, for example `BIOS ChangeThread at 0x800282C0 via
  0x80025248 > 0x8002536C > 0x800282BC`.
- Same 28 of 73 accepted, same 20 wired (generated files unchanged): all
  four bodies RA38 dropped reach ChangeThread through the same unlock
  (0x8001947C / 0x800194C8 by 0x80024D3C, race 0x80061210 by
  0x800269DC). Of the 65 callee rejections, 45 are ChangeThread and 20 are
  indirect calls (11 at 0x80025BB8, 6 at 0x80034410).
- Safety net: `decomp_bodies.c` notes the framework's scheduler escape
  count when a body's guest call starts; an escape taken while the call is
  open means it was dropped. Checked on the next body entry and every
  VBlank while ports are on (a VBlank hook registered only when a port is
  enabled): logged once, counted as `dropped_guest_calls` in
  `ra_native_report.json`, and the body context and journal levels that
  pointed into the dropped frames are reset (`ra_psx_journal_reset`).
  Checked with 0x8001FE40 wired again (temporary, not committed):
  `dropped_guest_calls` 1.
- With the 20 (ports on, checks off): DEMO0, DEMO1 and DEMO2 end in their
  recorded digests (3489cbcdcb7672d5, 0e31774f701d0776, dc6abae2060af438);
  8,905,291 / 8,860,359 / 8,447,093 port calls, none declined, none dropped.
- Tests: `test_thunk_gen.py` `test_thread_hazard` (critical section and
  break pass; ChangeThread via the stub, syscall 3, `jalr`, no listing
  fail; the path is named), `test_thread_hazard_through_a_call_cycle`,
  and with the checkout `test_thread_switching_body_is_rejected`
  (0x8001FE40 by 0x80025248 and ChangeThread).

## RA40 - Decomp body ports on by default

Status: Done (2026-12-08). User accepted.

Owner choice after RA39: turn the 20 generated decomp body ports on by
default.

- Accepted bodies: `decomp_calls.toml` gains `accepted`, a pin of the
  body's source (16 hex digits of its SHA-256), written by
  `thunk_gen.py accept NAME`. An accepted body is generated without
  `RA_PORT_OPT_IN`, so `RA_NATIVE` unset / `all` turns it on in Modernized
  (Vanilla still registers nothing). All 20 are pinned.
- Pins guard the checkout: the bodies are compiled from the decomp
  checkout as it is (someone else's live work). The generated CMake lists
  the pins (`RA_DECOMP_ACCEPTED`); CMake hashes each source (re-run when the
  file changes) and names any changed body in `RA_DBODY_CHANGED`. The
  registry leaves such a body off by default (it can still be named) and
  logs it, CMake warns, and `thunk_gen.py check` / `write` name it.
  Checked with a wrong pin on DecompRace80081588: the CMake warning, the
  port off (28 of 29 on), and back on after the pin was restored.
- Catch-up (RA29) wraps Race_AiPace, the function DecompAiPace replaces.
  The options are now registered before the ports and a port whose
  address an option holds is left off with a log line, so `--catch-up off`
  keeps working (checked: `ra_catchup` registered, DecompAiPace off, 28
  ports on). Before, with DecompAiPace on, catch-up off would have failed
  to register.
- Runs with the defaults (no `RA_NATIVE`, checks off; 29 ports on: the 9
  hand-written and the 20), none declined, no dropped guest calls; every
  body called in at least one run:

  | Run | Decomp body calls | Result |
  | --- | --- | --- |
  | DEMO0 | 8,677,769 | digest 3489cbcdcb7672d5 (recorded) |
  | DEMO1 | 8,862,629 | digest 0e31774f701d0776 (recorded) |
  | DEMO2 | 8,777,752 | digest dc6abae2060af438 (recorded) |
  | Scripted race | 16,005,067 | finished, 29.2 frames/s |
  | Menu tour | 78,123,562 | finished |
  | Ending tour | 19,270,495 | finished |

- Tests: `test_thunk_gen.py` `Accept` (pins written and replaced, a
  changed source reported); 16 tool tests and 5 host tests pass.
- Acceptance rule (owner decision, 2026-12-06): AGENTS.md accepts a port
  after a host oracle test with 0 failures and an in-game check with
  `check_diverged == 0`. These bodies are the decomp's own code, so there
  is no separate oracle, and in the RA38 checks three of them diverged on a
  few calls (DecompMain8001AFB0 6 of about 1,100 a run, DecompRace80060584
  1 to 3, DecompMain80023264 2 of 211,202), all in memory an interrupt
  writes (kernel RAM with the BIOS thread table, the CD callback word
  0x8004E944) because the port takes no guest cycles. AGENTS.md now has a
  rule for decomp body ports: an every-call check whose divergences are
  only in that memory (counted, never masked), the negative control, and a
  defaults run (demos in their digests, race and both tours finish, no
  declined or dropped calls), then the pin. All 20 meet it.
- Negative controls completed: the RA38 fault run (a race) never called
  five of the bodies, so each was run alone with `RA_NATIVE_CHECK=1` and
  `RA_NATIVE_CHECK_FAULT=1` where it is called: DecompMain80018B58 1,918 of
  1,918 checked diverged, DecompMain80018BC8 222 of 222 (76 of its 298 calls
  skipped: record too large), DecompMain80018C40 298 of 298 (menu tour),
  DecompRace8006442C 2 of 2 (DEMO0), DecompRace80064A30 231 of 231 (DEMO2).
  RA38's every-call checks (race, tour, demos): every body checked a
  nonzero number of times (DecompRace8006442C only twice: it runs twice in
  DEMO0), divergences only the three above. The pinned sources are the ones
  RA38 checked: none of the 20 files changed in the checkout after
  2026-12-05, before the RA38 runs.

## RA41 - The remaining checked ports on by default

Status: Done (2026-12-07). User accepted.

Owner choice after RA40: turn on the ports that were checked but opt-in,
the four RA13 leaf bodies and the three RA14 ports.

- On in Modernized (36 ports): DecompMemset, DecompStrcmp, DecompStrlen,
  DecompMatScale (pinned as `[[leaf]]` entries in `decomp_calls.toml`;
  `thunk_gen.py accept` and the CMake pin check now cover them, and the
  pin check runs whenever decomp bodies are built), and CarMoveStep,
  SteerOscillate, BodyLerp (`RA_PORT_OPT_IN` removed). Test:
  `test_leaf_bodies_are_pinned_too`.
- With interrupts on, the leaves diverged on a few calls (memset 75 of
  91,823, strcmp 1 of 9,588, matrix scale 3 of 24,783), some ending outside
  the memory the RA40 rule allows (`0x8004E844`, `0x80099BB0`,
  `0x8009BE5C`). Findings:
  - every one took a hardware interrupt inside the original's run (new
    report field `irqs`, from the runtime's delivered-interrupt counter);
    the leaves call nothing, so only interrupt code ran besides them;
  - memset's destination in each was a 28-byte stack buffer, far from the
    differing words;
  - a write trace (`PSX_WTRACE_BOOT_RANGES`) named the writers: the GPU
    library's queue (0x80035F84, sets `0x8004E844`) and its DMA callback
    (0x80036264, entered through callback slot `0x8004E848`, clears it);
    0x80041618, called from the registered callback 0x8003E508, which
    steps a counter at `0x80099BB0` and a 16-word mask array at
    `0x8009BE48..0x8009BE87`;
  - the first / last differing address undercounts: the new field
    `ram_other` (differing bytes outside kernel RAM and `0x8004E944`) was 3
    to 54 in 58 of the 59 divergences whose first and last bytes were both
    in that memory.
- Fix in `diffcheck.c` (pure ports only): the original runs with
  interrupts held off (status register IEc cleared, restored after; a
  pending interrupt is taken right after the call). Every call checked
  (`RA_NATIVE_CHECK=1`, the four leaves) over DEMO0..2, the scripted race,
  the menu tour and the ending tour:

  | Port | Checked | Diverged | Fault run (race, menu tour) |
  | --- | --- | --- | --- |
  | DecompMemset | 100,728 | 0 | 41,386 of 41,386 |
  | DecompStrcmp | 9,596 | 0 | 5,174 of 5,174 |
  | DecompStrlen | 54,956 | 0 | 22,029 of 22,029 |
  | DecompMatScale | 24,685 | 0 | 17,349 of 17,349 |

  The demos ended in their recorded digests with these checks on.
- RA14 ports (record / replay, unchanged), every call checked with the
  seven on: CarMoveStep 37,337 and SteerOscillate 35,560, 0 diverged;
  BodyLerp on its own (it is otherwise checked only outside CarMoveStep's
  checks) 34,485, 0 diverged. Fault runs diverged on every checked call
  (CarMoveStep 20,848, SteerOscillate 20,572, BodyLerp 22).
- Defaults run (no `RA_NATIVE`, checks off; 36 ports on), none declined, no
  dropped guest calls: DEMO0 3489cbcdcb7672d5, DEMO1 0e31774f701d0776,
  DEMO2 dc6abae2060af438 (recorded digests); scripted race, menu tour and
  ending tour finish. Calls of the seven in DEMO0: memset 16,489, strcmp
  897, strlen 9,979, matrix scale 648, CarMoveStep 7,568, SteerOscillate
  7,427, BodyLerp 6,694. That run used the build before the checker change,
  which only runs when checks are on.
- Report: each divergence now has `ram_last`, `irqs` and `ram_other`, and
  the log keeps 256 (was 16).
- Open for the owner: the RA40 bodies use record / replay, which still runs
  the original with interrupts on, and they were accepted on the first /
  last address check, which can miss bytes in between. Options: hold
  interrupts off there too (callees may enter and leave critical sections,
  so it needs care), or re-check them and require `ram_other` 0.

## RA42 - Interrupts and device writes in the checks

Status: Done (2026-12-08). User accepted.

Owner choice after RA41: hold interrupts off in record / replay too.

- `callrec.c`: the original's own code runs with interrupts held off
  (status register IEc cleared). Each recorded callee runs with the game's
  own IEc (it may enter or leave a critical section); the IEc it leaves is
  kept and restored when the call ends, and the hold resumes after it. A
  record that overflows (not compared) gives the IEc back at once. The
  divergence field `irqs` now counts only interrupts in the original's own
  code.
- Every call checked (`RA_NATIVE_CHECK=1`) of the 35 ports other than the
  hot pad converter, over DEMO0..2, the scripted race, the menu tour and
  the ending tour: 545,059 checked calls (189,696 of them record / replay,
  219,364 guest calls compared), 0 diverged. That run used the build
  before the DMA change below; the later runs used the final one.
- Ports reached mostly inside another port's check, on their own (same
  scenarios): TrackSegFlags 133,148, MoverPlace 43,928, VelocityDamp
  39,444, BodyLerp 30,400, SegIntersectXZ 22,796, DecompMain8001B444 2,025,
  DecompMain80018B58 1,877, SegPlaneIntersect 448, DecompMain80018BC8 204
  checked; 0 diverged.
- DecompMain80023264 (pad converter, 135 million calls), every 128th call
  checked after the first 4,096: 1,082,445 checks, 5 diverged, all in the
  scripted race with 0 interrupts. Cause: a CD-ROM DMA transfer in
  progress. The runtime writes CD data into RAM one word per guest cycle,
  so during the original's 58 to 94 cycles it wrote up to 58 words (232
  bytes) of the CD buffer (`0x801E90CC..`, `0x801F2014..`), which the port,
  taking no cycles, could not. New divergence field `dma` (channels that
  moved during the original's run) was 0x08 (channel 3, CD-ROM) for all
  five, and the same calls diverged on a rerun.
- Fix in `diffcheck.c`: after the original runs, the words each DMA
  channel wrote (its address before and after) are given to the port's
  side where the port left the byte unchanged (`ra_dma_apply`), counted
  per port as `check_dma_bytes` in the report. Rerun of the scripted race:
  128,082 checked, 0 diverged, 788 bytes applied (the five blocks exactly).
  Record / replay reports `dma` with a divergence but does not apply it
  (none seen).
- Fault runs (`RA_NATIVE_CHECK_FAULT=1`, the 16 record / replay ports;
  DEMO0, the race and the menu tour, DecompMain80018BC8 on its own in the
  tour): 99,964 of 99,964 checked calls diverged.
- Defaults run (checks off, 36 ports on), none declined, no dropped guest
  calls: DEMO0 3489cbcdcb7672d5, DEMO1 0e31774f701d0776, DEMO2
  dc6abae2060af438 (recorded digests); scripted race, menu tour and ending
  tour finish.
- Tests: 34 tool tests pass; host tests do not build the checkers.
- Acceptance rule (owner decision, 2026-12-08): with interrupts held off
  in both checkers and DMA writes given to both sides, AGENTS.md accepts a
  decomp body on `check_diverged == 0` (was: divergences only in interrupt
  memory, checked by first and last address; under that wording the five
  DMA divergences would have been a bug). A port reached only inside
  another port's check is checked on its own.

## RA43 - Decomp bodies whose guest calls can switch threads (RA39 follow-up)

Status: Done (2026-12-09). User accepted.

Goal: wire decomp bodies that `thunk_gen.py` rejects because a callee can
reach ChangeThread, without the hang RA38 met and without changing what the
game does.

### What blocks them

`thunk_gen.py report`: 28 of 73 bodies can be wired (24 are: the 20
generated bodies and the four RA13 leaves; the other four are never reached
by the coverage scenarios). Of the rejected bodies the scenarios reach
(calls from the RA15 coverage report):

| Blocker | Bodies reached (calls) |
| --- | --- |
| thread switch only | main `8001947C` (45,598), `800194C8` (44,413), `800195B4` (4,875), `80019698` (2,672), `80019950` (141), `8001FE40` (10); step 3 found `800195B4` and `80019698` also blocked by `$v0` (below) |
| thread switch and call order | main `800239EC` (71,302), menus `8006C994` (7) |
| thread switch and indirect call | race `80061210` (2,831), menus `80063B04` (10), `8006A728` (3) |
| thread switch and other | menus `80066944` (795; also passes a local array by pointer), race `80081DA0` (88) |
| indirect call only | menus `800765B0` (180,000), main `80021CBC` (64,880, also call order) |
| call order only | race `80076DC4` (53,634) |
| no `psx_mem.h` (decomp side) | main `80014184` (97,428), `80014E80`, race `8006A2A8`, and 5 more |

Every thread switch goes through the game's task scheduler `0x8002536C`,
which calls ChangeThread. It is reached from the unlock helper `0x80025248`
(when the lock count reaches 0 and work is pending: `0x8004C29E` and
`0x8004C29C` or `0x8004C2A0`), from `0x80024D3C` and from `0x80024FD0`.
Whether a given call switches depends on that state at the time.

### How a switch looks to a port

```mermaid
sequenceDiagram
    participant G as caller (generated)
    participant P as port (C)
    participant U as unlock 0x80025248
    participant S as scheduler loop
    participant T as other thread
    G->>P: call (host frame)
    P->>U: ra_call (host frame)
    U->>S: ChangeThread: TCB saved, longjmp (G, P, U frames dropped)
    S->>T: dispatch the other thread
    T->>S: ChangeThread back
    S->>U: dispatch the saved resume PC
    U-->>G: jr $ra to the ORIGINAL code at the call site: no port frame
```

The framework keeps no thread context in host stacks (traps.c
`psx_request_thread_switch`; it replaced host fibers on purpose). A resumed
thread returns up its call chain by guest return addresses, each dispatched
again by the scheduler loop (`psx_dispatch` of the resume PC; every block
leader is dispatchable). So after a switch the guest arrives at the call
site in the original function. Two consequences: the port's C state is
gone, and the call site is a place where code of ours can take over again,
since the dispatcher consults `func_override` before every game code
backend.

### Options

- A. Keep the port's C frame on a host fiber. Each body invocation runs on
  its own fiber; a framework hook before the scheduler's longjmp switches
  back to the main fiber first, and a resume hook at the call site
  switches into the suspended fiber. Small in code, but needs a framework
  patch, brings back the host fibers the framework removed, and puts state
  outside guest RAM: a save state, rewind or netplay rollback taken while a
  thread is switched out cannot restore it (func_override.h: keep all
  mutable state in guest RAM). Not recommended.
- B. Resumable bodies (recommended). `thunk_gen.py` generates, for a body
  with switching callees, a version whose locals live in a context record
  and whose hazardous call sites are resume points (protothread style: a
  `switch` on the resume point, legal inside loops in C). The body makes
  the call as now; if the callee returns, it simply continues. If the
  thread switches, the frames are dropped as today, and when the guest
  later returns to that call site, a resume override registered there finds
  the pending context (keyed by guest thread and `$sp`, so the original
  function's own resumes are left alone), re-enters the body at the resume
  point and finishes; it then returns to the original's caller (`$ra`,
  `$sp` as at entry, `$v0`). Nothing of ours is on a host stack across the
  switch. Open: where the context lives so save states keep it (the
  original's dead frame below entry `$sp` if it fits, else a guest RAM
  area the game never uses); renaming block-scoped locals (pycparser in
  `thunk_gen.py`); and the journal (no rollback across a guest call, as
  now).
- C. Hand back to the original at the call site: rebuild the original's
  registers and frame as of that `jal` and continue in its code. The
  decomp's NON_MATCHING bodies do not match the original's register and
  stack allocation, so this cannot be proven from the listings. Rejected.
- D. Defer the switch until the port returns. The other thread would run
  later than in the original, so the game would differ (demo digests).
  Rejected.

Not covered by this job: call order (two C calls to one callee that the
listing cannot tell apart; affects `80076DC4`, `800239EC`) and indirect
calls in callees (`0x80025BB8`, `0x800333B0`; affects `800765B0`). Each is
a separate `thunk_gen.py` analysis job.

### Plan

1. Probe, no generator work: confirm that a resume after a switch
   dispatches the call site through `func_override` (a counting override
   at one call site of `0x80025248`, checked with the debug server's thread
   events), and count how often the seven bodies' unlock calls actually
   switch in the coverage scenarios.
2. Prototype B by hand on `800194C8` (or `8001947C`): context record,
   resume override, savestate behaviour; check with record / replay and a
   forced-switch test; the defaults run must keep the demo digests.
3. Generate it in `thunk_gen.py`, then wire the six thread-switch-only
   bodies under the AGENTS.md acceptance rule.

### Step 1: probe (2026-12-08)

A temporary module (not committed; `RA_PROBE_RESUME=1`) wrapped the
hazardous callees of the bodies above and registered a declining override
at each of the 11 call sites' return addresses. A call was open from its
entry until it returned; a scheduler escape while it was open meant it
switched (its host frames dropped). Each consult of a call-site override
was matched against the switched calls by guest thread and `$sp`. Results
over DEMO0..2, the scripted race, the menu tour and the ending tour (calls
/ switched; every count summed over the six runs):

| Site (return address) | Callee | Body | Calls | Switched |
| --- | --- | --- | --- | --- |
| `800194A4` | `80019030` | `8001947C` | 240,992 | 0 |
| `800194E4` | `8001947C` | `800194C8` | 52,095 | 0 |
| `800199A8`, `800199E4`, `80019A68` | `80012704`, `80019ADC` | `80019950` | 1,769 | 0 |
| `8001FEA4` | `80025248` | `8001FE40` | 4 | 2 |
| `80066A10`, `80066A60`, `80066A68` | `80021248`, `80063DBC`, `80067D50` | `80066944` | 954 | 954 |
| `800195E8`, `800196C8` | `80019ADC` | `800195B4`, `80019698` | 0 | 0 |

- The resume path works as assumed: every one of the 956 switched calls
  came back to its call site through `func_override`, with the same guest
  thread and `$sp` as at the call, and nothing was left pending.
- The call-site override is also consulted on normal returns (all
  294,858 of them here, at least when the callee itself ran through an
  override), so a resume override must find a pending record before it
  acts and must be cheap; keying by thread and `$sp` separated the two
  cases exactly.
- How often calls switch differs by body: `80066944`'s calls switch every
  time (menus loading), `8001FE40`'s half the time, and the two most-called
  bodies never did in these runs although they can (their path goes
  through the CD loader). Their resume path would be rare, so step 2 needs
  a forced-switch test rather than relying on the scenarios.
- With the probe on, DEMO0..2 ended in their recorded digests; the race
  and both tours finished.
- Correction to the research above: switches come from the task scheduler
  `0x8002536C`, not only the unlock helper, and `80066944` also passes a
  local array, so six bodies are blocked by the switch alone.

### Step 2: hand prototype (2026-12-08)

`src/ra/native/resume.c` (opt-in, not accepted): three hand transforms of
the decomp's NON_MATCHING bodies, `ResumeText` (main `0x8001947C`, the
switching call inside a loop), `ResumeTextAt` (`0x800194C8`, which calls
it last) and `ResumeVoice` (`0x8001FE40`, the one body that really
switched in step 1), with the runtime they share.

```mermaid
sequenceDiagram
    participant G as caller
    participant P as port
    participant F as frame (guest RAM)
    participant C as callee
    participant S as scheduler
    participant R as resume override (call site)
    G->>P: call
    P->>F: record: tag, entry $ra, live locals
    P->>C: ra_call
    C->>S: ChangeThread: host frames dropped
    S->>C: thread resumes, callee returns
    C->>R: dispatch of the return address
    R->>F: tag matches $sp and site: read the record
    R->>R: continue the body after the call
    R-->>G: return to the entry $ra with the entry $sp
```

- Record: in the original's own frame at the lowered `$sp` (`tag =
  0x52413433 ^ $sp ^ site`, the entry `$ra`, then the live locals; for
  `ResumeText` the string pointer). The three callees keep their stores
  in their own frames (listings), so the record survives the call. It is
  written before each call that can switch and its tag cleared when the
  call comes back. A save state holds it like any guest RAM.
- Resume override at each such call's return address: no matching tag
  means the original's own code is returning there, and it declines
  (step 1: the site is consulted on normal returns). With one it clears
  the tag, continues the body from the call (`ResumeText` re-enters its
  loop) and returns to the entry `$ra` with the entry `$sp`.
- `RA_RESUME_FORCE=N` (test): every Nth such call that came back is
  treated as if the switch had dropped the port's frame: the port returns
  to the dispatcher at the call site and the resume override finishes the
  body. Off while a check replays the port.
- `RA_NATIVE=all,Name,...` turns on the default set plus the named ports.
- Record / replay: a switch while the original is recorded long-jumps
  past the checker; the next entry notices the scheduler escape, resets
  the checker and counts `check_abandoned` for that port (it had stayed in
  record mode and silently ended checking).
- Framework fix (`red-asphalt-framework.patch`): the scheduler loop now
  clears the override layer's active and bypass markers when a structured
  escape lands (`func_override_scheduler_escape_reset`). Before, a thread
  switch inside any override left `func_override_active()` set for the
  rest of the session, and every save or load waited forever (`wait:
  mod_callback`). It was already so with the default ports: in DEMO2 the
  save at the race start completed and every later one waited; with the
  fix nine saves during the race and a load all completed, with and
  without the prototype ports.

Results (DEMO0..2, the scripted race, the menu tour, the ending tour):

| Run | Result |
| --- | --- |
| prototypes + defaults, `RA_RESUME_FORCE=1` | the three demos in their recorded digests, race and tours finished, 0 dropped calls; 289,512 forced resumes (`ResumeText` 238,102, `ResumeTextAt` 51,410), plus `ResumeVoice` 2 forced and 2 real (DEMO0, DEMO2) |
| prototypes, `RA_NATIVE_CHECK=1` | `ResumeTextAt` 49,379 / 49,379 matched, `ResumeVoice` 24 / 24 (2 checks abandoned by a real switch); demo digests unchanged |
| `ResumeText` alone, `RA_NATIVE_CHECK=1` | 45,684 / 45,684 matched, 396 not compared (more guest calls than a record holds: long strings) |
| `--fault` | caught on every checked call: `ResumeTextAt` 17,403, `ResumeVoice` 19 (race, DEMO2), `ResumeText` 12,217 (menu tour) |
| defaults only, with the fix | the three digests, race and tours finished, 0 declined, 0 dropped |

The forced runs used first-estimate credits; with the credits set from
the checks' `self_avg` (`ResumeText` 60, `ResumeTextAt` 16, `ResumeVoice`
25) DEMO0 and DEMO2 were run forced again and kept their digests.

The first checked `ResumeText` run diverged on every direct call: the
recorder guard for `0x80019030` had a wrong word (a byte-order slip), so
no call was recorded ("extra call"). Fixed; every other guard word was
compared with the executable.

Open for step 3: the C transform in `thunk_gen.py` (locals into the record,
a resume point per call that can switch, a size check against the frame
and the callee's stores), then the six bodies blocked by the switch alone.
A real switch in the record phase can never be checked; the forced test
covers the resume path instead.

### Step 3: generated resumable bodies (2026-12-08)

`thunk_gen.py` now makes a call whose callee can switch threads a resume
point instead of refusing the body (03-hybrid-decomp-bridge.md "Resumable
bodies"):

- `tools/local/resume_xform.py` rewrites the body's C: spill every
  parameter and local before the call, a label after it, a reload-and-jump
  block at the top, a call inside a larger statement lifted into a
  temporary. It parses statements itself (no pycparser) and refuses what
  it does not cover, with a reason. CMake runs `thunk_gen.py transform`
  for each resumable body at build time into `build/ra_resume/`; the copy
  is decomp code and is never committed. `thunk_gen.py write` generates
  the site tables (resume points marked), a wrapper per body that serves
  both the entry and a resume, and one resume override per site.
- Placement: from the lowered `$sp`, through the frame and, when the
  original writes its argument home area itself, those 16 bytes too
  (`RA_PORT_HOME`); 16 bytes up when a switching callee writes its own
  home area. A record that does not fit is refused.
- Runtime (`decomp_bodies.c`): record save and reload, the resume
  override, forced resumes. Every scheduler escape now resets the body
  contexts and journal (it drops every host frame); a dropped ordinary
  call is still counted as `dropped_guest_calls`, a suspended resume point
  as `suspended_guest_calls`. The step 2 hand ports (`resume.c`) are gone.
- Tool tests: the transform on synthetic bodies (loop, lifted call, seven
  refusals); `0x8001FE40` resumable, `0x80019950` refused for its record.

Of the six bodies blocked by the switch alone, three are wired:
`DecompMain8001FE40`, `DecompMain8001947C`, `DecompMain800194C8`. The
others: `800195B4` and `80019698` are also blocked by `$v0` at the return
(a value the original leaves and a caller may read; hidden before because
the hazard check returned first), and `80019950` needs an 84-byte record
in a 72-byte frame. `thunk_gen.py report` accepts 33 of 76 bodies.

Results (DEMO0..2, the scripted race, the menu tour, the ending tour):

| Run | Result |
| --- | --- |
| the three + defaults, `RA_RESUME_FORCE=1` | DEMO0..2 in their recorded digests, race and tours finished, 0 dropped calls; forced resumes `8001947C` 238,784, `800194C8` 51,629, `8001FE40` 2, and 2 real switches of `8001FE40` resumed (DEMO0, DEMO2) |
| the three, `RA_NATIVE_CHECK=1` | `800194C8` 44,086 / 44,086 matched, `8001947C` 1,059 / 1,059 (its direct calls), `8001FE40` 13 / 13 (2 checks abandoned by a real switch); demo digests unchanged |
| `8001947C` alone, `RA_NATIVE_CHECK=1` | 47,218 / 47,218 matched, 392 not compared (more guest calls than a record holds) |
| `--fault` | caught on every checked call: `800194C8` 17,733, `8001FE40` 23 (race, DEMO2), `8001947C` 12,185 (menu tour) |
| the three + defaults, checks off | DEMO0..2 in their recorded digests (2 real switches of `8001FE40` resumed, DEMO0 and DEMO2), race and tours finished, 0 declined, 0 dropped |
| defaults only (the three off) | DEMO0..2 in their recorded digests |
| after `thunk_gen.py accept` (the three on by default), default settings | DEMO0..2 in their recorded digests (a real switch of 8001FE40 resumed in DEMO0 and DEMO2), race and tours finished, 0 declined, 0 dropped; calls 8001947C 54,270, 800194C8 53,088, 8001FE40 16 |

### Status (2026-12-09): Done

User accepted. The three bodies are pinned (`thunk_gen.py accept`) and on
by default in Modernized. AGENTS.md now also requires, for a resumable
body, a run with `RA_RESUME_FORCE=1` that ends the demos in their digests
(the only test of the resume path). Follow-ups, not started: a liveness
analysis to shrink records (`80019950` and three more bodies), and the
`$v0` blocker of `800195B4` / `80019698`.

## RA44 - Smaller resume records and $v0 through callee writes (RA43 follow-up)

Status: Done (2026-12-09). User accepted.

The two RA43 follow-ups: bodies whose resume record did not fit their frame
(main `0x80019950`, menus `0x80070ADC`, race `0x80061210`, `0x8007A25C`)
and bodies whose `$v0` at the return a caller might read (main
`0x800195B4`, `0x80019698`).

Acceptance: `thunk_gen.py report` accepts them where the analysis proves
it; every newly wired body passes the AGENTS.md rule for decomp body ports
(checks on every call, the negative control, checks off with the demo
digests kept, and the forced resume run for a resumable body).

### Record liveness

`resume_xform.py` spilled every parameter and local at each resume point.
Now a point spills only the variables live after its call: read on some
path before being written, by a backward pass over the statement tree
(compound, if, while, do, for, return, break, continue; the subset admits
no goto or switch, so the pass is exact up to expressions). An expression
statement `x = ...` writes `x` after reading its right side; every other
mention of a variable is a read; a variable whose address is taken stays
live everywhere. The record is per point (`ra_dbody_rsave` with that
point's variables, a reload per `case`), sized by the largest.

| Body | Before | Now |
| --- | --- | --- |
| main `80019950` | 84 bytes (18 variables), frame 72: refused | 52 bytes (10 live at the loop's allocation) |
| race `80061210` | 64 bytes, frame 56: refused | 16 bytes (`node` at its first point, nothing at its second) |
| race `8007A25C` | 72 bytes, frame 40: refused | 12 bytes (nothing live) |
| menus `80070ADC` | 84 bytes, frame 48: refused | fits; still blocked by argument registers it cannot reproduce |
| main `8001FE40`, `8001947C`, `800194C8` (RA43) | 16, 20, 24 bytes | 12, 16, 12 bytes |

### $v0 through callee writes

`decomp_asm.Program.liveness` let a call kill nothing (a callee may leave
a register as it found it), so `$v0` stayed live through every later call
and few `$v0` values were provably dead. Now:

- `callee_writes`: the tracked registers a function writes on every path
  to its return, through its own calls (a forward must-analysis; empty
  for recursion, a jump table or a BIOS vector). A call kills them.
- Library code listed without a `glabel` is followed from its address to
  the `jr $ra` that ends it (the RA39 `_raw_body`) for both callee reads
  and callee writes, instead of counting as "reads everything". The menus
  caller of `0x80019698` reads `$v0` only after calling such a function
  (`0x80038EE4`), which writes it.
- `thunk_gen.v0_dead`: a main function's callers are searched in main and
  in both overlays. Before, a main body's check looked only at main and
  race (`UNITS["main"]`), so `0x800195B4`, called only from menus, found
  no call and was refused; the same gap meant a "dead" verdict for a main
  body never looked at menus callers. No body changed from accepted to
  refused with the wider search.

`thunk_gen.py report`: 40 of 76 bodies (33 before). Newly accepted by the
tool: main `80019950`, `800195B4`, `80019698`, `8001AD28` (not resumable;
its `$v0` was the only blocker), menus `80063628` (same), race `80061210`,
`8007A25C`. The generated code of the bodies already wired changed only in
the smaller records. Tool tests: 23 (liveness cases, per-point records,
`80019950`'s live set, the `$v0` verdict of `80019698`).

### Results

Wired opt-in: `DecompMain80019950`, `DecompMain800195B4`,
`DecompMain80019698`, `DecompMain8001AD28`, `DecompMenus80063628`,
`DecompRace80061210`. Race `8007A25C` is not listed: no scenario reaches
it. Credits from the check runs (weighted `self_avg`).

| Run | Result |
| --- | --- |
| the six, `RA_NATIVE_CHECK=1` | `800195B4` 4,875 / 4,875 matched, `80019698` 2,706 / 2,706, `80061210` 2,395 / 2,395, `8001AD28` 106 / 106 (242 not compared), `80019950` 85 / 85 (56 not compared), `80063628` 3 / 3; demo digests unchanged. Not compared: calls that make more than the 8 guest calls a record holds (`RA_CALLREC_MAX_CALLS`) |
| `--fault` (race, DEMO2, menu tour) | caught on every checked call: `800195B4` 3,430, `80019698` 1,960, `80061210` 1,073, `8001AD28` 66, `80019950` 50, `80063628` 2 |
| the six + defaults, checks off | DEMO0..2 in their recorded digests, race and tours finished, 0 declined, 0 dropped |
| the six + defaults, `RA_RESUME_FORCE=1` | DEMO0..2 in their recorded digests, race and tours finished, 0 dropped; forced resumes `80019950` 1,769 (all three points), `80061210` 2,668 (first point), and the RA43 bodies as before (`8001947C` 238,697, `800194C8` 51,636, `8001FE40` 2 plus 2 real switches) |
| after `thunk_gen.py accept` (the four on by default), default settings | DEMO0..2 in their recorded digests (a real switch of `8001FE40` resumed in DEMO0 and DEMO2), race and tours finished, 0 declined, 0 dropped; calls `80019950` 141, `8001AD28` 1,005, `80063628` 3, `80061210` 3,234 |
| the same, `RA_RESUME_FORCE=1` | DEMO0..2 in their recorded digests, race and tours finished, 0 dropped; forced resumes `80019950` 1,769 (all three points), `80061210` 2,533 |

`800195B4` and `80019698` reach their switching call only when the
coordinate block has no parameter block yet (`[h + 0x44] == 0`, the
allocation); no scenario takes that path (0 calls at their resume sites),
so the forced run cannot exercise their resume path and AGENTS.md rule 4
(a nonzero forced count) is not met: they stay opt-in. `80061210`'s second
point (`0x8006135C`, nothing live) is not reached either; its first is.

### Status (2026-12-09): Done

User accepted. Main `0x80019950`, `0x8001AD28`, menus `0x80063628` and
race `0x80061210` are pinned (`thunk_gen.py accept`) and on by default in
Modernized. `0x800195B4` and `0x80019698` stay opt-in until a scenario
reaches their allocation path. Open: menus `0x80070ADC` (argument
registers), race `0x8007A25C` (unreached), calls the checker skips (more
than `RA_CALLREC_MAX_CALLS` guest calls).

## RA45 - Checks of calls that make many guest calls (RA44 follow-up)

Status: Done (2026-12-10). User accepted.

The checker (`callrec.c`) skipped a call whose original made more than 8
guest calls (`RA_CALLREC_MAX_CALLS`): each record kept a full 2 MiB copy of
RAM at its call. RA44 left `80019950` with 56 calls not compared and
`8001AD28` with 242.

Acceptance: those calls are compared with no divergence; every body that
makes guest calls still matches on every checked call; the negative
controls are caught, including one at a later call.

### Change

- A record keeps the RAM bytes the original's own code changed since the
  previous call (or since the entry) instead of a RAM copy. Recording keeps
  one running image (`s_cur`: the entry state, then after each callee);
  the replay rebuilds the RAM the original had at each call from the same
  changes and compares as before (outside the dead frame, named argument
  spans inside it). The scratchpad copy per call (1 KiB) stays.
- `RA_CALLREC_MAX_CALLS` 8 -> 1024, the change pool 1 MiB -> 8 MiB (both
  per check). Memory: three 2 MiB buffers and the pool, where 8 records
  needed 16 MiB. A record that overflowed stops recording at once.
- `RA_NATIVE_CHECK_FAULT=3`: a wrong RAM byte (`0x80001000`) before the
  last call of a check with two or more calls, a negative control for the
  rebuilt RAM.

### Results

Build host tests 5 / 5. The 25 ports that make guest calls (`RA_NATIVE`
listing them, including the opt-in `800195B4` and `80019698`),
`RA_NATIVE_CHECK=1`, every call checked:

| Run | Result |
| --- | --- |
| DEMO0..2, race, menu tour, ending tour | DEMO0..2 in their recorded digests, race and tours finished, 0 dropped; every check matched, 0 diverged, 0 skipped (`8001FE40`: 2 abandoned at its real thread switches, as in RA43) |
| compared that were skipped | `80019950` 141 / 141 (RA44: 85, 56 not compared), `8001AD28` 348 / 348 (RA44: 106, 242 not compared); 362,483 guest calls recorded over 251,588 checks |
| `--fault` (race, DEMO2, menu tour) | caught on every checked call of every port |
| `RA_NATIVE_CHECK_FAULT=3` (race, DEMO2, menu tour) | caught as `RAM at call` at `0x80001000` at a call index of 1 or more; checks of calls with fewer than two guest calls stay clean (`800195B4`, `80019698`, `8001B444`, `SteerOscillate`: 0 diverged), ports that always make several are caught on every check (`CarMoveStep` 6,664 / 6,664 on the tour) |

A check of every port at once (pure ones too) does not finish a demo in
30 minutes (`DecompMain80023264` alone is called 2.1 million times in
DEMO0); the runs above check the ports with guest calls.

## RA46 - The last unreached and blocked bodies (RA45 follow-up)

Status: Done (2026-12-10). User accepted.

Three leftovers: main `0x800195B4` / `0x80019698` (resumable, but no
scenario reaches their resume point), menus `0x80070ADC` (argument
registers the tool cannot reproduce) and race `0x8007A25C` (accepted by
the tool, reached by no scenario).

### Race 0x8007A25C: an ARENA route

`0x8007A25C` places the next car of the car list. Its only caller (race
`0x80065870`, the per-car update) calls it when the record's world is 4,
ARENA, the fifth world: a deathmatch where the next opponent comes when
one is destroyed. No scenario raced there. `menu_tour.py --route arena`
starts a career race with the record's world written to 4 (through the
debug server, as the ending route writes Cloud City) and knocks the
newest opponent out by writing its armor (body `+8`) to 0: the race code
then takes its own destroyed-car path, which calls it. Three calls per
race: the first two place cars 3 and 4, the third ends the list (placed
count 2 to 5), and the switching call (`func_80061210`) is reached twice per race.

### Menus 0x80070ADC: printf and BIOS stubs

The registers came from the critical-section exit `0x80025248`, which on
an error calls printf (`0x80028B60`) with `"exit_cs err\n"` and then
ChangeThread through a BIOS stub. Both counted as reading every argument
register: printf is variadic, a stub jumps through `$t2`. Now
(`decomp_asm.py`):

- a BIOS call stub (`addiu $t2, $zero, 0xA0 / 0xB0 / 0xC0; jr $t2; addiu
  $t1, $zero, n`) reads the argument registers of its function
  (`BIOS_ARGS`: 43 of the 45 functions the game's stubs call, from the
  psx-spx BIOS function summary); one not listed still reads all four;
- a printf call whose format is a constant string (a `lui` / `addiu` pair
  before the `jal`, the string from the listed `.asciz` data) reads `$a0`
  and one register per conversion.

`0x80025248` now reads no argument register. `0x80070ADC` is still
refused: its last blocker is real. The sound call `0x80022050` reaches
`0x80025B94`, which calls through a function pointer in the object it is
given (`jalr` on `[a0 + 0x14]`), so any register can be read. The new
models make main `0x8001F948` (the overlay BSS clear) accepted: its `$v0`
is dead. `thunk_gen.py report`: 45 of 80 (44 with the RA45 analysis; the
decomp has 80 bodies now). The generated code of the bodies already wired
is unchanged. Tool tests: 26 (printf formats, BIOS stubs, the
critical-section exit, `0x8001F948`).

### Main 0x800195B4 / 0x80019698: not reached

They allocate the coordinate record's parameter block (`func_80019ADC`,
which can switch threads) when `[h + 0x44]` is 0. The model loader
`0x80019950` clears it and allocates at once for flagged records; for the
others the first setter allocates. Of the menus functions that call them,
four call a sibling setter (`0x80019628`, `0x8001972C`) before them; five
(`0x80063B04`, `0x80066E88`, `0x80067D50`, `0x80068274`, `0x800710F0`)
do not, and no scenario (the demos, race, both tours, ARENA) reaches the
allocation through them. They stay opt-in.

### Results

Wired opt-in: `DecompRace8007A25C` (credit 422), `DecompMain8001F948`
(credit 39,731: 7,945 word stores). Build host tests 5 / 5.

| Run | Result |
| --- | --- |
| the two, `RA_NATIVE_CHECK=1` (ARENA, race, DEMO0, menu tour) | `8007A25C` 3 / 3 matched (ARENA), `8001F948` 16 / 16; DEMO0 in its digest |
| `--fault` (ARENA, race) | caught on every checked call: `8007A25C` 3, `8001F948` 4 |
| the two + defaults, checks off | DEMO0..2 in their recorded digests, race, tours and ARENA finished (placed count 2 to 5), 0 declined, 0 dropped |
| the same, `RA_RESUME_FORCE=1` | DEMO0..2 in their recorded digests, all finished, 0 dropped; `8007A25C` forced 2 (both reached calls of its resume point) |
| after `thunk_gen.py accept` (the two on by default), default settings | DEMO0..2 in their recorded digests, race, ending tour and ARENA finished (placed count 2 to 5), 0 declined, 0 dropped; the menu tour stopped once (see below), then finished 3 of 3 |
| the same, `RA_RESUME_FORCE=1` | DEMO0..2 in their recorded digests, race, both tours and ARENA finished, 0 dropped; `8007A25C` forced 2 |
| menu tour, defaults without the two (control) | finished 3 of 3 |

The one stopped menu tour (default settings, first run after the pin):
the game stopped answering the debug server about 2 seconds into the
tour's race (race state 1, frame 20,485), so the tour's next command timed
out. Neither new body runs there (`8007A25C` only in ARENA, `8001F948`
when an overlay is loaded, before the race), and the run's report has 0
dropped, 0 declined. It did not happen again in three runs with the same
settings and build; the cause is not known. RA48 stress (2026-12-11, the
RA48 build): twelve more menu tours, six with the defaults and six with
the defaults less the two, all finished (every phase, 0 declined, 0
dropped; `8007A25C` 0 calls, `8001F948` 10 per tour), so the stop is rare
and not tied to these bodies.

### Status (2026-12-10): Done

User accepted. Race `0x8007A25C` and main `0x8001F948` are pinned
(`thunk_gen.py accept`) and on by default in Modernized. Open: menus
`0x80070ADC` (a call through a function pointer in `0x80025B94`), main
`0x800195B4` / `0x80019698` (allocation path not reached; opt-in), the one
menu tour that stopped after the pin (not reproduced).

## RA47 - Bodies the tool accepts that were not wired (RA46 follow-up)

Status: Done (2026-12-11). User accepted.

`thunk_gen.py report` accepted 45 bodies and 31 were wired (plus the four
RA13 leaves). The other ten, and why:

| Body | Reach | Outcome |
| --- | --- | --- |
| race `0x80064C48`, models `0x80060A88`, `0x80060BDC`, `0x80060CE0` | every race scenario (coverage) | new in the decomp (B191, 2026-12-09) after the last wiring; wired |
| models `0x8007E2F4`, `0x8007E3F0` | DEMO1, ARENA | new in the decomp (B189, 2026-12-08); wired |
| menus `0x800761C8`, `0x800762C0` | no scenario | the memory card block grid: new `--route cards`; wired |
| main `0x8001A394`, race `0x8006F100` | none possible | no `jal`, address load or data word names them in the listings; not wired |

### The memory card block grid

`0x800761C8` / `0x800762C0` move the cursor of the card screen's block
grid (five rows of three blocks) forward and back. The screen's pad table
(`0x80078884`: mask, handler pairs) sends Up / Left to handlers that call
`0x800762C0` and Down / Right to ones that call `0x800761C8`, but only in
the grid mode (`0x80056100` = 1); the tour's card screen stays in the card
list (mode 4) because the test cards are empty. `menu_tour.py --route
cards` (also `coverage.py --collect cards`) starts a career, opens
OPTIONS > SAVE > card slot 1 (mode 2, then 1) and moves over every row and column
in each direction (the cursor wraps), then backs out without saving: 10
calls each. `coverage.py --collect` also gains `arena`.

### Results

Credits from the check runs (weighted `self_avg`): `80064C48` 550,
`80060A88` 64, `80060BDC` 129, `80060CE0` 128, `8007E2F4` 214, `8007E3F0`
39, `800761C8` 75, `800762C0` 74. Build host tests 5 / 5, tool tests 43.

| Run | Result |
| --- | --- |
| the eight, `RA_NATIVE_CHECK=1` (DEMO0..2, race, menus, ending, ARENA, cards) | DEMO0..2 in their digests, all finished; every checked call matched, 0 diverged, 0 skipped: `80064C48` 4,879, `80060A88` 28,369, `8007E2F4` 1,527, `8007E3F0` 427, `800761C8` 10, `800762C0` 10 |
| `80060BDC`, `80060CE0` on their own (their only caller is `80060A88`, which they ran inside) | 36,106 / 36,106 each (DEMO0..2, race, menus, ending, ARENA) |
| `8007E3F0` on its own (most of its calls come from `8007E2F4`) | 9,559 / 9,559 (DEMO1, ARENA) |
| `--fault` (the eight: cards, race, DEMO1; `80060BDC` / `80060CE0` alone: race; `8007E3F0` alone: DEMO1) | caught on every checked call of every body |
| the eight + defaults, checks off (`8007E3F0` credit 105) | DEMO0..2 in their recorded digests; race, menus, ending, ARENA and cards finished; 0 declined, 0 dropped; calls `80060A88` 61,234, `80060BDC` / `80060CE0` 35,316, `8007E3F0` 9,579, `80064C48` 4,656, `8007E2F4` 1,538, `800761C8` / `800762C0` 10 |
| the same after `8007E3F0` credit 105 -> 39 (its calls from `8007E2F4` are cheaper), checks off | DEMO0..2 in their recorded digests; race and ARENA finished (placed count 2 to 5); 0 declined, 0 dropped |

None of the eight is resumable (no callee can switch threads), so AGENTS.md
rule 4 does not apply.

### Status (2026-12-11): Done

User accepted. The eight are pinned (`thunk_gen.py accept`) and on by
default in Modernized; the post-pin runs are under RA48. Not wired: main
`0x8001A394` and race `0x8006F100` (no caller in the listings).

## RA48 - C call tags for ambiguous call sites (RA47 follow-up)

Status: Done (2026-12-11). User accepted.

The most common refusal of `thunk_gen.py report` was "after X the next
call to F may be A or B": eleven bodies. A thunk is shared by every C call
of one callee and finds its `jal` from the site graph (the sites that can
follow the previous call), so two sites to one callee after one state left
it nothing to choose by. The `$ra` matters: the checker compares it
strictly, and a resume point is keyed on it.

### The tags

Where the graph leaves such a choice, each C call to that callee gets its
own thunk, with the set of sites it can be (`thunk_gen.py`, `c_calls`):

- anchors: every psx_* load and store names the original instruction it
  stands for. An access that runs before the call on every path (in the
  call's arguments, an earlier statement of an enclosing block, the
  condition of an enclosing `if`) puts the `jal` after it (its delay slot at
  most); one that runs after it (an enclosing access, a later statement)
  puts the `jal` before it. A loop condition counts for neither (GCC puts it
  below the body), nor does a frame record's site;
- constants: a literal C argument must equal the constant the original
  loads into that register at the site, where it loads one;
- order: when a callee has as many C calls as sites and the source order
  fits every set, the n-th call is the n-th site.

A state where some C call still has two sites refuses the body. The build
copies such a body (as it does a resumable one, RA43: `thunk_gen.py
transform`, never committed) with each tagged call renamed `func_X__c<n>`
and its prototype added; the renaming comes before the resume rewrite, so
a body can be both. At run time `ra_dbody_site_in` narrows the graph's
candidates with the call's set only when the graph leaves more than one,
so a body without tags is unchanged.

| Body | Tags | Outcome |
| --- | --- | --- |
| menus `0x8006A728` | 5 calls to `0x800188A0`, by anchors | wired, opt-in: see below |
| menus `0x8006C994` | 3 calls to `0x80028AE0`, 2 to `0x8005FF88`, by constants and order | wired, opt-in: its resume point is not reached |
| race `0x80071280` | 2 calls to `0x800188A0`, by anchors (the arguments' loads) | wired; the new `--route pause` reaches it |
| race `0x80076DC4` | 2 calls to `0x80013AD8`, by anchors | wired |
| race `0x8007E05C` | 3 calls to `0x8007E3F0`, by anchors | wired |
| race `0x8007DAF4` | 6 calls to `0x8007DDBC`, by order only (no access between them) | passes; no scenario reaches it (its overlay is switched on by `0x8007D998` only for a track whose header, `D_800566A0` + `0x16`, is negative; no `.TK` file on the disc has one): not wired |
| main `0x800239EC`, menus `0x800624C4` | resolved | still refused: argument registers or `$v0` not reproducible |
| menus `0x80063B04`, `0x800710F0`, models `0x80021CBC` | resolved | still refused: stack arguments in a resumable body, an unsupported prototype, a frame record in a resumable body |

`thunk_gen.py report`: 51 of 80 (was 45). Every tag set the anchors fix
agrees with the source order.

### The race pause menu

`0x80071280` draws the MUSIC / SOUND FX lines of the race pause menu's
VOLUME page (pause page `0x80056494` = 2; the caller `0x80070CA0` picks the
page). `menu_tour.py --route pause` (also `coverage.py --collect pause`)
pauses a career race (Start: CONTINUE, RESTART, VOLUME, RADAR, INDICATORS,
CHANGE TUNE, QUIT), opens VOLUME, moves over both lines and their levels,
Cross back and Start to race on.

### Menus 0x8006A728: no check possible yet

Its callees switch guest threads inside every call the scenarios make
(the menu tour: 3 calls, 6 resume points), and a switch while the
original is recorded drops the check (RA43, `check_abandoned`). It runs
clean with checks off and under forced resumes (below), but AGENTS.md
rule 1 needs a checked call, so it stays opt-in.

### Results

Credits (weighted `self_avg`): `8006C994` 53, `80071280` 167, `80076DC4`
143, `8007E05C` 82; `8006A728` none (no checked call). Build host tests
5 / 5, tool tests 47.

| Run | Result |
| --- | --- |
| the five, `RA_NATIVE_CHECK=1` (DEMO0..2, race, menus, ending, ARENA, cards, pause) | DEMO0..2 in their digests, all finished; every checked call matched, 0 diverged, 0 skipped: `80076DC4` 69,624, `8007E05C` 1,958, `80071280` 221, `8006C994` 7; `8006A728` 3 calls, 3 checks dropped (thread switch) |
| `--fault` (menus, race, DEMO1, pause) | caught on every checked call of every body |
| the five + defaults, checks off | DEMO0..2 in their recorded digests; race, menus, ending, ARENA, cards and pause finished; 0 declined, 0 dropped; calls `80076DC4` 74,242, `8007E05C` 1,955, `80071280` 193, `8006C994` 7, `8006A728` 3 |
| the same with `RA_RESUME_FORCE=1` (DEMO0..2, menus, pause) | DEMO0..2 in their recorded digests; menus and pause finished; `80071280` forced and resumed 388 / 388; `8006A728` forced 21, resumed 21, and 3 real resumes; `8006C994`'s resume point (`0x8006CA14`) not reached |

Proposed for acceptance: race `0x80071280`, `0x80076DC4` and
`0x8007E05C`. Menus `0x8006A728` (no checked call) and `0x8006C994` (rule
4 untested) stay opt-in.

### Menus 0x80070ADC (looked at, not done)

Its last blocker (RA46) is the call through Stream `wait` (`+0x14`) in
`0x80025B94`. The decomp's types and source set that field in one place
(`0x80025AC8`: `0x80025C48` or `0x80025D00`, both reading `$a0` / `$a1`),
and a model of it clears the first refusal (`0x80022050`). The second
(`0x80022220`) goes through DrawSync (`0x80033EC8`) into the GPU library:
a debug printf pointer (`0x8004E838`), the driver table (`[0x8004E834] +
0x3C`), a command queue of (function, argument) pairs (`0x800363B8`) and
the game's DrawSync callback (`0x80036518`), each a call through a pointer
set at run time. Wiring it needs a model of where those pointers come
from, for one 84-byte body: left open (RA49).

### Status (2026-12-11): Done

User accepted. Race `0x80071280`, `0x80076DC4` and `0x8007E05C` are pinned
with the eight RA47 bodies (`thunk_gen.py accept`; 44 wired, all on by
default but main `0x800195B4` / `0x80019698` and menus `0x8006A728` /
`0x8006C994`). Post-pin runs, defaults only:

| Run | Result |
| --- | --- |
| checks off (DEMO0..2, race, menus, ending, ARENA, cards, pause) | DEMO0..2 in their recorded digests; every route finished; 0 declined, 0 dropped |
| `RA_RESUME_FORCE=1` (DEMO0..2, pause) | DEMO0..2 in their recorded digests; pause finished; `80071280` forced and resumed 404 / 404 |

Main `0x800239EC` and menus `0x800624C4` stay refused: their remaining
reasons go through calls via function pointers in library code (RA49).

## RA49 - Calls through function pointers in the register analysis (RA48 follow-up)

Status: Done (2026-12-12). User accepted.

`decomp_asm.py` counted every `jalr` as a call to an unknown function:
it reads every argument register and `$v0` and writes nothing. That
blocked menus `0x80070ADC`, `0x800624C4` and main `0x800239EC` through
library code (RA48). A `jalr` now has targets (`jalr_targets`) when the
listings fix them, from one of three sources:

- a field model (`FIELD_TARGETS`): Stream `wait` (`+0x14`), called in
  `0x80025B94`, is `0x80025C48` or `0x80025D00`. The decomp's `main.h`
  types and its source for `0x80025AC8` set it there and nowhere else. The
  check: no other code names either address;
- a pointer variable (`pointer_values`): its data word plus every value
  stored to it. The variable's address is never taken. Every store is in
  code that can run, or is shown dead: a piece after a `jr $ra` that
  nothing calls, names, branches into or lists in a jump table. Each
  stored value is a code address, a copy of one, an argument that every
  `jal` caller passes as one (the setter's address never taken), or what a
  callee returns on every path. Examples: the libgpu printf pointer
  `0x8004E838` is printf (its other store, in `0x80032880`, is dead); the
  DrawSync callback `0x8004E848` is `0x80022338`, set by the game;
- an entry of a table that a pointer variable points to (`table_values`).
  Nothing stores to the variable or takes its address. The table is named
  elsewhere only as a printf argument. Every load of the variable is
  followed through its function: the loaded pointer may be the base of
  loads and of stores whose values are shown, which add to the entry. It
  may go to a callee that does not read that register, or to a BIOS
  function that takes a value (`VALUE_BIOS`: GPU_cw). Anything else
  refuses the table. The libgpu driver table (`0x8004E834` ->
  `0x8004E7F4`, 16 entries) and the libetc interrupt table (`0x8004DBF4` ->
  `0x8004DBD4`) qualify. Entries `+4` and `+0x14` of the interrupt table
  are 0 in the data and are filled at startup (`0x80031B90`) with what
  `0x80032300` and `0x800321D8` return: `0x800324D4` and `0x800322A8`.

Liveness and `callee_writes` use the targets: a call reads what any target
reads (printf's format model included) and kills what every target writes.
Any other `jalr` still reads everything. `local_hazard` and the
thread-switch analysis stay conservative. One assumption is not checked:
an indexed store that names another symbol never reaches a pointer
variable.

### Results

- `jalr` sites with targets: 68 of the 135 in the main, menus and race
  listings.
- `thunk_gen.py check`: the outputs are unchanged (44 bodies).
- `thunk_gen.py report`: 51 of 80, the same bodies, with narrower reasons:
  - menus `0x800624C4` loses its six `$a2` / `$a3` refusals; only `$v0`
    at its return is left. It is called through the menus screen table
    (data word at `0x80077848`), whose callers are not followed.
  - menus `0x80070ADC` loses `0x80022050`. `0x80022220` still reads `$a1`
    to `$a3`: through DrawSync and the driver table into the GPU command
    executor `0x80036264`, whose queue call (`0x800363B8`) stays unknown.
  - main `0x800239EC` (a VSync callback, registered with `0x80031A88`):
    `$v0` at its return; its caller is the libetc interrupt dispatcher.
- Tool tests 51 (four new: pointer variable and setter, setter argument
  and dead store, an address-taken pointer, a table through a pointer).

### Open

- The GPU command queue `0x80099BD0` holds (function, argument, argument)
  records. Its functions come from driver-table entries passed as
  arguments to the enqueue function `0x80035F84`, which is itself reached
  only through the table. The queue is cleared with memset, and its
  parameter area is written through derived pointers. Modelling it means
  following table entries passed as values and bounding those writes.
- The callers of handlers kept in data tables (the menus screen table,
  the libetc VSync handlers), so that `$v0` at a handler's return can be
  shown dead.

## RA50 - The GPU command queue and menus 0x80070ADC (RA49 follow-up)

Status: Done (2026-12-12). User accepted.

RA49 left menus `0x80070ADC` blocked by one call through a pointer: the
libgpu command executor `0x80036264` runs queued commands with
`jalr` at `0x800363B8`. `decomp_asm.py` now follows it:

- callers through a table (`jalr_callers`): a function whose address is
  held only in entries of tables behind pointer variables (`table_values`),
  where every load of such an entry goes straight to a `jalr`, is called
  from those `jalr`s and nothing else. The enqueue function `0x80035F84`
  (driver table entry `+8`) has six such callers in live code; two more
  are in libgpu functions nothing calls;
- table entries as values: an argument loaded from such an entry has the
  entry's values (`0x80035EE4` and the other handlers, passed to the
  enqueue function);
- any other `jalr` whose register the function was given or made (the
  enqueue function's own `jalr $s3`): the register's values
  (`_value_at`: copies, saved registers, every caller's argument);
- a queue model (`QUEUES`): the libgpu queue `0x80099BD0` (64 records of
  0x60 bytes: function, two arguments, parameters from `+0xC`). Its
  function field holds what the enqueue function is given as its first
  argument. Checked against the listings: every store naming the field
  is in the enqueue function; no store names a field at a record's start;
  the queue's address is taken only by the enqueue function and by one
  call of the byte fill `0x80036A70` with zero (a zeroed record is never
  run); no data word holds an address in it; every call of the enqueue
  function passes a constant parameter size of at most 0x54 (0, 8,
  0x14, 0x40). Not checked: a store naming a later field
  (`D_80099BD4`, `D_80099BD8`) indexes whole records.

The queue holds `0x8003573C`, `0x80035998`, `0x80035BD4` and
`0x80035EE4`. The dead-code test also had a gap, now fixed: a branch to
the first instruction of a piece after a `jr $ra` did not count, so such a
piece looked dead (a store there was dropped).

`jalr` sites with targets: 74 of 135. `thunk_gen.py check`: outputs of
the 44 wired bodies unchanged. `thunk_gen.py report`: 52 of 80, with menus
`0x80070ADC` accepted (resumable: 8 resume points, a 24-byte record).

### Reaching it: the third difficulty's ending

`0x80070ADC` draws one frame of the item screen (`0x8007095C`), which the
ending (phase 15, menus `0x8006C8AC`) shows first on the third difficulty
(record byte `+0x8C` = 2); the screen waits for a button. On Sissy Boy
the career ends after Cloud City (menus `0x800688CC`). Above it, the
career goes on to ARENA, and it ends only when ARENA is won: menus
`0x800689F8` reads the player's place from the results word
`0x80098E20`, which the race writes when it ends (race `0x8007C8CC`).
Knocking the opponents out (armor to 0) does not end ARENA.
`menu_tour.py --route ending2` (also `coverage.py --collect ending2`)
therefore:

1. writes the ARENA record on the third difficulty;
2. ends the race by setting the player's armor to 0;
3. writes place 1 on the results screen, which waits for Cross before the
   career code reads it;
4. presses Cross through the item screen to the ending and the title.

### Results

| Run | Result |
| --- | --- |
| `RA_NATIVE_CHECK=1` (ending2) | 56,179 calls (the tour did not yet press a button, so the screen stayed up), 56,178 checks dropped: every call's frame wait (`0x80022220`) switches guest threads while the original is recorded (RA43, `check_abandoned`), as with menus `0x8006A728`; 0 diverged |
| the body + defaults, checks off (DEMO0..2, race, menus, ending, ending2, ARENA, cards, pause) | DEMO0..2 in their recorded digests; every route finished; 0 declined, 0 dropped; `80070ADC` 228 calls, real resumes at `0x80070CF4` / `0x80070CFC` 228 each |
| the same with `RA_RESUME_FORCE=1` (DEMO0..2, ending2) | DEMO0..2 in their recorded digests; ending2 finished; `80070ADC` 230 calls, forced and resumed 230 / 230 at each of its six other points |

No checked call, so AGENTS.md rule 1 is not met: menus `0x80070ADC` is
wired opt-in (credit 0), like `0x8006A728`. Tool tests 53 (two new: a
branch into a piece after `jr $ra`, the GPU queue and `0x80070ADC` on the
decomp listings); build host tests 5 / 5.

### Open

- A check that survives a thread switch inside the call (both
  `0x80070ADC` and `0x8006A728` need it): RA51.
- Main `0x800239EC` and menus `0x800624C4`: `$v0` at the return, called
  through the libetc VSync handlers and the menus screen table: RA52.

## RA51 - Checks across a guest thread switch (RA50 follow-up)

Status: Done (2026-12-12). User accepted.

A check was dropped when the guest thread switched while the original was
recorded (RA43): the framework's scheduler long-jumps past the checker's
host frame, and the thread later comes back through the dispatcher. Menus
`0x80070ADC` and `0x8006A728` switch in every call (their frame wait), so
neither ever had a checked call.

### Change

- `callrec.c` keeps the open check in static state instead of on the host
  stack, and closes it from two watched addresses:

```mermaid
flowchart TD
  A[record the original] --> B[recorded callee]
  B -->|returns| C[close the callee's record]
  B -->|switches threads: host frames dropped| D[other threads run]
  D -->|thread back at the call site, same $sp| C
  C --> E[the original's code goes on]
  E -->|next call| B
  E -->|returns to the entry $ra| F[replay the port, compare, restore]
```

- The callee's effect is everything that changed until the thread came
  back, the other threads' work included; the replay applies it as any
  callee's effect. Interrupts taken meanwhile count as the callee's.
- While the callee is switched out, other threads' calls run their
  originals and start no check.
- A switch in the original's own code, or a callee away for more than 256
  scheduler escapes, still abandons the check (`check_abandoned`).
- New count `check_switched` in `ra_native_report.json`: checks that
  crossed a switch and were compared.
- Framework patch: `func_override_watch(addr, fn)`, one watched address
  consulted before the overrides at every dispatch. A normal return to a
  call site is not dispatched, so a watch on a return address fires only
  when the guest gets there through the dispatcher. It is never set unless
  a check is recording. Tested in `test_func_override.c`.

### Results

| Run | Result |
| --- | --- |
| `RA_NATIVE_CHECK=1` (ending2: `80070ADC`; menus: `8006A728`) | 61 / 61 and 3 / 3 calls checked and matched, all across a switch; 0 abandoned |
| the same with `RA_NATIVE_CHECK_FAULT=1` | 62 / 62 and 3 / 3 diverged (caught) |
| all ports, the first 4,096 calls of each then every 50th (DEMO0, pause) | 656,760 checks over up to 43 ports, 0 diverged, 0 abandoned; DEMO0 in its recorded digest |
| both bodies + defaults, checks off (DEMO0..2, race, menus, ending, ending2, ARENA, cards, pause) | DEMO0..2 in their recorded digests; every route finished; 0 declined, 0 dropped; `80070ADC` 251 calls, `8006A728` 3 |
| the same with `RA_RESUME_FORCE=1` (DEMO0..2, ending2, menus) | DEMO0..2 in their recorded digests; both routes finished; every call at a resume point that did not really switch was forced and resumed (`80070ADC` 242 at each of six points, `8006A728` 21 over five); the real switches resumed at the others (242 at each of two, 3 at one) |

Both bodies now meet the AGENTS.md acceptance rules (measured credits:
`80070ADC` 556, `8006A728` 599 cycles); they stay opt-in until accepted.
`8006A728` has few calls (three per menus tour). Host tests 5 / 5, tool
tests 53, the framework's `test_func_override.c` (built alone) passes.

### Pinned (2026-12-12)

Both bodies pinned on the owner's decision (`thunk_gen.py accept`,
credits `8006A728` 599 and `80070ADC` 556) and on by default in
Modernized; 45 wired, all on by default but main `0x800195B4` /
`0x80019698` and menus `0x8006C994`. Post-pin runs, defaults only:

| Run | Result |
| --- | --- |
| checks off (DEMO0..2, race, menus, ending, ending2, ARENA, cards, pause) | DEMO0..2 in their recorded digests; every route finished; 0 declined, 0 dropped; `80070ADC` 229 calls (real resumes 229 at each of two points), `8006A728` 3 (3 at one) |
| `RA_RESUME_FORCE=1` (DEMO0..2, ending2, menus) | DEMO0..2 in their recorded digests; both routes finished; `80070ADC` forced and resumed 236 / 236 at each of six points, `8006A728` 21 / 21 over five |

Host tests 5 / 5.

### Open

- Main `0x800239EC` and menus `0x800624C4`: `$v0` at the return, called
  through the libetc VSync handlers and the menus screen table: RA52.

## RA52 - $v0 through callbacks and DMA in the callee checks (RA51 follow-up)

Status: Done (2026-12-13). User accepted.

Main `0x800239EC` and menus `0x800624C4` were refused only for `$v0` at
their return: each is `void`, its `$v0` is whatever its last callee left,
and each is called through a pointer, so the callers that might read it
were not known.

### Change

- `decomp_asm.Program.calls_of(F)`: the `jalr` sites that can call F
  through its address. The address is followed forward from where it is
  formed (an `addiu %lo`, a data word): through register copies and
  additions, arguments a callee reads (a `jalr`'s targets from
  `jalr_targets`), registers a call leaves as they were, stack slots,
  results returned to callers (callers through a pointer by the same
  search) and stores into data objects. A value is the address itself or
  a pointer into a data object at a known or unknown offset; an object
  that may hold one makes the code naming it and the data words holding
  its address sources too. Comparisons, bit operations, shifts and
  set-on-less end a path. Refused: a jump through the value, a store whose
  object is not found, an argument a BIOS function reads, one given to a
  `jalr` whose targets are not known. Assumed: an access through a pointer
  formed from a label stays inside that object (its `dlabel` block, or up
  to the next named address); `$v1` never holds a result that is an
  address; a BIOS call returns its result in `$v0`.
- `v0_dead_after_calls` (and `thunk_gen.v0_dead`): a function whose
  address is taken counts as `$v0`-dead when every `jal` to it and every
  site from `calls_of` writes `$v0` before reading it.

```mermaid
flowchart LR
  A["0x800231EC: addiu $a0, func_800239EC"] --> B["VSyncCallback 0x80031A88"]
  B -->|"jalr, table entry +0x14"| C["setter 0x800322A8"]
  C -->|"sw into D_8004DC08[i]"| D["8 callback slots"]
  D -->|"lw, jalr 0x80032278"| E["libetc VSync handler: $v0 not read"]
  C -->|"returns the old callback"| B
```

- The setter's result (the previous callback) is followed too, to the
  callers that keep and restore it; `calls_of(0x800322A8)` gives its two
  callers through the libetc table (`0x80031AA4`, `0x80031AD4`), not the
  table's other entries (offsets are kept).
- Checker (`callrec.c`): a DMA channel moving into RAM while the
  original's own code runs writes RAM the port cannot. The record keeps
  those bytes per stretch of the original's own code (before each call,
  after the last) and the replay applies them where the port left the
  byte unchanged, counted in `check_dma_bytes` (as the pure check does
  since RA42). `RADmaMark` keeps each channel's CHCR (direction).
- `thunk_gen.py report`: 52 -> 53 of 80 (only `0x800239EC` changes; the
  wired bodies' outputs unchanged). `0x800239EC` wired opt-in
  (`DecompMain800239EC`, resumable at its two `func_80024FD0` calls).

### Results

| Run | Result |
| --- | --- |
| `RA_NATIVE_CHECK=1`, before the DMA change (DEMO0, race, menus) | 500 of 38,919 calls diverged: 128-byte blocks at `0x8008Dx78` in the RAM at a call, every one with `dma` 0x02 (channel 1, MDEC out) |
| the same after it | 38,344 / 38,344 checked and matched; `check_dma_bytes` 14,251 (DEMO0), 16,535 (race) |
| `RA_NATIVE_CHECK_FAULT=1` / `=3` (race) | 8,799 / 8,799 and 9,063 / 9,063 diverged (caught) |
| all ports, the first 4,096 calls of each then every 50th (DEMO0, pause, ending2) | 1,060,695 checks over up to 44 ports, 0 diverged, 0 abandoned; DEMO0 in its recorded digest; `80070ADC` 46 / 46 across a switch |
| `RA_RESUME_FORCE=1` (DEMO0..2, menus) | DEMO0..2 in their recorded digests; menus finished; every call forced and resumed at both points (58,501), 0 dropped |
| checks off (DEMO0..2, race, menus, ending, ending2, ARENA, cards, pause) | DEMO0..2 in their recorded digests; every route finished; 0 declined, 0 dropped; `800239EC` 115,024 calls |

Credit from the checks: 120 cycles (weighted `self_avg`). Tool tests 58
(five new: a callback slot, a caller that reads `$v0`, a refusal through
the BIOS, a pointer table at a fixed offset, the VSync callback itself).

### Open

- Menus `0x800624C4` (the shop's confirm handler, data word `0x80077848`
  in the button table `D_8007781C`): `calls_of` reaches the button
  dispatcher `0x80072E4C` through the screen table `D_80077944`, where its
  call `0x80072F0C` does not read `$v0` afterwards, but the table pointer
  it holds in `$a2` is still live at that `jalr`, whose targets are not
  known. Needs the targets of `0x80072F0C`: the handlers of every button
  table a caller of `0x80072E4C` can pass (0, `D_80078884`, an entry of
  `D_80077944`), with a stride for the (mask, handler) records: RA53.
- Pin `0x800239EC` and run the post-pin set: done, see below.

### Accepted (2026-12-12)

`DecompMain800239EC` pinned with `thunk_gen.py accept` on the owner's
decision, credit 120 from the checks; on by default in Modernized.
Post-pin runs, defaults only: DEMO0..2 in their recorded digests; race,
menus, ending, ending2, ARENA, cards and pause finished; 0 declined,
0 dropped; `800239EC` 114,825 calls. `RA_RESUME_FORCE=1` (DEMO0..2,
ending2, menus): digests kept, every call forced and resumed at both
points (77,265), 0 dropped.

## RA53 - Button handler tables (RA52 follow-up)

Status: Done (2026-12-13). User accepted.

Menus `0x800624C4` (the EQUIPMENT screen's Cross handler) was the last body
RA52 left refused: `calls_of` reached the button dispatcher `0x80072E4C`,
whose call `0x80072F0C` holds the table pointer in `$a2` and whose targets
were not known.

### Change

- `decomp_asm.KEY_TABLES`: a function that walks a table of (key, handler)
  pairs ending in a zero key and calls the handlers. Declared for the
  dispatcher's two calls: `0x80072F0C` (the table in `$a2`; its loops stop
  at a zero key at `0x80072EA8` and `0x80072F20`) and `0x80072FB0` (`$a3`,
  `0x80072FC4`); 8-byte pairs, handler at +4.
- `jalr_targets` for such a call (`_key_targets`): the handlers of every
  table the function's callers can pass, read from the table's start a
  pair at a time up to its zero key. A caller's argument is null, a table
  address (`addiu %lo`), or an entry of a table of table addresses (an
  indexed load from it: every word of that table). Required: the function
  is called only by `jal`; every handler is listed code; each table ends
  inside its object; no store names an address inside a table or a table
  of tables, and their addresses are held or taken only where these calls
  get them. Assumed: those registers are not written through.

```mermaid
flowchart LR
  A["0x80060480: lw $a2, D_80077944[screen]"] --> D["dispatcher 0x80072E4C"]
  B["0x800763B0: $a2 = D_80078884"] --> D
  C["0x800759AC / 0x80075B54: $a2 = 0"] --> D
  D -->|"pairs up to the zero key"| E["jalr 0x80072F0C: 46 handlers"]
  E --> F["0x800624C4 (table D_8007781C, Cross)"]
```

- `calls_of(0x800624C4)` is then the one call `0x80072F0C`, where `$v0`
  is written before it is read; `thunk_gen.py report` 53 -> 54 of 80
  (only `0x800624C4` changes). Wired opt-in as `DecompMenus800624C4`.
- Its C writes the three refresh calls (`func_80065A10`, `func_80063DBC`,
  `func_80067D50`, each a thread hazard) on two paths to the same call
  sites: six resume points over three sites. The runtime already resumes
  by the point the record names; `thunk_gen.py transform` now compares its
  points with the analysis's plan instead of with the sites.
- `menu_tour.py --route equip`: a career's EQUIPMENT screen, where each
  Cross runs `0x800624C4`: ARMOR levels 2 and 3 bought (the cash runs
  out), ARMOR and ENGINE level 4 refused, CANCEL (ARMOR level 1 and the
  cash come back), ARMOR level 2 again, MAIN back to the panel. No other
  route reaches it (coverage: 0 calls).

### Results

| Run | Result |
| --- | --- |
| `RA_NATIVE_CHECK=1` (equip, menus) | 7 / 7 checked and matched (equip), 6 of them across a thread switch; menus does not reach it |
| `RA_NATIVE_CHECK_FAULT=1` / `=3` (equip) | 7 / 7 and 7 / 7 diverged (caught) |
| all ports, the first 4,096 calls of each then every 50th (DEMO0, equip) | 570,042 checks over up to 44 ports, 0 diverged, 0 abandoned, 0 skipped; DEMO0 in its recorded digest |
| `RA_RESUME_FORCE=1` (equip, DEMO0..2) | the refresh calls switch threads in every call: 6 real resumes at each of the three sites, 0 declined; DEMO0..2 in their recorded digests, `800239EC` forced and resumed in every call |
| checks off (DEMO0..2, race, menus, ending, ending2, ARENA, cards, pause, equip) | DEMO0..2 in their recorded digests; every route finished; 0 declined, 0 dropped; equip's steps as planned (cash back after CANCEL, MAIN to the panel) |

Credit from the checks: 83 cycles (weighted `self_avg`, 7 samples). Tool
tests 61 (three new: a key table, its refusals, the button handler
itself). Host tests 5 / 5.

### Open

- Pin `0x800624C4` and run the post-pin set: done, see below.

### Accepted (2026-12-12)

`DecompMenus800624C4` pinned with `thunk_gen.py accept` on the owner's
decision, credit 83 from the checks; on by default in Modernized.
Post-pin runs, defaults only: DEMO0..2 in their recorded digests; race,
menus, ending, ending2, ARENA, cards, pause and equip finished; 0 declined,
0 dropped. `RA_RESUME_FORCE=1` (DEMO0..2, ending2, menus, equip): digests
kept, every resume site of every port came back, 0 declined;
`800624C4` 6 real resumes at each of its three sites.

## RA54 - Race spawn descriptors: $v0 of their init functions (RA53 follow-up)

Status: Done (2026-12-13). User accepted.

`thunk_gen.py report` after RA53: 54 of 80 wired; of the 26 refused, 12
have no modeled memory (decomp side), and the largest group the tools can
take is three race bodies refused only for `$v0` at their return
(`0x80060938`, `0x80061E54`, `0x800622F4`).

Acceptance: `0x80061E54` and `0x800622F4` accepted by the tool through a
sound model of the table that holds them, with every rule of AGENTS.md for
decomp body ports met.

### Findings

- `0x80060938` has no reference in the listings and no call in any
  coverage run: nothing to gain.
- `0x80061E54` and `0x800622F4` are init functions of the race spawn
  descriptors (field +4 of types 1 and 5). Types 0-9 index ten 0x14-byte
  records from `D_8008659C`; types 10-36 index 12-byte records from
  `D_800865E4`, which is type 0's place in that layout, so type 10's record
  is at `0x8008665C` (its first 8 bytes are the last 8 of type 9's).
  Each record has an init function at +4 and an update function at +8
  (type 1's is `0x80062078`, the wired `DecompFxPartsUpdate`).
- The listing writes the function words as two `.short` lines each, so
  the tools did not see the addresses at all (the `$v0` check refused the
  two, which was safe, but the other analyses took them for functions
  whose address is never taken).
- The setter `0x80061384` calls field +4 at once (`jalr 0x80061490`, its
  last call: the init function's `$v0` is the setter's result, and its
  only caller `0x80061210` writes `$v0` at `0x8006134C`) and stores field
  +8 into the object `func_80027144` allocates (`sw` at `0x80061434`).
- The listing's `dlabel D_800865E4` splits type 3's record; type 5's is
  read through `D_8008659C` across the split.
- Found on the way: `v0_dead_after_calls` took `$v0` as dead at a
  caller's return, so a call whose `$v0` the caller returns as its own
  result was not followed to the caller's callers. No accepted body
  depended on it (report unchanged by the fix).

### Change

- `decomp_asm.short_words`: a word written as two `.short` lines (low half
  at a word-aligned address). `Program._scan` records a function held this
  way, `word_at` reads it, and `thunk_gen.data_words` lists it.
- `calls_of`: only word loads and stores (`lwl` / `lw` / `lwr`, `swl` /
  `sw` / `swr`) move an address; a byte or halfword cannot hold one.
- Offsets into an object are exact, unknown, or a class modulo m: a
  pointer plus an index that is a multiple of m keeps its offset modulo m.
  The factor comes from the index's definitions (constants, shifts, and
  additions or subtractions of one value defined once per call); a base
  and its index are paired branch by branch (the index's definitions on
  the paths from the base's), since the setter takes `D_8008659C` with
  20 x type on one branch and `D_800865E4` with 12 x type on the other. A
  load through field +8 then does not read what field +4 holds.
- `OBJECTS`: data objects the `dlabel`s split, by the label code forms
  pointers from (`D_8008659C` -> its ten records, `D_800865E4` -> types
  10-36, the label before its object). An address inside two declared
  objects (the 8 shared bytes) is held in both. A test checks the shape:
  every record has functions at +4 and +8, and the word past the last does
  not.
- `v0_dead_after_calls`: where the call's `$v0` can reach the caller's own
  return (liveness with `$v0` live there), the caller's callers are asked
  the same way; `thunk_gen.v0_dead` asks every program that can call that
  caller (a race caller of a main function included). A function nothing
  names has no reader.
- Report 54 -> 56 of 80 (only `0x80061E54` and `0x800622F4` changed).
  Tool tests 68 (four new: the tail case, a record field, offset classes,
  the descriptor shape).
- Wired opt-in: `DecompRace80061E54` (5 call sites, not resumable) and
  `DecompRace800622F4` (pure).

### Results

| Run | Result |
| --- | --- |
| both, `RA_NATIVE_CHECK=1` (DEMO0..2, scripted race) | `80061E54` 306 / 306 matched, `800622F4` 732 / 732; demo digests kept; self_avg 323 and 600 |
| fault controls 1 and 3 (DEMO0) | every check diverged (98 / 98, 238 / 238) |
| `all` plus both, `RA_NATIVE_CHECK=50` (DEMO0, scripted race) | 44 ports, 257,739 checks, 0 diverged, 0 abandoned; DEMO0 digest kept. The two were not reached: their caller `80061210` (420 calls) is inside the first 4096 checked calls, and a port being recorded runs its callees as the originals |
| `all` plus both, `RA_RESUME_FORCE=1` (DEMO0..2) | digests kept, 0 declined, 0 dropped; the two run inside the native `80061210` (252 and 459 calls) |
| `all` plus both, checks off (DEMO0..2, scripted race, menus, ending, ending2, ARENA, cards, pause, equip) | digests kept; every route finished; 0 declined, 0 dropped |

### Accepted (2026-12-13)

`DecompRace80061E54` and `DecompRace800622F4` pinned with `thunk_gen.py
accept` on the owner's decision, credits 323 and 600 from the checks; on by
default in Modernized. Post-pin runs, defaults only: DEMO0..2 in their
recorded digests; scripted race, menus, ending, ending2, ARENA, cards,
pause and equip finished; 0 declined, 0 dropped (the two ran 380 and 947
times). `RA_RESUME_FORCE=1` (DEMO0..2, ending2, menus, equip, scripted
race): digests kept, every forced resume of every port came back, 0
declined.

## RA55 - Stack-argument callees in resumable bodies (RA54 follow-up)

Status: Done (2026-12-13). User accepted.

`thunk_gen.py report` after RA54: 56 of 80 wired. Two bodies the tools
could otherwise take were refused with "a callee with stack arguments
(they would share the record's frame)": menus `0x80063B04` and
`0x800765B0`.

Acceptance: a resumable body whose callees take stack arguments wired
with its resume record placed clear of them, and every rule of AGENTS.md
for decomp body ports met.

### Findings

- A callee's arguments past `$a3` go to the caller's lowered `$sp` +
  0x10 on (o32). The thunk writes them there (`ra_dbody_stack_arg`) after
  `ra_dbody_rsave` has written the resume record, so a record starting at
  `$sp` + 0x10 or below would be overwritten by the arguments of the very
  call it is meant to survive. That was the reason for the refusal; the
  record only has to start above the largest such area.
- Menus `0x80063B04` is the menu block's slot animation: it turns a slot's
  models one step per frame and waits a frame between steps (its
  `func_80067D50` switches guest threads). It calls `func_80021248` with
  seven arguments (three at `$sp` + 0x10 .. 0x18). Its five call sites are
  all resume points; the record is 56 bytes, frame 0x60.
- Menus `0x800765B0` also calls a callee with stack arguments, but its own
  code writes a caller-frame record (`psx_frame_record`), which the next
  check refuses. It is not taken here.
- Found on the way: the sampled check of all ports on DEMO0 reported 595
  divergences of race `0x80060CE0` (accepted in RA47), every one an
  "extra call" to `0x8001B5B0`. The framework's override table holds 128
  entries, and a check run with every port registers one per port, per
  resume site and per recorded callee. RA55's port, five resume sites and
  two callees took it past 128; callee recorders register last, so the last
  one (`main_8001B5B0`) was refused without a log line and its calls were
  not recorded. The RA54 runs were just under the limit (no recorder
  missing). Normal play and the checks on one port register far fewer.

### Change

- `thunk_gen.Analysis._resumable`: the stack-argument refusal is gone; the
  record offset is the largest of the earlier one (0, or 16 when a
  switching callee writes its home area) and `0x10 + 4 * (params - 4)` over
  every call site whose callee takes more than four arguments. The frame
  check that follows uses that offset.
- Report 56 -> 57 of 80 (only `0x80063B04` changed; `0x800765B0` now names
  its frame record). Tool tests 69 (one new: the record above the stack
  arguments, at `$sp` + 0x1C, and inside the frame).
- Framework patch (8): `FO_MAX_OVERRIDES` 128 -> 256. `callrec.c` logs a
  callee recorder the framework refuses and reports "n of m callee recorders
  registered".
- Wired opt-in: `DecompMenus80063B04` (resume points at `0x80063C88`,
  `0x80063CB4`, `0x80063CFC`, `0x80063D44`, `0x80063D68`; record at `$sp`
  + 0x1C).

### Results

| Run | Result |
| --- | --- |
| `RA_NATIVE_CHECK=1` (menus, ending, DEMO0) | 7 / 7 checked and matched, all 7 across a guest thread switch; DEMO0 in its recorded digest |
| `RA_NATIVE_CHECK_FAULT=1` / `=3` (menus) | 5 / 5 and 5 / 5 diverged (caught) |
| all ports, the first 4,096 calls of each then every 50th (DEMO0, scripted race), after the patch | every callee recorder registered; DEMO0: 45 ports, 257,754 checks, `80063B04` 1 / 1; race: 44 ports, 386,110 checks; 0 diverged, 0 abandoned, 0 skipped; DEMO0 in its recorded digest |
| `RA_RESUME_FORCE=1` (menus, ending, DEMO0..2) | per call: one real resume at `0x80063C88` and `0x80063CB4`, 16 at the frame wait `0x80063D68`, 16 forced and resumed at `0x80063D44`; 0 declined; `0x80063CFC` not reached by any route; DEMO0..2 in their recorded digests |
| checks off (DEMO0..2, scripted race, menus, ending, ending2, ARENA, cards, pause, equip) | DEMO0..2 in their recorded digests; every route finished; 0 declined, 0 dropped |

Credit from the checks: 922 cycles (weighted `self_avg`, 7 samples). Tool
tests 69, host tests 5 / 5.

### Accepted (2026-12-13)

`DecompMenus80063B04` pinned with `thunk_gen.py accept` on the owner's
decision, credit 922 from the checks; on by default in Modernized.
Post-pin runs, defaults only: DEMO0..2 in their recorded digests; scripted
race, menus, ending, ending2, ARENA, cards, pause and equip finished; 0
declined, 0 dropped. `RA_RESUME_FORCE=1` (DEMO0..2, ending, ending2, menus,
equip, scripted race): digests kept, every forced resume of every port came
back, 0 declined; `80063B04` per call as in the checked runs (16 forced at
`0x80063D44`, real resumes at the other reached sites).

## RA56 - Caller-frame records in resumable bodies (RA55 follow-up)

Status: Done (2026-12-14). User accepted.

`thunk_gen.py report` after RA55: 57 of 80 wired. Two bodies were refused
with "a frame record (it would share the record's frame)": main
`0x80021CBC` and menus `0x800765B0`.

Acceptance: a resumable body that carves caller-frame records wired with
its resume record placed clear of them, and every rule of AGENTS.md for
decomp body ports met.

### Findings

- A caller-frame record (`psx_frame_record(site, size, align)`) is the
  original's own bytes at the lowered `$sp` plus the offset of the
  `addiu rt, $sp, offset` at `site`; the runtime reads that resident
  instruction. The tool can read the same instruction from the listing, so
  it knows where each record lies and can start the resume record above
  it, as RA55 does for stack arguments.
- Main `0x80021CBC` clears the draw buffer's ordering table (ClearOTagR)
  and writes its draw area and offset primitives (SetDrawArea,
  SetDrawOffset). Its records: `rect` at `$sp` + 0x10 (8 bytes) and `ofs`
  at `$sp` + 0x18 (4 bytes), so the resume record goes to `$sp` + 0x1C
  (32 bytes, frame 0x40). Its ClearOTagR call is the resume point. It runs
  about once per frame (64,880 calls in the RA15 coverage report). On a
  third path (`clip` set and out of range) it makes only the ClearOTagR
  call.
- Menus `0x800765B0` (the memory card screen's periodic animation) is past
  this refusal but meets the next one: its callee `0x80076404` reads `$a2`,
  which reaches the call with a different value on each path, so the thunk
  cannot reproduce it. Not taken here.

### Change

- `thunk_gen.Analysis._resumable`: for each `psx_frame_record` in the
  body, the instruction at its site must be an `addiu` from `$sp` (else
  refused with the site); a record below `$sp` + 0x10 (the callees' home
  area) is refused; the record offset is at least the end of every frame
  record, rounded up to a word, alongside the RA55 stack-argument areas.
- Report 57 -> 58 of 80 (only `0x80021CBC` and the reason given for
  `0x800765B0` changed). Tool tests 70 (one new: the record above the two
  frame records, at `$sp` + 0x1C, inside the frame).
- Wired opt-in: `DecompMain80021CBC` (resume point at `0x80021D08`,
  record at `$sp` + 0x1C).

### Results

| Run | Result |
| --- | --- |
| `RA_NATIVE_CHECK=1` (DEMO0, menus, ending, scripted race) | 47,185 / 47,185 checked and matched (9,956, 21,718, 7,692, 7,819); none switched threads; DEMO0 in its recorded digest |
| `RA_NATIVE_CHECK_FAULT=1` / `=3` (DEMO0) | 9,958 / 9,958 and 9,937 / 9,952 diverged (caught); the 15 left by mode 3 took the path with only the ClearOTagR call, and mode 3 needs two guest calls |
| all ports, the first 4,096 calls of each then every 50th (DEMO0, scripted race) | every callee recorder registered; DEMO0: 46 ports, 261,213 checks, `80021CBC` 4,213 / 4,213; race: 41 ports, 383,987 checks, `80021CBC` 4,135 / 4,135; 0 diverged, 0 abandoned, 0 skipped; DEMO0 in its recorded digest |
| `RA_RESUME_FORCE=1` (DEMO0..2, menus, ending, scripted race) | 74,976 calls, every one forced at `0x80021D08` and resumed; 0 declined; DEMO0..2 in their recorded digests |
| `all` plus `80021CBC`, checks off (DEMO0..2, scripted race, menus, ending, ending2, ARENA, cards, pause, equip) | 150,848 calls; DEMO0..2 in their recorded digests; every route finished; 0 declined, 0 dropped |

Credit from the checks: 157 cycles (weighted `self_avg`). Tool tests 70,
host tests 5 / 5.

### Accepted (2026-12-14)

`DecompMain80021CBC` pinned with `thunk_gen.py accept` on the owner's
decision, credit 157 from the checks; on by default in Modernized. Menus
`0x800765B0` was taken by RA57. Post-pin runs, with RA57's pin, defaults
only: DEMO0..2 in their recorded digests; scripted race, menus, ending,
ending2, ARENA, cards, pause and equip finished; 0 declined, 0 dropped;
`80021CBC` handled every call (1,956 to 21,704 per route).
`RA_RESUME_FORCE=1` (DEMO0..2, ending2, menus, ending, equip, cards,
scripted race): digests kept, every forced resume of every port came back
(824,794), 0 declined.

## RA57 - Constant print formats on joined paths (RA56 follow-up)

Status: Done (2026-12-14). User accepted.

`thunk_gen.py report` after RA56: menus `0x800765B0` refused with
"0x800769F4 -> 0x80076404: $a2 is read by the callee but not reproducible
(differs by path)". The decomp has grown since RA56: 59 of 82 bodies before
this job.

Acceptance: `0x800765B0` wired with every register its callees read
reproducible or shown unread, and every rule of AGENTS.md for decomp body
ports met.

### Findings

- `0x80076404` sets `$a2` before each of its own calls; the read comes from
  its callee `0x80075E18`, which loads the card icons: LoadImage (main
  `0x8003418C`) is called in its loop with whatever `$a2` the previous
  call left.
- LoadImage reads only its RECT and data pointers. Its RECT check
  (`0x80033F34`) prints through the libgpu print pointer `D_8004E838`
  (whose only listed value is printf, `0x80028B60`) when the debug level
  `D_8004E83E` is 1 or 2. The format is "%s:bad RECT" on one path and
  "%s:" on the other; both consume one argument, so the print reads `$a0`
  and `$a1` only.
- The RA46 printf model already narrows a call with a constant format, but
  only when `$a0` is set in straight-line code before the call; here the
  two paths join just before the `jalr`, so the tool assumed all four
  argument registers.
- The debug level is 0 in the data and only SetGraphDebug (`0x80033CA0`,
  never called) writes it, so the print does not run in this game at all;
  the change does not rely on that.
- `0x800765B0` runs in a busy loop on the memory card screen, about 2,700
  calls a frame (5.3 million on `menu_tour.py --route cards`). Every
  10,000th call recolours the lists and calls the redraw `0x80074154`,
  which switches guest threads (a real resume every time); when the
  selection pulse flag is set it also calls `0x80075674` with three stack
  arguments; every 40,000th call it calls `0x80076404`. Its phase table is
  a caller-frame record at `$sp` + 0x20 (RA56), so the resume record is at
  `$sp` + 0x2C.

### Change

- `decomp_asm.Program.format_count`: the printf narrowing (direct calls
  and calls through a pointer) accepts `$a0` set on several paths when
  every path ends in an `addiu %lo` of a listed string whose base is the
  `lui %hi` of the same label; it takes the most conversions of those
  formats. Otherwise unchanged (a0_const first; a delay slot that sets
  `$a0` stays a0_const's case).
- Report 59 -> 60 of 82 (only `0x800765B0` changed; race `0x80060938`
  stays refused for its `$v0`, the defining instruction the message names
  varies from run to run). Tool tests 72
  (two new: joined formats with one unknown path; the libgpu RECT check,
  LoadImage and `0x80076404` reading only their real arguments).
- Wired opt-in: `DecompMenus800765B0` (resume points at `0x80076974`,
  `0x800769D0`, `0x800769F4`; record of 20 bytes at `$sp` + 0x2C).

### Results

Checking every call of the full card route would take about two hours per
run (about 1 ms per check, 5.3 million calls), so the every-call runs use a
shortened card route (the card grid, one cursor move, then out; a scratch
wrapper over `menu_tour.py`'s cards route), plus the menus tour.

| Run | Result |
| --- | --- |
| `RA_NATIVE_CHECK=1` (short card route twice, the second staying 300 frames after the move; menus tour) | 2,222,853 / 2,222,853 checked and matched (704,263, 1,484,259, 34,331); 221 checks across a guest thread switch, all matched |
| `RA_NATIVE_CHECK_FAULT=1` / `=3` (short card route) | 724,259 / 724,259 and 17 / 17 diverged (caught); mode 3 needs two guest calls, which only the every-40,000th calls make |
| all ports, the first 4,096 calls of each then every 50th (full card route, DEMO0) | every callee recorder registered; cards: 19 ports, 562,548 checks, `800765B0` 108,215 / 108,215 including all 969 calls that reach a callee (318 through the stack-argument call); DEMO0: 45 ports, 256,743 checks; 0 diverged, 0 abandoned, 0 skipped; DEMO0 in its recorded digest |
| `RA_RESUME_FORCE=1` (full card route, DEMO0) | cards: 459 forced resumes (327 at `0x8007697C`, 132 at `0x800769FC`) all came back, 531 real resumes after the redraw's thread switch; 0 declined; DEMO0: 53,510 forced, all came back, in its recorded digest |
| `all` plus `800765B0`, checks off (DEMO0..2, scripted race, cards, menus, ending, ending2, ARENA, pause, equip) | 5,310,000 calls (cards and menus); DEMO0..2 in their recorded digests; every route finished; 0 declined, 0 dropped |

With every call checked the selection pulse flag was never set when a
10,000th call came (the checks charge the original's cycles, which changes
how many calls fall in a frame); the sampled run covered that path (318
calls, all checked). Credit from the checks: 42 cycles (weighted
`self_avg`). Host tests 5 / 5.

### Accepted (2026-12-14)

`DecompMenus800765B0` pinned with `thunk_gen.py accept` on the owner's
decision, credit 42 from the checks; on by default in Modernized. Post-pin
runs, with RA56's pin, defaults only: DEMO0..2 in their recorded digests;
scripted race, menus, ending, ending2, ARENA, cards, pause and equip
finished; 0 declined, 0 dropped; `800765B0` ran 3,884,227 times on the card
route and 94,297 on the menus tour, every call returned but those the
redraw's thread switch resumed (388 and 9). `RA_RESUME_FORCE=1` (DEMO0..2,
ending2, menus, ending, equip, cards, scripted race): digests kept, every
forced resume came back, 0 declined; `800765B0` 292 forced at `0x8007697C`
and 113 at `0x800769FC`.

## RA58 - A call after `else` read as a declaration (RA57 follow-up)

Status: Done (2026-12-15). User accepted.

`thunk_gen.py report` after RA57: 60 of 82. Menus `0x800710F0` was
refused with "func_800194C8_guest: unsupported prototype", although the
body declares that callee as `void func_800194C8_guest(int x, int y,
psx_u32 s)`.

Acceptance: `0x800710F0` wired with every callee prototype read from its
real declaration, and every rule of AGENTS.md for decomp body ports met.

### Findings

- The body ends an `if` with `else\n    func_800194C8_guest(0x28, 0x6A,
  ADDR_D_8005FB78);`. The tool's declaration pattern (a type, a callee name,
  a parameter list, `;`) matches that call statement too, with "else" as
  the type and the call's arguments as parameters; being later in the file
  it replaced the real declaration.
- Menus `0x800710F0` draws one frame of the title menu's hidden car display
  (its loop is `0x80070D1C`, entered from the title menu's `0x8006CAC4` when
  `func_8006C994(pad, 9)` returns 2: hold L2 + R1 and press Triangle,
  Triangle, Up, Up, Left, Right, Down, Down, Cross, Cross, the code at
  MENUS `D_800785BC`). The screen shows a car name with "Press X to
  Display Car" and "To exit press Triangle"; Left / Right step the name
  (each step redraws through `0x800710F0`), Triangle leaves. No coverage
  scenario reached it; a scratch route over `menu_tour.py` does.
- Each call ends with `func_80022050` (draws the frame) and
  `func_80022220(1)` (waits for the next one); both switch guest threads, so
  every call has two real resumes (the calls at `0x8007128C` and
  `0x80071294`).
  The record is 16 bytes at `$sp` + 0x14, above the outgoing stack argument
  of `func_800195B4`.
- Found on the way: pressing Cross on that screen (load and show the car,
  `0x800712B4`) stops the game thread in the heap allocator `0x80012704`,
  in Vanilla as well, so it is not caused by any port. The pad ring keeps
  filling but is no longer read; the allocator's free-list walk is at a
  null link. The heap list is sound when the screen opens (two free blocks
  in a ring). The view branch of `0x800710F0` (view active) is therefore
  not reached in these runs; nor is the caption chosen by `D_80056470`
  (`0x800711B8`), which the title menu leaves at 0.

### Change

- `thunk_gen.Body`: a declaration match whose type begins with a statement
  keyword (`else`, `return`, `do`, `case`, `goto`, `default`) is skipped.
- Report 60 -> 61 of 82 (only `0x800710F0` changed). Tool tests 73 (one
  new: the body's `func_800194C8_guest` prototype is the declared void one
  with three known parameters, and the body is accepted).
- Wired opt-in: `DecompMenus800710F0` (resume points at `0x80071100`,
  `0x80071168`, `0x8007118C`, `0x800711B0`, `0x800711CC`, `0x80071234`,
  `0x8007125C`, `0x80071278`, `0x8007128C`, `0x80071294`; record of 16
  bytes at `$sp` + 0x14).

### Results

The car route (scratch, over `menu_tour.py`): enter the code on the title
screen, step the car name Right then Left (20 or 40 presses each), leave
with Triangle.

| Run | Result |
| --- | --- |
| `RA_NATIVE_CHECK=1` (car route, 40 steps each way) | 81 / 81 checked and matched, all 81 across a guest thread switch; 891 callee calls recorded |
| `RA_NATIVE_CHECK_FAULT=1` / `=3` (car route) | 81 / 81 and 81 / 81 diverged (caught) |
| all ports, the first 4,096 calls of each then every 50th (car route, DEMO0) | car: 14 ports, 452,927 checks, `800710F0` 41 / 41; DEMO0: 46 ports, 261,591 checks; 0 diverged, 0 abandoned, 0 skipped; DEMO0 in its recorded digest |
| `RA_RESUME_FORCE=1` (car route, DEMO0) | car: per call four forced resumes on the caption path (the calls at `0x80071100`, `0x80071168`, `0x8007118C`, `0x800711CC`) all came back, and two real resumes; 7,300 forced in all, all came back; DEMO0: 63,503 forced, all came back, in its recorded digest; 0 declined, 0 dropped |
| `all` plus `800710F0`, checks off (DEMO0..2, scripted race, menus, ending, ending2, ARENA, cards, pause, equip, car route) | 41 calls (car route); DEMO0..2 in their recorded digests; every route finished; 0 declined, 0 dropped |

Credit from the checks: 87 cycles (`self_avg`, 81 samples). Tool tests 73,
host tests 5 / 5.

### Accepted (2026-12-15)

`DecompMenus800710F0` pinned with `thunk_gen.py accept` on the owner's
decision, credit 87 from the checks; on by default in Modernized. Post-pin
runs, defaults only: DEMO0..2 in their recorded digests; scripted race,
menus, ending, ending2, ARENA, cards, pause, equip and the car route
finished; 0 declined, 0 dropped; `800710F0` ran its 41 calls on the car
route. `RA_RESUME_FORCE=1` (DEMO0..2, ending2, menus, ending, equip, cards,
scripted race, car route): digests kept, every forced resume came back
(582,177), 0 declined; `800710F0` 41 forced at each of its four
caption-path calls. The Cross stall on the car display: RA59 (the
original game's own buffer overrun).

## RA60 - A switching call in a for loop's first clause (RA58 follow-up)

Status: Done (2026-12-15). User accepted.

`thunk_gen.py report` after RA58, with the decomp's newer bodies: 67 of 90.
Menus `0x8006C590` was refused with "not resumable: a call to
func_80023224 in a condition": it ends with `for (r = func_80023224(); r <
7; r++) func_80031804(0);`, and the resume transform treated all three
clauses of a `for` as conditions.

Acceptance: `0x8006C590` wired with its call in the loop's first clause as
a resume point, and every rule of AGENTS.md for decomp body ports met.

### Findings

- The first clause of `for (I; C; S) B` runs once, before the first test
  of C, so a call there can resume as `{ I; } for (; C; S) B` would: the
  call and its resume label go in a block before the loop, and the loop
  keeps its condition and step. A call in C or S still runs on every pass
  and stays refused.
- Menus `0x8006C590` draws one frame of a character's story page (the
  driver's story scrolls up; six pages, one per driver, in MENUS
  `D_800782F0` / `D_80078308` / `D_80078320`). Its caller `0x8006C2C8`
  calls it every frame until the text has gone or Cross / Start is pressed.
  `func_80022050` (draws the frame) and `func_80022220(1)` (waits for the
  next one) switch guest threads, so every call has two real resumes; the
  first-clause call `func_80023224` does not switch in practice.
- The page is opened by Cross on the CHARACTERS screen when its cursor
  (MENUS `D_80054AB4`) is 0x10 (`0x80061B18`), and the screen then shows a
  STORY item beside SELECT and MAIN. No code in the shipped game sets the
  cursor to 0x10: the screen opens at 0x12 (`0x8006747C`), the direction
  handlers (`0x800615F8`, `0x800616A8`, `0x800618A8`, `0x80061764`) move it
  among 0x11 .. 0x15 (0x13 .. 0x15 are the experience rows, once a driver
  is chosen) and only ever move it away from 0x10, and nothing else writes
  it. The page is a cut feature,
  so no coverage scenario reaches it; the checks use a scratch route that
  starts a career, selects the first driver, writes 0x10 to the cursor
  through the debug server and presses Cross. Everything after the write is
  the game's own code.

### Change

- `resume_xform.py`: the parser marks a `for`'s first clause as `init`;
  `plan` takes a switching call there like one in an expression statement
  (one call, at most a plain assignment to a variable beside it); its
  liveness is what is live at the loop's head; `rewrite` emits
  `{ save; [tmp =] call; ra_resume_n: [x = tmp;] } for (; C; S) B`.
  `thunk_gen`'s C call anchors treat the first clause as always run, as
  before for statements.
- Report 67 -> 68 of 90 (only `0x8006C590` changed). Tool tests 75 (two
  new: a first-clause call with an assignment and a bare one, with calls
  in the condition and the step still refused; `0x8006C590`'s analysis with
  `func_80023224` as a first-clause resume point).
- Wired opt-in: `DecompMenus8006C590` (resume points at `0x8006C5B0`,
  `0x8006C66C`, `0x8006C704`, `0x8006C70C`, `0x8006C734`; record of 28
  bytes at `$sp` + 0).

### Results

| Run | Result |
| --- | --- |
| `RA_NATIVE_CHECK=1` (story route, the page opened twice) | 565 / 565 checked and matched, all 565 across a guest thread switch; 9,157 callee calls recorded |
| `RA_NATIVE_CHECK_FAULT=1` / `=3` (story route) | 584 / 584 and 576 / 576 diverged (caught) |
| all ports, the first 4,096 calls of each then every 50th (story route, DEMO0) | every callee recorder registered; story: 18 ports, 297,046 checks, `8006C590` 288 / 288; DEMO0: 46 ports, 261,843 checks; 0 diverged, 0 abandoned, 0 skipped; DEMO0 in its recorded digest |
| `RA_RESUME_FORCE=1` (story route, DEMO0) | story: per call three forced resumes (the calls at `0x8006C5B0`, `0x8006C66C` per line drawn, and the first-clause call at `0x8006C70C`) all came back, and two real resumes; 81,796 forced in all, all came back; DEMO0: 63,523 forced, all came back, in its recorded digest; 0 declined, 0 dropped |
| `all` plus `8006C590`, checks off (DEMO0..2, scripted race, menus, ending, ending2, ARENA, cards, pause, equip, car and story routes) | DEMO0..2 in their recorded digests; every run finished; 0 declined, 0 dropped; `8006C590` ran 297 calls on the story route (two real resumes each) and none elsewhere |

Credit from the checks: 317 cycles (`self_avg`, 565 samples). Tool tests
75, host tests 5 / 5.

### Accepted (2026-12-15)

`DecompMenus8006C590` pinned with `thunk_gen.py accept` on the owner's
decision, credit 317 from the checks; on by default in Modernized. Post-pin
runs, defaults only: DEMO0..2 in their recorded digests; scripted race,
menus, ending, ending2, ARENA, cards, pause, equip, car and story routes
finished; 0 declined, 0 dropped; `8006C590` ran its 294 calls on the story
route and none elsewhere. `RA_RESUME_FORCE=1` (DEMO0..2, ending2, menus,
ending, equip, cards, scripted race, car and story routes): digests kept,
every forced resume came back (655,217), 0 declined; `8006C590` 281 forced
at each of its two once-per-call sites and 2,014 at the per-line call.

### Open

- Optional Modernized change: let Left / Right reach the STORY item, so the
  six driver stories can be read in play.

## RA62 - Bodies new in the decomp since RA60 (RA60 follow-up)

Status: Done (2026-12-16). User accepted.

`thunk_gen.py report` after RA60: 68 of 90 can be wired, 54 were. Of the
14 accepted but not wired, main `0x8001A394` and race `0x8006F100` have no
caller (RA47) and race `0x8007DAF4` no track that loads it; the other seven
are new in the decomp (B204, 2026-12-14, and B205, 2026-12-15): race
`0x80065588` and six callee access models that B205 wrote for its race
`0x80064584` pilot.

Acceptance: the seven wired, and every rule of AGENTS.md for decomp body
ports met.

### Findings

| Body | What it does | Reach |
| --- | --- | --- |
| race `0x80065588` | applies a driver set-up record to a slot's car (colour, flags, both weapon records through `0x80081DA0`, the local player's sound range); resumable, resume points at its two `0x80081DA0` calls | every race start, 6 calls in a race |
| main `0x8001AC00` | walks a model bank's primitive groups and colours each through `0x8001B0EC` | race and ARENA, 9 to 462 calls |
| main `0x8001B0EC` | writes up to four RGB triples into one primitive (leaf) | through `0x8001AC00` |
| main `0x8001B5B0` | links a primitive into the ordering table at a scaled depth (leaf) | menus and race, thousands a run |
| race `0x8007F0D0` | switches the ordering-table mode (two bases) through `0x8001B588` | tens of thousands a run |
| race `0x80067AC8` | one step of a 7-byte sine oscillator (`rsin`) | race and menus |
| race `0x80060074` | sets the colour of a light primitive pair and links both | see below |

- Race `0x80060074` is called only by the update functions of the timed
  car effects, spawn types 23 (`0x800640F4`) and 26 (`0x80064880`), 210
  frames each, and only while the camera (`D_800999F0`) is in mode 0 (the
  in-car view, Select during a race) and follows the affected car;
  otherwise the effect only plays its sound. No coverage scenario uses
  that view. Scratch route `light_view.py`: the pause route's career race,
  Select until the camera byte is 0, then drive with nitro and weapons.
  The effect lands on the player's car in some runs and on others in
  others, by how the route's inputs fall: in the three checked runs it did
  (209 calls each), in the four checks-off runs it landed on other cars
  (also with only the default ports: not caused by these ports).
- None of the seven needs a framework or tool change.

### Change

- `decomp_calls.toml`: the seven listed, opt-in (`DecompMain8001AC00`,
  `DecompMain8001B0EC`, `DecompMain8001B5B0`, `DecompRace80060074`,
  `DecompRace80065588`, `DecompRace80067AC8`, `DecompRace8007F0D0`);
  `thunk_gen.py write`: 61 bodies wired, report 68 of 90 unchanged.

### Results

| Run | Result |
| --- | --- |
| the seven, `RA_NATIVE_CHECK=1` (DEMO0..2, scripted race, ARENA, menus) | DEMO0..2 in their recorded digests; every checked call matched: `8007F0D0` 68,981, `8001B5B0` 40,676, `80067AC8` 11,407, `8001AC00` 653, `80065588` 41; 0 diverged, 0 abandoned, 0 skipped; every callee recorder registered (the ones missing are ports themselves) |
| `8001B0EC`, `8001B5B0`, `8007F0D0` on their own (they ran inside `8001AC00` / `80060074` / `80060CE0` above) | `8007F0D0` 57,483, `8001B5B0` 36,169, `8001B0EC` 18,572, all matched; DEMO0..2 in their digests |
| `80060074`, `RA_NATIVE_CHECK=1` (camera route) | 209 / 209 matched |
| `RA_NATIVE_CHECK_FAULT=1` (the seven: race, DEMO1; the three on their own: race; `80060074`: camera route) | every checked call diverged (caught): 60,065 |
| `all` plus the seven, first 4,096 calls of each then every 50th (race, DEMO0, camera route) | 74 ports; race 391,042 and DEMO0 270,784 checks, 0 diverged; `80060074` 209 / 209; DEMO0 in its digest |
| `RA_RESUME_FORCE=1`, `all` plus the seven (race, DEMO0, DEMO1) | 236,392 forced resumes, all came back, 0 declined; `80065588` 6 forced at each of its two sites per run, all came back; DEMO0 / DEMO1 in their digests |
| `all` plus the seven, checks off (DEMO0..2, scripted race, ARENA, menus, ending, ending2, cards, pause, equip, car and story routes; camera route three times) | DEMO0..2 in their recorded digests; every run finished; 0 declined, 0 dropped; calls `8007F0D0` 171,825, `8001B5B0` 99,982, `80067AC8` 28,753, `8001B0EC` 26,968, `8001AC00` 940, `80065588` 81; `80060074` none (the effect fell on other cars) |

Credits from the checks (weighted `self_avg`): `8001AC00` 338, `8001B0EC`
83, `8001B5B0` 36, `80060074` 46, `80065588` 151, `80067AC8` 53,
`8007F0D0` 20. Tool tests 88, host tests 5 / 5.

### Accepted (2026-12-16)

The seven pinned with `thunk_gen.py accept` on the owner's decision, with
the credits above; on by default in Modernized (74 ports). Post-pin runs,
defaults only: DEMO0..2 in their recorded digests; scripted race, menus,
ending, ending2, ARENA, cards, pause, equip, car, story and camera routes
finished; 0 declined, 0 dropped in all 14 runs. The camera route reached
`80060074` this time with checks off (209 calls, all handled), which no
checks-off run had before. `RA_RESUME_FORCE=1` (DEMO0..2, ending2, menus,
ending, equip, cards, scripted race, car, story and camera routes): digests
kept, every forced resume came back (821,031), 0 declined; `80065588` 53
forced at each of its two resume points, all came back.

### Open

- Race `0x80064584` (B205's pilot, type 25's update) and main
  `0x800171F8` were refused: their call to `0x80067AC8` leaves `$a2` that
  the analysis said the callee reads. Taken in RA63.

## RA63 - A callee's argument count from the decomp's stub contracts (RA62 follow-up)

Status: Done (2026-12-16). User accepted.

`thunk_gen.py report` after RA62 refused main `0x800171F8` and race
`0x80064584` for the same reason: each calls race `0x80067AC8` (the sine
oscillator step) with a leftover `$a2` that cannot be reproduced, and the
analysis said the callee reads it.

Acceptance: the analysis says what `0x80067AC8` really reads, the two
bodies wired, and every rule of AGENTS.md for decomp body ports met.

### Findings

- `0x80067AC8` itself writes `$a2` (`mflo`) before reading it. The read
  comes from its call to `rsin` (main `0x80038EE4`, libgte), which the
  listing analysis follows into two fifth arms: after the four quadrant
  tests, `return a1` for a positive angle and `return -a2` for a negative
  one. Those arms are unreachable: the angle is reduced to 0..4095 by
  `sra` / `sll` 12 (with the +4095 adjust for a negative value, `0x80000000`
  included), so one quadrant test always holds.
- The decomp says the same in its reviewed stub contract
  `main-80038ee4-rsin` (`decomp/config/stub-contracts.json`, B205): one
  argument word, the fifth arms a `require` that never fails, qualified
  against rsin's original bytes (SHA-256 of 312 bytes, the CORDIC kernel
  `0x8003901C` included).
- The file has five contracts; all five hash to our listings' bytes. The
  other four (`ClearOTagR`, the DMA6 OT clear, `SetDrawArea`,
  `SetDrawOffset`) already read what their contracts say, so only rsin
  changes.

### Change

- `decomp_asm.py`: `Program.contract_args`. A function with a reviewed stub
  contract reads the contract's `stub.args` argument registers
  (`callee_live`), like a BIOS stub (RA46). A contract counts only when
  its image is among the program's units and the listing's bytes at its
  address hash to its `original_sha256`; otherwise the listing decides.
- Report 68 -> 70 of 90: main `0x800171F8` (a car's colour pulse: the
  pack header's colour, plus the oscillator's offset while the car's flag
  0x80000 is set) and race `0x80064584` (spawn type 25's update, the ring
  effect: fades the ring colour, pulses the camera car's light) accepted.
  Both listed in `decomp_calls.toml`, opt-in; `thunk_gen.py write`: 63
  bodies wired.
- Tests: `test_thunk_gen.py` `test_stub_contract_reads_its_arguments`
  (the contract narrows a synthetic function's reads; a hash mismatch or
  another image leaves the listing's) and
  `test_rsin_contract_lets_the_oscillator_callers_in` (rsin reads `$a0`,
  `0x80067AC8` `$a0` / `$a1`; both bodies accepted).

### Results

| Run | Result |
| --- | --- |
| the two, `RA_NATIVE_CHECK=1` (DEMO0..2, scripted race, ARENA, menus, camera route) | DEMO0..2 in their recorded digests; every checked call matched: `800171F8` 20,106, `80064584` 1,358; 0 diverged, 0 abandoned, 0 skipped; every callee recorder registered |
| `RA_NATIVE_CHECK_FAULT=1` (scripted race, camera route) | every checked call diverged (caught): 5,381 |
| `all` plus the two, first 4,096 calls of each then every 50th (race, DEMO0, camera route) | 76 ports; 1,141,592 checks, 0 diverged; `800171F8` 6,351 and `80064584` 1,125 checked, all matched; DEMO0 in its digest; the callees without a recorder are all ports |
| `RA_RESUME_FORCE=1`, `all` plus the two (race, DEMO1) | 170,529 forced resumes, all came back, 0 declined; DEMO1 in its digest |
| `all` plus the two, checks off (DEMO0..2, scripted race, ARENA, menus, ending, ending2, cards, pause, equip, car, story and camera routes) | DEMO0..2 in their recorded digests; every run finished; 0 declined, 0 dropped; calls `800171F8` 25,065, `80064584` 1,100 |

Credits from the checks (weighted `self_avg`): `800171F8` 70 (20,106
samples), `80064584` 98 (1,358). Tool tests 90, host tests 5 / 5.

### Accepted (2026-12-16)

The two pinned with `thunk_gen.py accept` on the owner's decision, credits
70 and 98; on by default in Modernized (76 ports). Post-pin runs, defaults
only: DEMO0..2 in their recorded digests; scripted race, menus, ending,
ending2, ARENA, cards, pause, equip, car, story and camera routes
finished; 0 declined, 0 dropped in all 14 runs; calls `800171F8` 25,129,
`80064584` 1,051. `RA_RESUME_FORCE=1` (the same routes but ARENA and
pause): digests kept, every forced resume came back (820,976), 0 declined.

## RA64 - Local arrays passed to a callee as views of the original's frame (RA63 follow-up)

Status: Done (2026-12-16). User accepted.

`thunk_gen.py report` refused menus `0x80066944` and main `0x80014400`
(callee access model): each passes a C local array to a callee. A local
array is a host object; the guest callee needs an address in guest RAM,
where the original keeps the same bytes in its own frame.

Acceptance: such an array placed at the original's frame bytes, the two
bodies wired, and every rule of AGENTS.md for decomp body ports met.

### Findings

- Menus `0x80066944` is MENUS's idle hook (registered through
  `func_80073014`, called every frame of a menu): it reads the time stamp
  (`func_8002378C` writes 8 bytes at `$sp+0x20`), every fifth tick draws
  the next frame of the animated image and, when a flag is pending, calls
  `0x80063DBC`; then `0x80067D50`. Three of its calls can switch threads
  (resumable, RA43); its frame is 0x30 bytes.
- Main `0x80014400` returns the normal of `a - b` (`func_800393D0`,
  libgte VectorNormal, with the difference at `$sp+0x10` and the result at
  `$sp+0x20`); B205's model for race `0x800767EC` and `0x8007E3F0`.
- The decomp's way for such bytes is `psx_frame_record` (RA56), which
  these two bodies, written earlier, do not use; the decomp checkout is
  read-only here.

### Change

- `thunk_gen.py`: a local array passed by name to a callee becomes a frame
  view. The analysis (`Analysis._arrays`) requires a declaration alone
  (`T name[N];`, a known element type), every site of that callee setting
  the argument register by one `addiu rt, $sp, offset` (one offset), the
  bytes inside the frame above the callees' home area and aligned, no
  `sizeof` or `&name` use, and no member of the same name. The build-time
  copy (`thunk_gen.py transform`, `array_views`) drops the declaration and
  defines the name as `((T *)ra_dbody_host_ptr(psx_frame_record(site, size,
  align)))`: element reads and writes go to the original's frame bytes and
  the callee gets their guest address (the thunk's `ra_psx_guest_of`).
- The resume record (RA43) starts above the views, unless a view is dead at
  every resume point (`_view_dead_at_resume`: no loop or goto in the
  definition, every use before the first call to a switching callee); then
  it may share their bytes, since it is written just before each resume
  call. `0x80066944`: record at `$sp+0x1C` (12 bytes), its view `stamp` at
  `$sp+0x20`, used only before the first resume point.
- Report 73 -> 75 of 94 (the decomp's 2026-12-16 bodies included). The two
  listed in `decomp_calls.toml`, opt-in (`DecompMenus80066944`,
  `DecompMain80014400`); `thunk_gen.py write`: 65 bodies wired.
- Tests: `test_thunk_gen.py` `test_local_arrays_become_frame_views` (the
  two bodies' views, the record offset, the transformed text) and
  `test_host_local_array_is_found` (argument positions, declarations).

### Results

| Run | Result |
| --- | --- |
| the two, `RA_NATIVE_CHECK=1` (DEMO0..2, scripted race, ARENA, menus, camera route) | DEMO0..2 in their recorded digests; every checked call matched: `80014400` 25,636, `80066944` 942 (each `80066944` call switches threads in its check, as RA60's `8006C590`); 0 diverged, 0 abandoned, 0 skipped; every callee recorder registered but `80014400`'s (a port itself) |
| `RA_NATIVE_CHECK_FAULT=1` (scripted race, camera route, menus) | every checked call diverged (caught): 9,750 |
| `all` plus the two, first 4,096 calls of each then every 50th (race, DEMO0, camera route, menus) | 78 ports; 2,767,451 checks, 0 diverged; `80014400` 8,590 and `80066944` 801 checked, all matched; DEMO0 in its digest; the callees without a recorder are all ports |
| `RA_RESUME_FORCE=1`, `all` plus the two (race, DEMO1, menus) | 293,479 forced resumes, all came back, 0 declined; DEMO1 in its digest. `80066944`'s resume points are not forced: each of its calls there switches threads, and all 571 came back through the resume override |
| `all` plus the two, checks off (DEMO0..2, scripted race, ARENA, menus, ending, ending2, cards, pause, equip, car, story and camera routes) | DEMO0..2 in their recorded digests; every run finished; 0 declined, 0 dropped; calls `80014400` 31,656, `80066944` 1,968; its 2,375 resume-point calls all came back, 0 declined |

Credits from the checks (weighted `self_avg`): `80014400` 59 (25,636
samples), `80066944` 75 (942). Tool tests 91, host tests 5 / 5.

### Accepted (2026-12-16)

The two pinned with `thunk_gen.py accept` on the owner's decision, credits
75 and 59; on by default in Modernized (78 ports). Post-pin runs, defaults
only: DEMO0..2 in their recorded digests; scripted race, menus, ending,
ending2, ARENA, cards, pause, equip, car, story and camera routes
finished; 0 declined, 0 dropped in all 14 runs; calls `80014400` 30,737,
`80066944` 1,991, its 2,408 resume-point calls all came back.
`RA_RESUME_FORCE=1` (the same routes but ARENA and pause): digests kept,
every forced resume came back (830,499), 0 declined.

### Open

- New in the decomp (2026-12-16): main `0x80017154` and `0x80017C08`
  and sixteen more pass the tool (RA65);
  `models/main_80019950.c` is a second variant of the
  wired `main/main_80019950.c`.

## RA65 - The decomp's 2026-12-16 bodies, and room for their overrides (RA64 follow-up)

Status: Done (2026-12-17). User accepted.

`thunk_gen.py report` after RA64 passed eighteen bodies new in the decomp
(B207 and B208, 2026-12-16): main `0x80017154` and `0x80017C08`, race
`0x80083330` and `0x80083A84`, and fourteen callee access models B208
wrote for its race rows.

Acceptance: the bodies wired, and every rule of AGENTS.md for decomp body
ports met.

### Findings

| Body | What it does | Reach |
| --- | --- | --- |
| main `0x80017C08` | the car-model loader (B207): fills a car record's thirteen model slots, loads the weapon model file through the CD reader and builds its instances, links the coordinate chain; resumable, four resume points (the CD reads switch threads) | each car model loaded (garage, race set-up); a few calls a run |
| race `0x80083330` | an effect's placement for a car (`0x8001FF88`, then two `0x80061210` calls); resumable, two resume points | race effects; tens to hundreds a race |
| race `0x80083A84` | an effect's track-segment list from its four corners (race `0x8008261C`'s tail) | race effects; tens to hundreds a race |
| main `0x800141F4`, `0x800142C8`, `0x80014374`, `0x8001476C`, `0x8001FB9C`, `0x8001FDA4` | callee access models, guest-address variants of matched C functions: vector, plane and sphere tests, a mode switch | through race `0x8006CF70`, `0x8007F5B0`, `0x80083A84` and main `0x8001FCA4`; `0x80014374` 195,630 checked calls |
| race `0x80079E78`, `0x8007E510`, `0x8007E610`, `0x8007E680`, `0x8007E6F0`, `0x8007E764`, `0x8007F964`, `0x80083CF4` | callee access models: track-segment links and lookups, an effect's index list | race; `0x8007F964` 287,486 checked calls |

- Main `0x80017154` was wired and checked (3 calls, all matched, on the
  menus route), then withdrawn by the decomp (B211); it is left out.
- Race `0x80083A84`'s source changed in the decomp after the checks
  (withdrawn, then reinstated); the code is the same once comments are
  stripped, so the checks stand.
- With the seventeen on, the checked set's forced resumes failed: DEMO1 did
  not end within 12,000 frames and the menus route hung. The runtime keeps
  at most `RA_RESUME_MAX` (64) resume sites with an override, and the
  generated ports now have 67: the last three registered none, among them
  the accepted `0x80065588`'s, and a resume at one of them ran the
  original from the middle. Nothing reported it.
- The framework's override table (`FO_MAX_OVERRIDES`, 256) was nearly as
  short: ports, callee recorders and resume overrides now take 290
  entries, besides the hand-written hooks.

### Change

- `decomp_bodies.c`: `RA_RESUME_MAX` 64 -> 256; registration logs when
  sites are left without an override.
- Framework patch: `FO_MAX_OVERRIDES` 256 -> 512. Dispatch looked up the
  entries one by one; it now goes through a hash index (1,024 slots,
  linear probing, rebuilt when package entries are reset), so the larger
  table costs nothing per call. `test_func_override.c`
  `test_full_table_and_index`: fills the table (package and direct
  entries), checks that every entry dispatches, that a full table refuses,
  and that direct entries survive a package reset.
- `thunk_gen.py write` refuses to generate when the runtime tables are
  too small: resume sites past `RA_RESUME_MAX`, or ports, callee recorders
  and resume overrides plus 32 hand-written entries past
  `FO_MAX_OVERRIDES` (read from the framework patch). Tests:
  `test_thunk_gen.py` `Capacity`.
- `ra_native_report.json`: `body_stops` lists the stops that rolled a body
  back (a decline), by site and kind, with the last address and a count
  (`guest_mem.c`; host test `test_journal.c`); the stop messages go to
  stderr, which the run scripts do not capture.
- `decomp_calls.toml`: the seventeen, opt-in; `thunk_gen.py write`: 82
  bodies wired (67 resume sites, 98 ports, 125 callee recorders). Report
  now 106 of 129 (the decomp keeps adding bodies).

### Results

| Run | Result |
| --- | --- |
| the seventeen, `RA_NATIVE_CHECK=1` (DEMO0..2, scripted race, ARENA, menus, camera route), and the nested eight on their own (DEMO0..2, scripted race, ARENA) | DEMO0..2 in their recorded digests; every checked call matched (559,515); 0 diverged, 0 abandoned, 0 skipped; every body reached; the callees without a recorder are all ports |
| `RA_NATIVE_CHECK_FAULT=1` (scripted race, camera route, menus; the eight on their own: scripted race) | every checked call diverged (caught): 322,357 |
| `all` plus the seventeen, first 4,096 calls of each then every 50th (race, DEMO0, camera route, menus) | 93 ports; 2,793,208 checks, 0 diverged |
| `RA_RESUME_FORCE=1`, `all` plus the seventeen (race, DEMO1, menus), after the change | 67 resume sites registered; 279,397 forced resumes, all came back, 0 declined; `0x80017C08`'s and `0x80083330`'s resume points forced and came back, and so did `0x80065588`'s; DEMO1 in its digest |
| `all` plus the seventeen, checks off (DEMO0..2, scripted race, ARENA, menus, ending, ending2, cards, pause, equip, car, story and camera routes) | DEMO0..2 in their recorded digests; every run finished; 0 dropped; resume points 4,045 calls, all came back; 0 declined but one: in the scripted race, the accepted main `0x800171F8` declined 250 of 2,588 calls (see below) |
| the scripted race again with `body_stops` (three runs with the seventeen, two with defaults only) | 0 declined, no body stops |
| defaults only (DEMO0, DEMO1) | in their recorded digests |

Credits from the checks (weighted `self_avg`): `80017C08` 278, `800141F4`
58, `800142C8` 94, `80014374` 74, `8001476C` 190, `8001FB9C` 17,
`8001FDA4` 84, `80083330` 141, `80083A84` 178, `80079E78` 61, `8007E510`
42, `8007E610` 36, `8007E680` 36, `8007E6F0` 39, `8007E764` 39,
`8007F964` 14, `80083CF4` 67. Tool tests 94, host tests 5 / 5, framework
`test_func_override` all checks passed.

The `0x800171F8` declines: a decline is a stop before the body's first
guest call (an address outside RAM and the scratchpad), rolled back, after
which the original runs; the race finished. That run's stderr was not
captured and the five reruns did not repeat it, so the address is not
known. `0x800171F8` reads the car's segment index (a signed halfword) and
indexes the segment table by it times 60, so a wild index can reach past
RAM; the next occurrence names its site and address in `body_stops`.

### Accepted (2026-12-17)

The seventeen pinned with `thunk_gen.py accept` on the owner's decision,
with the credits above (the sources unchanged since the checks but
`0x80083A84`'s comments). On by default in Modernized: 92 ports. Three of
the seventeen, main `0x8001476C` and race `0x8007E610`, `0x8007F964`, are
functions that hand-written ports already replace (`SegPlaneIntersect`,
`TrackSegNext`, `TrackSegFlags`, RA12); those are listed first and keep
the function, so the decomp bodies stay off unless named in `RA_NATIVE`
without them (as in the checks above). The registry's message for that
case now says so. Post-pin runs, defaults only: DEMO0..2 in their recorded
digests; scripted race, menus, ending, ending2, ARENA, cards, pause,
equip, car, story and camera routes finished; 0 declined, 0 dropped, no
body stops in all 14 runs; resume points 4,447 real resumes, all came
back. `RA_RESUME_FORCE=1` (the same routes but ARENA and pause): digests
kept, every forced resume came back (828,948), 0 declined.

### Open

- The `0x800171F8` declines above, should `body_stops` show them again.
- Which port owns `0x8001476C`, `0x8007E610` and `0x8007F964`: the
  hand-written ports (now) or the accepted decomp bodies. (RA70: the
  decomp bodies, the hand-written ports their fallback.)
- New in the decomp since the wiring: race `0x8005F2B0`, `0x8006CF70`,
  `0x8008261C`, the reinstated `0x80061A78`, models `0x80014B98`,
  `0x800270B0` and more (report 106 of 129).

## RA66 - Bodies new in the decomp since RA65 (RA65 follow-up)

Status: Done (2026-12-19). User accepted.

`thunk_gen.py report` after RA65 passed fourteen bodies new in the decomp
(B208 to B211, 2026-12-16 and 2026-12-17): race `0x8005F2B0`,
`0x80061A78`, `0x8006CF70`, `0x8007F5B0`, `0x8008261C` and nine callee
access models for their rows.

Acceptance: the bodies wired, and every rule of AGENTS.md for decomp body
ports met.

### Findings

| Body | What it does | Reach |
| --- | --- | --- |
| race `0x8005F2B0` | orders up to twenty entries by a key, in two records in its own frame (`order` at `$sp`, `key` at `$sp` + 0x14), and sets their slots (B211) | 14 to 44 calls a run |
| race `0x80061A78` | appends a job to the race's ten-record queue (`D_80057CF4`) from the position at `D_80099A2C`; calls `0x800650BC` | up to 320 calls a run; none on the camera and menus routes |
| race `0x8006CF70` | looks up the track segment that holds a point, through the segment links and the plane and point-in-segment tests | up to 615 calls a run (ARENA); none in DEMO2 |
| race `0x8007F5B0` | the track's reverb update (`Race_TrackReverbUpdate`): segment flags to a reverb mode (`0x8001FB9C`); resumable, two resume points | 1,100 to 3,400 calls a run |
| race `0x8008261C` | starts a weapon's effect: a node from the free list (`0x80027144`), the weapon type's row of `D_80087870`, the effect's placement and segment list (`0x80083878`, `0x80083A84`) | 7 to 274 calls a run |
| main `0x80014B98`, `0x80027144`, `0x800271AC`, `0x8003AF30` | callee access models: a point-in-quad test (crossing parity), a list pop, a list's count, a Z rotation matrix | through the race rows above; `0x8003AF30` and `0x80014B98` over 100,000 checked calls each |
| race `0x800650BC`, `0x80067B70`, `0x8007ECC0`, `0x8007F794`, `0x80083878` | callee access models: whether five bytes sum to under 5, a halfword step, a point-in-segment test, a segment's four corner vectors, the effect's set-up | through the race rows above |

- The first checked run declined every call of `0x8005F2B0` (148 of 148).
  The native report's `body_stops` named the site, `0x8005F39C`, and the
  kind: "frame record (no addiu from $sp)". The original forms its
  `order` record's address with `move $a2, $sp` (`addu $a2, $sp, $zero`,
  offset 0), not an `addiu`; `psx_frame_record` took only the `addiu`.
- `thunk_gen.py` read a record's offset from its site only for resumable
  bodies (RA56), so it did not see the site either: a body whose site
  forms no offset from `$sp` passed the tool and failed at run time.
- Three of RA65's accepted bodies stay off by default because hand-written
  ports of the same functions are listed first (RA65, Accepted); the tool
  did not say so.

### Change

- `decomp_bodies.c`: `psx_frame_record` reads the offset from the site's
  `addiu rt, $sp, offset`, or 0 from a `move rd, $sp` (`addu` / `or` with
  `$zero`, either order, shift 0); anything else is still a stop.
- `thunk_gen.py`: every body's frame-record sites are decoded the same
  way when the body is analysed; a site that forms no offset from `$sp`,
  or a record outside the frame, refuses the body. The resumable check
  uses those offsets. `generate` notes a body whose function a
  hand-written port (outside the generated region of `ports.def`)
  already replaces. Tests: `test_thunk_gen.py` `test_sp_offsets`,
  `test_frame_record_at_sp`, `Shadowed`.
- `decomp_calls.toml`: the fourteen, opt-in; `thunk_gen.py write`: 96
  bodies wired (69 resume sites, 112 ports, 148 callee recorders). Report
  106 of 129.

### Results

| Run | Result |
| --- | --- |
| the fourteen, `RA_NATIVE_CHECK=1` (DEMO0..2, scripted race, ARENA, menus, camera route); the nested eight and four on their own (DEMO0..2, scripted race, ARENA) | DEMO0..2 in their recorded digests; every checked call matched (444,574); 0 diverged, 0 abandoned, 0 skipped; every body reached; no body stops |
| `RA_NATIVE_CHECK_FAULT=1` (scripted race, camera route, menus; the eight and the four on their own: scripted race) | every checked call diverged (caught): 164,138 |
| `all` plus the fourteen, first 4,096 calls of each then every 50th (race, DEMO0, camera route, menus) | 106 ports; 2,816,373 checks; 1 diverged, in a hand-written port: MoverPlace (race `0x800679F4`, RA12) on the menus route, one byte at the car record's `+0x1D` (see below) |
| `RA_RESUME_FORCE=1`, `all` plus the fourteen (race, DEMO1, menus) | 69 resume sites; 291,369 forced resumes, all came back, 0 declined; `0x8007F5B0`'s two resume points forced 2,745 times and came back; DEMO1 in its digest |
| `all` plus the fourteen, checks off (DEMO0..2, scripted race, ARENA, menus, ending, ending2, cards, pause, equip, car, story and camera routes) | DEMO0..2 in their recorded digests; every run finished; 0 declined, 0 dropped, no body stops in all 14 runs; resume points 4,222 real resumes, all came back |

Credits from the checks (weighted `self_avg`): `8005F2B0` 567, `80061A78`
243, `8006CF70` 139, `8007F5B0` 119, `8008261C` 150, `80014B98` 230,
`80027144` 34, `800271AC` 7, `8003AF30` 226, `800650BC` 516, `80067B70`
10, `8007ECC0` 19, `8007F794` 78, `80083878` 149. Tool tests 97, host
tests 5 / 5.

The MoverPlace divergence is the test route's own write. During its short
races `menu_tour.py` sets the player car's `+0x1D` back to 1 every 0.3 s
over the debug server, and the differing byte is that one (MoverPlace's
`m` is the car + 0x468; it writes only `m` + 0x24..0x2F). The checker
holds interrupts off while the original runs (RA41), but the runtime's
interrupt check still services debug-server commands when interrupts are
off (`interrupts.c`, `debug_server_poll`), so a write can land inside the
check window: `irqs` 0, `ram_other` 1. Not a port difference.

### Accepted (2026-12-19)

The fourteen pinned with `thunk_gen.py accept`, with RA67's four (one
pass, the same post-pin runs; see RA67, Accepted), with the credits above;
the sources unchanged since the checks (`thunk_gen.py check` current).

### Open

- Checked runs that write guest memory over the debug server can see such
  a write inside a check; the checker could hold debug commands off while
  it runs the original (framework), or the routes could stop writing
  during checks. (RA69: held off.)
- Which port owns `0x8001476C`, `0x8007E610` and `0x8007F964` (RA65).
  (RA70: the decomp bodies.)

## RA67 - The refusals the tool can lift (RA66 follow-up)

Status: Done (2026-12-19). User accepted.

After RA66, `thunk_gen.py report` refused 23 of 129 bodies. Most
refusals are the decomp's to settle (a model that does not return the
`$v0` its callers read, a body with no caller, a callee with no listing).
Four were the tool's own limits.

Acceptance: the tool's limits lifted where the original's behaviour allows
it, the bodies that pass wired and checked, and every rule of AGENTS.md
for decomp body ports met.

### Findings

| Body | Refused for | What it does |
| --- | --- | --- |
| main `0x8001FCA4` (callee access model) | not resumable: the record needs 16 bytes, the frame has 12 | a sound step with a key-on (`0x8001FE40`); called by race `0x8007F5B0`, the track's reverb update |
| race `0x80079C44` | not resumable: the record needs 40 bytes, the frame has 36 | fills a six-word record from the player's record and tables (caller race `0x80079A4C`); a few calls a race |
| main `0x8001294C` (callee access model) | `$a2` / `$a3` of its `0x80028B60` call (the game's `printf`) not reproducible, and `$v0` carried from that call | the heap's free (B194 model), which reports a bad block through `printf`; called by the CD reader, the car loader and many more |
| race `0x80081DA0` | `func_8007A160` has a `double` parameter; the body calls itself (`jal 0x80081DA0` at `0x8008204C`) | starts a weapon effect (one of fifteen records, the weapon type's row of `D_80087870`) and may start a second one through itself; called by the accepted race `0x80065588` |

- The resume record's header was 12 bytes: the tag, the entry `$ra` and
  the resume point. The point needs no word of its own: the tag can carry
  it, and the override tries the body's few points.
- `printf` reads only the arguments its format names. A constant format
  string tells how many; the tool counted all four argument registers.
- A `void` callee whose every path writes `$v0` leaves `$v0` defined for
  the caller; the tool treated it as carried and unknown.
- o32 passes a `double` in two words, starting at an even one; the tool
  knew one word per argument. A body's call to itself had no C call to
  map the `jal` to.

### Change

- `decomp_bodies.c`: the resume record's header is 8 bytes, the tag and
  the entry `$ra`; the tag also holds `0x9E3779B1` times the resume point,
  and the resume override finds the point by trying the body's points
  (1..n; the generated table now gives n), declining when none fits.
  `ra_dbody_f64_word`: word 0 or 1 of a `double` as o32 passes it.
- `thunk_gen.py`: `RECORD_HEADER` 8. A `printf` call with a constant
  format counts only the argument registers the format uses. `$v0` after
  `void` callees that write it on every path is kept, for a body that
  would otherwise be refused. `double` parameters take two argument
  words at an even slot (`arg_slots`, `to_words`; past `$a3` on the
  stack); a `double` result or body parameter is still refused. A body's
  calls to itself are renamed to a `__self` callee and go through the
  guest (`rename_self_calls`). Tests: `test_thunk_gen.py`
  `test_record_header_fits_the_small_frames`,
  `test_printf_format_and_a_callee_result`,
  `test_double_arguments_and_recursion`, `test_argument_slots`,
  `test_self_calls_renamed`.
- `decomp_calls.toml`: the four, opt-in; `thunk_gen.py write`: 100
  bodies wired (80 resume sites, 116 ports, 158 callee
  recorders). Report 110 of 129.
- Save states taken before this change while a body waits at a resume
  point hold the old record: no tag matches, the body is not resumed, and
  the game may not go on correctly from such a state. States taken at
  other moments are unaffected.

### Results

| Run | Result |
| --- | --- |
| the four, `RA_NATIVE_CHECK=1` (DEMO0..2, scripted race, ARENA, menus, car, story and camera routes) | DEMO0..2 in their recorded digests; every checked call matched (16,246: `8001294C` 11,758, `8001FCA4` 4,356, `80079C44` 38, `80081DA0` 94); 0 diverged, 0 abandoned; every body reached; no body stops |
| `RA_NATIVE_CHECK_FAULT=1` (scripted race, menus, car route) | every checked call diverged (caught): 10,009 |
| `all` plus RA66's fourteen and the four, first 4,096 calls of each then every 50th (race, DEMO0, menus) | 110 ports; 2,327,196 checks, 0 diverged; DEMO0 in its digest |
| `RA_RESUME_FORCE=1`, `all` plus RA66's fourteen and the four (DEMO0..2, scripted race, ARENA, menus, ending, ending2, cards, pause, equip, car, story and camera routes) | 80 resume sites; 935,093 forced resumes, all came back, 0 declined; the four's resume points forced (`8001294C` 11,989, `80081DA0` 488, `80079C44` 38, `8001FCA4` 8) and came back; DEMO0..2 in their recorded digests |
| `all` plus RA66's fourteen and the four, checks off (the same 14 runs) | DEMO0..2 in their recorded digests; every run finished; 0 declined, 0 dropped, no body stops; resume points 4,455 real resumes, all came back |
| defaults only (DEMO0..2) | in their recorded digests; 92 ports; real resumes came back |

Credits from the checks (weighted `self_avg`): `8001294C` 146, `8001FCA4`
53, `80079C44` 159, `80081DA0` 218. Tool tests 102, host tests 5 / 5.

The record change touches every resume site, accepted ones included: the
forced runs above are the check that the new tag finds the point at each.
No route reaches the resume sites of main `0x800195B4`, `0x80019698`
(opt-in) and menus `0x8006C994` (0 calls there in RA65, RA66 and these
runs); they are generated the same way.

The first sampled-check menus run was cut by its 40-minute limit at shot
63 of 72 (the same game frame RA66's run reached in 26 minutes; other
work on the machine slowed it, and the four add 3,034 checks); 1,427,179
checks to that point, 0 diverged. Run again with a longer limit, it
finished (1,646,509 checks, 0 diverged; the row above).

### Accepted (2026-12-19)

The four pinned with `thunk_gen.py accept`, together with RA66's fourteen,
with the credits above (the sources unchanged since the checks). On by
default in Modernized: 110 ports. Post-pin runs, defaults only: DEMO0..2
in their recorded digests; scripted race, menus, ending, ending2, ARENA,
cards, pause, equip, car, story and camera routes finished; 0 declined,
0 dropped, no body stops, 0 diverged in all 14 runs; all eighteen reached
(from 51 calls of `0x80079C44` to 122,171 of `0x80014B98`); resume points
4,369 real resumes, all came back. `RA_RESUME_FORCE=1` (the same routes
but ARENA and pause): digests kept, every forced resume came back
(813,713), 0 declined. In that set's scripted race the accepted
`0x800171F8` (RA63) declined 167 of 2,567 calls, one body stop of kind
`PSX_ADDR` (a host pointer outside guest memory turned back into a guest
address; that path knows no site): RA65's open item again, not one of
the eighteen. A declined call runs the original.

### Open

- No route reaches the three resume sites above. (RA72: `0x8006C994`'s,
  with the title's movie player code; the other two still not.)
- RA65's `0x800171F8` declines (above): `PSX_ADDR` stops should name
  their site, so the next one can be traced. (RA71: `&off` at
  `0x8001729C`.)

## RA69 - Debug commands held off during a check (RA66 follow-up)

Status: Done (2026-12-20). User accepted.

RA66's sampled checks saw one divergence that was the test route's own
memory write: the runtime services debug-server commands at its
interrupt checks even while the checker holds interrupts off (RA41), so a
write can land while the original runs, on that side of the comparison
only.

Acceptance: no debug command runs while a check runs the original; the
checker still catches a wrong port; a route's commands are still served.

### Change

- Framework (`red-asphalt-framework.patch`): `debug_server_set_hold(held)`.
  `debug_server_poll` asks `held()` after its watchdog heartbeat and, while
  it returns nonzero, leaves the commands for a later poll. NULL clears it.
- `diffcheck.c`: a pure check's window is the call of the original
  (`ra_diffcheck_holding`). A pure port's original makes no calls, so it
  cannot switch threads out of it.
- `callrec.c`: record / replay's window is the original's own code with
  interrupts held, not a callee in flight (that one runs with the game's
  interrupts and is recorded with what it changes), and not after a
  thread switch the recorder has not taken back (`ra_callrec_holding`).
- `native_registry.c`: check runs set the hold to either window and
  count held polls (`debug_held` in the native report).
  `RA_NATIVE_CHECK_HOLD=0` leaves it off (the negative control). Normal
  play sets no hold.

### Results

A stress route (scratch `stress_hold.py`): boot, the original DEMO0 race,
then for 600 s a changing word written to `0x8000FFF0` (kernel RAM the
game does not use: read back before each write, never changed by the
game) as fast as the server answers; every default port checked on its
first 4,096 calls and every tenth after.

| Run | Result |
| --- | --- |
| hold on | 4,345 writes; 1,057,172 checks, all matched; 297 polls held |
| `RA_NATIVE_CHECK_HOLD=0` | 4,424 writes; 1,068,635 checks, 28 diverged, every one at `0x8000FFF0` (`irqs` 0), in 17 ports |
| `RA_NATIVE_CHECK_FAULT=1`, sampled checks of the defaults (DEMO0) | every checked call diverged (caught): 294,081; 91 polls held |
| sampled checks of the defaults, first 4,096 calls of each port then every 50th (scripted race, DEMO0..2, menus) | 2,900,778 checks, 0 diverged; 816 polls held (411 on the menus route, whose short races write the player car's `+0x1D` over the debug server, the RA66 divergence); every route finished; DEMO0..2 in their recorded digests |

The writes come at about seven a second: a command waits for the next
poll, and with checks on those come rarely.

### Open

- Save-state, rewind and netplay polls sit beside the debug poll and are
  not held; a save state loaded inside a check would show as a divergence
  (none of the routes loads one). (RA73: save states already wait for an
  override to finish; Rewind does now too; netplay rollback is a stub.)

## RA70 - Decomp bodies own the functions hand-written ports also replace (RA65 follow-up)

Status: Done (2026-12-20). User accepted.

Three accepted decomp bodies, main `0x8001476C` and race `0x8007E610`,
`0x8007F964` (RA65), replace functions RA12's hand-written ports
`SegPlaneIntersect`, `TrackSegNext` and `TrackSegFlags` already replaced.
The hand-written ports are listed first in `ports.def` and the first
registration of an address wins, so the bodies stayed off.

Acceptance: one owner per function, chosen; the other kept or removed on
purpose; checked.

### Decision

The decomp body owns the function; the hand-written port is its fallback.

- The bodies are generated from the decomp's reviewed sources and pinned
  to them (RA40): a source change turns the body off until it is checked
  again. The hand-written ports name decomp files (`decomp/src/main/...`,
  `decomp/src/race/...`) that no longer exist; the decomp keeps these
  functions in `src_nonmatching/models` now.
- Both are checked: the bodies in RA65 (every call), the hand-written
  ports since RA12, and both again below.
- Kept as fallback, the hand-written port takes the function whenever the
  body is off: opt-in, not named in `RA_NATIVE`, or its source changed.
  Its host oracle tests stay.

### Change

- `native_registry.c`: decomp bodies (a `decomp_source` under
  `decomp/src_nonmatching/`) register first, then the hand-written ports;
  a hand-written port of a function a body owns is logged as left off.
  An option that wraps a function still registers before both (RA40).
- `thunk_gen.py`: its note for such a body says the body owns the
  function when on.

### Results

| Run | Result |
| --- | --- |
| defaults, the three hand-written ports' functions | the decomp bodies on, the hand-written ports off (every run below) |
| only the three hand-written ports named, every call checked (DEMO0) | the hand-written ports on: 28,341 checked calls, all matched; DEMO0 in its digest |
| defaults, sampled checks (scripted race, DEMO0..2, menus; RA69's runs) | 110 ports; the three bodies 112 / 16,584 / 59,608 calls, 36,390 checked of them, 0 diverged; DEMO0..2 in their recorded digests |
| defaults, checks off (DEMO0..2, scripted race, ARENA, menus, ending, ending2, cards, pause, equip, car, story and camera routes) | the three bodies 1,971 / 32,768 / 232,183 calls, the hand-written ports off; DEMO0..2 in their recorded digests; every run finished; 0 declined, 0 dropped, no body stops in all 14 runs; resume points 4,248 real resumes, all came back |

Tool tests 102, host tests 5 / 5.

## RA71 - PSX_ADDR stops name their call (RA66 follow-up)

Status: Done (2026-12-20). User accepted.

RA65's and RA66's forced-resume runs saw the accepted main `0x800171F8`
decline with a `PSX_ADDR` stop at site 0: a host pointer outside guest
memory turned back into a guest address, by a path that knew no site.

Acceptance: the next such stop names where it happened; its cause found.

### Change

- `guest_mem.c`: a guest-call thunk's site lookup (`ra_dbody_site`,
  `ra_dbody_site_in`) records the call (`ra_psx_call_site`: its `jal` and
  callee) until the call is made; a `PSX_ADDR` stop meanwhile is the
  thunk's argument and is listed as `PSX_ADDR argument` at that `jal`,
  with the callee as its address. The body's own `PSX_ADDR` conversions
  keep site 0.
- `thunk_gen.py`: `Body.host_local_addrs` finds a callee call that passes
  the address of one of the body's own scalar C locals (`&x`, a cast
  before it allowed; RA64 already handles local arrays); `write`, `check`
  and `report` print it as a note (the body is still wired: every call
  that gets there declines, exactly).

### Results

| Run | Result |
| --- | --- |
| `thunk_gen.py check` | one note, of the 100 bodies: `DecompMain800171F8` passes `&off` to `func_80067AC8` at `0x8001729C` |
| `RA_RESUME_FORCE=1`, scripted race | `body_stops`: site `0x8001729C`, `PSX_ADDR argument`, callee `0x80067AC8`, 1,039 (of 3,171 calls of `0x800171F8`) |
| defaults: DEMO0..2, scripted race | DEMO0..2 in their recorded digests; 0 declined, no body stops |

The cause: `main_800171F8.c` keeps the callee's output halfword in a C
local, `short off`, and passes `&off`; the original passes `$sp + 0x10`, a
slot in its own frame. A host stack address has no guest address, so the
body declines whenever the car's `0x80000` flag is set (the only path
that calls `func_80067AC8`). The game is unaffected: the stop comes before
the body's first guest call, is rolled back, and the original runs.

Tool tests 103, host tests 5 / 5.

### Open

- The body itself: the decomp's way is `psx_frame_record` for `off`
  (decomp side), or `thunk_gen.py` could map a scalar local whose address
  is passed onto the original's frame slot, as RA64 does for arrays.

## RA72 - A route to the unreached resume points (RA66 follow-up)

Status: Done (2026-12-20). User accepted.

No route reached the resume points of main `0x800195B4`, `0x80019698`
and menus `0x8006C994` (all opt-in).

Acceptance: a route that reaches them, or the reason it cannot.

### Findings

- `0x8006C994` is the title's code check. Its resume point is the call
  `func_8006BAA8(0)` (`0x8006CA14`), made when the key history ends in the
  12-key code at MENUS `D_800785A4`. The title menu (`0x8006CAC4`) calls
  it with length 12 when L1 + R1 are held (`andi 0xC`). Key bytes, from
  the two known codes: up `01`, right `02`, down `04`, left `08`,
  Triangle `10`, Circle `20`, Cross `40`, Square `80`; so the code is Down,
  Up, Cross, Triangle, Up, Right, Down, Left, Triangle, Circle, Cross,
  Square. It opens a movie player ("INTRPLAY: X to Play Movie, Triangle
  for Title Screen"); Triangle goes back to the title. After the hidden
  car display the title no longer takes this code, so the route enters it
  first.
- `0x800195B4` / `0x80019698` reach their resume point only when a
  coordinate record has no parameter block yet (RA44). The car display's
  view (Cross, since RA68) calls both on the shown car's record every
  frame, but that record already has its block: 0 calls at either point.
  They stay opt-in.
- The view also reaches, for the first time, the accepted menus
  `0x800710F0`'s resume point at `0x80071280` (the call to `0x80017840`).
  Its resume override is never consulted: race `0x80071280`
  (`DecompRace80071280`) is a port at the same address in the RACE
  overlay, the first registration of an address wins, and in MENUS that
  port's guard misses. Forced resumes there do not come back through the
  override (the original's code goes on from the call site, and the next
  two points' overrides decline). In normal play no switch happened there
  (592 calls); if one does, the same applies. It is the only such clash
  among the 80 resume sites and 116 ports.

### Change

- `menu_tour.py --route codes`: the movie player code (Triangle back),
  then the car display code, three steps of the car name, Cross (skipped
  with `--vanilla` and in check runs: there the RA68 fix is off, since
  checks record the allocator `0x80012704`, and Cross freezes), Triangle
  twice.

### Results

| Run | Result |
| --- | --- |
| defaults | finished (7 screenshots: the movie player, the car shown); 0 declined, 0 dropped, no body stops |
| defaults plus the three | `0x8006C994`'s point: 1 call, 1 real resume (the thread switched); `0x800195B4` 594 calls, `0x80019698` 658, 0 at their points; 0 declined, 0 dropped |
| the same, `RA_RESUME_FORCE=1` | `0x8006C994`'s point: 1 call, 1 real resume (a call that switches is not forced); 24,896 of 26,120 forced resumes came back, the other 1,224 those at `0x80071280` (above) |
| the three only, `RA_NATIVE_CHECK=1` | 88 checked calls, all matched (`0x8006C994` 21, `0x80019698` 66, `0x800195B4` 1); the call that switches abandoned its check (1) and its resume override declined once (the original's own return) |
| the same, `RA_NATIVE_CHECK_FAULT=1` | caught on all 88 |
| Vanilla | finished (6 screenshots, no Cross) |

### Open

- Menus `0x800710F0`'s resume point at `0x80071280`: the function
  override table keeps one entry per address. Either the framework keeps
  several guarded entries per address, or `thunk_gen.py` refuses a resume
  point whose return address is another port's address. (RA75: the
  framework keeps them.)
- `0x8006C994`'s point has a real resume but no forced one (rule 4 asks
  for a nonzero forced count; the call always switches). (2026-12-21: its one
  point, `0x8006CA1C`, is the call that opens the movie player, which
  switches threads on every call; `RA_RESUME_FORCE` only takes calls that
  come back, so no run can force it. The resume path itself runs on the
  real switch (1 of 1 on the codes route), and 21 of 21 checked calls
  matched. Whether a real resume meets rule 4 for such a point is for the
  owner to decide.) (Settled 2026-12-21: it does; AGENTS.md rule 4 now
  says so. Accepted with RA77's three, see RA77, Accepted.)
- `0x800195B4` / `0x80019698`: still no route. (2026-12-20: over the
  menus route from boot the allocator `0x80019ADC` is called only from
  `0x80019A68`, in the accepted `0x80019950`, and `0x80019FE0`: the game
  gives every handle its block before these two see it. They stay
  opt-in.) (2026-12-21, a staged test with the owner's go-ahead: scratch
  `inject_probe.py` clears `+0x44` of the handles the two got last, a
  state the game makes itself (`0x80019950` clears it when its flag is
  0). `0x80019698`'s point then runs on the codes route: 2 calls, 2 of 2
  forced resumes came back, 0 declined. It cannot be checked there: the
  car view needs the RA68 fix, which check runs leave off. `0x800195B4`'s
  point stays unreached on that route: its caller there, menus
  `0x800710F0`, calls `0x80019698` on the same handle first every frame.
  On the menus route (clearing only handles called in the last two
  frames: an older one may be freed and reused) both points run: with the
  two on, `0x800195B4` 3 calls, `0x80019698` 15; with `RA_RESUME_FORCE=1`
  3 of 3 and 12 of 12 forced resumes came back; with `RA_NATIVE_CHECK=1`
  every call matched (1,985 and 1,466, the allocator recorded 17 times);
  0 declined, 0 dropped, no body stops. The cleared handles change the
  route (three phase waits time out); the same three with the two off,
  where the original allocates at both points, so they are the staged
  state's, not the ports'. With `RA_NATIVE_CHECK_FAULT=1` the fault was
  caught on every checked call, 1,985 and 1,452, both points run (the
  allocator returned to `0x800195E8` 6 times, to `0x800196C8` 24). The
  owner took the staged test as the route: both accepted with RA77's
  three, see RA77, Accepted.)

## RA73 - Rewind waits for function overrides (RA69 follow-up)

Status: Done (2026-12-20). User accepted.

RA69 left the save-state, rewind and netplay polls open: a snapshot
loaded inside a check would show as a divergence.

Acceptance: no snapshot is captured or loaded while a check, or a port's
guest call, has host frames on the stack.

### Findings

- Save states already wait: `savestate_poll` returns while
  `func_override_active()` (an override is running: a port, its guest
  calls, a checker's call of the original).
- Rewind does not: its capture and load check only the title's projection
  and the snapshot-safe resume point, and a port's guest call
  (`func_override_guest_call`) does not raise the host call depth that
  check reads. A capture there holds a guest PC inside the callee with the
  port's frame gone; a load there drops the port's frame.
- Netplay rollback (`psx_netplay_rb_poll`) is a stub in this framework.

### Change

- Framework (`red-asphalt-framework.patch`): `psx_rewind_poll` returns
  while `func_override_active()`, as `savestate_poll` does; a due capture
  or a chosen load waits for the next poll. The framework's
  `rewind_load_context_test` gets the double and two assertions (no
  capture, no load while an override runs).

### Results

| Run | Result |
| --- | --- |
| `rewind_load_context_test` (built standalone with MinGW GCC) | passes; with the gate removed it fails at the new capture assertion |
| Rewind loads during the original DEMO0 race (scratch `rewind_stress.py`: the debug host pad, Select + R3, Left four snaps, Cross, every 20 s for 600 s; a marker word in kernel RAM shows each load) | 26 of 26 loads; 0 declined, 0 dropped, no body stops |
| the same with every default port checked (first 4,096 calls, every tenth after) | 1,238,261 checks, all matched; 0 dropped, no body stops; 11 loads (in the other 13 tries the slowed game missed the timed Select + R3 and the panel stayed closed) |

There is no live run without the gate: the unit test is its negative
control.

## RA75 - Overlays' overrides share an address (RA72 follow-up)

Status: Done (2026-12-20). User accepted.

RA72 found menus `0x800710F0`'s resume point at `0x80071280` never
consulted: race `0x80071280` (`DecompRace80071280`) is a port at the same
address in the RACE overlay, the function override table kept one entry
per address, and the first registration won.

Acceptance: both register; in MENUS the resume override takes the forced
resumes at `0x80071280`, in RACE the port runs and checks as before.

### Change

- Framework (`red-asphalt-framework.patch`, `func_override.c`): a guarded
  entry may join others at its address when no resident bytes satisfy
  both guards (they differ in a word both check). The hook checks every
  entry at the address and runs the one whose guard matches; each entry
  counts its own guard misses, as if alone. Guards that could both match,
  and an unguarded entry next to any other, are still `FO_ERR_DUPLICATE`
  (so RA40's options and RA70's hand-written fallbacks, which guard the
  same bytes as their port, are refused as before). The common path (no
  entry at the address) is unchanged: one probe of the hash index.
- The framework's `func_override_test` gets a case: two overlays' entries
  and a third differing only in word 1 at one address, each run when its
  bytes are resident, nothing when none are, the same guard, a prefix
  guard and an unguarded entry refused, and the miss counts.

Among the 196 registrations (116 ports, 80 resume sites) one address is
newly shared: this pair. The other three shared addresses (RA70's
`0x8001476C`, `0x8007E610`, `0x8007F964`) guard the same bytes and are
refused as before.

### Results

| Run | Result |
| --- | --- |
| `func_override_test` (built standalone with MinGW GCC) | passes; with the old `func_override.c` it fails 7 checks of the new case |
| codes route, defaults plus the three opt-in bodies, `RA_RESUME_FORCE=1` | `0x80071280`: 589 forced, 589 resumed (before: 1,224 forced, 0 resumed); all 22,693 forced resumes came back (before: 24,896 of 26,120), 0 declined (before: 2,447) |
| codes route and menus route, defaults, `RA_RESUME_FORCE=1` | codes 23,163 / 23,163 resumed; menus 133,169 / 133,169; 0 declined, 0 dropped, no body stops |
| codes route, DEMO0..2, scripted race, defaults | DEMO0..2 in their recorded digests; 0 declined, 0 dropped, no body stops |
| pause route (race `0x80071280`), defaults / `RA_RESUME_FORCE=1` | 213 calls, 0 declined / 458 of 458 forced resumes at `0x800713A4` came back |
| the same, the two bodies only, `RA_NATIVE_CHECK=1` / `RA_NATIVE_CHECK_FAULT=1` | 195 checked calls, all matched / 226 of 226 caught |

## RA76 - A scalar local passed by address is a frame view (RA71 follow-up)

Status: Done (2026-12-20). User accepted.

RA71 found the accepted main `0x800171F8` declining on the path that
calls `0x80067AC8(&off, ...)` (car flag `0x80000`): `off` is a C local of
the body, a host object, so the thunk's `PSX_ADDR` argument stops. The
original passes `$sp + 0x10`, a slot of its own frame. The decomp is not
changed (it is read-only here); `thunk_gen.py` maps the local, as RA64
does for local arrays.

Acceptance: the path runs natively; every checked call matches.

### Change

- `thunk_gen.py`: a scalar local whose address a body passes to a callee
  (RA71's `host_local_addrs`, now with the argument's position) becomes a
  view of the original's frame slot when it is declared alone (`T x;`,
  a known type), its size is not taken, its name is no member name, every
  site of that callee sets the argument by one `addiu rt, $sp, offset`
  with the same offset, the slot lies above the callees' home area in the
  frame, and it shares no bytes with another view. In the build-time copy
  the declaration goes and `#define x (*(T *)ra_dbody_host_ptr(
  psx_frame_record(site, size, align)))` takes its place, so reads and
  writes go to the frame and `&x` is the guest address. A local that
  cannot be mapped keeps RA71's note, which now names why.
- main `0x800171F8`: `off` is `$sp + 0x10` (`addiu $a0, $sp, 0x10` at
  `0x800172A0`, the `jal`'s delay slot). No other body has such a local.
- Tests: `test_local_scalar_address_becomes_frame_view`, and the RA71
  test with positions and `local_scalar`.

### Results

The path is taken only in the scripted race with `RA_RESUME_FORCE=1`
(forced resumes run the originals, with their own cycle costs, so the
race goes differently); there RA71 saw 1,039 of 3,171 calls stop.

| Run | Result |
| --- | --- |
| scripted race, `RA_RESUME_FORCE=1` | `0x800171F8` 3,191 calls, 0 declined, no body stops (before: 1,039 declined); 111,662 forced resumes, all came back |
| the same, `RA_NATIVE_CHECK=50` | `0x800171F8` 1,470 calls, all checked, all matched; `0x80067AC8` recorded 271 times in checks, at least 262 of them from `0x800171F8`'s path (its other caller, race `0x80064584`, had 9 checked calls); all 391,833 checks matched |
| the same, `RA_NATIVE_CHECK_FAULT=1` | caught on all 1,487 of `0x800171F8`'s checks (392,904 in all) |
| DEMO0..2, scripted race, defaults | DEMO0..2 in their recorded digests; 0 declined, 0 dropped, no body stops |

## RA77 - A full unaligned word load writes its register (wiring)

Status: Done (2026-12-21). User accepted.

`thunk_gen.py report` refused three callee access models because their
`$v0` at the return is not reproducible "and a caller may read it": main
`0x8001B588`, `0x800270B0` and race `0x800835D4`. Each reader was the same
false alarm: a caller (or a caller of a caller, RA54) loads `$v0` with
`lwl $v0, off + 3(rs)` / `lwr $v0, off(rs)`, an unaligned word load. Each
half merges into the register, so `decomp_asm.py` counted the first half
as reading `$v0`; the two halves together write all four bytes (race
`0x80082898`, right after its call of `0x800835D4`, at `0x80082A98`).

Acceptance: the three wired and checked on every call; nothing already
wired changes.

### Change

- `decomp_asm.py`: `word_pair_first`, and `liveness` uses it: the first
  of an `lwl` / `lwr` pair (either order, same base and register, offsets
  3 apart, the register not the base, the first not in a delay slot and
  always followed by the second) does not read its register.
- `decomp_calls.toml`: the three wired, opt-in (103 bodies). The
  generated code of the 100 already wired is unchanged (`thunk_gen.py
  check` current before the toml change).
- Tests: a synthetic pair in both orders, and three that still read
  (one half, offsets 7 apart); the three bodies' `$v0` is dead.

`thunk_gen.py report`: 113 of 129 bodies can be wired (was 110). The one
refusal left that is not the decomp's (13 bodies without modeled memory) or
unreached (main `0x8001A394`, race `0x8006F100`, `0x8007DAF4`) is
main `0x8003AD90` (no listing).

### Results

| Run | Result |
| --- | --- |
| the three + defaults, checks off (DEMO0, scripted race, codes, menus) | DEMO0 in its recorded digest; all finished; 0 declined, 0 dropped, no body stops; calls `8001B588` 9,437 / 12,616 / 663 / 15,037, `800270B0` 1,922 / 1,156 / 18 / 1,818, `800835D4` 191 / 67 / 0 / 93 |
| defaults (DEMO0..2) | in their recorded digests |
| the three, `RA_NATIVE_CHECK=1` (DEMO0, race, codes, menus) | DEMO0 in its digest; every checked call matched, 0 diverged, 0 skipped: `8001B588` 37,560, `800270B0` 4,957, `800835D4` 335 |
| the same, `RA_NATIVE_CHECK_FAULT=1` | caught on every checked call of all three (DEMO0, race, codes, menus) |

None of the three is resumable (no callee; they are leaves), so rule 4 does
not apply. Credits (`self_avg` of the checked originals): `8001B588` 16,
`800270B0` 27, `800835D4` 87.

Proposed for acceptance: the three, with those credits.

### Accepted (2026-12-21)

The three pinned with `thunk_gen.py accept`, with the credits above, in
one pass with three opt-in bodies RA72 left open: main `0x800195B4` and
`0x80019698` (the staged test as their route, its fault control caught on
every checked call; RA72, Open) and menus `0x8006C994` (its point always
switches threads; AGENTS.md rule 4 now takes a real resume for such a
point). The sources unchanged since the checks (`thunk_gen.py check`
current). On by default in Modernized: 109 decomp bodies, 116 ports with
the hand-written ones. The build also held RA78's `0x8003AD90`, opt-in, so
off in these runs.

| Run (defaults, no checks) | Result |
| --- | --- |
| DEMO0..2, scripted race, menus, ending, ending2, ARENA, cards, pause, equip, codes, car, story and light routes | DEMO0..2 in their recorded digests; all 15 finished; 0 declined, 0 dropped, no body stops, 0 diverged; all six reached (from 39 calls of `0x8006C994` to 97,809 of `0x8001B588`); resume points 5,447 real resumes, all came back, `0x8006C994`'s point 1 |
| the same with `RA_RESUME_FORCE=1` (but ARENA and pause) | DEMO0..2 in their digests; all 13 finished; 877,690 of 877,690 forced resumes came back, 0 declined, 0 dropped; `0x8006C994`'s point 1 real resume |

`0x800195B4`'s and `0x80019698`'s points are not reached by these routes
(the game gives every handle its block first); the staged test (RA72,
Open) is what runs them.

## RA78 - A function inside another's listing (RA77 follow-up)

Status: Done (2026-12-21). User accepted.

After RA77 the one refusal left on this side was main `0x8003AD90` (a
callee access model of a libgte rotation): "no listing for the function".
The decomp's split assembly has no `glabel` for it. Splat lists the block
of handwritten library code at `0x8003A960` (0x5C8 bytes) as one function,
`func_8003A960`, which holds three: `0x8003A960`, `0x8003ABF0` and
`0x8003AD90`, each ending in `jr $ra`. The callers (race `0x80064AA4`,
`0x8006A45C`, `0x800857FC`, `0x80085898`, `0x8008650C`) already call
`func_8003AD90`, and the recompiled code has a function there. Only the
body's own lookup used the `glabel` table; callees were already followed
by address (RA44's library code).

### Change

- `decomp_asm.py`: `Program.piece(a)`, the instructions of a function
  with its own `glabel` or, inside another's, from `a` to the `jr $ra` and
  slot no earlier branch jumps past. Only when `a` starts a piece (the code
  before it, past nop padding, ends in a `jr $ra` and its slot; `a` is
  not that slot), something names `a`, and no branch or jump of the piece
  leaves it. `flow()` takes the piece too, with the listing's operands.
- `thunk_gen.py`: a body's listing (and its caller-area stores) come from
  `piece`.
- `coverage.py`: a port at an address the decomp index has no `glabel`
  for (the index reads labels too) gets its own row when its source file
  names that address; any other unindexed port is still an error.
- `decomp_calls.toml`: `0x8003AD90` wired, opt-in (104 bodies). The
  generated code of the 103 already wired is unchanged (`thunk_gen.py
  check` current before the toml change).
- Tests: a synthetic block of four pieces (one called, one that nothing
  names, a return's slot, one whose branch leaves it); `0x8003AD90`'s
  analysis from the real listings (`0x8003AD90` to `0x8003AF24`, no call
  sites); a coverage row for such a port. Tool tests 114.

`thunk_gen.py report`: 114 of 129 bodies can be wired (was 113); nothing
else changed. Left: 13 bodies without modeled memory (the decomp's), and
main `0x8001A394`, race `0x8006F100`, `0x8007DAF4` (unreached).

### Results

| Run | Result |
| --- | --- |
| `0x8003AD90` + defaults, checks off (DEMO0..2, scripted race, menus, ending) | DEMO0..2 in their recorded digests; all finished; 0 declined, 0 dropped, no body stops; calls 4,578 / 331 / 1,529 / 5,082 / 4,948 / 1,780 |
| `0x8003AD90` only, `RA_NATIVE_CHECK=1` (DEMO0..2, race, menus) | DEMO0..2 in their digests; every call checked and matched, 0 diverged, 0 abandoned: 16,509 |
| the same, `RA_NATIVE_CHECK_FAULT=1` (DEMO0, race) | caught on every checked call (4,578 and 5,415) |

It is a leaf (no call), so rule 4 does not apply. Credit (`self_avg` of
the checked originals, weighted by checked calls): 219.

Proposed for acceptance: `0x8003AD90`, credit 219.

### Accepted (2026-12-21)

Pinned with `thunk_gen.py accept`, credit 219 (the source unchanged since
the checks). On by default in Modernized: 110 decomp bodies, 117 ports
with the hand-written ones.

| Run (defaults, no checks) | Result |
| --- | --- |
| DEMO0..2, scripted race, menus, ending, ending2, ARENA, cards, pause, equip, codes, car, story and light routes | DEMO0..2 in their recorded digests; all 15 finished; 0 declined, 0 dropped, no body stops, 0 diverged; `0x8003AD90` 30,757 calls; resume points 5,654 real resumes, all came back |
| the same with `RA_RESUME_FORCE=1` (but ARENA and pause) | DEMO0..2 in their digests; all 13 finished; 882,154 of 882,154 forced resumes came back, 0 declined, 0 dropped |

## RA79 - Matched C as bodies (stage 3)

Status: Done (2026-12-22). User accepted.

After RA78 nothing was left on this side of the bridge: every body the
decomp writes against modeled memory (`decomp/src_nonmatching/`) is wired
or refused for a reason that is the decomp's. The census (RA52) found the
race is not host-CPU bound, and the functions that cost the most guest
cycles have no modeled body at all. The decomp's matched C
(`decomp/src/`, 1,010 files) is the larger source: it compiles to the
original bytes, but with raw pointers, so it cannot run on the host as it
is. Only 6 of the 1,010 use GTE inline assembly.

### Change

- `tools/local/c_port.py` (new): translates one matched file into a
  modeled-memory body (documentation/03, "Matched C as bodies"). `gcc -E`
  with the decomp's include path, then pycparser (`pip install
  pycparser`); the decomp's types laid out as MIPS o32; every pointer a
  guest address (`psx_u32`), pointer arithmetic scaled by the guest size;
  every access of guest memory a `psx_r*` / `psx_w*` at its address (site
  = the function's address); plain `char` unsigned; division by anything
  but a nonzero constant through `psx_div_*`; a variable shift masked to 5
  bits; read-modify-write as one evaluation of the address. Phase 1
  refuses calls, floating point, inline assembly, string literals,
  bitfields, struct values, local arrays or records, static locals, the
  address of a local, function pointers, 64-bit integers and a global
  with no known address. `c_port.py report` lists every file and why.
- `thunk_gen.py`: `[[matched]]` entries in `decomp_calls.toml` (`file`
  under `decomp/src/`). The body is the translation (made into
  `build/ra_matched`, never committed); its pin is the translation's hash,
  so a change of the source or of `c_port.py` leaves an accepted one
  opt-in. Their thunks and `ports.def` lines sit under
  `#ifdef RA_DECOMP_MATCHED`.
- `recomp/CMakeLists.txt`: `c_port.py write` for each matched entry at
  configure time; if every one translates, `RA_DECOMP_MATCHED=1` and the
  translations join the build (`-fwrapv`); if any fails, only these bodies
  are left out.
- `native_registry.c`: `RA_NATIVE` takes a name prefix (`Matched*`), and
  its buffer is 8 KB (a list of 137 names was cut at 1 KB).
- Framework (patch): `FO_MAX_OVERRIDES` 512 -> 1024 (`FO_INDEX_BITS` 11);
  the bridge now registers 527 overrides.
- `decomp_asm.def_value` (found by the checks, below): a load names a
  fixed address only when its base is the `lui %hi` of the same symbol
  (`_plain_load`). `lui $at, %hi(D_X); addu $at, $at, $v0; lw $v0,
  %lo(D_X)($at)` reads `D_X[i]`; the thunk had replayed `$v0 = D_X`.
- `decomp_calls.toml`: 136 `[[matched]]` leaves, opt-in, no credit: those
  that translate, that `thunk_gen.py report` accepts, that the coverage
  runs reach and that no port replaces yet.
- Tests: `test_c_port.py` (layout and pointer scaling, globals, division
  and shift forms, refusals, a record walk compiled and run against a
  guest RAM with `char` signedness, a zero divisor stops), and an indexed
  symbol load has no replay value. Tool tests 121.

`c_port.py report` (decomp at `c9f86287`): 207 of 1,010 files translate.
Refused: 578 for calls, 180 for a local array or record, 25 for struct
values, parameters or returns, 9 for bitfields, 3 for floating point, 6
that pycparser cannot parse (GTE inline assembly), 1 for a 64-bit
integer. Of the 207, `thunk_gen.py report` wires 198; 137 of those are
reached in the coverage runs and not replaced by a port.

### The check that found a bug

With every call checked (DEMO0, DEMO1), main `0x8001B55C` diverged on
about 45% of its calls (701 of 1,549 in DEMO0), always in `$v0`. The
translation is right (`D_80054830 = D_800546F4[D_80098EC8]`); the thunk
was not. The function is void, but the checker compares `$v0`, which the
original leaves holding the loaded element; `def_value` took the load for
one of `D_800546F4` itself. With the fix `thunk_gen.py` refuses the body
(`$v0` not reproducible, and a caller may read it), so it is not wired.

The same load shape is in the accepted race `0x80065588` (the car setup,
credit 151): its thunk replayed `$v0 = D_8008685C` for
`D_8008685C[D_80099948]`. Its checks matched because the index was 0 on
every checked call. Now its `$v0` is found dead at the return (no caller
reads it), so the thunk no longer writes it and the checker skips it, as
for the other such bodies. Its pin is unchanged (the source is); the runs
below check it again.

### Results

The 136 bodies, opt-in (`RA_NATIVE` names them; `Matched*` is all of
them). The two hot menu bodies (`0x80066AA0`, `0x80073134`: 102M calls
on the menus and ending tours) are checked every 50th call; the other 134
on every call.

| Run | Result |
| --- | --- |
| defaults, checks off (DEMO0..2, scripted race) | DEMO0..2 in their recorded digests; all finished; 0 declined, 0 dropped, no body stops (race `0x80065588` with its `$v0` change) |
| all 136 + defaults, checks off (DEMO0..2, race, menus, ending) | DEMO0..2 in their recorded digests; all finished; all 136 reached, 187,285,316 calls; 0 declined, 0 dropped, no body stops |
| the 134 + `0x80065588`, `RA_NATIVE_CHECK=1` (DEMO0..2, race, menus, ending) | DEMO0..2 in their digests; all finished; 2,829,500 checks, all matched, 0 abandoned, 0 declined; `0x80065588` 43 of 43 |
| the hot two, `RA_NATIVE_CHECK=50` (menus, ending) | 2,064,703 checks, all matched |
| main `0x800205D8` alone, `RA_NATIVE_CHECK=1` (DEMO0, DEMO1, race) | 3 of 3 matched (its one caller is `0x80065588`; with that body checked, its callees run as recorded originals, so it needs that body off) |
| the same sets, `RA_NATIVE_CHECK_FAULT=1` (DEMO0, race, menus; the hot two on ending; `0x800205D8` on DEMO0) | caught on every checked call: 1,415,875, 670,257 and 1 |

All 136 are leaves (no call), so rule 4 does not apply. Credits
(`self_avg` of the checked originals, weighted by checked calls), to go
in `decomp_calls.toml` on acceptance (`Matched` dropped from the names):

```
Main80011F80 22  Main80012074 6  Main8001255C 6  Main80013A74 28
Main80013AAC 25  Main80013AD8 15  Main80013E3C 7  Main80014068 45
Main80014F98 48  Main80015EA4 37  Main8001649C 166  Main80016B94 9
Main80017368 264  Main80017918 3  Main80018330 30  Main80018640 8
Main80018888 3  Main800188A0 4  Main80018D9C 13  Main80018F50 24
Main80019014 3  Main80019020 4  Main8001B1A0 77  Main8001B424 8
Main8001B61C 14  Main8001FC7C 102  Main8001FF88 28  Main80020068 10
Main80020090 21  Main800200D4 20  Main800205D8 7  Main8002090C 9
Main80020928 23  Main80021470 5911  Main80021580 17  Main80021638 5
Main800223A4 15  Main80022428 20  Main800224C4 4  Main800234DC 6
Main80023534 7  Main800239DC 4  Main80023DF8 13  Main80023ECC 5
Main80024110 19  Main800251DC 5  Main800251F0 4  Main80025EC0 15
Main800271C0 7  Main800271E8 7  Main800272EC 7  Main80027300 16
Menus80060C3C 33  Menus800634F8 5  Menus80063504 49  Menus8006370C 49
Menus80066AA0 11  Menus80068BB8 6  Menus800696E0 958  Menus80069C28 142
Menus8006A71C 5  Menus80073014 3  Menus800730B0 4  Menus80073134 8
Menus80073164 4  Menus80075890 218  Race8005EDEC 6  Race8005FC48 21
Race8005FD28 9  Race8006049C 40  Race800611A4 3  Race80062DA4 2
Race800631A8 2  Race80063768 14  Race800637A4 12  Race800637E4 12
Race80063804 2  Race800638F4 34  Race80063A14 40  Race80063EDC 27
Race80063F28 2  Race80063F30 20  Race80063F80 2  Race80063F88 11
Race80063FA4 2  Race80064274 23  Race800657C0 36  Race80065800 3
Race8006580C 3  Race80065818 7  Race8006583C 11  Race80066110 7
Race80067C4C 76  Race8006822C 30  Race80069588 68  Race80069DEC 28
Race80069FE0 40  Race8006B080 5  Race8006B498 9  Race8006D51C 30
Race8006EBBC 4  Race8006F198 9  Race8006F1B8 10  Race80070154 26
Race800713FC 2  Race80072C30 42  Race8007462C 15  Race80075498 767
Race800759C0 526  Race80075BFC 1029  Race80076BD4 4  Race800781D4 51
Race800783C4 2  Race80078988 24  Race80078DCC 2  Race800796E0 5
Race80079BFC 18  Race8007A214 40  Race8007E4CC 12  Race8007E590 42
Race8007F578 19  Race8007F758 61  Race8007F8F0 74  Race8007F9C8 14
Race800802E4 5517  Race800805B0 2  Race800805B8 2  Race80082304 85
Race80082558 13  Race80082584 16  Race800825B0 22  Race800832D8 29
Race8008412C 5  Race80084D44 40  Race800851D0 2  Race800855B0 9
```

Sum 17,848; the largest are main `0x80021470` (5,911) and race
`0x800802E4` (5,517).

Proposed for acceptance: the 136, with these credits.

### Accepted (2026-12-22)

Pinned with `thunk_gen.py accept` (the translations unchanged since the
checks), credits as above in `decomp_calls.toml`. On by default in
Modernized: 246 decomp bodies, 253 ports with the hand-written ones.

The pin check of the matched bodies had a bug: the translation pins were
compared before RA40's check reset the list of changed bodies
(`RA_DECOMP_CHANGED`), so a changed translation would have warned but
stayed on. The list is now reset once, before both checks; with a pin
changed by hand the body is named in `RA_DBODY_CHANGED` (stays opt-in),
with the real pins it is empty.

| Run (defaults, no checks) | Result |
| --- | --- |
| DEMO0..2, scripted race, menus, ending, ending2, ARENA, cards, pause, equip, codes, car, story and light routes | DEMO0..2 in their recorded digests; all 15 finished; all 136 reached, 330,837,417 calls; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` (but ARENA and pause) | DEMO0..2 in their digests; all 13 finished; 886,752 of 886,752 forced resumes came back (5,297 real ones), 0 declined, 0 dropped, no body stops |


## RA80 - Matched C with calls (RA79 follow-up)

Status: Done (2026-12-25). User accepted.

RA79 took the matched leaves. Of the 1,010 matched files, 578 were
refused only for their calls. This job lets `c_port.py` translate those,
with each callee reached through a thunk, as for the modeled bodies.

### Change

- `c_port.py`: calls to `func_<address>` (or a named callee from the
  symbol files), declared after `psx_mem.h` with pointers as guest
  addresses. An expression's calls run first, innermost first and left to
  right, each into a temporary, as the original compiler orders them (gcc
  2.x `preexpand_calls`). `&&`, `||`, `?:` and the comma keep their order;
  where their operands call, the rest of the expression may not access
  guest memory. Refused: calls through a pointer and to variadic
  functions. The leaves' translations are byte for byte as in RA79 (their
  pins hold).
- `thunk_gen.py`: a matched body with resume points or C call tags is
  transformed at build time from its translation
  (`RA_DECOMP_MATCHED_RESUME`); the matched bodies' resume sites come last
  in the table, under `RA_DECOMP_MATCHED`, so the others keep their index.
  Two refusals the checks asked for (documentation/03): a main body's
  callee in the overlay range must start a function of race, and a
  replayed load must have no store between it and its use that may write
  the variable (`decomp_asm.def_value`, `thunk_gen.addr_taken`).
- Report: `dropped_first` (callee and return address of the first dropped
  guest call) and `dropped_escape` (the scheduler escape that dropped it).
  The framework counts the interrupt path's thread switches in that ring
  too (`psx_sched_note_escape`); before, they dropped host frames without
  moving the escape count.
- Tables: `RA_RESUME_MAX` 1024, framework `FO_MAX_OVERRIDES` 2048.
- `decomp_calls.toml`: 252 `[[matched]]` entries with calls, opt-in, with
  credits from the checks (sum 33,315). Ten are not listed, each with its
  reason in the file: main `0x80015FEC` and `0x80018828` (the checks found
  them, above), two wrappers whose callee stays switched out past the
  checker's limit, two wait loops, and four start-up functions that no
  check run reached.

### Checks

| Run | Result |
| --- | --- |
| every call checked, in passes until each body was checked (DEMO0..2, scripted race, menus, ending) | all finished, digests kept; the 250 non-hot bodies: 1,113,698 of 1,113,708 calls checked, all matched but `0x80015FEC` and `0x80018828` (dropped). Not compared: 10 calls (one abandoned at a thread switch, nine run natively while another check was open) |
| the hot two (menus `0x80073020`, main `0x80026170`), every 50th call (DEMO0..2, race) | 1,041,646 checks, all matched; digests kept |
| fault control on DEMO0, each pass's set and the hot two | caught every checked call (60,223, 55,564, 56,195, 215,918) |
| defaults only | DEMO0..2 in their digests; 0 declined, 0 dropped, no body stops |
| everything on, no checks | **failed**: DEMO2 and the menus tour ran wild (body stops, over 5,500 declines), one dropped guest call each; the scripted race finished with one dropped call; DEMO0, DEMO1 and ending clean |

The dropped calls had no switching callee. The report's escape entry
shows the cause (documentation/03, "Every call is a resume point"): the
game's interrupt handler asks for a thread switch, and the framework
makes it at the next interrupt poll inside whatever guest code runs, here
three calls below the body's callee. Every body with calls was exposed,
the accepted ones too; the many RA80 bodies only made it likely. RA81
makes every call a resume point. The runs above, repeated on that build
with every body on, are in RA81's table: all finished, 0 dropped.

### Open

- Rule 4 is not met for 10 bodies: no route reaches any of their calls
  (they return before them), forced or not. Main `0x80025FB4`,
  `0x8002609C`, `0x80026130`, `0x80026170`, `0x800261F0`, `0x8002635C`,
  `0x800264CC`, `0x80027064`; race `0x8007F86C`, `0x80080378`. Their
  checked calls all matched. They stay opt-in.
- Rule 1 is not met on the final build for menus `0x8006BF48` (one call
  and a return): its callee stays switched out past the checker's limit
  (`RA_CALLREC_MAX_ESCAPES`) on every route, so all its 51 checks were
  abandoned. One check matched before RA81. Two wrappers of the same kind
  were left out above. It stays opt-in.

### Accepted (2026-12-25)

241 of the 252 pinned with `thunk_gen.py accept`, the 11 above not. On by
default in Modernized: 487 decomp bodies, 494 ports with the hand-written
ones.

| Run (defaults, no checks) | Result |
| --- | --- |
| RA81's 15 routes | DEMO0..2 in their recorded digests; all finished; every accepted body reached, 968,067,219 calls; 672,137 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 324,752,707 forced resumes, all came back, and 679,046 real ones |
| RA77's staged menus route with `RA_RESUME_FORCE=1` | main `0x800195B4` 6 / 6 and `0x80019698` 11 / 11 forced resumes came back, 82,451,749 in all; 0 declined, 0 dropped. Three waits for a phase ran out, as in RA77, where the probe did the same with the bodies off |

## RA81 - Every call is a resume point (RA80 follow-up)

Status: Done (2026-12-25). User accepted.

A body survives a thread switch inside its guest call only at a resume
point (RA43), and those were placed only where the callee itself can
switch. An interrupt can switch inside any callee (RA80), so every call
of every wired body has to be one.

### Change

- `thunk_gen.py`: every call site of a body is a resume point; a body
  where one cannot be is refused. `thread_hazard` still names the calls
  that switch by themselves.
- `c_lower.py` (new): rewrites a body that `resume_xform.py` refuses as
  written, so that every call is a statement or the right side of an
  assignment (a call in a condition, beside an assignment, in a statement
  expression or a `switch`). The other bodies keep their text.
- Tight frames: frame record addresses formed again instead of spilled;
  the variables below the header, in the callee's register argument area,
  where those callees leave it alone (`val_off`: main `0x8001294C`);
  `home = true` in `decomp_calls.toml` for a record in the argument home
  area, refused unless every caller leaves it alone (`home_in_use`). Set
  for main `0x80014400`, race `0x80060A88`, `0x800611B0`, `0x80072550`,
  `0x80078228`, `0x8007A4A4`, `0x8007E05C`, `0x8007E3F0` and `0x8007ECC0`.
- A callee that stores into its own stack arguments (`0x80034DD4`) moves
  the record above them; the callee-area scan follows a frame lowered
  after the prologue (`0x80038DE8`) and library code after a BIOS stub
  (`0x80029C24`).
- Tables: 919 resume sites, `RA_RESUME_MAX` 2048, framework
  `FO_MAX_OVERRIDES` 4096 (`FO_INDEX_BITS` 13).

All 321 wired bodies with calls take a resume point at every call (69
accepted, 252 RA80), 919 sites; before, 47 of them could not. 33 bodies
go through `c_lower.py`.

### Found by the checks

A first version gave 5 tight bodies a one-word header: `$ra`, the point
and a 7-bit check. The checked menus tour (2026-12-24, frame 18132)
aborted in main `0x8001294C` (heap free): the original, running for a
check, returned from its first call, and the `$s0` it had saved in the
record's place (`0x80109160`, a heap pointer) passed for a record, so the
body continued in its error path. 1,039 of the 131,072 aligned heap
addresses pass at that slot. Every header is two words again, a full word
of it tag; the runs before the fix do not count for the acceptance.

### Checks

All on the build with the two-word headers. "15 routes": DEMO0..2, the
scripted race, the menus, ending, ending2, ARENA, cards, pause, equip,
codes, car, story and camera routes; "six": the first six of them.

| Run | Result |
| --- | --- |
| everything on (505 ports), no checks, 15 routes | all finished, DEMO0..2 in their digests; 0 declined, 0 dropped, no body stops; 674,525 real resumes |
| the same with `RA_RESUME_FORCE=1` | the same; 326,430,772 forced resumes, all came back, and 675,856 real ones |
| the same, camera route twice more, for race `0x80060074` | its three points 209 / 209 each; 42,054,737 forced resumes, all came back |
| defaults only, six routes | all finished, digests kept; 0 declined, 0 dropped |
| the 319 non-hot bodies with calls, `RA_NATIVE_CHECK=1`, in passes until each was checked (six routes, the other nine, then the camera route until race `0x80060074` came up, on the seventh try: 209 / 209) | 318 bodies, 1,975,283 calls checked, all matched; the one left is menus `0x8006BF48` (RA80's open item). Not compared: 67 checks abandoned at thread switches and 11 calls run while another check was open (menus `0x8006BF48`, `0x8006BF90`, main `0x80025D00`, `0x8002261C`, `0x80025150`) |
| the hot two (menus `0x80073020`, main `0x80026170`), every 50th call (DEMO0..2, race) | 820,619 checks, all matched; digests kept. The race did not finish in its 25 minutes at this rate |
| the hot two, every 1000th call (race, menus, ending) | 139,149 checks, all matched; all finished |
| fault control: DEMO0 and the race with the 319, DEMO0 with the hot two | caught every checked call (113,793 and 179,462) |

Over the unchecked runs 846 of the 919 points came back at least once
(777 forced, 69 by a real switch only); no route calls the other 73. Of
the 321 bodies 12 had no resume: the 10 in RA80's open item, and main
`0x800195B4` and `0x80019698`, whose one point needs RA77's staged route
(repeated with RA80's acceptance: 6 and 11 forced resumes came back).

### Open

- One checked DEMO0 run on the earlier build (2026-12-24) ended with a
  lost debug connection and left no crash dump. Not explained; every
  DEMO0 run since finished.
- The hand-written ports and wrappers that call guest code still have no
  resume record.

## RA82 - The decomp's new bodies (RA81 follow-up)

Status: Done (2026-12-27). User accepted.

The decomp added modeled-memory bodies on 2026-12-23 to 2026-12-25. Ten
of them can be wired, are run by the check routes and had no port yet.

### Change

`decomp_calls.toml`: ten `[[body]]` entries, opt-in, with credits from
the checks (`self_avg`, sum 1,380). 502 bodies are wired, 950 resume
sites; the existing 492 bodies' code differs only in the resume table's
numbering.

| Function | What it does | Credit |
| --- | --- | --- |
| main `0x80017154` | frees the heap blocks and the sound bank of the race and menu set-up (left out in RA65) | 102 |
| main `0x80019030` | draws one character of a text | 319 |
| main `0x800334F4` | SDK: semi-transparency bit of a packet | 9 |
| main `0x8003D1A0` | SDK soft float: float to int | 32 |
| main `0x8003D420` | SDK soft float: int to float | 66 |
| main `0x8003D94C` | SDK soft float: multiply | 94 |
| main `0x80045378` | SDK: compacts the sound memory table | 300 |
| main `0x80045680` | SDK: frees a sound memory block | 41 |
| race `0x80061644` | race function, 1,076 bytes, six calls | 364 |
| race `0x800844A8` | moves an item node to the free list | 53 |

Not wired: main `0x8001A394`, race `0x8006F100` and `0x8007DAF4` (no
route runs them), and the files `thunk_gen.py` refuses.

The decomp withdrew eight of its own entries on 2026-12-25, among them
bodies accepted here (race `0x80071280`). The fault is in its test stubs;
the body text is unchanged, so the pins and the checks here stand.

### Checks

"15 routes" and "six" as in RA81.

| Run | Result |
| --- | --- |
| every call checked, two passes over the six routes (the second for main `0x8003D420`, which in the first ran only inside other checks) | all finished, DEMO0..2 in their digests; 649,033 calls, all matched, none abandoned |
| fault control: DEMO0, race, menus, the same two sets | caught every checked call (116,354 and 252,126) |
| everything on (515 ports, the ten named), no checks, 15 routes | all finished, digests kept; all ten reached, 991,906,102 calls; 676,621 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 327,379,930 forced resumes, all came back, and 683,526 real ones |
| defaults only, six routes | all finished, digests kept; 0 declined, 0 dropped |

A first round of the 15 routes does not count for the ten: it ran with
`RA_NATIVE=all,Matched*`, and `all` leaves opt-in bodies off that are not
named. The repeat checks in the report that all ten are on.

Of the ten bodies' 31 resume points 26 came back in the forced runs. Not
reached: three in race `0x800844A8` (its six others came back), and the
only one of main `0x8003D1A0` and of `0x8003D94C`.

### Open

- Rule 4 is not met for main `0x8003D1A0` and `0x8003D94C`: their one
  call reports a numeric overflow, which no route produces. They stay
  opt-in, as the 10 bodies of RA80.
- In the first round (the ten off), one of 19,194,628 forced resumes of
  menus `0x80073020` (RA80, a wait loop) in ending2 did not come back:
  not declined, no dropped call, the route finished. Not explained. The
  game may have quit, or left the loop's thread, between the forced
  return and the resume. The repeat of the route and ten short runs that
  quit in that loop (52,071,869 forced resumes) had no such case.
- The decomp withdrew 22 more entries on 2026-12-27 (its R252), among
  them main `0x80017154` and race `0x80061644`, accepted here, and
  several accepted earlier. The ground is again its test stubs (reads and
  critical sections they leave out, or effects not proved); for most it
  is a ruling on the proof, not the finding of a defect. The body text is unchanged, and the
  thunks here call the guest's own functions, not those stubs. If a
  restored body changes, its pin turns it off until it is checked again.

### Accepted (2026-12-27)

Eight of the ten pinned with `thunk_gen.py accept`, main `0x8003D1A0` and
`0x8003D94C` not. On by default in Modernized: 495 decomp bodies, 502
ports with the hand-written ones.

| Run (defaults, no checks) | Result |
| --- | --- |
| 15 routes | DEMO0..2 in their recorded digests; all finished; all eight reached, 1,000,378,260 calls; 675,699 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 325,914,608 forced resumes, all came back, and 680,760 real ones |

## RA83 - Thread switches in hand-written ports and options (RA81 follow-up)

Status: Done (2026-12-28). User accepted.

A guest thread switch drops every host frame, and an interrupt can ask for
one inside any guest call (RA81). The decomp bodies resume from their
records; the hand-written ports with calls and the options' wrappers could
not, and their misses were not counted.

### Change

- Hand-written ports (`CarMoveStep`, `SteerOscillate`, `BodyLerp`): at
  each call they hold the original's `$s` registers and frame
  (`ra_call_exact()`), so after a switch the original's own code finishes
  the function.
- Wrappers with work after the original (draw distance, camera options,
  catch-up off, quick restart): that work is a function of saved values
  (`ra_wrap_original()`), which an override at the caller's return address
  runs when the wrapper was dropped. `native/guest_returns.def` lists the
  8 call sites and 17 return addresses.
- The checker compares `$s0`-`$s8`, `$gp` and the frame at such calls
  (new faults 4 and 5). `RA_SWITCH_FORCE=N` makes real switches in every
  Nth such call; the report has a `guest_returns` section.
- `ra_option_wrap()` / `ra_option_original()`: options register before the
  ports and run the port of the same function inside the wrapper (below).
- `menu_tour.py --route restart`: quick restart three times, a plain
  pause, the camera views; fails when a restart does not happen.

Design: documentation/03-hybrid-decomp-bridge.md, "Host frames and thread
switches" and "Options and ports of one function".

### Found: options shut out by accepted ports

One address holds one override. The options, except catch-up, registered
after the ports, so a port accepted for a function an option wraps took
the address and the option was refused; the only sign was a log line that
a normal build does not show.

- Camera distance and field of view (race `0x8006F1B8`, `0x8006F198`):
  refused since RA79 (2026-12-22). From the code; not run on that build.
- Quick restart (race `0x8006B094`, on by default): since RA80
  (2026-12-25). Select + Start only paused; seen in a run.

No route used either one. Now all options register first, the report lists
each with `registered`, and `test_guards.py` checks the order. All 502
default ports stay on: `MatchedRace8006B094` handled its 3,236 calls in
the restart route inside the wrapper.

### Checks

All on the final build; 77 runs, all finished. "15 routes" and "six" as in
RA81.

| Run | Result |
| --- | --- |
| the three ports, every call checked, six routes and the camera route | 120,693 calls, all matched, none abandoned |
| faults 1, 4 and 5 (DEMO0, race) | 1: all 32,293 checked calls caught. 4 and 5: 19,417 and 20,085, in DEMO0 every call that makes a guest call (8,728) |
| all 502 default ports, every call checked (DEMO0, race) | 244,372 calls, all matched; 2 checks abandoned (main `0x80025D00`, as in RA81) |
| defaults, 15 routes and restart | DEMO0..2 in their digests; 1,050,085,908 calls; 743,141 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_SWITCH_FORCE=1` | the same; 171,166 forced switches, the call or wrapper finished after every one |
| `RA_SWITCH_FORCE` 2, 3, 5, 7 (DEMO0, race) | digest kept, none lost |
| camera 130 % / 110 % / 75 degrees and catch-up off (race, restart) | distance 720 -> 936, height 180 -> 198, projection 250 -> 209; quick restart works; none lost |
| the same with `RA_SWITCH_FORCE=1` (race, restart, camera route) | the same values, none lost |
| `RA_RESUME_FORCE=1`, 15 routes | digests kept; 332,737,340 forced resumes, all came back |
| `RA_RESUME_FORCE=1` with `RA_SWITCH_FORCE=3` (DEMO0, race) | digest kept; 27,334,165 forced resumes, all came back; none lost |

In the 33 runs without forced switches the game's own switches dropped
the draw distance wrapper 40 times; each was finished. Before, those
frames lost the extra scenery.

A forced switch landed in six of the eight call sites and three of the six
wrappers. Never in `0x80066B64` and `0x80066B78`, nor in catch-up, camera
distance and field of view, with N = 1, 2, 3, 5 and 7: their callees seem
not to reach an interrupt poll.

Runs before the options fix do not count. One of them (restart route,
forced switches) froze at 10:20 while Windows reported low virtual memory;
the route passed with the same setting afterwards.

### Open

- A save state or rewind point taken between a drop and the return (less
  than a frame) does not hold the wrapper's saved values.
- While a check is recording a function that calls a wrapped one, that
  call runs without the option, so quick restart may not react in a run
  with `RA_NATIVE_CHECK`.

## RA84 - Checks across long waits (RA80 follow-up)

Status: Done (2026-12-29). User accepted.

RA80 left three one-line wrappers unchecked: their callee stays switched
out past the checker's 256 scheduler escapes.

### Change

- `RA_NATIVE_CHECK_WAIT=N` sets that limit (0: none; default unchanged).
  One check is open at a time, so it is for runs with only the waiting
  ports in `RA_NATIVE`.
- The checker knows the returning thread by the call site, `$sp` and now
  also the saved registers it held at the call.
- The report has `check_wait`: the limit, the longest wait that came back
  and the port whose check was still open at the end.

| Function | What it does | Result |
| --- | --- | --- |
| menus `0x8006BF48` | plays movie 0 (`0x8006ABA8`) | checked; opt-in since RA80, credit 11 |
| menus `0x8006BF6C` | plays movie 1 | wired opt-in, checked; credit 11 |
| main `0x80024D3C` | the boot code's start of the thread scheduler | not wired: called once, it never returns, so no check can complete, and it would hold the checker for the whole run |

### Checks

"15 routes" and "six" as in RA81.

| Run | Result |
| --- | --- |
| the two, every call checked, no limit, 15 routes | all finished, DEMO0..2 in their digests; 34 calls (17 each), all matched, 0 abandoned; every one waited, up to 2,307 escapes. Two more calls of `0x8006BF48` were still waiting when the route quit |
| the same with the default limit (codes; an earlier build that also had main `0x80024D3C`) | no check completed, as in RA80 |
| fault 1 (codes, DEMO0) | caught all 4 checked calls |
| all 502 default ports, every call checked (DEMO0, race) | 244,194 calls, all matched; 2 checks abandoned (main `0x80025D00`, as in RA83) |
| defaults and the two, 15 routes | digests kept; 1,016,369,075 calls; 684,169 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 328,481,596 forced resumes, all came back, and 679,242 real ones |

Rule 4: a movie switches threads every time, so the two calls cannot be
forced; their real resumes stand in (34 in each of the last two
rows).

### Open

- Of RA80's bodies only the ten whose calls no route reaches stay opt-in.

### Accepted (2026-12-29)

Both pinned with `thunk_gen.py accept`. On by default in Modernized: 495
decomp bodies, 504 ports with the nine hand-written ones. (RA80 and RA82
give 487 and 495 decomp bodies; counted this way they were 485 and 493.
Their port totals, 494 and 502, are right.)

| Run (defaults, no checks) | Result |
| --- | --- |
| 15 routes | DEMO0..2 in their recorded digests; all finished; 1,010,630,990 calls, 36 of them of the two; 684,623 real resumes, 34 in the two; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 328,820,252 forced resumes, all came back, and 679,115 real ones, 34 in the two |

The other two calls, of `0x8006BF48`, were still waiting when their route
quit, as in the checks.

## RA85 - Plain C port bodies (RA82 follow-up)

Status: Done (2026-12-29). User accepted.

Of the decomp's port bodies 19 had no port here; the coverage routes reach
ten of them. `thunk_gen.py` refused seven of the ten because they are plain
C, not written on `psx_mem.h`.

### Change

- `c_port.py` (RA79, matched C) also takes a plain C body of
  `decomp/src_nonmatching/`: `NON_MATCHING` defined, `__builtin_memcpy`
  between a guest address and a local, small local arrays with constant
  subscripts ([bridge document](../documentation/03-hybrid-decomp-bridge.md)).
  The translations of the 389 matched bodies are unchanged (no pin moved).
- `decomp_calls.toml`: six `[[matched]]` entries marked `plain`, opt-in.
  509 bodies are wired, 957 resume sites. `progress.py` counts them with
  the port bodies.

| Function | What it does | Credit |
| --- | --- | --- |
| main `0x80012640` | sets up the heap, once at start-up | 40 |
| main `0x80014184` | ground distance of two positions, with a limit | 33 |
| main `0x80014E80` | is a point inside a widened box and ellipse | 59 |
| main `0x8001AB24` | puts a coordinate node between a node and its parent | 59 |
| race `0x8005F1E4` | palette and texture page words of a sprite | 84 |
| race `0x8006A2A8` (`Race_CarNodeMatrix`) | rotation and position of a car part | 39 |

Not wired: race `0x800860F4` (it passes a local record to its callee) and
the plain bodies no route reaches (main `0x800132C8`, `0x80014FE4`,
`0x8001507C`, `0x80020C2C`, `0x800218F0`). Reached, and refused for other
reasons: main `0x800271FC` ($v0 at the return), main `0x80043CA4` (a call
the C does not have) and race `0x800841C4` (an indirect call).

### Checks

"15 routes" as in RA81.

| Run | Result |
| --- | --- |
| the six, every call checked, 15 routes (before the credits were set) | DEMO0..2 in their digests; 211,450 calls, all matched, 0 abandoned |
| fault 1 (DEMO0, race, menus) | caught all 71,594 calls; each of the six at least 3 times |
| final build: the six, every call checked (DEMO0, race) | 59,624 calls, all matched |
| final build: all 510 ports, every call checked (DEMO0, race) | 244,255 calls, all matched; 2 checks abandoned (menus `0x8006BF48`, below) |
| defaults and the six, 15 routes | digests kept; 1,019,909,622 calls; 681,479 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 330,346,052 forced resumes, all came back, and 682,631 real ones |

Rule 4: all six call sites of the three that call were forced on every
call (1,591 in all) and all came back.

### Open

- Menus `0x8006BF48` is on by default since RA84, so a check run of all
  ports at the default wait limit abandons its check once for each run;
  in RA83 and RA84 the abandoned one was main `0x80025D00`.

### Accepted (2026-12-29)

All six pinned with `thunk_gen.py accept`. On by default in Modernized:
501 decomp bodies, 510 ports with the nine hand-written ones.

| Run (defaults, no checks) | Result |
| --- | --- |
| 15 routes | DEMO0..2 in their recorded digests; all finished; 1,012,544,206 calls, 225,211 of them of the six; 681,872 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 329,656,709 forced resumes, all came back, and 680,563 real ones |

## RA86 - The refused port bodies (RA85 follow-up)

Status: Done (2026-12-30). User accepted.

RA85 left four functions the coverage routes reach and `thunk_gen.py`
refused, each for a reason of its own.

### Change

The four forms are described in the
[bridge document](../documentation/03-hybrid-decomp-bridge.md) (RA86). All
four are wired opt-in: 513 bodies, 968 resume sites. No pin of an accepted
body moved by this.

| Function | What it does | What was missing | Credit |
| --- | --- | --- | --- |
| race `0x800841C4` (`Race_GridEffectsUpdate`) | runs and retires the active effects | a call through a pointer (one of 17 handlers, from a table of 20 records) | 622 |
| race `0x800860F4` | a pulsing sprite | a record in its own frame given to its callee | 68 |
| main `0x800271FC` | takes a node out of a list | its $v0 (the new count), which three menus functions called through a table may pass on | 88 |
| main `0x80043CA4` | closes a sound bank | the listing also holds a routine nothing names | 43 |

- `RA_NATIVE_CHECK_FAULT=6` alters the first byte of a frame record at a
  call: the control for the new record compare.
- The report counted recorded calls for the first 256 entries of
  `callees.def` only; now for all (404).

### Checks

"15 routes" as in RA81. A check of `0x800841C4` hides the calls inside it,
so the other three were also checked without it.

| Run | Result |
| --- | --- |
| the four, every call checked, 15 routes (before the credits were set) | DEMO0..2 in their digests; 20,952 calls, all matched, 0 abandoned |
| the three without `0x800841C4` (DEMO0..2, race, menus) | 4,818 calls, all matched |
| fault 1 (DEMO2; the four, then the three) | caught all 3,720 calls |
| fault 6 (DEMO2, race `0x800860F4`) | caught all 478 calls |
| final build: the four, every call checked (DEMO2, race) | 4,863 calls, all matched |
| final build: all ports, every call checked (DEMO0, DEMO2, race) | 377,774 calls, all matched; 1 check abandoned in each run (menus `0x8006BF48`, see RA85) |
| defaults and the four, 15 routes | digests kept; 1,013,593,748 calls, 21,675 of them of the four; 678,304 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 329,779,777 forced resumes, all came back, and 680,075 real ones |

Rule 4: all 11 call sites of the four were forced on every call (459,835 in
all) and all came back.

### Found: an accepted body fell back to opt-in

The decomp changed `race_8006A348.c` (`DecompWheelSpinSteer`, race
`0x8006A348`) on 2026-12-30: its two calls now pass the raw guest address
instead of a host pointer made from it. Its pin no longer matched, so the
build left it opt-in, and the final build's runs above had 513 ports on, not
514. It was checked again in the final build:

| Run | Result |
| --- | --- |
| every call checked (DEMO0..2, race, menus, ending) | DEMO0..2 in their digests; 15,703 calls, all matched |
| fault 1 (DEMO0) | caught all 2,596 calls |

### Open

- The routes reach five of the 17 handlers `0x800841C4` can call (race
  `0x800852D4`, `0x800854EC`, `0x8008577C`, `0x80086308`, `0x8008649C`). The
  thunk calls whatever address the table holds, so the other twelve take the
  same path, but no run has shown it.
- Race `0x800860F4` is reached only in DEMO2, main `0x80043CA4` 58 times
  over the 15 routes.
- Ports the routes reach and the tool refuses: none left. Of the decomp's port
  bodies the unwired ones are those no route reaches.

### Accepted (2026-12-30)

The four pinned with `thunk_gen.py accept`, and `DecompWheelSpinSteer` pinned
again to its new source. On by default in Modernized: 505 decomp bodies, 514
ports with the nine hand-written ones.

| Run (defaults, no checks) | Result |
| --- | --- |
| 15 routes | DEMO0..2 in their recorded digests; all finished; 1,016,901,590 calls, 21,869 of them of the four and 23,620 of `DecompWheelSpinSteer`; 684,637 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 329,679,051 forced resumes, all came back, and 679,897 real ones |

## RA87 - Locals in the original's frame (RA86 follow-up)

Status: Done (2027-01-01). User accepted.

287 functions the coverage routes reach had matched C and no port. The
largest group, 145, was refused for one reason: their C has a record, an
array or a scalar whose address is taken, which the original keeps on its
stack and hands to its callees.

### Change

`c_port.py` gives each such local the place gcc gave it, and `thunk_gen.py`
holds the places against the listing (the rules are in the
[bridge document](../documentation/03-hybrid-decomp-bridge.md), RA87). Record
copies, brace lists, bitfields and functions as values came with it.

- 174 of the 287 now pass both tools. 162 are wired opt-in (98 race, 41 main,
  23 menus): 675 bodies, 1,539 resume sites. No translation of an accepted
  body changed, so no pin moved.
- The other twelve cannot be checked (boot code that never returns, wait
  loops, functions run only at start-up); `decomp_calls.toml` names them.
- `c_port.py write-all` and `thunk_gen.py transform @LIST` do in batches what
  the build started once per body: 30 s for all translations.

### Found by the checks

- **Two layout rules were wrong.** Race `0x8006B35C` and `0x80063024`
  diverged in 5 calls of DEMO1. A parameter whose address is taken stays in
  its word of the caller's argument area, and the end of a block gives no
  slot back. Both rules fixed; the listing check now asks that each place is
  used.
- **A resume record in the area a BIOS call may write.** With
  `RA_RESUME_FORCE=1` the game stopped at start-up in main `0x80012B78`: the
  BIOS function `open` stores into the 16 bytes at its caller's `$sp`, where
  the record was. The tool reads a callee's stores from its code, and a BIOS
  stub shows none. A thread switch in that call would have failed the same
  way. Now a BIOS call counts as one that writes there. This moved the
  records of eleven bodies: three new ones and eight accepted ones (main
  `0x80012C68`, `0x8001F974`, `0x8001F9F0`; menus `0x800717A4`, `0x80071990`,
  `0x80071B70`, `0x80071C2C`, `0x80071CDC`). The eight never failed: the BIOS
  functions they call leave those bytes alone in the bundled OpenBIOS;
  another BIOS may not. Menus `0x80071C2C`, `0x80071CDC` and `0x80071ECC` have
  `home = true` for the room.

### Checks

"15 routes" as in RA81.

| Run | Result |
| --- | --- |
| the 162, every call checked, six routes (DEMO0..2, race, menus, ending) | DEMO0..2 in their digests; 473,530 calls, all matched |
| the same, the other nine routes | 377,813 calls, all matched |
| all ports, every call checked (DEMO0, DEMO2, race) | 377,505 calls, all matched; 1 check abandoned in each run (menus `0x8006BF48`, see RA85) |
| fault 1 (DEMO0, the 162) | caught all 91,588 calls |
| fault 6 (DEMO0, the 162) | caught 52,676 calls, every one that names a frame record at a call; of the other 34,632, 30,283 are of bodies without one and 4,349 returned before their first call (4,278 more are leaves, where any fault is fault 1's) |
| after the record moved: the eleven, every call checked, six routes | 73,534 calls, all matched |
| the same without menus `0x80073174`, whose check hides the memory card bodies (cards, menus) | 29,668 calls, all matched; menus `0x80071B70`, hidden by `0x80071C2C`, alone in cards: 2 calls, matched |
| after the record moved: all ports, every call checked (DEMO0) | 142,564 calls, all matched; 1 abandoned as above |
| after the record moved: defaults and the 162, 15 routes | digests kept; 1,016,091,837 calls, 1,155,538 of them of the 162; 686,946 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 329,438,965 forced resumes, 2,277,606 of them of the 162, which all came back; 678,937 real ones |

- Each of the 162 matched in at least one call.
- Abandoned in these runs: menus `0x80072840` (a wait inside it), and menus
  `0x8006C810` and `0x80073174` on some routes. Menus `0x8006C810` matched with
  `RA_NATIVE_CHECK_WAIT=0`.

Rule 4: 522 of the 571 call sites came back from a resume. Two bodies have no
site a route reaches and stay opt-in: main
`0x80018980` (8 sites) and menus `0x80067898` (2).

### Open

- 39 more call sites, in 17 bodies, that no forced run resumed (paths the
  routes do not take): main `0x800206D8` (11 of 14), `0x80020A9C`,
  `0x80020EAC`, `0x80022080`, `0x8002414C`, `0x80025AC8`; menus `0x8006118C`,
  `0x8006F9EC`, `0x80071ECC`; race `0x80060FD0`, `0x800640F4`, `0x80064F90`,
  `0x80068B58`, `0x8006B35C`, `0x80070CA0`, `0x8007E7D8`, `0x80084C24`.
- One of 19,291,942 forced resumes of menus `0x80073020`, accepted before
  this job, did not come back in ending2: not declined, no dropped call, the
  route finished. RA82's open item, seen a second time, still unexplained.
- Of the 287, 113 are still refused: a resume record that does not fit, jump
  tables and `goto`, calls through a pointer, records passed or returned by
  value, variadic calls, floating point, inline GTE code and 64-bit integers.

### Accepted (2027-01-01)

160 of the 162 pinned with `thunk_gen.py accept`; main `0x80018980` and menus
`0x80067898` stay opt-in. On by default in Modernized: 665 decomp bodies, 674
ports with the nine hand-written ones.

| Run (defaults, no checks) | Result |
| --- | --- |
| 15 routes | DEMO0..2 in their recorded digests; all finished; 986,640,690 calls, 1,139,901 of them of the 160; 681,572 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 326,530,487 forced resumes, 2,280,718 of them of the 160, all came back, and 680,562 real ones |

Menus `0x80073020` lost no forced resume this time; its open item stays.

## RA88 - Bodies that branch (RA87 follow-up)

Status: Done (2027-01-02). User accepted.

RA87 left 113 functions with matched C that the routes reach and the tools
refused. This job takes the ones refused for their control flow or for the
place of their resume record.

### Change

`switch`, `goto`, labels and jump tables go through the tools
([bridge document](../documentation/03-hybrid-decomp-bridge.md), "Bodies that
branch"). A new `c_flow.py` tells apart calls of one callee by what can follow
them, where the order in the listing does not. Functions that set up their
frame late and callees without a prototype came with it.

- 37 bodies wired opt-in (9 main, 13 menus, 15 race): 712 bodies. No
  translation of an accepted body changed.
- Thirteen of them, race `0x80068EE8` and main `0x80019C70` have `home = true`:
  the record does not fit in the frame alone. That moved the record of six
  accepted bodies (main `0x80020114`, `0x80019C70`; menus `0x800738AC`; race
  `0x80080378`, `0x800804D4`, `0x80068EE8`), which were checked again.
- The checker folds a call that repeats the one before it exactly into a count
  (`callrec.c`), so a screen that polls for a button can be checked. Faults 7
  and 8 are its controls.

### Found by the routes: a body that hangs

Menus `0x8006DFA0`, the TOTAL CHAOS screen, was the 38th. Its check matched
over a whole visit (3,988,723 calls), and then the menus route hung in it: the
screen was drawn and no button did anything.

Its loop waits until menus `0x80073020` reports a button. That one and its
callee, main `0x80023264`, are native as well, so with the screen native no
guest code runs in the loop. Interrupts are taken in guest code only: the pad
was never read. A check cannot show this, because the replay hands the body the
recorded answers. Only a route that plays the screen does.

It is not wired; `decomp_calls.toml` says why. A scan of all 713 bodies for
loops that wait on a call or on a global found no other: the rest empty a
queue, walk a list, or wait through guest code (CD, memory card).

### Checks

"15 routes" as in RA81.

| Run | Result |
| --- | --- |
| the 37, every call checked, 15 routes; six hidden by other checks alone on six routes; menus `0x8006C8AC`, `0x80063958` with `RA_NATIVE_CHECK_WAIT=0` | 728,055 calls, all matched; each body in at least one |
| the six whose record moved, the same runs | 15,478 calls, all matched |
| the same bodies with the changed checker (DEMO0, cards) | 74,484 calls, all matched |
| all ports, every call checked (DEMO0), final build | 144,268 calls, all matched; 1 check abandoned (menus `0x8006BF48`) |
| faults 1, 2, 3, 6 (DEMO0) | caught 65,127 (all), 56,599, 51,214, 15,795 calls |
| faults 7, 8 and none (TOTAL CHAOS, a build with that body) | caught; caught; 699,136 calls matched |
| defaults and the 37, 15 routes, final build | digests kept; 1,011,042,919 calls, 1,184,593 of them of the 37; 752,100 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 334,317,348 forced resumes, 3,521,510 of them of the 37, all came back; 751,285 real ones |
| tool tests; `thunk_gen.py check`; framework patch `--check` | 159 passed, none skipped; current; applies |

- Abandoned (a wait or a thread switch in the original's own code): menus
  `0x80063958` and `0x8006C8AC` twice each, `0x80061B18` once; all three
  matched in other calls. In the run of all ports, menus `0x8006BF48` (RA85).
- The first fault 7 took one from the recorded count and was not caught. The
  port's loop follows the recorded answers, so it made one call fewer and
  nothing was wrong. The controls now make the port wrong instead.

Rule 4: 215 of the 274 call sites came back from a resume. Race `0x80074668`
returned before its two calls each time it ran and stays opt-in; the other 36
are accepted.

### Open

- 57 more call sites, in 13 bodies, that no run resumed: main `0x80019DA8`,
  `0x800201B0`, `0x8002040C`; menus `0x80061764`, `0x80061B18`, `0x80062800`,
  `0x800628D8`, `0x80062B14` (9 of 17), `0x80063958` (11 of 25), `0x80069EA8`,
  `0x8006C8AC`, `0x80074154` (16 of 29); race `0x8007CADC`.
- Menus `0x8006DFA0` needs guest code in its loop, for one by running the
  original of menus `0x80073020` from there.
- The scan for loops that wait was made by hand, not by `thunk_gen.py`. A new
  body with such a loop is caught only by a route that plays it.
- Of the 113, 76 are still without a port: 12 that cannot be checked (boot
  code, wait loops), the rest refused, most for calls through a pointer, for
  records passed or returned by value, or for a `$v0` the callers leave open.

### Accepted (2027-01-02)

36 of the 37 pinned with `thunk_gen.py accept`; race `0x80074668` stays opt-in.
On by default in Modernized: 701 decomp bodies, 710 ports with the nine
hand-written ones.

| Run (defaults, no checks) | Result |
| --- | --- |
| 15 routes | DEMO0..2 in their recorded digests; all finished; 990,984,346 calls, 1,160,177 of them of the 36; 745,406 real resumes; 0 declined, 0 dropped, no body stops |
| the same with `RA_RESUME_FORCE=1` | the same; 329,378,686 forced resumes, 3,485,678 of them of the 36, all came back, and 743,136 real ones |
| tool tests; `thunk_gen.py check`; framework patch `--check` | 159 passed; current; applies |

## RA14 - Impure port validation

Ports that call other guest functions cannot be run twice. Options: record
the callee results from the original run and replay them to the native run;
lockstep comparison at each guest call boundary; or per-callee pure stubs.
Choose and prototype one.

### Status (2026-12-05): Review

Chosen: record / replay with lockstep call boundaries (both of the first
two options; documentation/05-native-ports-and-validation.md, "Ports that
call guest functions"). Per-callee stubs were not chosen: a stub is a
second implementation of the callee that would itself need checking.

- `src/ra/callrec.c`: the original runs first and its direct calls are
  recorded (target, `$ra`, `$a0-$a3`, `$sp`, RAM and scratchpad at the call,
  the bytes the callee changed, its registers and GTE state, its cycles);
  then the native port runs from the same snapshot and its `ra_call()`s
  are compared with the record and answered from it without running the
  callee; then the end states are compared and the original's run stands.
  Every callee runs once, so device effects are never doubled.
- New port flag `RA_PORT_CALLS`, `ra_call()` / `ra_call_arg_span()`,
  `native/callees.def` (callee recorders, only in check runs), report
  fields `calls_recorded`, `check_skipped`, `self_avg` and a `callees`
  list with recorder consults and guard misses.
- Prototype ports (`native/race_calls.c`, opt-in): CarMoveStep `0x80066B10`
  (a stack local passed by pointer; two port callees and the 824-byte car
  update), SteerOscillate `0x800688F0` (the callee writes the port's stack
  local), BodyLerp `0x80068AA4` (two main-unit callees, a condition read
  after a call).
- Host oracle `ra-native-calls-test`: the decomp's source of each port
  against test doubles of the callees; 100,000 cases each, 0 failures.
  Mutants: 6 of 7 caught (call order, a wrong field, the result mask, a
  condition read before a call, the oscillator step, a wrong call site);
  the 7th (`<` to `<=` in a clamp) changes nothing observable.
- In game, every call checked (RA_NATIVE=everything, RA_NATIVE_CHECK=1):
  scripted race CarMoveStep 4,312, SteerOscillate 4,262, BodyLerp 1;
  DEMO0..2 CarMoveStep 21,170, SteerOscillate 19,732, BodyLerp 20; all
  matched, 0 divergences of any port; the three demos ended in their
  recorded states (3489cbcdcb7672d5, 0e31774f701d0776, dc6abae2060af438)
  with the checks on. BodyLerp is called from inside the car update that
  CarMoveStep calls, so in those runs it was checked only outside
  CarMoveStep's checks; checked on its own (RA_NATIVE=BodyLerp) over
  DEMO0..2: 17,514 calls, all matched, end states unchanged.
- Ports on without checks (RA_NATIVE=everything): DEMO0..2 end in their
  recorded states (handled: CarMoveStep 21,170, SteerOscillate 19,732,
  BodyLerp 17,514).
- Negative controls (scripted race, the three ports only, so MoverPlace and
  VelocityDamp were recorded by callee recorders): `$v0` flipped (fault 1):
  9,509 of 9,509 checked calls diverged; first call's `$a1` altered
  (fault 2): every checked call that makes a call diverged with "call
  arguments" (SteerOscillate: exactly its 532 calls that reached the
  oscillator).
- Found by the checker on the first run: one callee guard word copied from
  the listing without swapping its bytes; the recorder never matched, so
  the port's calls showed as "extra call". New tool test
  `tests/tools/test_guards.py` checks every guard word in `ports.def` and
  `callees.def` against the decomp listings.
- Credits from `self_avg`: CarMoveStep 47, SteerOscillate 44, BodyLerp 52
  cycles (each original takes 92 to 1,900 cycles including its callees).
- Not done: enabling these ports by default (an owner decision; they are
  checked but opt-in), stack arguments beyond `$a3` (compared only when
  named), ports whose own code touches devices.

### Status (2026-12-05): Done

User accepted. The three prototype ports stay opt-in; enabling
them by default is a separate decision.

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

### Status (2026-12-05): Done

User accepted.
