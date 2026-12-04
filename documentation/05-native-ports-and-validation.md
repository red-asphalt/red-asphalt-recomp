# Native ports and validation

## Adding a port

1. Pick a function from `recomp/decomp_index.json` with state `matched` (or
   `port`). Prefer leaf functions: no calls, no device I/O. Read its decomp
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
