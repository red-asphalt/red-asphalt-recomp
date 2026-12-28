# Agent instructions

Red Asphalt (USA, SLUS-00282) native PC recompilation, built on PSXRecomp.
Companion project: the matching decompilation at `$RA_DECOMP_ROOT` (default
`D:/Projects/RED-ASPHALT-PSX-decomp`), a separate repository with its own
rules. Never edit it from this repository.

Read first: `README.md`, `documentation/00-status.md`,
`documentation/01-architecture-and-roadmap.md`, and the job board
`MODERNIZATION_JOBS.md`.

## What this tree is

- `recomp/` is the title project root (CMake, `game.toml`, title code, tools,
  tests). `recomp/psxrecomp` and `recomp/recomp-ui` are pinned upstream
  submodules. Framework changes live only in
  `recomp/patches/red-asphalt-framework.patch`, which `build.py` applies.
- `recomp/generated/` is the recompiler's output, produced locally from the
  player's disc. It is never committed and **never hand-edited**.
- `recomp/src/ra/` is title code: profile selection, the native-port registry,
  the differential checker, guest-memory access, native ports and enhancements.
- `game/` holds the player's disc. Only `game/README.md` is tracked.

## The three code tiers

Every guest function runs in exactly one tier at a time:

1. **Generated** - PSXRecomp's translation of the original MIPS (default).
2. **Native port** - readable C in `recomp/src/ra/native/`, ported from the
   decomp's matched C or NON_MATCHING port body, listed in
   `recomp/src/ra/native/ports.def`, selected at run time (`RA_NATIVE`).
3. **Enhancement** - intentional behavior changes (Modernized profile only).
   They must never be confused with ports: a port claims equivalence, an
   enhancement claims a deliberate difference.

## Native ports: rules

- Port only from evidence: the decomp's matched C (preferred), a NON_MATCHING
  body with its recorded review, or the original instructions. Cite the decomp
  file and address in the port's header comment and in `ports.def`.
- Key every port by unit (main | menus | race) AND address. MENUS and RACE
  overlay code share addresses, so set the residency guard words to the
  original's first two instruction words.
- Follow the C abstract-machine order of the source, including re-reads after
  stores (outputs may alias inputs). Use `guest_mem.h` wraparound helpers; title
  sources build with `-fwrapv`.
- Declines must leave guest state untouched. Validate every guest span and
  detect special divisions (`x / 0`, `INT_MIN / -1`) before the first store.
- A port is accepted only after:
  1. the host oracle test (`ra-native-test`: port vs the decomp's own C on
     randomized and edge inputs) passes with 0 failures, and
  2. an in-game differential run (`run.py --check 1`, then a sampled soak)
     reports `check_diverged == 0` with a nonzero `checked` count over the
     exercised paths, and
  3. the negative control (`run.py --check 1 --fault`) is detected.
  Record the counts in the job log. Checks prove exercised paths, not all
  paths; say so.
- Only `RA_PORT_PURE` ports (no guest calls, no device I/O) are checked by
  running twice. A port that calls guest functions is `RA_PORT_CALLS`: it
  calls them only through `ra_call_exact()` with the original's saved
  registers and frame (RA83, so that a guest thread switch can drop it;
  test: `RA_SWITCH_FORCE=1`), lists its non-port callees in
  `native/callees.def`, and is checked by callee record / replay
  (documentation/05-native-ports-and-validation.md). A port whose own code
  touches devices still has no check and must not be enabled by default.
- An option that wraps a guest function registers with `ra_option_wrap()`
  before the ports and ends with `ra_option_original()` or
  `ra_wrap_original()`; never `func_override_add_guarded()` (RA83: an
  accepted port of the same function shut options out).
- Calibrate `credit_cycles` from the `original_cycles.avg` that a check run
  writes to `ra_native_report.json`.
- Decomp body ports (RA40): a body compiled in place from the decomp's
  NON_MATCHING C (`thunk_gen.py`, `decomp_calls.toml`) is the decomp's own
  code, so it has no separate host oracle. Instead of step 1 above it is
  accepted for default use only after:
  1. an in-game check of every call (`RA_NATIVE_CHECK=1`) over the
     coverage scenarios with a nonzero `checked` count and
     `check_diverged == 0` (RA42: both checkers hold interrupts off during
     the original's own code, and the pure check gives the port's side the
     words a DMA transfer wrote meanwhile, counted in `check_dma_bytes`).
     A port reached only inside another port's check is checked on its
     own. A port too hot for every call to finish the scenarios in time
     (for example the pad converter `0x80023264`, about 135 million calls)
     may be sampled with `RA_NATIVE_CHECK=N` (the first
     `RA_NATIVE_CHECK_WARMUP` calls are still all checked); record N and
     the checked count in the job log. Any divergence is a bug; never mask
     it;
  2. the negative control (`--fault`) being detected; and
  3. a run with default settings and checks off: the three attract demos
     end in their recorded digests, the scripted race and both menu tours
     (`menus`, `ending`) finish, with no declined or dropped guest calls;
  4. for a resumable body (RA43: a call that can switch threads is a resume
     point), the same run with `RA_RESUME_FORCE=1`, which sends every such
     call through the resume path (no check can see it): the demos end in
     their recorded digests, the race and tours finish, with no dropped
     guest calls and a nonzero forced count for the body in
     `resume_sites`. A point whose call switches threads every time cannot
     be forced (the force takes only calls that come back without a
     switch); for such a point a nonzero `resumed` count (a real resume,
     in a run with the body on) stands in for the forced one (RA72's open
     item, settled 2026-12-21).
  Then pin it with `thunk_gen.py accept NAME`. A body whose source changed
  in the checkout after it was pinned stays opt-in until it passes again.
  With the acceptance commit, refresh `PROGRESS.md`
  (`python recomp/tools/local/progress.py --write`, RA74).

## Game work

- Modernized is the default profile. Vanilla (`run.py --vanilla`,
  `RA_PROFILE=vanilla`) registers nothing and must stay exactly the recompiled
  original.
- Never hand-edit generated recompilation C, overwrite original media, or use
  the player's memory cards. Use test copies for automated runs.
- Prefer headless or hidden-window diagnostic runs with the debug server
  (`run.py --debug`, `tools/local/rdbg.py`). Close a running game before a
  build.
- Seeds come from `recomp/tools/local/import_decomp.py`. Add runtime
  discoveries to `recomp/seeds/extra_seeds.txt`, never to `ghidra_funcs.txt`.

## Job board

`MODERNIZATION_JOBS.md` is the canonical backlog. Job descriptions are in
`jobs/<category>.md`. The dated session log is `jobs/log-YYYY-MM.md`. Asking
for the job list does not start a job. Implement and test the selected job,
then present it for review. Do not commit or push unless the user asks.

## Git

- Never commit retail media, BIOS, memory cards, `recomp/generated/`, build
  output, captures, `research/`, or anything under `game/` except its README.
- Small, exact native ports of individual routines are tracked title code.
  Keep them narrow and purpose-built.
- After framework edits, run `python recomp/tools/local/export_framework_patch.py`
  and then `--check`.
- Line endings: this repository and its submodules use `core.autocrlf=false`
  (LF). Shell scripts and the framework's source hashes break under CRLF.
- Commit messages follow Conventional Commits: `<type>(<scope>): <summary>`,
  with type one of `feat`, `fix`, `perf`, `refactor`, `docs`, `test`,
  `build`, `ci`, `chore`. Use the job ID as the scope when there is one,
  for example `feat(RA20): keep the race end wide` or
  `docs(jobs): mark the accepted Review jobs Done`. Keep the summary short,
  imperative and lowercase after the colon; put details in the body.

## Writing

- Use plain ASCII hyphen-minus `-`; no Unicode dashes in tracked text.
- Do not quote the user in tracked files. Write `User accepted.` for
  acceptance and paraphrase decisions in neutral technical wording.
- Never write a personal home directory or account name into tracked files.
  Use repository-relative paths, `~/`, or environment variables.
- Draw every diagram (architecture, data flow, pipelines, state machines,
  sequences) as a fenced `mermaid` block, which GitHub renders. No ASCII-art
  diagrams; keep `text` blocks for commands and program output.
- Credit or cite another project with a link to it, never by name alone.
