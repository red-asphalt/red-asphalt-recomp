# Quality-of-life jobs

## RA26 - Fast loads and intro skip

Evaluate the framework's turbo CD loading for Red Asphalt (load screens
between MENUS and RACE). Add an optional skip for the intro FMVs. These play
through the main-EXE streamed-screen task (install `0x80016054`, vsync
consumer `0x8001620C`). Find the end-of-movie path first.

### Status (2026-12-01)

- Measured (L.A. track 1, from the pre-race NOW LOADING screen to the
  flyover): authentic 617 frames / 11.9 s; CD data reads x4 336 / 5.8 s;
  x8 284 / 4.7 s; instant 282 / 4.7 s; host pacing on top adds nothing.
  The generic host-pacing detector alone: 615 frames / 5.7 s.
- Shipped: `src/ra/loading.c` + package `redasphalt.qol.loading`, Modernized
  default x8 (`psx_mod_set_disc_speed`), `run.py --fast-loads off` restores
  authentic timing; Vanilla unchanged (619 frames).
- Checks at x8: intro movies play the same frames at the same times (boot
  timeline screenshots); race music streams (`cd_in` audible); scripted
  race with the differential checker 3,493 / 3,493 matches.
- Intro skip: the original already skips each movie with Start (main menu at
  about frame 1,200 instead of 2,700+). The framework's FMV auto-skip is not
  used: it fast-forwards on any XA/CD-DA streaming, which includes the race
  music. An automatic title-owned skip needs the movie loop's Start check.
- Open: the MENUS load after a race and at boot not timed separately; the
  globe animation before the load (about 6 s) is presentation, not CD.

### Fix (2026-12-02): after-race movie played too fast

- Report: at x8 the animation in the right panel of the race results screen
  ran too fast. It is `M_STR/AFTRMTH1.STR` (AFTRMTH1..4): MDEC video in a
  plain Form 1 file, no XA audio, read in data mode `0x80`. The runtime kept
  only XA streams at authentic timing, and the player decodes as sectors
  arrive, so x8 reads played it about 6 to 7 times faster (sector 996 of
  1,031 after 60 frames instead of about 150).
- Fix (framework patch item 4): `cdrom.c` keeps authentic read timing while
  the last delivered sector is STR video (header `0x80010160`) or marked
  realtime in its XA subheader, and with it the hardware read semantics: the
  accelerated-read hold (keep an unacknowledged sector instead of
  overwriting it) is off for those sectors. With the timing alone the hold
  came on top of the real period and the movie ran 3% slow. Derived from
  the saved last sector, so a loaded state paces the same. Test
  `cdrom_movie_pacing_test`.
- Measured from a fresh boot, sectors read 1,500 frames after the movie
  starts (the clip loops about every 420 frames): x8 before the fix far
  ahead (996 after 60 frames); x8 fixed 640; fast loads off 650; 1x runs
  from one savestate 646..650. Scripted race with the differential checker:
  3,789 / 3,789 matches.
- Found on the way: a savestate carries the CD speed it was saved with
  (`g_disc_speed_divisor` / `g_game_divisor` are in the state, for netplay).
  A state saved in Modernized and loaded in Vanilla reads at x8, and the
  reverse at x1, until the next boot. Not changed; see the owner's call.

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, after testing the v0.1.0 release and the
run.py options.

## RA27 - Quick restart and pause options

Research the race state machine for a safe "restart race" entry point and
any pause-menu additions.

### Research (2026-12-02, RA30 flow pass)

- The original pause menu already has RESTART (`Race_PauseMenuInput`,
  RACE `0x800704BC`): race state 2 -> 3 -> 0 -> 1 in 39 frames, no disc
  load, lap clock / laps / segment reset. Cursor `0x80056498` (1 =
  RESTART), menu state `0x80056494` (Cross stores the item number).
- A Modernized quick-restart key can therefore drive the game's own path
  (select RESTART while paused) instead of new restart code. See
  documentation/06-game-state-map.md, Game flow.

### Status (2026-12-02): Review

- Shipped `src/ra/restart.c` (Modernized, default on; `run.py
  --quick-restart off`): hold Select and press Start in a race. Start
  pauses as usual (`Race_ApplyPad`), then the title points the pause cursor
  at RESTART and hands `Race_PauseMenuInput` a Cross press, so the game's
  own restart runs. Select's press is held back while it is down so the
  combo does not switch the camera; a plain tap switches it on release.
  Off during demos; `mod_cmd name=ra_restart` counts restarts.
- Checked live from a race-start state: combo after 300 frames of driving
  -> race state 3, 0, 1 and the race back at its start (751 segments, 4
  laps, lap clock 0), camera view unchanged; a Select tap still switches
  the view; Start alone still pauses and resumes. Vanilla: the combo only
  pauses. DEMO0 ends with the same digest as before.
- Pause-menu additions: none needed so far (the original has RESTART,
  VOLUME, RADAR, INDICATORS, CHANGE TUNE, QUIT).

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, after testing the v0.1.0 release and the
run.py options.

## RA29 - AI catch-up option

RA34 found the AI's catch-up: each AI car's speed cap is one of five pace
bands chosen by its segment gap to the best-placed human, slow when ahead
and fast when behind, with random nitro only when level or behind. Offer a
Modernized option to turn it off; the default stays the original.

### Status (2026-12-05): Review

- Shipped `src/ra/catchup.c` (Modernized; `run.py --catch-up off`,
  `RA_CATCH_UP=0`): around each call of `Race_AiPace` (RACE `0x80077C40`)
  the four band limits at `0x800564F0` are widened so every car takes
  band 2 (its level-with-the-player pace and nitro chance), then the
  game's limits are put back. Guarded overlay hook; nothing is registered
  at the default. Off while a demo plays. `mod_cmd name=ra_catchup` counts
  calls.
- Checked live (Modernized, headless, blank test memory card, L.A. track
  1, all AI cars far ahead of the player): off, 610 of 610 samples had
  every AI car at its band 2 cap (the original rule would give band 0 caps:
  244 of 610 equal, the rabbits'), and the limits read back as 5, 1, -1, -5;
  7,176 hooked calls. Default (on): 369 of 370 samples on the original rule,
  no command registered. DEMO0 with `RA_CATCH_UP=0`: digest 3489cbcdcb7672d5,
  the recorded end state.
- The rabbits (slots 3 and 4) already have one pace in all bands; their
  quarter-lap slowdowns and the manoeuvres are unchanged.

### Status (2026-12-08): Done

User accepted.

## RA68 - Hidden car display: show the car (RA59 follow-up)

RA59 found that Cross on the title's hidden car display freezes the game,
in the original as well: the car's CDF gets a heap block of its exact
size and the car's guns model is read past its end. The owner chose a
Modernized fix: the display's car load gets the room the garage gives
it; Vanilla keeps the original behaviour.

Acceptance: in Modernized, Cross on the display shows the car and the game
goes on; Vanilla and the option off freeze as before.

### Status (2026-12-19): Done

User accepted.

- Shipped `src/ra/cardisplay.c` (Modernized; `run.py --car-display-fix
  off`, `RA_CAR_DISPLAY_FIX=0`). After a call of the display's car load
  (menus `0x800712B4`, Cross), the CD reader's allocation for a file with
  no destination (heap allocator `0x80012704` called at `0x800244BC`)
  asks for at least `0xC000` bytes, the garage buffer's size, while the
  garage buffer `D_8005636C` is 0. The block comes from the game's own
  allocator and is freed as the original frees it; the CDF and its guns
  model fit, as they do in the garage. Guarded hooks that change only the
  size argument before the original runs (the CD reads switch guest
  threads, which drops host frames). The hook disarms after that one
  allocation, or 1,800 frames. `mod_cmd name=ra_cardisplay` counts loads
  and grown blocks.
- This is not quite the plan recorded at RA59's acceptance (allocate the
  garage's buffer and set it with `func_80017918`): the allocator can
  switch guest threads, so the runtime cannot call it from a hook;
  enlarging the reader's own allocation gives the same room.
- Checked live (headless, the display reached with the title code, cars
  0, 3 and 7 shown with Cross, Triangle after each):

  | Run | Result |
  | --- | --- |
  | Modernized | each car shown (screenshots: the car turning, guns on); blocks of 0x6924, 0x6A44 and 0x4C5C bytes given 0xC000; the heap's free list intact after each, and at the end no less free space than before the first Cross; Triangle leaves the display, the title goes on to its intro movie |
  | Modernized, `RA_CAR_DISPLAY_FIX=0` | the free block at `0x80197640` overwritten (`0x0044001E`, `0x0000FFEE`, as RA59 found); the display stays on the car list and Triangle no longer leaves it |
  | Vanilla | the same as the option off; the hooks are not registered |

- Checked runs that record main `0x80012704` as a callee (a body that
  calls it, checks on) register that address first; the fix then stays
  off for that run, logged. Normal play has no recorders.
- The RA67 runs used this build: the hooks are registered in all of them
  and fire only after a display Cross, which no route presses.
