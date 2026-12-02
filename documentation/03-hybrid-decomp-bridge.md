# The hybrid decomp bridge

How results from the matching decompilation reach the native game.

## 1. Function boundaries and seeds

`recomp/tools/local/import_decomp.py` reads the decomp checkout
(`$RA_DECOMP_ROOT`, default `D:/Projects/RED-ASPHALT-PSX-decomp`):

- `decomp/asm/<unit>/**.s` `glabel` entries (split assembly), and
- `decomp/src/<unit>/<unit>_<ADDR>.c` (matched C) and
  `decomp/src_nonmatching/<unit>/<unit>_<ADDR>.c` (NON_MATCHING port bodies).

It writes:

| Output | Use |
| --- | --- |
| `recomp/seeds/decomp_funcs.txt` | main-EXE entries (975) |
| `recomp/seeds/ghidra_funcs.txt` | merged recompiler seeds: disc-probe JAL targets + decomp entries + `extra_seeds.txt` |
| `recomp/decomp_index.json` | every function by unit and address: `matched` / `port` / `asm`, source path, first behaviour sentence |

The disc probe alone finds 671 JAL targets. The decomp adds the functions
reached only through pointers (task callbacks, handler tables), which the
recompiler would otherwise discover late or at run time.

## 2. Native ports from decomp C

A matched decomp function is C that compiles to the original bytes under the
original compiler. Its C semantics, read under that compiler's
implementation choices (32-bit `int`, two's-complement wraparound, truncating
division, arithmetic right shift), are the function's behavior. A native port
transcribes it into the override ABI:

| Decomp C | Native port |
| --- | --- |
| `int f(T *a, ...)` | `int port(CPUState *cpu)`; arguments from `$a0-$a3`, then `$sp+16...` |
| `p->field` | `ra_lw(p + offset)` after `ra_span_ok(p, size, align)` |
| `a * b`, `a - b`, `x << n` | `ra_mul`, `ra_sub`, `ra_shl` (wraparound, no host UB) |
| `a / b` | decline first when `ra_div_special(a, b)`, otherwise `/` |
| `return v` | `cpu->gpr[2] = v; return 1;` |
| a global `D_8005xxxx` | its guest address |

Ports keep the source's evaluation order around stores. When an output may
alias an input, every read after a store goes back to guest memory, as the
C abstract machine does.

## 3. The decomp's port-only memory API

The decomp's NON_MATCHING bodies may use modeled memory accessors
(`decomp/include_port/psx_mem.h`: `psx_r8/16/32`, `psx_w8/16/32`,
`psx_lwl/lwr/swl/swr`, each tagged with the original instruction's address).
`recomp/src/ra/guest_mem.c` implements that API over the runtime's guest RAM.
A body written against it can therefore be linked into this runtime without
edits. Job RA13 adds guest-call thunks for the functions those bodies call.

## 4. The decomp as test oracle

`ra-native-test` compiles the decomp's own matched source files for the host
and compares each port with them on randomized and edge-case inputs. It
places identical records in a stub guest RAM for the port and in host memory
for the oracle. This needs no disc and no game: a fast first gate before the
in-game differential check.

## What does not cross the bridge

- No decomp source is copied into this repository. Ports are new code that
  cites the decomp file they follow. The oracle test reads the decomp
  checkout at build time.
- Decomp evidence IDs (B/M/R/T...) stay in the decomp. This repository's
  jobs use `RA` IDs.
- Matching-build concerns (compiler steering, `// !FAKE` marks, `AVOID_UB`
  arms) do not apply to ports. A port follows the matched C's meaning, not its
  spelling. Where the decomp records an inherited-UB site, the port reproduces
  the original machine behavior and notes the site.
