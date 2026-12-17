# Research jobs

## RA30 - Game state map

From the decomp's evidence (unit headers `main.h`, `race.h`, `menus.h`,
`carelem.h`, `camrec.h`, `racepath.h` and behaviour notes), write a map of
the race state: car records, the player car, race progress, the camera
record, and the per-phase SDA reuse at `0x80054AA8`. Write it to
`documentation/` with addresses keyed by unit, plus a matching `symbols.toml`
entry per settled name.

### Status (2026-12-01)

- Race pass: [documentation/06-game-state-map.md](../documentation/06-game-state-map.md),
  `recomp/src/ra/ra_state.h`, `recomp/symbols.toml` (14 functions, 6
  confirmed live), live reader `recomp/tools/local/race_state.py`.
- Proved live: car table and HUD car, armour, nitro, rank, laps to go,
  speed, gear, position, weapon charge, lap seconds, skull counter, camera
  view and followed car, control preset 0.
- Open: kills, weapon 1 firing, L1 / L2 / R2 actions, menus, the SDA reuse
  at `0x80054AA8`; two decomp labels to report (see the document).

### Status (2026-12-02): career pass

- Mapped the game record `0x80099948`: per-player profile (cash in
  thousands, experience points, Driving / Aggression / Tactical levels with
  their titles, chaos points, driver, owned car, radar flag) and the
  results-screen counters (prize, bonuses, EXP earned, points needed).
- Proved by a menu route with a capture after every press and one race won
  from a race-start state; writes checked on the results screen.
- Tweak panel: a "Career (player 1)" group (cash, EXP, the three stats,
  points, radar flag).
- Correction: the decomp's profile `cash` (+0x02) is experience points.
- Open: kill / death counters (weapons pass), the six option words.

### Status (2026-12-02): weapons and damage pass

- Damage path traced: `Race_WeaponHit` stores a pending hit (kind,
  attacker slot, damage), `Race_CarUpdate` applies it, `Race_CarWreck` /
  `Race_CarWreckUpdate` wreck, respawn and count; armour restored by
  `Race_CarReset`.
- Kills / deaths: `0x80098E18` (P1 kills), `0x80098E1A` (P2 kills),
  `0x80098E1C` (P1 deaths); written values showed on the HUD tally and the
  results screen.
- Weapon record: damage per hit +0x08, charge cost +0x14, owner +0x20.
  BOMBACK: Fazer (kind 5) and Optical (kind 13). Weapon 1 does fire
  (pass 1 said it did not).
- Tweak panel: weapon damage and cost, kills and deaths.
- Open: L1 needs a targeting weapon; kind-to-name mapping; flags 0x80 /
  0x100 / 0x10000.

### Status (2026-12-02): game flow pass

- Phase word `0x800543A0` (0 boot, 1 title, 3 world menu, 11 race, 13
  results) and the full race-state list (3 restarting, 5 finish, 8 over).
- Pause menu mapped (`Race_PauseMenuInput`): cursor, state, volumes; its
  RADAR / INDICATORS options are profile +0x1F / +0x1E.
- RESTART exists in the original and takes 39 frames (no reload): the RA27
  entry point.
- Overlay memory layout: SDA `0x80054AA8`, BSS `0x8005626C` (cleared per
  load), BIN `0x8005DE90`; the race tables live in RACE's BSS.
- Open: untried phases (two-player, trial, load / save), QUIT.

### Status (2026-12-02): track pass

- Track pack: header `0x800566A0` (segment count, colour table, fog
  entries), segment table `0x800566F4` (0x3C bytes: kind, flags, next /
  prev, distance to the line, edges, up vector). L.A. track 1: 249-segment
  lap plus a pit lane (249..263) joined through `0x800565FC`.
- Correction: car body +0x22 / +0x24 are segments left to the line / to
  the finish (rank order), not a segment number.
- Fog: `FogSet` (`0x8001B3D0`) from the header each frame; writes changed
  the image (RA24 input). Draw range still open (in `Race_RenderFrame`).
- Tweak panel: Track group (fog distance and colour index) via a new
  `track` base.

### Status (2026-12-02): demo (owner tip)

- OPTIONS > DEMO plays recorded races (phase 8). The first demo scores two
  kills at fixed frames: the live write trace caught both increments in
  `Race_CarWreckUpdate` (now confirmed) and the reset in
  `Race_StatsReset` (`0x80079BFC`). It is the reproducible kill test.
- Demo format decoded (`Race_DemoLoad` / `Race_FeedPads`): record image,
  per-frame entry counts, 8-byte pad entries; all three files parse
  exactly, and all three demos played in order with the playback indices
  matching the files. Record +0x00 is the world (corrected).
- Open: the names of worlds 1..4.

### Status (2026-12-02): custom demos

- `demo_scr.py` (decode / export / build from scripts), `demo_run.py`
  (play + end-state digest), `run.py --demo-file`, plugin `src/ra/demo.c`
  (package `redasphalt.test.demo`, inert without the option).
- Found: the game's own file table (`0x80049260`, `FileFind`
  `0x80023EE0`); disc-file relocation needs its entry updated.
- Checked: custom script played to its exact length, two runs identical
  (headless and OpenGL), a no-input control stayed on the line; tests in
  `recomp/tests/tools/test_demo_scr.py`.

### Status (2026-12-05): flow and segment flags; Review

- Game flow: every store to the phase word traced with its PC on four
  routes (blank test memory card). Title idle -> 9: the intro movies, then
  an attract demo race, then the title again. LOAD GAME -> 4: the card
  screen (OPTIONS > LOAD / SAVE stay in phase 3). TWO PLAYER is skipped by
  the cursor without a link cable. Pause QUIT, YES -> phase 3 with no
  results.
- The phases not reached are explained from the main loop's code (decomp
  B148 diagnostic draft): 6 / 18 / 19 are the link-cable handshake, the
  partner's wait and the link race; 17 is the forced controller
  configuration for an uncalibrated NeGcon; 7, 12, 14..16 and 20 have no
  route found.
- Segment flags (+0x02) decoded from all 16 reader sites: bits 0 / 1 walls
  (open only at the pit-lane junctions on L.A. track 1), 2 / 3 sky, 4..5
  fog mode (6..7 facing back), 8..10 reverb mode (11..13 facing back),
  14 / 15 respawn junctions. Checked live: clearing bit 2 blacked out the
  sky; fog mode 0 gave fog distance 0; reverb modes written to the table
  appeared in `0x800547BC`; while driving, the reverb mode followed the
  camera segment's bits (1,491 samples; tunnel stretches 156..224).
- The "view" that selects the facing-back bits and the four visibility
  tables is RACE `0x8006D6E0`, the camera heading against the followed car.
  RA12 had named that port HitSide; it is now ViewQuadrant.
- 13 new names in `recomp/symbols.toml`, flag bits and phases in
  `ra_state.h`, two Track read-outs in the tweak panel.
- Still open (listed in the document): career option words, L1 / L2 / R2,
  weapon kind names, body flag bits, the skull counter, lap fractions, and
  the unreached phases above. They are follow-ups rather than gaps in the
  map's structure.

### Status (2026-12-05): Done

User accepted.

## RA31 - Chase camera

Locate the chase-camera computation (camera record, `camrec.h`) and its
parameters: distance, height, look-ahead, FOV. Prerequisite for RA20 and any
camera options.

### Status (2026-12-01)

- Mapped in documentation/06-game-state-map.md (Chase camera): distance
  `0x80054BB4` (399 / 720), height `0x80054BAC` (130 / 180), screen
  distance camera +0x196 (250 chase, 325 bumper), the per-frame camera
  `0x8006D7D8` and its three setters.
- Options: `run.py --camera-distance PCT --camera-height PCT --camera-fov DEG`
  (`recomp/src/ra/camera.c`, Modernized only, nothing registered at the
  original values). Verified from a fresh boot with screenshots.
- Tweak panel (`run.py --tweak`, `tools/local/tweak.py` + `tweak_vars.toml`):
  live sliders for the camera and the mapped variables. Tested against a
  race: reads all 28 rows, writes take effect, Lock holds a value, the
  camera command changes distance, height and FOV at once.
- Open: choose Modernized defaults with the owner; check edge pop-in at
  wide fields of view (the track renderer may cull by angle); look-ahead
  of the chase views (computed through the track probe, not a constant).

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, after testing the v0.1.0 release and the
run.py options.

## RA32 - Game state map: open questions

Answer the open questions listed at the end of
documentation/06-game-state-map.md with decomp evidence and a live test
each (watch, write or trace through the debug server): the career's six
option words and the other unknown record fields, how the points threshold
and the prizes are chosen, L1 targeting and the L2 / R2 drive flags, the
body flags that block hits, body +0x45C 0x10 and +0x508, the weapon kinds
behind the shop's names, the skull counter, and the lap clock, lap count
and lap bonus timer. The unreached phases move to RA35. Each answer goes
into the map (Evidence column), `ra_state.h`, `symbols.toml` and the tweak
panel where useful; questions that stay open say why.

### Status (2026-12-05): Review

Answers in documentation/06-game-state-map.md (pass 7), each from the
decomp and, where marked, a live probe race (Vanilla, headless, blank test
memory card; BOMBACK, Jack, L.A. track 1):

- Career record: the six words are car upgrade levels (armor, engine,
  tires, weapon 1, weapon 2, an unused nitro word); +0x48 nitro count;
  +0x8C difficulty; +0x90 the race's random seed; +0x06 / +0x07 the
  two-player and coop flags. Live: armour level 3 gave 1,280 armour,
  weapon level 3 with Aggression 8 gave Fazer damage 138 (128 x 1.08),
  nitro count 7 started the race with 7, difficulty 0 lowered the AI
  armour and moved the target lap from 1:00 to 1:03.
- Prizes and advancing: prize, EXP and chaos tables by world and rank,
  2,000,000 points per world, lap bonus = record laps x world rate. Live:
  three record laps (target written above each lap) paid LAP BONUS 30.
- Lap timing: the skull counter is the lap time limit (s16, per track,
  refilled at each crossing); at 0 the car is wrecked and the race ends
  without results (race state 4). Lap clock with frames, target lap
  (HUD LAP BONUS) with difficulty slack, record lap count. Live.
- Body: status flags (wrecked, ghost 210 race frames after a respawn,
  shield, drain, finished), +0x45C 0x10 = facing backwards (108 of 108
  samples), +0x508 engine revs and +0x468 road speed (correcting pass 1),
  L2 / R2 slide and wider steering (live), lock-on fields (code only).
- Weapons: damage formula (Aggression factor explains 29 vs 30), +0x0A
  shot delay (live: a shot every 7 race frames), kinds of the six player
  cars.
- Fog mode 2 is used by no track: all 25 track files read from the disc
  image (Neo 4..6 carry the cycling fog entries, no segment selects them).
- `ra_state.h`, 20 function names in `symbols.toml` (7 confirmed live),
  tweak panel rows (upgrades, nitro count, difficulty, lap timing, revs,
  speed cap, status flags); `race_state.py` read the lap limit and the
  lap clock with the wrong widths (fixed, checked live).
- Still open: the lock-on was not seen live (no AI car came into range
  ahead in the probe); the engine and tires upgrade effects; the cash
  bonus pickups. Phases moved to RA35.

### Status (2026-12-08): Done

User accepted.

## RA33 - File formats

Document the disc layout (the game's own file table) and the formats of the
track packs, models, textures and sound banks from the decomp's loaders,
and add a read-only extractor tool that decodes them from the player's disc.
Extracted media is written under the build tree and never committed.

### Status (2026-12-05): Review

Documented in documentation/12-file-formats.md from the decomp's loaders,
each format checked against every file of its type on the disc:

- Disc layout: one data track (518 files, 34 directories) and nine CD
  audio tracks (the music; the `MUSIC/*.WAV` entries point at them). The
  game ignores the ISO directory and reads its own 510-record table in the
  executable (`0x80049190` / `0x80049218` / `0x80049260`); 509 records
  point at the same sectors as the ISO.
- Formats: the pack container (TK, TX, PAA, BA, BBA), track packs (TK
  chunks and the chunk 0 walk), track textures (TX), TIM, sprite and MDEC
  ANMs, BS stills, MDEC STR movies with XA audio (and the movie index
  table), model packs (PMD), car definitions (CDF, with the player cars'
  inline VAB headers), VAB sound banks, font and car equipment tables,
  overlays and their small data.
- New `disc_files.py`: list, the file table against the ISO, info, check,
  extract and decode (PNG for images, WAV for samples and the CD audio;
  raw frames for MDEC). Read-only; output under `recomp/build/extract/`.
  `check`: 517 of 518 files parse (`C_NIT/NITMIS2.PMD` does not tile: an
  unused older model). Tests: `recomp/tests/tools/test_disc_files.py`.
- 13 loader function names in `symbols.toml`.
- Open: most TK chunk 0 header fields and tables, the model pack's
  trailing block, the CDF weapon tail, the CAR_EQ fields; no built-in
  MDEC decoder.

### Status (2026-12-08): Done

User accepted.

## RA34 - Computer-driven cars

How the AI cars drive: the racing line through the segments, speed and
braking, catch-up (rubber band) behaviour, weapon and nitro use, and how the
Driving / Aggression / Tactical levels or the difficulty option change it.
Decomp evidence plus live watches; groundwork for difficulty options.

### Status (2026-12-05): Review

Mapped in documentation/06-game-state-map.md, "Computer-driven cars"
(pass 8), from the decomp and live probe races (Vanilla, headless, blank
test memory card, L.A. track 1):

- The AI drives through the player's drive block (throttle always on,
  steering -1 / 0 / +1, slide flags, nitro, fire flags); AI record layout
  (0xA4 bytes) as far as the code shows.
- Setup: rival (slot 2), two rabbits (3, 4) and a pack of two (5, 6);
  cars, skills, upgrades, weapons and pace bands. Live: every value in the
  L.A. track 1 field matched the code's tables at Sissy Boy, Veteran and
  Death Wish (base speed 249 / 250 / 251).
- Catch-up: the segment gap to the best-placed human picks one of five
  speed caps. Live: 533 of 545 samples matched with all cars far ahead,
  90 of 90 with the gap forced into the middle band, 258 of 265 across all
  five bands (thresholds shifted); misses fall during manoeuvres.
- Nitro only when level with or behind the player (live: none in 40 s
  far ahead, five in 20 s held in the middle band).
- Racing line: four lanes, a per-track lane table, a 4-segment look-ahead.
  Live: lane 0 held the car at 0.23 of the road width, lane 3 at 0.75.
- Weapons: fire chance by distance and angle plus a fire bonus from
  Aggression - Tactical. Live: the bonus forced to its minimum stopped all
  AI fire for 20 s.
- `ra_state.h` AI constants, 11 function names (4 confirmed live), tweak
  panel group "AI cars" (base speed, catch-up limits).
- Not done: the per-track lane tables, segment kind bits 0x02 / 0x04 /
  0x10, the quarter-lap gate, the Arena behaviours; the lock-on still not
  seen live (no L.A. AI car carries a lock-on weapon).

### Status (2026-12-08): Done

User accepted.

## RA35 - Menu screens and unreached phases

Drive every menu screen under the tools, explain phases 7, 12, 14..16 and 20
(routes, or the code that makes them unreachable), and raise the MENUS
coverage (38.7% reached in RA15) with the screens found.

### Status (2026-12-05): Review

Mapped in documentation/06-game-state-map.md, Game flow (pass 9), from the
code that stores or returns each phase (main loop, MENUS screens,
`Race_Main`) and live runs (headless, scratch memory-card directories):

- Phase 7 is TOTAL CHAOS, a hidden quick-race screen: hold L2 + R2 on the
  title menu and press Down, Right, Down, Right, Circle x3. It picks
  character, car, world, track, NPC's, SPECIALS and difficulty; RACE is
  phase 12, its results phase 14, then back to 7; CONTROLLER CONFIG is
  phase 17. Live: 1 -> 7 -> 12 -> 14 -> 7, every item and its values.
- Phases 15 and 16 are the ending and game over (`Menus_Ending`). Live,
  with the record written before the race: Sissy Boy on Cloud City's last
  track with the points (13 -> 15, credits, 0 -> 1); the Arena on Veteran,
  1st (13 -> 15, an arena movie and the credits); the cheat flag (13 -> 16,
  "Cheaters never win..."); Veteran with two failed attempts and no points
  (13 -> 16, a lose movie).
- Phase 20 is unreachable: no code stores or returns it.
- Correction to pass 7: failed attempts are record +0x8D; +0x95 is the
  cheat flag, which two world-menu button codes set.
- `menu_tour.py` (new): scripted tour of the card screen, TOTAL CHAOS, its
  race, controller configuration, the career menus (car shop, characters,
  OPTIONS with the credits, EQUIPMENT, help), a TRIAL and a RACE with the
  pause menu and results; `--route ending` plays the Sissy Boy ending.
  `coverage.py` gains the `menus` and `ending` scenarios.
- Coverage (documentation/11-coverage.md, six runs): MENUS 148 / 238
  functions reached (62.2%, from 38.7%), RACE 81.0%, MAIN 68.4%.
- 8 function names (4 checked live), phase and record constants in
  `ra_state.h`, tweak panel rows for the failed attempts and the cheat
  flag.
- Still open: the link phases (6, 18, 19) need two consoles; the other
  title and world-menu button codes were read from the code only.

### Status (2026-12-08): Done

User accepted.

## RA36 - Naming pass

Name the race code's functions in `symbols.toml`, ranked by how often each
runs (coverage counts), each name backed by decomp evidence or a live test.

### Status (2026-12-05): Review

- Ranked the 344 reached RACE functions without a name by their calls in
  the six coverage runs (documentation/11-coverage.md) and named the top
  100 (194,640 down to 1,901 calls): each name from the decomp's body,
  callers, callees and the globals it touches, mapped to
  documentation/06-game-state-map.md; the native ports keep their port
  names (Race_MoverPlace, Race_AngleDecay, Race_CarMoveStep, ...). A
  one-line note per name states the evidence. Where the purpose is not
  shown, the name says what the code does mechanically.
- Corrections to decomp labels: `0x8007CB6C` runs every frame (not the
  race finish), `0x80072D48` draws the nitro count, `0x80074668` is the
  lock-on warning lamp, `0x80078228` is the AI's low-armour sound.
- Live: `Race_NitroUpdate` (Circle set body flag 0x20 with the +0x04 timer
  at 89; it counted to 0 over 90 race frames and the flag cleared).
- `coverage.py` now shows overlay names (by their Race_ / Menus_ prefix;
  before, only main's names were used); the report's tables carry them.
- `symbols.toml`: 208 functions (51 checked live); 244 reached RACE
  functions remain unnamed (1,901 calls or fewer each).

### Status (2026-12-08): Done

User accepted.

## RA59 - Hidden car display freezes on Cross (RA58 follow-up)

Status: Done (2026-12-18). User accepted.

RA58 found that pressing Cross on the title menu's hidden car display
(hold L2 + R1, then Triangle Triangle Up Up Left Right Down Down Cross
Cross; menus `0x80070D1C`) stops the game thread in the heap allocator
`0x80012704`, in Vanilla as well as Modernized.

Acceptance: the cause found, and shown to be either the original game's
own behaviour or a difference in the recompiled build.

### Findings

- Cross calls `0x800712B4(car)`, which loads the car through
  `func_80016C64` -> `func_80017924`. For car 0 that reads
  `C_BOM/BOMBACK.CDF` (26,916 bytes) into a heap block of exactly that size
  (the reader `0x80024410` allocates the file's size when no destination is
  given), then `func_80017C08` reads `C_BOM/GUNS.PMD` (12,472 bytes) to the
  position the loader has reached inside the CDF (`D_80054488`, here the
  CDF + 0x4F4C). That needs 0x8004 bytes; the block holds 0x6924, so the
  last 0x16D4 bytes land past it: over the ordering table that follows and
  the next free block's header at `0x80197640` (its size and link become
  vertex data, 0x0044001E and 0x0000FFEE). The next allocation walks into
  that link and never leaves the loop.
- The writes are the CD-ROM DMA (channel 3) of the game's own sector
  callback, seen with `wtrace_range` / `wtrace_dump`. The file sizes are
  the disc's (`disc_files.py list`), and the reader's last partial sector
  is cut to its word count (`D_80093F64`; the CDF's last DMA ends at its
  last word), so neither the file system nor the CD emulation adds bytes.
- The garage screen loads cars the same way (`func_80016C64(model, record,
  1, 0, 0)` at menus `0x80069AE4`) but first calls `func_80017918` with
  `D_8005636C`, a 48 KB buffer the menu block allocates (menus `0x8005FFE8`,
  0xC000 bytes), so the CDF and its guns fit. The hidden display does not
  make that call, and from the title menu `D_8005636C` is still 0 (read on
  the screen), so the loader allocates the CDF's exact size.
- The overrun follows from the game's code and the heap layout the game's
  own allocations leave, which the recompiled build reproduces; it is the
  original game's behaviour (a leftover development screen), not a
  difference of this build. Not run on a reference emulator (none is
  built in this workspace).
- Left / Right (car names) and Triangle (leave) work; only Cross, which
  loads a car, stops. The view branch of menus `0x800710F0` (RA58) is
  therefore not reachable in the game as shipped.

### Accepted (2026-12-18)

Accepted on the owner's decision as the original game's behaviour. The
owner chose the Modernized fix: the display gets the buffer the garage
uses (allocate 0xC000 with the game's allocator and pass it through
`func_80017918` before the load, free it when the screen closes); Vanilla
keeps the original behaviour. Taken in RA68.
