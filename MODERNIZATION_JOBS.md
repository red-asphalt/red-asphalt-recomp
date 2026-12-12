# Modernization jobs

The canonical backlog for Red Asphalt Recompiled. Job descriptions and
acceptance criteria are in [`jobs/`](jobs/). Work happens one selected job at
a time and is logged in `jobs/log-YYYY-MM.md`.

## Vision

A native Windows (and later Linux/macOS) Red Asphalt that:

1. **Plays the original faithfully** (Vanilla): the recompiled game, unchanged.
2. **Grows readable source function by function** (the hybrid bridge): each
   guest function can move from generated C to a native port written from the
   matching decomp, verified against the original by differential testing,
   until the game logic is readable C.
3. **Adds a Modernized profile on top**: widescreen, high resolution, smooth
   presentation, modern controls and quality-of-life options. Vanilla stays
   one flag away.

## Rules

- Status values: `Ready`, `In progress`, `Review` (implemented, awaiting
  acceptance), `Done`, `Blocked`, `Research`.
- A job is `Done` only after its acceptance criteria pass and the user accepts
  it. Record the evidence (commands, counts, captures) in the job log.
- Native-port jobs follow AGENTS.md "Native ports: rules"; checks prove
  exercised paths only.
- Enhancements never change Vanilla.

## Jobs

| ID | Category | Job | Status |
| --- | --- | --- | --- |
| RA01 | project | Windows bootstrap: repo layout, pinned framework, build.py/run.py, first boot | Done |
| RA02 | project | Native RACE/MENUS from first visit: AOT overlay profile from disc + decomp entry points | Done (static shard from the disc, audited; fresh cache races at 60 frames/s with no overlay code interpreted; same end states as the interpreter) |
| RA03 | project | Boot and soak matrix: attract, menus, every track, 2P split-screen, saves | Done (all 25 tracks and 10 cars race, NEXT WORLD and TRIAL work, card save / load round trip, 0 unknown dispatches; 2P is a link-cable mode, see RA28) |
| RA04 | project | CI: tools and host tests on Windows and Linux (no disc) | Done (GitHub Actions: tool checks, Windows and Linux setup-host builds, host tests; green on GitHub) |
| RA05 | project | Linux and macOS build validation | Done (Linux: fresh clone, build.py from the disc and a scripted race pass on Ubuntu 24.04; macOS: CI job builds the setup host and passes the host tests; build.py fixes: no double compile, --jobs bounds every build, cue case, moved checkout) |
| RA06 | project | Player release: bundled zip, recomp-ui first-run disc picker | Done (local Windows zip via tools/local/package_release.py; v0.1.0 accepted by the owner's play test, 2026-12-03) |
| RA10 | bridge | Native-port pipeline: registry, differential checker, oracle tests; first two geometry ports | Done |
| RA11 | bridge | Hot-function census: rank guest functions by host time in a race, joined with decomp state | Done (census.py; race not CPU bound: game code under 6% of host time; queue led by the two mesh renderers; documentation/08) |
| RA12 | bridge | Port RACE collision and physics leaf routines (guarded overlay ports) | Done (7 RACE ports on by default: oracle 0 failures, 125,380 in-game checks 0 diverged, fault control detected, demo end states unchanged; SegPlaneIntersect now on; checker handles scratchpad stacks) |
| RA13 | bridge | Compile decomp NON_MATCHING port bodies in place (psx_mem API, guest-call thunks) | Done (research: what each of the 69 bodies needs; pilot: 4 bodies compiled from the checkout with a rollback journal, checked in game; thunks open) |
| RA14 | bridge | Validation for impure ports (callee record/replay, lockstep) | Done (record / replay checker with lockstep call boundaries, callrec.c; 3 prototype RACE ports, opt-in: host oracle 0 failures, 6 of 7 mutants; in game 67,011 checked calls, 0 diverged, demo end states unchanged with checks on and off; both negative controls detected) |
| RA15 | bridge | Coverage report: decomp state x native ports x runtime reach | Done (exact reach from a dispatcher hook; coverage.py; 1,110 of 1,703 functions reached by the race and the three demos: documentation/11-coverage.md) |
| RA20 | graphics | Widescreen 16:9 (races native-wide, HUD at the wide edges; edge culling audit, 2P open) | Done |
| RA21 | graphics | Internal resolution and texture filtering presets | Done (Modernized 4x xBR, Vanilla 1x nearest; nearest option) |
| RA22 | graphics | Higher frame rate: race sim is fixed-step at 30 frames/s; 60 needs interpolation | Parked (owner: stay at 30, 2026-11-30) |
| RA23 | controls | Modern input: SDL gamepads with analog steering, keyboard map, rumble | Done (gamepad as the game's NeGcon in races: stick steering, RT / LT gas / brake; arrow keys drive; damage rumble) |
| RA24 | graphics | Draw distance and fog research | Done (view = per-segment visibility lists; Modernized also draws the next 15 segments' scenery; fog mapped; --draw-distance N) |
| RA25 | audio | CD-DA music and mix quality | Done (race music restored; selection, song-to-song play and disc-end restart match the original; CD volume = music volume; owner ear check of the mix passed) |
| RA26 | qol | Fast loads and intro/FMV skip | Done (Modernized CD reads 8x: race load 11.9 -> 4.7 s; movies already skip with Start) |
| RA27 | qol | Quick restart race and pause-menu options | Done (Modernized: Select + Start restarts through the game's own pause-menu RESTART; --quick-restart off) |
| RA28 | multiplayer | Two-player split-screen on two controllers; netplay feasibility | Parked (owner, 2026-12-02: the game's 2P is a link-cable mode needing SIO1 link emulation; left out for now) |
| RA29 | qol | AI catch-up option (Modernized --catch-up off) | Done (AI cars hold their middle pace band whatever the gap: 610 of 610 samples; default unchanged, 369 of 370 on the original rule; DEMO0 digest unchanged with the option off) |
| RA30 | research | Game state map: cars, race state, camera, from decomp evidence | Done (race, career, weapons / kills, game flow, track and segment-flag passes: documentation/06-game-state-map.md; every phase traced or explained from code; segment flags decoded and checked live: walls, sky, fog mode, reverb) |
| RA31 | research | Chase camera research (distance, height, FOV) | Done (mapped; options --camera-distance / -height / -fov; owner: keep the original camera as default, 2026-12-01) |
| RA32 | research | Close the game state map's open questions with live tests (career words, targeting, body flags, boost, skull counter, lap clock, weapons) | Done (upgrades, difficulty, prizes, lap timing and time out, body flags, revs, slides, weapon damage and delay: checked in live probe races; fog mode 2 unused on the disc; lock-on code only) |
| RA33 | research | File formats: disc layout, tracks, models, textures, sound banks; read-only extractor (output never committed) | Done (the game's own file table; every format checked against every file on the disc, 517 of 518 parse; disc_files.py decodes images and sound) |
| RA34 | research | Computer-driven cars: racing line, speed control, catch-up, weapon use | Done (AI field setup, five-band catch-up to the player, nitro and fire rules, lanes; checked in live probe races at three difficulties) |
| RA35 | research | Menu screens and the unreached phases (7, 12, 14..16, 20); menu coverage | Done (hidden TOTAL CHAOS screen and its race, ending and game over, 20 unreachable: checked live; menu tour tool; MENUS coverage 38.7% -> 62.2%) |
| RA36 | research | Naming pass over the race code, ranked by calls (symbols.toml) | Done (the 100 most-called unnamed RACE functions named from decomp evidence, one checked live; coverage report shows overlay names) |
| RA37 | bridge | Guest-call thunks for decomp bodies (RA13 follow-up) | Done (Race_AiPace compiled from the decomp with per-call-site thunks: 10,418 of 10,418 checked calls matched, all three call sites; thunks need per-site argument registers) |
| RA38 | bridge | Thunk generator: wire decomp bodies from the assembly listings (RA37 follow-up) | Done (thunk_gen.py proves call sites, argument registers and callee reads from the listings; 20 bodies wired opt-in, every one checked in game: all matched except interrupt-path bytes; fault runs caught them; a body whose callees enter a critical section hung a demo when run for real and is excluded) |
| RA39 | bridge | Guest calls that switch threads: the RA38 hang (RA38 follow-up) | Done (cause: a callee's ChangeThread makes the HLE scheduler drop the port's host frame, by design; thunk_gen.py rule made exact, BIOS stubs included, same 20 bodies; a dropped guest call is now logged and counted) |
| RA40 | bridge | Decomp body ports on by default (RA38 / RA39 follow-up) | Done (the 20 generated ports on in Modernized, each pinned to the decomp source it was checked with, a changed source stays opt-in; catch-up off keeps its function; demos match their digests, race and tours finish; AGENTS.md has an acceptance rule for decomp body ports) |
| RA41 | bridge | The remaining checked ports on by default (RA13 leaves, RA14) | Done (memset, strcmp, strlen, matrix scale and CarMoveStep, SteerOscillate, BodyLerp on in Modernized; leaf bodies pinned; the pure-port checker holds interrupts off during the original, after which every checked call matched; report gives each divergence's interrupt count and bytes outside interrupt memory; demos match their digests, race and tours finish) |
| RA42 | bridge | Interrupts held off in record / replay; DMA writes in the checks | Done (callrec runs the original's own code with interrupts off, callees with the game's own interrupt state; the pure-port checker gives the port's side the words a DMA transfer wrote during the original's cycles, counted; every port checked, nested ones on their own, 0 diverged; fault runs caught every checked call; demos match their digests, race and tours finish; AGENTS.md now accepts decomp bodies on 0 divergences) |
| RA43 | bridge | Decomp bodies whose guest calls can switch threads (RA39 follow-up) | Done (thunk_gen.py makes such a call a resume point: build-time C transform, record in the original's frame, resume override at the call site; main 8001FE40, 8001947C, 800194C8 on by default, checked on every call and forced through the resume path with the demo digests kept; framework fix for save states blocked after a thread switch inside an override; 800195B4 / 80019698 also blocked by $v0, 80019950 by record size) |
| RA44 | bridge | Smaller resume records and $v0 through callee writes (RA43 follow-up) | Done (User accepted; records hold only the variables live after the call; a call kills the registers its callee writes on every path, library code followed to its jr $ra, main bodies' callers searched in both overlays; report 40 of 76; main 80019950, 800195B4, 80019698, 8001AD28, menus 80063628, race 80061210 wired and checked; 80019950, 8001AD28, 80063628, 80061210 on by default; 800195B4 / 80019698 opt-in, they never reach their resume point in the scenarios) |
| RA45 | bridge | Checks of calls that make many guest calls (RA44 follow-up) | Done (User accepted; the checker records the RAM at a call as the original's own changes instead of a RAM copy; limit 8 -> 1024 guest calls per check; 80019950 and 8001AD28 compared on every call; 25 ports with guest calls checked on every call, 0 diverged, 0 skipped; new negative control RA_NATIVE_CHECK_FAULT=3 caught) |
| RA46 | bridge | The last unreached and blocked bodies (RA45 follow-up) | Done (User accepted; menu_tour.py --route arena reaches race 8007A25C, wired and checked; printf and BIOS stubs read only their arguments, main 8001F948 accepted by the tool and wired; 8007A25C and 8001F948 on by default; report 45 of 80; menus 80070ADC still blocked by a call through a function pointer; 800195B4 / 80019698 allocation not reached) |
| RA47 | bridge | Bodies the tool accepts that were not wired (RA46 follow-up) | Done (User accepted; race 80064C48 and models 80060A88, 80060BDC, 80060CE0, 8007E2F4, 8007E3F0 new in the decomp, wired; menu_tour.py --route cards reaches menus 800761C8 / 800762C0 (card block grid), wired; all eight checked on every call, 0 diverged, faults caught, checks-off runs clean; the eight on by default; main 8001A394 and race 8006F100 have no caller) |
| RA48 | bridge | C call tags for ambiguous call sites (RA47 follow-up) | Done (User accepted; thunk_gen gives each C call to a callee with two possible sites its own thunk, the sites fixed by the body's load / store addresses, constant arguments and source order: report 45 -> 51 of 80; menus 8006A728, 8006C994, race 80071280 (new menu_tour.py --route pause), 80076DC4, 8007E05C wired; 80071280, 80076DC4, 8007E05C checked on every call, faults caught, checks-off and forced-resume runs clean; 8006A728 (no checkable call) and 8006C994 (resume point not reached) stay opt-in; 80071280, 80076DC4, 8007E05C on by default, post-pin runs clean; race 8007DAF4 cannot run with the shipped tracks; menus 80070ADC needs GPU library function-pointer models: RA49) |
| RA49 | bridge | Calls through function pointers in the register analysis (RA48 follow-up) | Done (User accepted; decomp_asm gives a jalr its targets where the listings fix them: the Stream wait field, pointer variables and their setters, tables behind a pointer such as the libgpu driver and libetc interrupt tables; 68 of 135 jalr sites; generated outputs unchanged, report still 51 of 80 with narrower reasons: 800624C4 only $v0 left, 80070ADC blocked by the GPU command queue; tool tests 51) |
| RA50 | bridge | The GPU command queue and menus 0x80070ADC (RA49 follow-up) | Done (User accepted; decomp_asm follows the libgpu command queue: callers through table entries, entries passed as values, a checked queue model; 74 of 135 jalr sites; report 52 of 80, menus 80070ADC accepted and wired opt-in; new menu_tour.py --route ending2 (third difficulty's ending, its item screen); every check dropped by a thread switch, as 8006A728; checks-off and forced-resume runs clean) |
| RA51 | bridge | Checks across a guest thread switch (RA50 follow-up) | Done (User accepted; callrec.c keeps a check open when a recorded callee switches threads, closed from a new framework watch, func_override_watch; menus 80070ADC 61 / 61 and 8006A728 3 / 3 calls checked and matched, faults caught; sampled checks of all ports, checks-off and forced-resume runs clean; both bodies meet the acceptance rules; both pinned and on by default, post-pin runs clean) |
| RA52 | bridge | $v0 through callbacks and DMA in the callee checks (RA51 follow-up) | Done (User accepted; decomp_asm.calls_of follows a function's address forward to the jalr sites that can call it: registers, call arguments, results, stack slots, data objects with offsets; a function whose address is taken is $v0-dead when those sites do not read it; report 52 -> 53 of 80, main 800239EC (the VSync callback) wired, then accepted with credit 120 and on by default (post-pin runs clean); callrec.c applies DMA writes into RAM made during the original's own code, as the pure check does; 800239EC checked on every call, 0 diverged, faults caught; sampled checks of all ports, checks-off and forced-resume runs clean; menus 800624C4 still needs the targets of the button dispatcher's call 0x80072F0C) |
| RA53 | bridge | Button handler tables (RA52 follow-up) | Done (User accepted; decomp_asm.KEY_TABLES: the menus button dispatcher's calls walk (key, handler) tables up to a zero key; their targets are the handlers of every table its callers pass, so menus 800624C4 (the EQUIPMENT Cross handler) is $v0-dead; report 53 -> 54 of 80, wired, then accepted with credit 83 and on by default (post-pin runs clean); thunk_gen transform takes a call site with more than one C call; menu_tour.py --route equip reaches it; checked 7 / 7 (6 across a thread switch), faults caught, real resumes 6 / 6 at each site, sampled checks of all ports and checks-off runs clean) |
| RA54 | bridge | Race spawn descriptors: $v0 of their init functions (RA53 follow-up) | Review (function words written as .short halves read; calls_of moves addresses only through word loads and stores, keeps offsets modulo an index's factor (base and index paired branch by branch) and takes declared OBJECTS where dlabels split a table; a $v0 the caller returns is followed to its callers; report 54 -> 56 of 80, race 80061E54 / 800622F4 wired opt-in: 306 / 306 and 732 / 732 calls checked and matched, faults caught; sampled checks of all ports, forced-resume and checks-off runs clean) |

Details and acceptance criteria: [project](jobs/project.md),
[bridge](jobs/bridge.md), [graphics](jobs/graphics.md),
[controls](jobs/controls.md), [audio](jobs/audio.md), [qol](jobs/qol.md),
[multiplayer](jobs/multiplayer.md), [research](jobs/research.md).
