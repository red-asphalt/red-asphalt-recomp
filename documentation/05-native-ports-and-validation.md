# Native ports and validation

## Adding a port

1. Pick a function from `recomp/decomp_index.json` with state `matched` (or
   `port`). Leaf functions (no calls, no device I/O) are `RA_PORT_PURE`;
   functions that call others are `RA_PORT_CALLS` (see below). Read its decomp
   source and header comment. The coverage report (`coverage.py`,
   documentation/11-coverage.md) ranks reached functions by calls.
2. Find the original's first two instruction words (residency guard) and its
   frame size: the first `addiu sp, sp, -N` in
   `recomp/generated/*.c`. For example:

   ```sh
   python -c "import struct;d=open('recomp/disc/SLUS_002.82','rb').read();a=0x8001476C;print([hex(w) for w in struct.unpack_from('<2I',d,a-0x80010000+0x800)])"
   ```

   RACE and MENUS functions: read the words from the overlay file
   (`RACE.BIN` / `MENUS.BIN`, loaded at `0x8005DE90`), and confirm the other
   overlay holds different words at that address, so the guard tells them
   apart.

   `$v0`: the checker compares it strictly, also for `void` functions.
   Trace what the original's last instructions leave there and set it (see
   `race_physics.c`); callers do not read it.
3. Write the port in `recomp/src/ra/native/<unit>_<area>.c` (see
   `main_geometry.c`) and add its line to `recomp/src/ra/native/ports.def`.
4. Add an oracle case to `recomp/tests/native/` that drives the port and the
   decomp source with identical inputs (`test_native_geometry.c` for main,
   `test_native_race.c` for RACE). Include exact boundary values, and check
   the test with a few mutated ports: each mutation must fail it.
5. `python recomp/tools/local/build.py --test`. The oracle test must report 0
   failures.
6. In-game check (below), then a sampled soak. Record the counts in the job log.
7. Set `credit_cycles` to the measured `original_cycles.avg` and rebuild.

## The differential checker

`run.py --check N` sets `RA_NATIVE_CHECK=N`. For every checked call of a
`RA_PORT_PURE` port:

1. snapshot CPU registers, 2 MiB RAM and the scratchpad (state S);
2. run the native port (state N). A decline is verified to have changed
   nothing;
3. restore S and run the original through `func_override_call_original`
   (state O), measuring its guest cycles;
4. compare N with O. These are strict: `$v0`, `$s0-$s8`, `$gp`, `$sp`, `$ra`,
   all RAM and the scratchpad except the original's dead stack frame
   `[sp - dead_stack, sp)`. The frame is in the scratchpad when `$sp`
   points there: RACE runs on a scratchpad stack (`$sp` near
   `0x1F800358`);
5. keep O. A checked call always continues with the original's result, so a
   check run plays exactly like Vanilla for the checked functions.

Sampling: every call for the first `RA_NATIVE_CHECK_WARMUP` (4096) calls of
each port, then every Nth. Each check copies 6 MiB, so `--check 1` is slow
on hot functions. Use it for short targeted runs, and `--check 64` for soaks.

Outputs:

- stderr lines `[red-asphalt] diffcheck ... DIVERGED` with the arguments, the
  first differing register or byte, and the differing-byte count (first 32,
  `RA_NATIVE_CHECK_LOG`);
- `ra_native_report.json` in the run directory (`recomp/build/`): per port,
  `calls`, `handled`, `declined`, `checked`, `check_match`,
  `check_diverged`, `check_declined`, and the original's cycle statistics;
- the `ra_native` debug command: `python recomp/tools/local/rdbg.py mod_cmd
  name=ra_native`.

Negative control: `run.py --check 1 --fault` flips the native `$v0` on every
checked call. Every checked call must then be reported as diverged. A checker
that cannot fail proves nothing.

## Ports that call guest functions (RA14)

A port whose original calls other functions cannot run twice: a callee may
touch the GPU, SPU, CD or timers, and the pure check above would do that
twice. Such a port is flagged `RA_PORT_CALLS`, makes its calls through
`ra_call()` (`native_registry.h`), and is checked by callee record / replay
(`recomp/src/ra/callrec.c`):

```mermaid
sequenceDiagram
    participant C as checker
    participant O as original
    participant K as callee
    participant N as native port
    C->>C: snapshot S (registers, RAM, scratchpad)
    C->>O: run (record)
    O->>K: call (intercepted at depth 1)
    K-->>O: runs once; target, $ra, $a0-$a3, $sp, RAM at the call, changed bytes, registers, GTE recorded
    O-->>C: state O
    C->>C: save O, restore S
    C->>N: run (replay)
    N->>C: ra_call(target, $ra)
    C->>C: compare with the record: target, $ra, $a0-$a3, $sp, RAM and scratchpad
    C-->>N: apply the recorded effect and registers (callee not run)
    N-->>C: state N
    C->>C: compare N with O (end state, GTE), then restore O
```

- The original runs first and its run stands: every callee runs exactly
  once, with its real device effects, and the game continues from O.
- At every call the native port must match the record: the same target,
  call site (`$ra`), `$a0-$a3`, `$sp` (the port lowers `$sp` to the
  original's frame) and all RAM and scratchpad outside the original's dead
  frame. Stack locals passed by pointer are inside that frame; the port
  names them with `ra_call_arg_span()` so they are compared too. An extra,
  missing or reordered call is a divergence.
- Callees are intercepted by recording overrides on the addresses in
  `recomp/src/ra/native/callees.def` (registered only in check runs; they
  decline unless a check is recording) and, when the callee is itself a
  native port, by `ra_native_enter`. Nested calls inside a callee are not
  recorded: they are part of its effect.
- The RAM at a call is recorded as the bytes the original's own code
  changed since the previous call (or since the entry), and rebuilt from
  them for the compare (RA45; before, each call kept a full RAM copy, which
  limited a check to 8 calls). A check whose original makes more than 1024
  calls, or whose recorded changes exceed 8 MiB, is skipped
  (`check_skipped`; `check_abandoned` when a later call of it switches
  threads); the original still stands. RA88: a call that repeats the one
  before it exactly, with no change of memory in between, is a count on that
  record and not a record of its own, so a screen that polls for a button
  thousands of times a frame can be checked. The replay compares every repeat.
- Negative controls: `--fault` (`RA_NATIVE_CHECK_FAULT=1`) flips the native
  `$v0`; `RA_NATIVE_CHECK_FAULT=2` alters the first call's `$a1` as the
  checker sees it, exercising the boundary compare;
  `RA_NATIVE_CHECK_FAULT=3` changes a RAM byte (`0x80001000`) before the
  last call of a check that makes two or more, exercising the rebuilt RAM
  at a later call. `4` and `5` alter `$s0` and a register saved in the
  frame before a call that keeps the original's state (RA83,
  `ra_call_exact`). `6` alters the first byte of the frame record a port
  names at a call (RA86). `7` and `8` act on a repeated call (RA88): a wrong
  RAM byte at its last repeat; a call of another function while repeats are
  to come, as by a port that leaves its loop too early. `RA_NATIVE_CHECK_HOLD=0` lets debug commands run inside
  a check (RA69).
- The report adds per port `calls_recorded`, `check_skipped` and
  `original_cycles.self_avg` (the original's cycles minus its callees':
  the port's credit), and a `callees` list: recorded calls, and for each
  recorder how often the dispatcher consulted it and how often its residency
  guard declined. A recorder that only misses its guard records nothing,
  and the port's calls to it then diverge as "extra call".
- Interrupts (RA42): during the record the original's own code runs with
  interrupts held off (status register IEc cleared), as the pure check does;
  each callee runs with the game's own IEc, which it may change (a callee
  can enter or leave a critical section), and the value it leaves is kept
  for the rest of the call and restored at the end. Interrupts a callee
  takes are part of its recorded effect. If the record overflows, the
  game's IEc is given back at once (that check is not compared anyway).
- DMA (RA52): a DMA channel moving into RAM (CHCR bit 0 clear) while the
  original's own code runs writes RAM the native port cannot. The record
  keeps the bytes each such channel changed within its transfer range for
  every stretch of the original's own code (before each call and after
  the last), and the replay applies them at the same boundary wherever the
  port left the byte as the original had it at the stretch's start;
  counted in `check_dma_bytes`, as in the pure check. Found with main
  `0x800239EC`, the VSync callback, which runs while channel 1 (MDEC out)
  writes 128-byte blocks to RAM: 500 of 38,919 checked calls diverged
  there before (`dma` 0x02 in every one), none after.
- Limits: arguments beyond `$a3` on the stack are compared only through
  `ra_call_arg_span`. A port reached
  inside a callee that another check is recording runs as the original and
  is not counted for that call: BodyLerp is called from inside the car
  update that CarMoveStep calls, so with both on it is checked only
  outside CarMoveStep's checks. Check such a port on its own
  (`RA_NATIVE=BodyLerp`).

Host oracle (`recomp/tests/native/test_native_calls.c`): the decomp's source
of each port runs against test doubles of its callees, and the port runs
with a test `ra_call` over the same doubles; both must make the same calls
with the same arguments (pointer arguments as record offsets, stack locals
by content) and leave the same bytes. The doubles' effects come from a
per-case random stream, so ordering errors (reading a field before a call
that changes it) show up. The port side also checks each call's `$ra` and
`$sp`. `recomp/tests/tools/test_guards.py` checks every guard word in
`ports.def` and `callees.def` against the decomp's assembly listings.

## Decomp bodies compiled in place (RA13)

The decomp's own NON_MATCHING bodies can be ports without being rewritten
(documentation/03-hybrid-decomp-bridge.md, section 3): they are compiled
from the checkout, wrapped in `native/decomp_bodies.c` and declined through
the write journal when an access stops. They are checked like any pure port.
Two things the checker sees that a hand-written port would avoid:

- `$v0` of a `void` body is not modeled by its C; such a body needs its
  wrapper to set the traced value before it can pass the check.
- A long original (memset with a large size) is more likely to take an
  interrupt during its run than the port: the interrupt then saves a
  thread's registers into the BIOS thread control block at another moment,
  and those bytes differ. Check such a difference's address against the
  TCB table (kernel word `0x110`, 0xC0-byte entries) before treating it as
  a port bug.
- The same holds for any memory an interrupt handler writes: RA38 saw it in
  kernel RAM (`0x80004C58`, `0x80008528..`, the TCB at `0x8000EB98`) and in
  the CD library's state word `0x8004E944`, which a callback reached from a
  table in the game's data (`0x8004E818`) writes. A port takes no guest
  cycles, so an interrupt that lands inside the original's run is missing
  from the port's. Check that every differing byte is such memory (the log
  gives the first and last differing address) before treating it as a bug.
- RA41: the pure-port checker now holds interrupts off while the original
  runs (status register bit IEc cleared, then restored), as a critical
  section would; a pending interrupt is taken right after the call. A
  pure port makes no calls or syscalls, so nothing inside changes the
  status register. With that, the four leaf bodies matched on every
  checked call (189,965 over the demos, race and tours) where they had
  diverged on 79 with interrupts on. Each logged divergence also gives
  `irqs` (hardware interrupts taken during the original's run) and
  `ram_other` (differing bytes outside kernel RAM and `0x8004E944`).
  The first / last address check above misses bytes in between: in the
  RA41 runs with interrupts on, 58 of the 59 divergences whose first and
  last bytes were both in that memory had 3 to 54 bytes elsewhere
  (interrupt handlers also write game data, for example the GPU library flag
  `0x8004E844` and the callback state at `0x80099BB0` and
  `0x8009BE48..`). Since RA42 record / replay holds interrupts off too
  (above).
- RA69: debug commands. The runtime services debug-server commands at its
  interrupt checks even while interrupts are held, so a test route's
  memory write could land inside the original's run (RA66 saw one). Check
  runs now hold commands off while the original's own code runs with
  interrupts held (`debug_server_set_hold`); they wait for a later poll,
  counted as `debug_held` in the report. `RA_NATIVE_CHECK_HOLD=0` is the
  negative control. Save states already wait while any function override
  runs (`savestate_poll`), so through every check and every port's guest
  call; RA73 makes Rewind capture and load wait the same way. Netplay
  rollback is a stub in this framework.
- RA42: device writes. The runtime moves a CD-ROM transfer into RAM one
  word per guest cycle (MDEC output in jobs), so a transfer in progress
  writes RAM during the original's cycles, and the port, which takes none,
  cannot. DecompMain80023264 (the pad converter, 15 to 94 cycles) diverged
  on 5 of 1,082,445 sampled checks in the scripted race with no interrupt:
  blocks of up to 232 bytes (58 words) in the CD buffer, one block further
  on per call. The pure check now notes each DMA channel's address before
  and after the original's run and gives the port's side the words written
  in between, only where the port left the byte unchanged
  (`ra_dma_apply`), counted per port as `check_dma_bytes`; each logged
  divergence gives `dma`, the channels that moved (bit n = channel n).
  The rerun: 0 diverged, 788 bytes applied (the five blocks exactly).
  With both, AGENTS.md accepts a decomp body on `check_diverged == 0`
  (owner decision, 2026-12-08); the interrupt-memory allowance above is
  history.

## Generated decomp ports (RA38)

Ports generated by `thunk_gen.py` (documentation/03-hybrid-decomp-bridge.md)
use three checker features:

- `ra_call_masked(cpu, target, site_ra, mask)`: as `ra_call`, comparing
  only the argument registers in the mask. A thunk leaves out only a
  register it cannot reproduce that the callee never reads (live-in
  analysis of the callee's listing). `ra_call` compares all four.
- `RA_PORT_V0_DEAD`: neither check compares `$v0` (no caller can read it,
  proven from every caller's listing); its fault injection flips `$s0`
  instead, so the negative control still bites.
- The journal nests (a level per running body, rolled back only while that
  body has made no guest call), and callee recorders go up to 256 entries.

What record / replay cannot see: a callee is never run from the port during
a check (its recorded effect is applied), so a problem in the guest call
itself only shows when the port runs for real. RA38 met one: main
`0x8001FE40` matched every checked call, yet DEMO2 never ended with it on;
the port was entered twice and returned once. RA39 found why: its third
callee (the unlock helper `0x80025248`) calls ChangeThread, and the HLE
thread scheduler switches threads by a long jump that drops the port's
host frame; the thread then resumed inside the original function with a
frame the port never built. thunk_gen.py rejects any body whose callees
can switch guest threads (03-hybrid-decomp-bridge.md "Thread switches"),
and a dropped guest call is counted as `dropped_guest_calls` in
`ra_native_report.json` (and logged once). Run the attract demos with the
ports on and checks off (they must end in their recorded digests, with no
dropped calls) after any change to generated ports.
RA65: a decline (a stop before the body's first guest call, rolled
back) is listed in the report's `body_stops` by site and kind, with the
last address and a count; the stderr message is not captured by the run
scripts. RA71: a host pointer outside guest memory given to a callee
(a thunk's argument, `ra_psx_guest_of`) is listed as `PSX_ADDR argument`
at the call's `jal`, with the callee as its address; the body's own
`PSX_ADDR` conversions still have no site. `thunk_gen.py` also notes,
when it writes or checks, a body that passes the address of one of its own
C locals (`&x`) to a callee: a host object, so every call that gets there
declines. Since RA76 such a local is a frame view when it can be (see
`03-hybrid-decomp-bridge.md`), and the note names why when it cannot.

RA43: a thread switch can also happen while a check records the original
(its callees run for real). The long jump skips the checker's own
cleanup; the next entry notices the scheduler escape, resets the checker
and counts `check_abandoned` for that port. The original's code goes on
as usual. RA51: a switch inside a recorded callee no longer drops the
check. The record stays open with that callee pending, and a framework
watch (`func_override_watch`, framework patch) on the callee's return
address closes its record when the thread comes back there through the
dispatcher with the caller's `$sp`; the callee's effect is everything that
changed meanwhile, the other threads' work included. The original's
remaining code then runs from the dispatcher, and a watch on the entry
`$ra` runs the replay and the compare when it returns. Such checks are
counted as `check_switched` (also in `checked`). While a callee is
switched out, other threads' calls run their originals and start no
check. A switch in the original's own code, or a callee away for more
than 256 scheduler escapes, still abandons the check. The recorded cycles
of a switched check include the other threads' time.

RA84: `RA_NATIVE_CHECK_WAIT=N` sets that limit (0: none). A function that
plays a movie waits for 600 to 2,300 escapes (menus `0x8006BF48` and
`0x8006BF6C`). Only one check is open at a time, so use it with only the
waiting ports in `RA_NATIVE`; one that never returns would hold the checker
for the whole run. The thread is known again by the call site, `$sp` and,
since RA84, the saved registers it held at the call (`$s0`-`$s8`, `$gp`).
The report's `check_wait` has the limit, the longest wait that came back
and the port whose check was still open at the end (counted neither as
checked nor as abandoned).

A resumable body's resume path is still never seen by a
check (the replay applies the callee's effect without switching); its
test is `RA_RESUME_FORCE=1`, which sends every call that can
switch through that path in a normal run (03-hybrid-decomp-bridge.md
"Resumable bodies"); the demos must still end in their recorded digests.
A body flagged `RA_PORT_HOME` keeps part of its record in the argument
home area above its entry `$sp`, so the checks count those 16 bytes as
its frame.

RA40: the 20 generated ports are on by default in Modernized, each pinned
to the source it was accepted with (03-hybrid-decomp-bridge.md "On by
default"). Accept a new or changed body (`thunk_gen.py accept NAME`) only
after the checks above and a defaults run: the three demos ending in their
recorded digests, the scripted race and both menu tours finishing, no
declined or dropped calls.

RA41: the four RA13 leaf bodies are pinned too (`[[leaf]]` entries in
`decomp_calls.toml`, the same `accepted` field and CMake check) and on by
default, as are the three RA14 ports (CarMoveStep, SteerOscillate,
BodyLerp).

RA38 runs, every call checked unless noted (scripted race, menu tour,
DEMO0..2, each text port also on its own since it is otherwise only reached
inside another port's check): every port matched on every checked call
except for interrupt-path bytes as described above (`8001AFB0` 6 of about
1,100 per run, `80060584` 1 to 3, `800194C8` 4 of 11,851, `80023264` 2 of
211,202 sampled checks). The checker found one generator bug on its first
demo run: a register set in a call's delay slot was replayed at the next
call, where it is the callee's leftover (fixed; regression test). Negative
controls: fault 1 diverged on every checked call of every port; fault 2
(a corrupted `$a1` at the first call) diverged wherever `$a1` is compared
and reached, and not where the callee never reads it.

## What the checks prove

- The oracle test shows the port equals the decomp's C on the tested inputs.
- The in-game check shows the port equals the original machine code on the
  states the run reached.
- Neither proves equivalence on unreached inputs. Report counts, not
  certainty. Extend coverage with targeted routes (attract demo, each track,
  split-screen).

## Divergence classes

| Class | Meaning | Action |
| --- | --- | --- |
| `$v0` / RAM differs | port bug, or decomp C not equivalent | fix the port; if the decomp C is wrong, report it to the decomp project |
| decline changed state | port wrote before deciding to decline | move every check before the first store |
| caller-saved registers differ | expected (not compared) | none, unless a hand-written assembly caller relies on them; then make the port register-exact |
| dead-stack bytes differ | expected (excluded) | none |
