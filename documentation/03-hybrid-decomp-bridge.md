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

### Bodies that call guest functions (RA37)

A body calls other functions by their C prototypes. CMake renames each
callee (`-D func_XXXXXXXX=...`; the plain names are the generated main
functions) to a thunk in `decomp_bodies.c` that makes the original's `jal`
through `ra_call` (`RA_PORT_CALLS`: the checker records the original's
calls and replays them, comparing every call boundary). What a thunk needs:

- The call site: `ra_call` takes the original's return address, so a thunk
  belongs to one call site of one body.
- `$sp`: the wrapper lowers it to the original's frame for the calls.
- Pointers: `PSX_PTR` hands the body a host pointer into guest RAM;
  `guest_mem.c` remembers each conversion, so the thunk passes back the
  exact guest address (segment included).
- All four argument registers. The checker compares `$a0`-`$a3`, and an
  original often leaves a value from an earlier load in an argument
  register its C call does not name. The thunk sets those registers as the
  original's instructions have them at that site; this is per-site tracing
  work, not something the C prototype says.
- No rollback after a call: the callee's effects are not journalled, so a
  stop after the first call aborts. A stop before it still declines.

Wired up (opt-in, `RA_NATIVE=DecompAiPace`): RACE `0x80077C40`
(`Race_AiPace`, `src_nonmatching/race/race_80077C40.c`) with its three call
sites (`0x80077CA8` the halfword difference `func_80018640`, `0x80077DAC`
the random draw `func_80013A74` with `$a1` = `D_800564C8`, `0x80077E78` the
pace record `func_800781D4` with `$a2` = `D_800564C8`). Checked in a 4-minute
race, every call: 10,418 / 10,418 matched with 10,612 calls compared at their
boundaries (the three sites 10,418, 192 and 2 times); the fault run
diverged on all 2,014 calls. It shares its address with the catch-up option
(`catchup.c`), so the two are not used together. Since RA38 its thunks are
generated (below); the generator reproduces the hand-traced ones exactly.

### Generated thunks (RA38)

`recomp/tools/local/thunk_gen.py` derives what RA37 traced by hand from the
decomp's assembly listings (`decomp_asm.py` reads them: every instruction's
address and word, symbol names in the operands). For a body it works out:

- The call site of each C call. A thunk is shared by every C call of one
  callee, so it finds its site at run time from a site graph: for the
  previous call (or the entry), the sites that can come next. A body is
  accepted only if the next site for each callee address is unique, or
  (RA48) the C call itself tells: where two sites to one callee can come
  next, each C call to that callee gets its own thunk (the build-time copy
  of the body names it `func_X__c<n>`) with the sites it can be. That set
  comes from the body's psx_* loads and stores, which name the original
  instruction each stands for: one that runs before the call on every path
  (in its arguments, an earlier statement of an enclosing block, an
  enclosing `if` condition) puts the `jal` after it, one that runs after
  it puts the `jal` before it; a literal argument must equal the constant
  the original loads there; and when a callee has as many C calls as
  sites and the source order fits, the n-th call is the n-th site. A
  state that still leaves two sites refuses the body; the check compares
  `$ra` strictly, so a wrong set shows up there.
- Where each argument register comes from at each site, searching back
  from the `jal` (its delay slot first): a C argument; a constant or a
  load from a fixed address (replayed by the thunk); or unchanged since the
  entry or the previous call's return (left as is; equal by induction,
  because every earlier call boundary was equal). The thunk reads such a
  load's variable at the call (or the return, for a void body's `$v0`),
  so RA80 requires that no store between the load and that point may
  write it: a store to the variable by name, or through a pointer when
  some listing takes the variable's address (`thunk_gen.addr_taken`: an
  `addiu` / `ori` / `addu` of its `%lo` or `%gp_rel`, or a `.word` naming
  it). The check found main `0x80018828`: void, `$v0` = `D_80054818` as
  loaded, after which the function may clear it.
- RA80: a main body's callee in the overlay range must start a function
  of race (main's program holds race only). Main `0x80015FEC` calls menus
  `0x80078B78`, which in race is inside `func_80078B50`: its residency
  guard was race's words and never matched, so the check saw no recorded
  call.
- What each callee reads: its live-in argument registers, through its own
  calls (an unknown callee, an indirect call or a jump table counts as all
  four). A call kills the registers its callee writes on every path to its
  return (a forward must-analysis through the callee's own calls; RA44);
  one the callee may leave as it found it stays live through the call.
  Library code listed without a `glabel` is followed from its address to
  the `jr $ra` that ends it. RA78: so is a function listed inside another's
  `glabel` (splat keeps a block of handwritten library code as one
  function: main `func_8003A960` holds three libgte rotations), when it
  starts after a `jr $ra`, its slot and nop padding, something names it,
  and no branch leaves it (`Program.piece`); such a function can also be a
  wired body itself. RA46: a BIOS call stub reads the argument
  registers of its function (`BIOS_ARGS`, from the psx-spx function
  summary; one not listed still reads all four), and a call to printf
  (`0x80028B60`) with a constant format string reads `$a0` and one argument
  register per conversion instead of all three varargs; RA57: also when
  `$a0` is set to a constant format on every path that joins before the
  call (the most conversions of those formats). RA49: an indirect
  call (`jalr`) reads what any of its targets reads and kills what all of
  them write, where the listings fix the targets (`jalr_targets`): a field
  model from the decomp's types (Stream `wait`); a pointer variable whose
  address is never taken, from its data word and every store in live code
  (code addresses, setter arguments every caller passes, callee returns);
  or an entry of a table behind such a pointer, with every load of the
  pointer followed through its function (the libgpu driver table, the
  libetc interrupt table). RA50 adds callers of a function held only in
  such a table (the `jalr`s its entry is loaded for), table entries passed
  as values, and the libgpu command queue (`QUEUES`: its records' function
  field holds what the enqueue function is given, with the writes to the
  queue checked). RA53 adds tables of (key, handler) pairs ending in a
  zero key that a function walks and calls the handlers of (`KEY_TABLES`:
  the menus button dispatcher `0x80072E4C`, its tables in `$a2` and `$a3`):
  the targets are the handlers of every table its callers can pass (an
  address, null, or an entry of a table of table addresses), read up to
  the zero key; the function must be called only by `jal`, and no store
  may name an address inside a table, whose addresses are held or taken
  only where those calls get them (taken not to be written through
  there). Any other indirect call still reads all four.
  The thread-switch check below stays conservative.
  A register the thunk cannot reproduce is left out of the
  comparison only if the callee never reads it and it is not carried into
  a later call that reads it; otherwise the body is rejected.
- `$v0` of a void body: reproduced the same way, or, where it cannot be,
  proven dead: every `jal` to the function is followed by code that writes
  `$v0` before reading it, and so is every `jalr` its address can reach. A
  main function's callers are searched in main and in both overlays (race
  and menus share an address range, so they are separate listings; RA44).
  RA52 (`calls_of`): a function whose address is taken (an address load or
  a data word) is followed forward from each place that forms its address:
  through register copies and additions, call arguments the callee reads
  (a `jalr`'s targets from `jalr_targets`), stack slots, results returned
  to callers (also to callers through a pointer, by the same search), and
  stores into data objects. A value is the address itself or a pointer into
  a data object at a known or unknown offset; an object that may hold one
  of them makes the code naming it and the data words holding its address
  sources too. Comparisons end a path, and so do bit operations (a call
  target is formed only by loads and additions). It refuses a jump through
  the value, a store whose object is not found, an argument a BIOS function
  reads, or one given to a `jalr` whose targets are not known. Assumed: an
  access through a pointer formed from a label stays inside that object
  (its `dlabel` block, or up to the next named address); `$v1` never holds
  a result that is an address; a BIOS call returns its result in `$v0`.
  RA54: a function word the listing writes as two `.short` lines is read
  as one; only word loads and stores move an address; a pointer plus an
  index that is a multiple of m (shifts, additions and subtractions of one
  value, paired with its base branch by branch) keeps its offset modulo m,
  so a call through one field of a record table does not reach the
  functions held in another field; objects the `dlabel`s split are declared
  (`OBJECTS`: the race spawn descriptors). Where a call's `$v0` can reach
  the caller's own return, the caller's callers are asked the same way.
  The port is then `RA_PORT_V0_DEAD` and the checks skip `$v0`.
- Pointers: a callee's pointer parameter gets the exact guest address back
  (`PSX_PTR` ring); a pointer result becomes a host pointer the body turns
  back with `PSX_RESULT_ADDR`; a `float` travels as its bit pattern.
  Caller-frame records (`psx_frame_record`) are the original's own: the
  lowered `$sp` plus the offset of the resident `addiu rt, $sp, offset`
  (or 0 for a `move rd, $sp`, RA66); the tool checks every site.

Rejected outright: bodies without modeled memory (raw host pointers), a
callee with no listing, a body that passes its own local array to a callee
(a host object; the original passes an address in its guest frame), a
callee that can switch guest threads or run code the tool cannot follow
(below), and the cases above. `thunk_gen.py report` lists every body with
its reasons; at the time of writing it accepts 45 of 80 (RA43: a call that
can switch threads becomes a resume point, below).

Thread switches (RA39). The framework's HLE thread scheduler keeps a guest
thread's context only in its TCB: ChangeThread saves the running thread
and long-jumps to the scheduler loop, dropping every host frame on the way,
a port's included. When the thread resumes, the callee returns into the
original function's code at the call site, whose stack frame the port never
built, and the game runs wild. This is the scheduler's design (no host
stacks, so no host fibers), not a framework bug, so a port must never make
a guest call that can switch threads. `decomp_asm.thread_hazard` walks
everything a callee can reach through direct calls and rejects:

- the BIOS calls that switch, ChangeThread (B0:10h) and ReturnFromException
  (B0:17h), in the library's stub form `li $t2, 0xB0; jr $t2; li $t1, n`;
- a `syscall` other than 1 and 2 (enter / leave a critical section, which
  the framework handles in place and returns from), and `rfe`;
- code it cannot follow: `jalr`, a `jr` through a register that is not a
  jump table, a callee with no listing.

In this game every guest thread switch goes through the task scheduler
`0x8002536C`, which calls ChangeThread; the unlock helper `0x80025248`,
`0x80024D3C` and `0x80024FD0` call it (RA43). RA38 met
it as a hang (main `0x8001FE40` matched every checked call, but with it on
DEMO2 never ended: checks replay callees, so they cannot see it) and
excluded such bodies with a broader rule (any `syscall`, COP0 write or
indirect call). RA39 found the cause and made the rule exact; the accepted
set is the same 28 (every rejected body reaches ChangeThread or a real
indirect call). A miss would not be silent: `decomp_bodies.c` notes a
scheduler escape taken while a body's guest call is open, logs it once
and counts it as `dropped_guest_calls` in `ra_native_report.json`.

Resumable bodies (RA43). A body survives such a call if nothing it needs
afterwards is on the host stack. For a body whose callee can switch,
`thunk_gen.py` makes that call a resume point instead of refusing the body:

- The body's C is transformed at build time (`thunk_gen.py transform`,
  `tools/local/resume_xform.py`; the copy is decomp code, written to the
  build directory and never committed). Right before each such call it
  spills the parameters and locals live after the call to a record
  (`ra_dbody_rsave`; RA44: read on some path before being written, by a
  backward pass over the statement tree, so the record is per point); a
  label follows the call, and a block at the top of the body reloads that
  point's variables and jumps to the label when the runtime hands it a
  resume point. A call used inside a larger statement (`psx_w32(..., f(h))`) is
  lifted into a temporary first. One call site can have more than one C
  call (RA53: menus `0x800624C4` writes its three refresh calls on two
  paths); each C call is its own point, and the record's tag names the
  point.
- The record lives in guest RAM, in the original's own frame at the
  lowered `$sp`: a tag (`0x52413433 ^ record ^ site ^ 0x9E3779B1 * point`),
  the entry `$ra`, then the variables. RA67: the point is folded into the
  tag (the override tries each of the body's points), which saves a word
  for frames with little room. It may extend into the 16-byte
  argument home area above the entry `$sp` when the original writes there
  itself (`RA_PORT_HOME`; the checks treat it as frame), and moves up 16
  bytes when a callee writes its own home area (RA87: a BIOS call always
  counts as one; `open` does, and its stub does not show it). It starts above
  the outgoing stack arguments (`$sp` + 0x10 on) of any callee with more
  than four (RA55): the thunk writes them after the record; and above the
  body's caller-frame records (RA56), whose offsets the tool reads from the
  original's `addiu` at each record's site.
- The thunk writes the tag, makes the call and clears the tag when the
  call comes back (`ra_dbody_rcall`). After a switch the guest returns to
  the call site through the dispatcher, where a resume override (one per
  site, generated) finds the tag, runs the body again from the record and
  returns to the entry `$ra`. Without a matching tag it declines: the
  original's own code is returning there. A save state holds the record
  like any guest RAM.
- `RA_RESUME_FORCE=N` treats every Nth such call that came back as if the
  switch had dropped the frame (the body returns to the dispatcher at the
  call site), so the resume path runs in a normal session.

The transform takes only the plain C of the decomp's model bodies and
refuses the rest with a reason (`thunk_gen.py report`): declarations at the
top, integer scalar variables, no `switch` / `goto`, a switching call only
in an expression statement or a return and never in a condition, and
nothing else with an effect in that statement (RA81 rewrites a body whose
calls sit elsewhere, below). A record that does not fit the frame is
refused too (RA44: main `0x80019950` spills 10 of its 18 variables, 52
bytes in its 72-byte frame).

Every call is a resume point (RA81). `thread_hazard` answers whether the
callee's own code can switch threads. An interrupt can switch as well: the
game's handler asks for ChangeThread, the framework cannot leave a handler
that nested host frames are waiting on, so it keeps the switch pending
(`interrupts.c`) and makes it at the next interrupt poll, which is at some
function entry inside whatever guest code runs then, a port's callee
included. RA80 met it once its hundreds of bodies were on together: race
`0x80067480` lost its call of `0x80014184` and DEMO2 ran wild. In the
scripted race the main thread left at the entry of `0x80040F08`, three
calls below `0x8003FA5C`, which main `0x80027C5C` had called.

```mermaid
sequenceDiagram
    participant P as port (host frame)
    participant C as guest callee
    participant I as interrupt handler
    participant S as scheduler loop
    P->>C: guest call, record in the frame
    C->>I: interrupt
    I-->>C: ChangeThread pending
    C->>S: next poll: longjmp, P's host frame is gone
    S->>C: later: the thread runs on
    C->>P: returns to the call site: the resume override runs P from the record
```

So a body is wired only when every one of its calls is a resume point.
`thread_hazard` still names the calls that switch by themselves. What that
took:

- `tools/local/c_lower.py` rewrites a body `resume_xform.py` refuses as
  written, so that each call is a statement or the right side of an
  assignment: a call in a condition, beside an assignment or an increment,
  in a statement expression or in a `switch` (whose cases must end in a
  break or a return). C's own order is kept where C has one; bodies that
  need no rewrite keep their text. A tool test compiles 13 bodies and
  their rewrites and compares every call and result.
- A frame without room for the record: the addresses of the body's own
  frame records are formed again instead of spilled; then the variables go
  below the header, into the area for the callee's register arguments,
  when no callee of a call that keeps variables writes there (`val_off`);
  then `home = true` in `decomp_calls.toml`, which lets the record use the
  argument home area though the original does not. The tool refuses the
  last unless every caller reserves those 16 bytes and never touches them
  (`home_in_use`), and it moves the records of wired callers above them.
- The header stays two words, the first all tag. Where the original's own
  code returns to a call site (a checked run, a declined body), those bytes
  hold whatever the original saved there, and the tag is all that tells it
  from a record. A one-word header with a 7-bit check was tried: about 1
  in 126 heap pointers passed, and a checked menus run resumed main
  0x8001294C from the `$s0` the original had saved.
- A callee that stores into its own stack arguments moves the record above
  those, where it refused the body before.

A body's call that is dropped all the same is counted as
`dropped_guest_calls`, and the report names the first one
(`dropped_first`, and in `dropped_escape` the switch that dropped it; the
framework counts the interrupt path's switches too).

#### Host frames and thread switches

The hand-written ports and wrappers have no record. Since RA83 they
survive a switch in two other ways (`guest_returns.c`, `guest_returns.h`):

- A hand-written port with calls (`race_calls.c`) keeps the original's
  state at each call: it saves the registers the original saves, in the
  original's frame slots, and holds the original's `$s` registers. A
  switched thread returns to the call site in the original's own code,
  which finishes the function; nothing has to be resumed. The port calls
  through `ra_call_exact()`, and a check run compares `$s0`-`$s8`, `$gp`
  and the whole frame with the original's at every call.
- A wrapper that does work after the original (draw distance, the camera
  options, catch-up off, quick restart) splits it off as a function of a
  few saved values and calls `ra_wrap_original()`. When a switch drops the
  wrapper, an override at the caller's return address runs that work and
  lets the caller go on. A wrapper with nothing after the original needs
  none of this.

`native/guest_returns.def` lists the return addresses: each
`ra_call_exact()` site, and every caller of a wrapped function.
`test_guards.py` compares them with the decomp's listings. Where a body's
resume override already sits at such an address, it runs the wrapper's
work first.

`RA_SWITCH_FORCE=N` asks the framework for a deferred switch of the
running thread to itself in every Nth such call. It happens at the next
interrupt poll inside the callee, as in play, so it drops every host frame
there, a calling body's included. The report's `guest_returns` gives, per
call site and wrapper, `calls`, `back` (dropped and finished at the return
address) and `lost` (called again while still open). With N=1 a call whose
callee does not poll hands its switch to the next one; other values of N
reach the sites behind it.

What a dropped wrapper still has to do is host state: a save state taken
in the part of a frame between the drop and the return does not hold it.

The same escape used to leave the function-override layer's active marker
set (its restore runs after the override returns, which a long jump
skips), and save states waited for it forever. The framework patch clears
the markers when the scheduler loop lands (RA43).

#### Options and ports of one function

One address holds one override. An option that wraps a guest function
(quick restart, the camera options, catch-up off, the car display fix, draw
distance) registers it with `ra_option_wrap()` before the ports
(`ra_main.c`), and its wrapper ends with `ra_option_original()` (or
`ra_wrap_original()`), which runs the function's port when one is on, else
the original. A check that is recording the wrapper's caller records the
call without the option, so it compares the original. The report's
`options` lists each one with `registered`, the port it runs and its calls.

Before RA83 only catch-up registered first. Ports accepted since then took
the address and the option was refused, with only a log line: camera
distance and field of view (RA79, race `0x8006F1B8`, `0x8006F198`) and
quick restart (RA80, race `0x8006B094`) did nothing. `test_guards.py`
checks the order and `menu_tour.py --route restart` uses the options.

Bodies to wire are listed in `src/ra/native/decomp_calls.toml` (file, port
name, credit). `thunk_gen.py write` generates `decomp_calls.gen.c` (site
tables, thunks, wrappers), `decomp_calls.gen.cmake` (sources and their
renames) and the marked regions of `ports.def` and `callees.def`;
`thunk_gen.py check` (also a tool test) fails when they are not current.
The runtime is in `decomp_bodies.c`; the journal nests, since a body's
callee can be another body.

Wired: 54 bodies (every accepted body the coverage scenarios reach, except
the four RA13 leaves wired by hand; RA43 added the resumable main
`0x8001FE40`, `0x8001947C` and `0x800194C8`; RA44 main `0x80019950`,
`0x800195B4`, `0x80019698`, `0x8001AD28`, menus `0x80063628` and race
`0x80061210`; `0x800195B4` and `0x80019698` are opt-in, the rest accepted;
RA46 race `0x8007A25C`, reached only in ARENA (`menu_tour.py --route
arena`), and main `0x8001F948`, both accepted; RA47 race `0x80064C48`,
the callee models `0x80060A88`, `0x80060BDC`, `0x80060CE0`, `0x8007E2F4`,
`0x8007E3F0` and menus `0x800761C8` / `0x800762C0` (the memory card block
grid, `menu_tour.py --route cards`), all accepted; RA48, by C call tags:
menus `0x8006A728`, `0x8006C994`, race `0x80071280` (the race pause
menu's VOLUME page, `menu_tour.py --route pause`), `0x80076DC4` and
`0x8007E05C`, the three race bodies accepted, `0x8006C994` opt-in (no
scenario reaches its resume point); `0x8006A728` switches guest threads
inside every call the scenarios make, so it had no checked call until RA51
(which keeps a check open across a switch) and is accepted since; RA50
menus `0x80070ADC`, the item screen of the third difficulty's ending
(`menu_tour.py --route ending2`): its frame wait switches guest threads
inside every call, so it too is checked and accepted since RA51); RA52 main
`0x800239EC`, the VSync callback (its `$v0` is dead at the one call that can
reach it, the libetc VSync handler's `0x80032278`), checked on every call
and accepted; RA53 menus `0x800624C4`, the EQUIPMENT screen's Cross handler
(called by the button dispatcher's `0x80072F0C`, whose targets `KEY_TABLES`
gives; `menu_tour.py --route equip`), checked on every call and accepted;
RA54 race `0x80061E54` and `0x800622F4`, the init functions of race spawn
descriptors 1 and 5 (called only at the setter's `0x80061490`, whose `$v0`
its caller writes), checked on every call and accepted; RA55 menus `0x80063B04`, the menu block's
slot animation (its record above `func_80021248`'s stack arguments), checked
on every call and accepted. RA56 main `0x80021CBC`, the ordering table clear (its
record above its two caller-frame records), checked on every call and
accepted. RA57 menus
`0x800765B0`, the memory card screen's periodic animation (its callee
`0x80076404` reaches LoadImage, whose RECT check prints a one-conversion
format, so the `$a2` it is left is not read), checked on every call and
accepted. RA58 menus `0x800710F0`, one frame of the title menu's hidden car
display (a call after `else` was read as a declaration of its callee),
checked on every call and accepted. RA60 menus `0x8006C590`, one frame of a
character's story page (a cut feature; its call in a `for` loop's first
clause is a resume point), checked on every call and accepted. RA62 race
`0x80065588` (a car's set-up at race start) and the callee access models
main `0x8001AC00`, `0x8001B0EC`, `0x8001B5B0`, race `0x80060074`,
`0x80067AC8`, `0x8007F0D0`, new in the decomp, checked on every call and
accepted. RA63: a function with a reviewed stub contract in the decomp
(`decomp/config/stub-contracts.json`, matched by its original bytes) reads
the argument registers its contract names; with rsin's, main `0x800171F8`
and race `0x80064584` are wired, checked on every call and accepted. RA64:
a local array a body passes to a callee is, in the build-time copy, a view
of the original's own-frame bytes (`psx_frame_record` at the call's `addiu`
from `$sp`); menus `0x80066944` and main `0x80014400` wired that way,
checked on every call and accepted. RA76: so is a scalar local declared
alone (`T x;`) whose address the body passes (`&x`): main `0x800171F8`'s
`off` is the original's `$sp + 0x10`, so its call of `0x80067AC8` gets
the guest address the original passes instead of stopping. RA65: the decomp's 2026-12-16
bodies (main `0x80017C08`, race `0x80083330`, `0x80083A84` and fourteen
callee access models) wired, checked and accepted (three of them replace
functions hand-written ports also replace; since RA70 the bodies own
them, the hand-written ports their fallback); the runtime now has room
for 256 resume sites and 512 framework overrides, and `thunk_gen.py`
refuses a list that would not fit (past the old 64, resume sites went
without an override, silently). RA66: the decomp's bodies of B208 to
B211 (race `0x8005F2B0`, `0x80061A78`, `0x8006CF70`, `0x8007F5B0`,
`0x8008261C` and nine callee access models) wired, checked and accepted; a
frame record may sit at `$sp` itself (`move rd, $sp`), and `thunk_gen.py`
names a body whose function a hand-written port also replaces.
RA67: the tool's own refusals lifted where the original allows it (an
8-byte resume record header, a `printf` call's arguments from its format,
`$v0` after `void` callees that set it on every path, `double` arguments,
a body's calls to itself); main `0x8001294C`, `0x8001FCA4`, race
`0x80079C44` and `0x80081DA0` wired, checked and accepted.
Race `0x8007DAF4` passes with tags
but cannot run with the shipped tracks: its overlay is switched on only for
a track whose header (`D_800566A0` + `0x16`) is negative, and no `.TK`
file has one. Main
`0x8001A394` and race `0x8006F100` pass the tool but nothing in the
listings calls or names them, so no scenario can reach them. Checked
results are in
documentation/05-native-ports-and-validation.md and jobs/bridge.md (RA38).

On by default (RA40). A body is on by default in Modernized once it is
accepted: checked in game on every call (`RA_NATIVE_CHECK=1`), then run with
checks off through the three attract demos (each must end in its recorded
digest), the scripted race and the menu tours, with no declined or dropped
calls. `thunk_gen.py accept NAME` pins it in the toml (`accepted`, 16 hex
digits of the SHA-256 of its source). The pin matters because the bodies are
compiled from the decomp checkout as it is: the build hashes each accepted
body's source (CMake `file(SHA256)`, re-run when the file changes) and a body
whose source no longer matches stays opt-in, with a CMake warning and a log
line, until it is checked and accepted again (`thunk_gen.py check` names it
too). All 20 are accepted, and since RA41 the four RA13 leaf bodies too
(`[[leaf]]` entries in the same toml). A build without the checkout has
none of them.
An option that wraps the same function runs the body inside its wrapper
(RA83, below).
Not covered yet: a body where two sites of one callee can follow the same
call (for example `race_8007DAF4.c`, six calls of one function with a
condition between), which needs the C call's identity, not just the order.

### Matched C as bodies (RA79)

The decomp's matched C (`decomp/src/<unit>/<unit>_<addr>.c`, about a
thousand functions) compiles to the original bytes, but it uses raw
pointers: compiled for the host it would read host memory. The bodies
above are written against `psx_mem.h` by the decomp for that reason.
`tools/local/c_port.py` writes such a body from matched C instead:

```mermaid
flowchart LR
    M[decomp/src matched C] -->|gcc -E| P[pycparser AST]
    P -->|c_port.py| B[modeled-memory body<br/>build/ra_matched, never committed]
    B -->|thunk_gen.py| T[thunk + ports.def entry]
    T --> G[in-game checks<br/>RA_NATIVE_CHECK, fault, defaults]
```

- Every pointer value becomes a guest address (`psx_u32`); pointer
  arithmetic is scaled by the guest size of the pointed type, from a MIPS
  o32 layout of the decomp's types (int and long 4 bytes, pointers 4,
  natural alignment).
- Every read or write of an object in guest memory (through a pointer, a
  member, an array element, a global) becomes `psx_r*` / `psx_w*` at its
  address. A global's address is its `D_XXXXXXXX` name or the decomp's
  symbol files (`config/symbols/<unit>.txt`).
- Integer types keep their width and signedness; plain `char` is unsigned,
  as the original compiler's. A division by anything but a nonzero
  constant goes through `psx_div_*` (a zero divisor stops: the body
  declines and the original runs its `break`). A shift by a variable is
  masked to 5 bits, as `sllv` / `srlv` / `srav` do.
- Locals and parameters stay host variables.
- The accessors' site argument is the function's own address. The
  bridge's accessors use the site only to name a stop (`guest_mem.c`); the
  checks compare outcomes, so the decomp's per-instruction site rule (its
  `memory_model.py`) is not needed here.

- Calls (RA80) go to `func_<address>` (a named callee by the symbol
  files), declared after `psx_mem.h` with pointers as guest addresses;
  thunk_gen.py makes the guest call, as for the modeled bodies. An
  expression's calls run first, innermost first and left to right, each
  into a temporary. The original compiler does the same (gcc 2.x expands
  an expression's calls before the rest, `preexpand_calls`), so a read
  after the call sees what the callee wrote. `&&`, `||`, `?:` and the
  comma keep their order; where their operands call, the expression
  around them may not access guest memory (the order would be the host
  compiler's). A translation with resume points or C call tags is
  transformed at build time like a modeled body (`thunk_gen.py transform`
  on the translation).

Refused: calls through a pointer or to variadic functions, floating
point, inline assembly, string literals, records passed or returned by value,
static locals, 64-bit integers and a global with no known address (`c_port.py
report` lists every file with its reason). Local records and arrays, the
address of a local, record copies, bitfields and functions as values came with
RA85 to RA87, below. `decomp_calls.toml`
lists such bodies as `[[matched]]` (`file` under `decomp/src/`); their pin
is the hash of the translation, so a change of the source or of the tool
leaves an accepted one opt-in. CMake runs `c_port.py` at configure time
(it needs pycparser: `pip install pycparser`); if any translation fails,
only these bodies are left out (`RA_DECOMP_MATCHED` guards their thunks and
`ports.def` lines). `RA_NATIVE=Matched*` names them all.

Plain C port bodies (RA85). Some of the decomp's NON_MATCHING bodies
(`decomp/src_nonmatching/`) are plain C, not written on `psx_mem.h`, so
`thunk_gen.py` refuses them as they are. `c_port.py` translates them as it
does matched C, with `NON_MATCHING` defined; they are `[[matched]]` entries
marked `plain = true` (`progress.py` counts them as port bodies), named
`Plain*`. Two forms were added for them:

- `__builtin_memcpy` between a guest address and a local is one `psx_r*` /
  `psx_w*` for each element, of the local's type. All reads come before
  the local changes; the writes go in address order.
- A local array of up to 16 scalars that is used only that way or with
  constant subscripts becomes one host variable for each element.

Matched C has the original's bytes behind it; a plain body has only the
decomp's statement that it does the same, so its evidence here is the
in-game checks. A file is looked for under `decomp/src/` first: when the
decomp matches such a function its text moves there, the translation
changes, and the pin leaves the port opt-in until it is checked again.

Four forms the tools refused before (RA86):

- **A call through a pointer.** The decomp writes one as
  `((handler_t)psx_indirect(SITE, target))(args)`. `thunk_gen.py` turns it
  into a call of a stand-in callee whose thunk calls the address `target`
  holds, whatever it is, as the original's `jalr` does; it is a call site and
  resume point like any other. The tool must know the possible callees all
  the same: which argument registers they read, and which functions the
  checker has to record. It takes them from the listing (`jalr_targets`, or
  a table named in `decomp_asm.py` `TABLE_TARGETS`: the load must name the
  table's column, no listed store may name an address in it, every word must
  be listed code) and refuses the body otherwise.
- **A listing that holds more than its function.** splat keeps a routine
  nothing names in the listing of the function before it. What follows the
  last return is left out when the entry cannot reach it and nothing names an
  address in it.
- **A local record given to a callee** (`c_port.py`, `frame = { name =
  address }` in the entry). The address is that of the original's
  `addiu rt, $sp, offset`; the local lives at that place in the guest frame
  (`psx_frame_record`). The checker compares its bytes at each call
  (`ra_dbody_frame`), as nothing else would show a wrong one.
- **A void function whose $v0 a caller may read** (`c_port.py`,
  `v0 = "stored"`): the body gives the runtime the word its last statement
  stores (`ra_dbody_v0`). `thunk_gen.py` checks in the listing that the one
  value of $v0 it could not replay is the one stored last; on every other path
  $v0 is what the entry or the last call left.

Locals in the original's frame (RA87). Matched C compiles to the original's
bytes, so the compiler's rules give the place of each of its locals, and
`c_port.py` needs no option for them:

- gcc 2.x expands a function while it parses it, so slots are given out in
  source order, from above the area for the calls' arguments (none in a
  function that calls nothing). A record or array takes one at its
  declaration, a multiple of 8 bytes, a scalar at the first `&` of it; the end
  of a block gives none back. A brace list with a value that is not constant is
  built in a slot of its own and copied; that one is free again after it. A
  parameter whose address is taken stays in its word of the caller's
  argument area (`ra_dbody_home`).
- Every such local is guest memory at `ra_dbody_local(offset)`, the lowered
  $sp plus its offset. A callee gets its address and reads and writes it like
  the original's; a resume record needs no word for it and starts above it.
- `thunk_gen.py` holds the places against the listing: below the saved
  registers, above the argument area, each one used, and no other use of $sp
  between them.
  A body that fails this is refused. The checker compares their bytes at every
  call (`ra_dbody_frame`), and `RA_NATIVE_CHECK_FAULT=6` is the control.
- A function is translated this way only when the translation without it is
  refused, so the bodies wired before keep their text and their pins.

With it came record copies, brace lists, `memcpy` between two guest
addresses, bitfields (little endian, never across a unit of the declared
type) and functions as values (their guest addresses). Still refused: calls
through a pointer from matched C, variadic calls, records passed or returned by
value, floating point, inline assembly and 64-bit integers.

Bodies that branch (RA88). `switch`, `goto` and labels stay in the C. A resume
jumps to its label with a `goto`, which C lets into a switch or a loop, so only
the analysis had to learn them:

- `resume_xform.py` and `c_lower.py` take them with `flow=True`: what is live
  at a label is what is live at its gotos, and a case falls into the next.
  They are asked for it only when the body is refused without, so the bodies
  wired before keep their text. A tool test compiles bodies, drops every call
  of them by a `longjmp`, resumes each from its record and compares the calls
  and values with the body as written.
- A `jr` through a jump table goes to the words of the table the compiler's
  bounds test lets through (`decomp_asm.Program.jump_tables`), each of which
  must be an address in the function.
- `c_flow.py` tells calls of one callee apart where the rules of RA48 do not.
  It relates the graph of the C's calls (what can come next, through every
  branch) to the graph of the listing's `jal`s: a C call can be a site only if
  whatever can follow the one has a match that can follow the other, both ways.
  Where the flow leaves two alike, such as two cases with the same calls, the
  source order decides, if it fits. A merged tail (two C calls, one `jal`)
  and a doubled loop test (one call, two `jal`s) come out right.
- A function that lowers $sp after an early test has the frame of its one
  `addiu $sp, $sp, -N`, when that comes before every call.
- A callee without a prototype in the C (not declared, or declared as `f()`)
  gets its arguments' promoted types, the same in every call of the body.

`home = true` on a body moves the records of its wired callers above the area
it takes, so their checks have to be made again.

A loop that waits for an interrupt must run guest code. Interrupts are taken
in guest code only, so a loop in which the body and everything it calls are
native never sees the pad, the CD or the vertical blank change anything, and
hangs (menus `0x8006DFA0`, not wired for this). The checker cannot find it:
its replay supplies the recorded answers. Look at the loops of a new body, and
run a route that plays it without checks.

With this many bodies both steps run in batches: `c_port.py write-all LIST DIR`
once at configure time, `thunk_gen.py transform @LIST` for 48 bodies per build
command. A file is written only when its text changes.

## 4. The decomp as test oracle

`ra-native-test` compiles the decomp's own matched source files for the host
and compares each port with them on randomized and edge-case inputs. It
places identical records in a stub guest RAM for the port and in host memory
for the oracle. This needs no disc and no game: a fast first gate before the
in-game differential check.

## What does not cross the bridge

- No decomp source is copied into this repository. Ports are new code that
  cites the decomp file they follow. The oracle test reads the decomp
  checkout at build time, and the matched C translations (RA79) are made
  in the build tree at configure time.
- Decomp evidence IDs (B/M/R/T...) stay in the decomp. This repository's
  jobs use `RA` IDs.
- Matching-build concerns (compiler steering, `// !FAKE` marks, `AVOID_UB`
  arms) do not apply to ports. A port follows the matched C's meaning, not its
  spelling. Where the decomp records an inherited-UB site, the port reproduces
  the original machine behavior and notes the site.
