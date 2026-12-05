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
edits.

### Bodies compiled in place (RA13)

When the decomp checkout is present, CMake compiles chosen
`decomp/src_nonmatching/` files straight from it (`NON_MATCHING`,
`PSX_MEM_PORT`, the port-only include root) into the runtime, and
`recomp/src/ra/native/decomp_bodies.c` wraps each as a native port: the
argument registers go in as guest addresses and words, the return value
comes back in `$v0`. Without the checkout the ports are left out
(`RA_DECOMP_BODIES`, the last block of `native/ports.def`).

A body cannot validate its spans before its first store, so the wrapper
opens a write journal: each `psx_w*` store records the bytes it replaces,
and an unmapped or misaligned access rolls them back and long-jumps to the
wrapper, which declines (the original runs on untouched state). The
accessors map main RAM (mirrored through the first 8 MiB) and the
scratchpad only, so a body that touches device registers declines.

What each body needs, over the 69 files in `src_nonmatching/` (52 bodies
and 17 callee access models; 2026-12-05):

| Files | Kind | In place |
| ---: | --- | --- |
| 12 | Leaf, accessors only, returns a value | yes: wrapped as is (4 are wired up, below) |
| 6 | Leaf, `void` | the wrapper must set `$v0` to what the original leaves there (traced per function; the checker compares it) |
| 4 | Calls callee access models (`func_XXXXXXXX_guest`) | compile the models with it; a model that itself calls out needs thunks |
| 2 | Own-frame records (`psx_frame_record`) | needs records carved below the guest `$sp` |
| 32 | Calls C-prototyped functions or converts pointers (`PSX_PTR`, `PSX_ADDR`) | needs guest-call thunks: a host definition of each callee that turns host pointers back into guest addresses (`PSX_PTR` gives a pointer into guest RAM, `ra_span`) and calls the guest function through `ra_call` (`RA_PORT_CALLS`, record / replay check); a stop after a callee has run cannot be rolled back |
| 13 | Plain C on host pointers (`main.h` structures) | no: these are ports in the old sense, not modeled memory |

Wired up (opt-in, `RA_NATIVE=DecompMemset,DecompStrcmp,DecompStrlen,
DecompMatScale`): main `0x800288F0` (memset), `0x80028A08` (strcmp),
`0x80028AB0` (strlen) and `0x80039FE0` (scale a matrix's rotation by a
vector), from `src_nonmatching/models/`. Checked in a smoke race with every
call compared: strcmp 968 / 968, strlen 4,972 / 4,972, the matrix scale
4,469 / 4,469 and memset 11,693 / 11,698 matched; the fault run diverged on
every call. The 5 memset differences are not in its output: they are 14 to
70 bytes of the BIOS thread control block at `0x8000EB88` (the saved
registers of a thread), written by an interrupt that the original's longer
run (up to 2,291 cycles) took at another moment. `recomp/tests/native/
test_journal.c` checks the journal and runs the models on stub RAM,
including a fill that runs off the end of RAM and must leave it unchanged.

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
