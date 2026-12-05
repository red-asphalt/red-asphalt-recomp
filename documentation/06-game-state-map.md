# Game state map (RA30)

What the game keeps in memory, where, and how each entry was proved. RA30
pass 1 mapped the race: the cars, the player's car, race progress, weapons,
the camera and the controls. Pass 2 mapped the career: the player profiles
and the results screen. Pass 3 mapped weapons, damage, wrecks, kills and
deaths. Pass 4 mapped the game flow: the phases, the race states, the
pause menu and the overlay memory layout. Pass 5 mapped the track data:
segments, laps, the pit lane, race progress and the fog. Pass 6 finished
the game flow (attract mode, LOAD GAME, QUIT, the link-cable phases) and
decoded the segment flags: walls, sky, fog mode and reverb per segment.

The same addresses are in [`recomp/src/ra/ra_state.h`](../recomp/src/ra/ra_state.h)
for native code. Function names are in [`recomp/symbols.toml`](../recomp/symbols.toml),
synced to `recomp/psx_symbols.h`.

## Reading it live

```text
python recomp/tools/local/run.py --debug          # play with the debug server
python recomp/tools/local/race_state.py           # print the race state once
python recomp/tools/local/race_state.py --watch 30
```

For live editing, `run.py --tweak` (or `launch/Play with tweak panel.bat`)
opens the tweak panel next to the game: every variable in
`recomp/tools/local/tweak_vars.toml` as a slider, field, drop-down or
read-out, with Lock to hold a value. New findings are added to that file.
The panel opens one connection per request (the debug server answers one
request per connection), so it can run next to `race_state.py`.

The tool prints every car's rank, laps to go, armour, nitro, speed, gear and
position, the HUD car's two weapons and the camera. Outside a race it says so.

## How entries were proved

Each entry comes from one or more of these, named in the Evidence column:

- **decomp**: the matching decomp's headers and function sources
  (`carelem.h`, `camrec.h`, `race.h`, `race_800675BC.c`, `race_8006B094.c`).
- **watch**: recorded while driving a scripted race (L.A. track 1, six cars)
  and compared across throttle, steering, coasting and button presses.
- **search**: full 2 MB RAM snapshots searched for a value the HUD showed.
- **write**: a value written through the debug server and the HUD or view
  changed to match (screenshots).

Runs started from a savestate taken at the start of the race, so every
experiment began from the same frame.

## Race globals

| Address | Type | Meaning | Evidence |
| --- | --- | --- | --- |
| `0x800543A4` | int | Race state, see Game flow | RA20 pause work; RA26 load timeline; flow run; decomp (`Race_ApplyPad` stores 2 on Start) |
| `0x80054D18` | int | Current lap time in whole seconds; 0 when the lap starts | search (followed the HUD lap clock across eight snapshots) |
| `0x80056404` | int | HUD skull counter, seconds; about 120 at the start line, then -1 per second | search; write (42 appeared on the HUD) |
| `0x80056520` | CarElem * | The car the HUD shows (player 1) | decomp; write (pointing it at an AI car switched rank, nitro and speed on the HUD; the camera stayed) |
| `0x8005D9A0` | CarElem[7] | Car elements, 0x38 bytes each (RACE overlay BSS) | decomp (`carelem.h`); watch |
| `0x8005DB28` | CarElem *[7] | Car table; null slot = no car (slot 1 is empty in a six-car race) | decomp; watch |
| `0x800999F0` | CamRec | Camera record, 0x1C0 bytes (main BSS, persistent) | decomp (`camrec.h`); write |
| `0x80048E10` | u16[11][9] | Control presets (button maps), see Controls | decomp (`race_8006B094.c`); watch |
| `0x80059808` | RaceWeapon[15] | Live weapon records, 0x80 bytes (RACE) | decomp (`race.h`); watch |

## Game flow

`GameMainLoop` (`0x8001157C`) runs the game from one phase word,
`0x800543A0`, through a jump table (`0x800100AC`); each phase calls into
the resident overlay. Recorded along the test route (a capture after every
press, then a race, the pause menu and the results):

| Phase (`0x800543A0`) | Screen | Overlay |
| --- | --- | --- |
| 0 | Boot, intro movies | MENUS |
| 1 | Title (ONE PLAYER / TWO PLAYER / LOAD GAME) | MENUS |
| 3 | World menu: CARS, CHARACTERS, NEXT WORLD, TRIAL, RACE (and its shops) | MENUS |
| 11 | Race | RACE |
| 13 | Results, then TOTAL CHAOS POINTS; back to 3 | MENUS |
| 8 | A demo race (OPTIONS > DEMO) | RACE |
| 5 | OPTIONS, back from a demo | MENUS |
| 4 | LOAD GAME from the title: the memory card screen (LOAD / SAVE / DELETE / EXIT), then the world menu; Triangle goes back to 1 | MENUS |
| 10 | TRIAL (solo race) | RACE |
| 9 | Title left alone for about 30 s: the intro movies again, then an attract demo race (race states 0, 1, 5, 8), then the title (1) | MENUS, then RACE |

Pass 6 traced every store to the phase word (write trace with the storing
PC) on four routes from a fresh boot, with a blank test memory card:

- Idle title: 1 -> 9 at frame 7,615 (stored after the title menu
  `Menus_TitleMenu`, `0x8006CAC4`, returned 9). `Menus_AttractIntro`
  (`0x8006C850`) replays the movies; the main loop then runs phase 9 as a
  race: the LSMENUS loading screen and a demo race with the HUD, the same
  path as OPTIONS > DEMO (phase 8). After it the title comes back and the
  cycle repeats (1 -> 9 again at frame 18,160).
- LOAD GAME: 1 -> 4 and the card screen; Triangle returns to 1. The card
  screens behind OPTIONS > LOAD and SAVE run inside phase 3 (no phase
  change).
- TWO PLAYER: the title cursor skips it (Down goes from ONE PLAYER to LOAD
  GAME), also with a pad in port 2, as RA28 found: the mode needs a link
  cable.
- Pause menu QUIT, YES: race state 2 -> 6, then phase 11 -> 3 (the world
  menu) with no results screen; `Race_Main` (`0x8007A6FC`) returned 3.

The phases not reached, from the main loop's code (decomp B148 diagnostic
draft of `GameMainLoop`, written from its instructions, and the accepted
callees `main_80012E40.c`, `main_80013524.c`, `main_80013590.c`,
`main_800234DC.c`):

| Phase | What the code does | Why not reached |
| --- | --- | --- |
| 2 | Kept inside the title loop: `Menus_TitleMenu` is called again while it returns 2 | internal |
| 6 | TWO PLAYER: `LinkHandshake` (`0x80012E40`) exchanges ids over the serial port (Triangle cancels); on success the record's link flag (+0x06) is set | no link cable |
| 18 | Link partner: `LinkReceivePhase` (`0x80013524`) waits for the other console's next phase | no link cable |
| 19 | Link race: RACE with the link flag held; a result of 13 is sent to the partner (`LinkSendPhase`, `0x80013590`) | no link cable |
| 7 | `0x8006DFA0` (MENUS) runs until it returns something other than 17 | not found from the menus tried |
| 17 | Controller configuration (`0x8006EF50`): entered before a race when the port-1 pad's type is 2 (a NeGcon, `main_800234DC.c`) and it is not calibrated (`0x8009B3D4`), which is the forced CONTROLLER CONFIG that RA23 met | the gamepad is a NeGcon only in races (RA23) |
| 12 | A race phase with the same loading as 11 | no route found |
| 14, 15, 16 | World-menu phases (`Menus_WorldMenu` takes 14; 15 / 16 go through `0x8006C8AC`) | no route found |
| 20 | Leaves the main loop and calls `0x80031AEC` | no route found |

The race phases (8..12, 19) pick the track's heap size from the record's
world and track (`0x8001B4A4`: 60,000 for world 2 track 6, 82,000 for
world 2 track 3, world 0 track 3 and world 1 track 6, else 90,000) and show
NOTRACK.BS instead when the track file is missing.

### Demos

OPTIONS > DEMO plays the next of three recorded races, in order
(`SPLASH/DEMO0.SCR`, `DEMO1.SCR`, `DEMO2.SCR`, 23,108 bytes each), then
returns to OPTIONS (phase 5). `Race_DemoLoad` (RACE `0x8007D5D4`, n) reads
the file; `Race_DemoFree` (`0x8007D73C`) releases it. The game keeps the
career record and puts it back after the demo (checked after each of the
three demos).

File layout (decomp `Race_DemoLoad`; all three files parse to exactly
their size):

| Offset | Content |
| --- | --- |
| +0x00 | 0x98-byte game record image, copied over `0x80099948` (world, driver, car, stats, options for the demo) |
| +0x98 | s16 frame count (1,350 in all three) |
| +0x9A | s16 pad entry count (2,700 in all three) |
| +0x9C | s8 per frame: pad entries applied in that frame, padded to 4 bytes |
| then | 8-byte pad entries: u16 pressed, u16 held, u8 analog flag, steer, gas, brake (the game's active-high button word: Cross 0x40, Square 0x80, Triangle 0x10, Circle 0x20, L1 4, L2 1, R1 8, R2 2, Start 0x800, Select 0x100, Up 0x1000, Right 0x2000, Down 0x4000, Left 0x8000) |

Playback, in `Race_FeedPads` (`0x8007D764`) while `0x80054E22` is set:
each race frame reads its count from the per-frame bytes (pointer
`0x800566F0`, frame index `0x800566C8`, frame total `0x800566AC`) and
passes that many entries (pointer `0x800566B4`, entry index `0x800566F8`,
entry total `0x800566A4`) to `Race_ApplyPad` for the HUD car; the count is
also the frame's simulation steps (`0x800549EC`). When either index
reaches its total the race state becomes 5 and the demo ends. In normal
play the same function feeds the frame's live pad samples instead.

The demo player keeps reading one count per frame after the entries run
out, until the race state reaches 8: the disc's demos end with 79..237
empty frames (count 0) for that. A file without them makes the game read
pad bytes as counts (seen with a custom file: 64 entries of garbage after
the end).

Measured: each demo's frame index advanced about one per two vertical
blanks (the race runs at 30 frames per second, mostly 2 entries per
frame), and every demo ended on the entry total (2,700) at frame index
1,272, 1,217 and 1,114. The recorded input is digital only (analog flag
0). DEMO0 presses Square 24 times; its two kills are the kill test in
Damage, wrecks, kills and deaths. The game has no recorder: only these
three functions touch the buffers.

### Custom demos (repeatable races)

`tools/local/demo_scr.py` decodes the disc's demos (`info`, `export` to
JSON; `verify` round-trips all three byte for byte) and builds new ones from
JSON or a timeline script (`hold` / `tap` buttons at times, `set` world /
track / driver / car, `end`; 2 entries per frame, then 120 empty frames).
`run.py --demo-file SLOT=PATH` plays a built file as OPTIONS > DEMO slot
0..2 (`src/ra/demo.c`, package `redasphalt.test.demo`, any profile, inert
without the option); `tools/local/demo_run.py SCRIPT [--runs N]` builds,
drives the menus, and prints how the race ended with a digest.

The game finds files through its own table, not the disc directory: main
data `0x80049260`, 0x18 bytes per file (name, LBA +0x10, size +0x14), by
directory through the first-index table `0x80049218` (34 directories);
`FileFind` (`0x80023EE0`) looks a name up there. Relocating a file on the
disc (`psx_mod_replace_disc_file`) therefore also needs its table entry
changed: `demo.c` does it from a VBlank callback once the game has booted,
only while the entry still holds the original LBA and size
(`mod_cmd name=ra_demo` reports the state).

Checked: a 30-second script (`tools/local/demos/example_drive.txt`) played
to exactly its 1,800 entries; two runs ended with every car's position,
rank and armour identical, headless and in an OpenGL window alike; a
no-input script left the car on the start line.

The end state is taken inside the emulation: `demo.c` copies every car's
rank, laps, armour, segments to the finish and position on each racing
VBlank (`mod_cmd name=ra_demo args=end`), so `demo_run.py` digests the last
racing frame exactly. Reading guest memory from the tool after the race had
ended raced the teardown (moving cars, then freed car bodies) and made
digests differ between identical runs (found 2026-12-02).

The world menu's left panel cycles CARS, OPTIONS, EQUIPMENT (Left). OPTIONS
holds MUSIC, SOUND FX, TUNES, DIFFICULTY, LOAD, SAVE, CONTROLLER CONFIG.,
CREDITS, DEMO and MAIN; the cursor opens on MAIN, and DEMO is nine Downs
from there. From a fresh boot: Start, Start, Cross (new career), Left,
Cross, Down x9, Cross.

Race states (`0x800543A4`) while the phase is 11:

| Value | Meaning | Evidence |
| --- | --- | --- |
| 6 | Pre-race loading screen | RA26 timeline |
| 0 | Track flyover (also briefly after a restart) | flow run |
| 1 | Racing | flow run |
| 2 | Paused | flow run |
| 3 | Restarting (pause menu RESTART) | flow run |
| 5 | Crossing the finish line | flow run |
| 8 | Race over; the phase moves to 13 when MENUS has loaded | flow run |

### Pause menu

`Race_PauseMenuInput` (RACE `0x800704BC`) runs the pause menu: CONTINUE,
RESTART, VOLUME, RADAR, INDICATORS, CHANGE TUNE, QUIT.

| Address | Meaning | Evidence |
| --- | --- | --- |
| `0x80056498` | Cursor: 0 CONTINUE, 1 RESTART, 2 VOLUME, 3 RADAR, 4 INDICATORS, 5 CHANGE TUNE, 6 QUIT (wraps) | decomp; flow run (Down moved 0 -> 1) |
| `0x80056494` | Menu state: 7 the list, 2 volume panel, 5 tune list, 12 quit question, 6 quit, 0 / 13 resume; Cross on an item stores its number (1 = restart) | decomp; flow run (7 when paused, 1 after Cross on RESTART) |
| `0x8005439A` | Music volume 0..127 (VOLUME panel, upper row) | decomp |
| `0x80054398` | Effects volume 0..127 (also the menu sounds) | decomp |
| `0x800543A9` / `0x800543AA` | Music selection (0 random, 1..9) / track count (9 on this disc) | music runs (RA25) |

QUIT asks QUIT? with NO preselected; YES (Left, Cross) ends the race
without results: race state 6, then phase 3, the world menu (pass 6).

RESTART is already in the original and needs no reload: race state
2 -> 3 -> 0 -> 1 in 39 frames, with the lap clock, laps to go (4) and the
track segment back at their start values. Modernized quick restart (RA27,
`src/ra/restart.c`: Select + Start) drives this path: the pause from
`Race_ApplyPad`, then cursor 1 and a Cross press for `Race_PauseMenuInput`.

### Race music (CD audio)

The nine songs are CD audio tracks 2..10. Music selection `0x800543A9`
1..9 plays disc track selection + 1 (`Music_Play` 0x800209CC: CdlPlay at
the TOC entry `0x80093A8C[track]`); 0 is random (`0x80054858`, set by
`Music_SetRandom` 0x8002090C). The race state machine (RACE 0x8007A6FC)
sets the CD input volume to the music volume (`CdVolumeSet` 0x800281E0,
volume << 8) and starts the track, resumes it after a pause
(`Music_Resume` 0x80020B48), and moves the selection to the next song at
race end (`Music_NextTrack` 0x80020928, wraps to 1).

The game leaves the drive mode at 0 (no auto-pause), so at the end of a
song the drive plays on into the next track, as the hardware does
(psx-spx: Setmode bit 1 auto-pause is the only stop at a track end).
`Music_Update` (0x80020A9C, every race frame) polls the drive status and
calls `Music_Play` again when the play bit drops, which happens only at
the disc end.

| Address | Meaning | Evidence |
| --- | --- | --- |
| `0x800543A9` | Music selection: 0 random, 1..9 = disc track 2..10 | music run: 1 played track 2 |
| `0x800543AA` | Track count (TOC tracks - 1): 9 | music run |
| `0x80054858` | Random mode (selection was 0) | decomp |
| `0x8005485C` | Music started (Music_Resume plays only after this) | music run (1 from race start) |
| `0x80054860` | Play bit last frame (Music_Update) | music run (0x80 while playing) |

Checked live (`cdrom_state` reports `cdda`): selection 1 played track 2,
then the drive went on to track 3 at its end; with selection 9 (track 10,
the last) the drive stopped at the disc end and `Music_Update` started
track 10 again (17,504 sectors played over 14,114 to the end plus 3,386
from the start).

### Overlay memory

The overlay loader (`OverlayLoad`, `0x8001F8AC`) loads a pair of files per
overlay (decomp R001): `X.BIN` at `0x8005DE90` (code and data) and `X.SDA`
at `0x80054AA8` (small data, 6,076 bytes for MENUS, 6,084 for RACE), then
clears `[0x8005626C, 0x8005DE90)` as the overlay's BSS. So:

| Range | Holds | Lifetime |
| --- | --- | --- |
| below `0x80054AA8` | main's small data (phase, race state, volumes) | whole session |
| `0x80054AA8` - `0x8005626B` | the overlay's small data (`$gp` variables) | until the next overlay load |
| `0x8005626C` - `0x8005DE8F` | the overlay's BSS: in RACE the car elements, car table, weapons, HUD car, skull counter; in MENUS the results counters, the pause menu's MENUS twin | cleared at each overlay load |
| `0x8005DE90` - | the overlay's code and data (weapon kind table, stat prices) | until the next overlay load |
| main BSS above the overlay | kills / deaths, game record, camera | whole session |

The same address means a different variable in each overlay. Examples from
the flow run: `0x80054AB4` is the MENUS cursor (18) but a RACE pointer
(`0x800562BC`); `0x80054B2C` is the MENUS pointer to the player-1 profile
(`0x80099954`) but a RACE value; `0x80054AC8..0x80054B08` hold the driver
cameo file names (NITCAMEO...) in MENUS. Code that reads these addresses
must check which overlay is resident (the RACE guard words, as
`race_state.py` and `presentation.c` do).

## Track data

The RACE overlay loads the track pack and keeps two pointers (decomp B25):
`0x800566A0` to the header (`TrackHead`, 0x188 bytes) and `0x800566F4` to
the segment table that follows it. Values below are L.A. track 1.

| Header offset | Meaning | Evidence |
| --- | --- | --- |
| +0x12 | Segment count (265) | decomp; track pass |
| +0x14 | Model count (146) | decomp |
| +0x20 | Colour table, 4 bytes per entry (RGB + pad) | decomp asm (`func_8007ECFC`) |
| +0x80 + 4k | Fog settings: u16 colour index, u16 fog distance (entry 0: colour 16 = (25, 20, 15), distance 40,000; entries 1..3: colour 15, 3,000) | decomp asm; track pass |

Segments are 0x3C bytes (`TrackSeg`):

| Offset | Type | Meaning | Evidence |
| --- | --- | --- | --- |
| +0x00 | u8 | Kind: 0 road, 64 corner (the four bends), 8 pit lane, 1 end marker | track pass (map) |
| +0x02 | u16 | Flags: walls, sky, fog mode, reverb (see Segment flags) | decomp; pass 6 |
| +0x04 / +0x06 | s16 | Next / previous segment | decomp; track pass |
| +0x08 | u16 | Segments to the start line (segment 1: 248, segment 248: 1, segment 0: 0) | track pass |
| +0x0A | s16 | Link to a junction pair in `0x800565FC`, -1 none | decomp; track pass |
| +0x0C | int[3] + pad | Left edge point x, y, z | track pass (the car sits between the edges) |
| +0x1C | int[3] + pad | Right edge point (road about 1,890 units wide) | track pass |
| +0x2C | int[3] + pad | Up vector (y = -4096) | track pass |

L.A. track 1: the lap is segments 0..248 (about 1,520 units apart), the
start line at segment 0. Segments 249..263 are a pit lane beside the start
straight: they leave the loop at 242 and rejoin at 7 (junction pairs
(249, 242) and (263, 7)); 264 ends it. A top-down map
drawn from the segment edges showed the loop, the four corner stretches
and the pit lane under the PIT sign.

### Segment flags

`Race_TrackSegFlags` (`0x8007F964`, `(flags >> shift) & mask`) is the only
reader; its 16 call sites in RACE use these fields:

| Bits | Meaning | Readers | Evidence |
| --- | --- | --- | --- |
| 0 / 1 | Left / right edge closed: the car is tested against that edge plane, and the next-segment walk takes the junction on that side only when the bit is clear | `0x8006C358`, `0x8006D208`, `0x8007816C`, `0x8006C5F8`, `0x80083A84` | decomp; dump: on L.A. track 1 bit 0 is clear only at segments 7 and 242, bit 1 only at 249, 263 and 264, exactly where the pit lane leaves and rejoins |
| 2 | Draw the sky backdrop | `Race_TrackSkyVisible` (`0x8007F83C`) from `Race_DrawFrame` (`0x8007CFFC`) | write: clearing bits 2 and 3 on every segment turned the sky black; restoring them brought it back |
| 3 | The same, used instead when the HUD car body +0x45C has 0x10 | `Race_TrackSkyVisible` | decomp |
| 4..5 | Fog mode: 0 or 3 no fog, 1 fog entry 0, 2 the entry in `0x80054E40`, which steps back and forth through 1..header +0x0C each frame when that byte is nonzero | `Race_RenderFrame` (`0x8007ECFC`) | write: mode 0 on every segment made `FogSet` store distance 0 (`0x80054840`), restored 40,000 |
| 6..7 | Fog mode when the camera faces back (view 3) | `Race_RenderFrame` | decomp |
| 8..10 | Reverb mode: 1, 2, 3 select SPU reverb types 3, 4, 2 at depth 0x50, other values off | `Race_TrackReverbUpdate` (`0x8007F5B0`) -> `ReverbModeSet` (`0x8001FB9C`, current mode `0x800547BC`) | watch: driving L.A. track 1 the mode was 1 through segments 156..173, 2 through 174..199, 1 again, 0 elsewhere (1,491 samples agreed with the camera segment's bits, 2 lagged one frame at a boundary); write: modes 1, 2, 3, 0 written to every segment appeared in `0x800547BC` |
| 11..13 | Reverb mode when the camera faces back | `Race_TrackReverbUpdate` | decomp |
| 14 / 15 | The respawn walk (`0x8006B35C`, called by `Race_CarReset`) may take the left / right junction even where that edge is closed | `0x8006B35C` | decomp |

L.A. track 1 by segment: 0x5F (both walls, sky, fog entry 0, no reverb) on
most of the lap; 0x95F / 0x95B on 156..173 and 200..224 (reverb 1; 0x95B
also drops the forward sky); 0x125F on 174..199 (reverb 2); 0x5E at 7 and
242 and 0x5D at 249, 263, 264 (an open edge at the pit-lane junctions).

The camera's "view" that picks the heading variants is
`Race_ViewQuadrant` (`0x8006D6E0`, the RA12 port ViewQuadrant): the camera
direction (camera record +0x3C) against the followed car's frame (its
+0x364 record): 0 when it points ahead (dot product of 3,000 / 4,096 or
more), 3 when it points back, else 1 or 2 by side. The same value indexes
the four visibility tables in What is drawn. `0x800565C0` holds the
segment `Race_RenderFrame` last drew from.

### Fog

Every race frame the renderer (`func_8007ECFC`) passes the header's fog
setting chosen by the camera segment's fog mode (Segment flags) to `FogSet` (main `0x8001B3D0`): the distance goes to
`0x80054840` and, when nonzero, the far colour is set (`0x8003A340`) and
the GTE fog starts at that distance (`0x80038DE8`, with the camera's
screen distance). Geometry darkens toward the far colour with distance;
on L.A. track 1 that starts at 40,000 units (about 26 segments), so it is
faint. Written values: 2,000 and 300 visibly darkened the side stands;
the game re-reads the header each frame, so writes to `0x80054840` alone
do not stick.

### What is drawn

There is no distance cut-off. `Race_RenderFrame(camera segment, view)`
draws the models listed for the camera's segment in a precomputed
visibility table, `D_800565E0[view]` (four views; view 0 while racing):

| Offset | Content |
| --- | --- |
| table +0x04 | Pointer to the current entry (cache; index in `D_800566D0[view]`) |
| table +0x08 | Entry count (L.A. track 1: 171 / 187 / 186 / 188) |
| table +0x0C | Entries: u16 first segment, u16 last segment, u8 group count, groups of {u8 flag, u8 count, model indices}, padded to 2 bytes |

Flag 1 groups are drawn by `MeshRender` (`0x8001D8F8`), flag 0 groups by
`0x8001B764`, both called as (model pointer list, count); model pointers
come from `D_800566D8` (146 models on L.A. 1), and the model at header
+0x1A is skipped. Entries list about 13 models; the scenery further ahead
appears only a few segments before the car reaches it. Modernized also
draws the next 15 segments' lists (RA24, `src/ra/drawdist.c`).

## Car element (CarElem, 0x38 bytes)

| Offset | Type | Meaning | Evidence |
| --- | --- | --- | --- |
| +0x00 | int | Slot index | decomp; watch (0, 2..6) |
| +0x04 | ptr | Human cars only; its first byte is the control preset | decomp; watch (non-null only for the player) |
| +0x08 | ptr | AI cars only | watch (non-null only for AI cars) |
| +0x0C | ptr | HUD record (human cars only), filled by `Race_HudFill` | decomp |
| +0x10 | int[7] | Distance to car *i* (symmetric: car A's entry for B equals B's for A), -1 = not tracked | watch; decomp (radar range test `< 7650 * 7650`, so squared distance) |
| +0x34 | ptr | Car body | decomp; watch |

## Car body (element +0x34, about 0x6F0 bytes, heap)

| Offset | Type | Meaning | Evidence |
| --- | --- | --- | --- |
| +0x000 | int | Input flags: 8 fire weapon 1, 0x10 fire weapon 2, 0x100000 nitro | decomp (`Race_ApplyPad`) |
| +0x008 | s16 | Armour now | decomp (HUD ratio); write (80 of 320 turned the ARMOR bars red) |
| +0x00A | s16 | Armour maximum (320 player; 416..848 for the AI cars) | decomp; watch |
| +0x00C | s16 | Nitro charges | search (4 -> 3 on Circle); write (9 appeared on the HUD) |
| +0x00E | s16 | Wreck timer: 60 when the car is wrecked, 30 after the respawn spawns, counts down | trace (written by `Race_CarWreck`, `Race_CarWreckUpdate`) |
| +0x01C | u8 | Rank, 1 = leader | search (the six cars hold 1..6, player 6; two AI cars swapped during the race) |
| +0x01D | u8 | Laps to go; drops by one at each start-line crossing (4 -> 3 at the first) | watch |
| +0x022 | s16 | Segments left to the start line in this lap (the segment's +0x08 distance) | track pass (equals 250 minus the nearest segment for every car, at two times) |
| +0x024 | s16 | Segments left to the finish: +0x022 plus 249 per remaining lap; the ranks sort by it | track pass (751 = 4 + 3 x 249 at the start; ranks 1..6 matched 695..751) |
| +0x028 | RaceWeapon * | First weapon slot | decomp; watch |
| +0x02C | RaceWeapon * | Second weapon slot | decomp; watch |
| +0x030 | s8 | Pending hit: weapon kind, -1 = none; cleared when the damage is applied | trace; decomp (`Race_WeaponHit`) |
| +0x031 | s8 | Attacker's car slot of the last hit (kills are credited to it) | trace (2 for an AI car's hit); decomp |
| +0x032 | s8 | Weapon kind hit by this frame, else -1 | decomp (`Race_CarUpdate`) |
| +0x033 | s8 | Weapon kind of the last hit | trace (17) |
| +0x034 | s16 | Pending damage (weapon damage, x1.5 when the weapon's +0x12 is set) | trace (7 = kind 17's damage); decomp |
| +0x040 | s8 | Target slot for L1 (decomp: lane); -1 for the BOMBACK, where L1 then does nothing | watch (stayed -1 through six L1 presses); decomp |
| +0x360 | CarDrive | Drive block (control bytes +0x1C2..+0x1C6, gear at +0x1AA) | decomp |
| +0x466 | s16 | Speed; the HUD shows `speed * 360000 / 369600` | decomp; watch (raw 163, HUD 158) |
| +0x468 | s16 | Engine revs: rise with throttle, fall when coasting | watch |
| +0x47C | int[3] | World position x, y, z | decomp; watch (z grows driving forward) |
| +0x48C | int[3] | Position copy (decomp: motion) | decomp; watch |
| +0x4B4 | int[3] | Forward unit vector (4096 = 1.0) | decomp (radar) |
| +0x4D4 | int[3] | Side unit vector | decomp (radar) |
| +0x506 | s16 | Engine gauge maximum (250) | decomp |
| +0x50A | u8 | Gear 0..4 (drive block +0x1AA) | watch (0 -> 4 accelerating, back to 0 after a crash); decomp |

## Weapon record (RaceWeapon, 0x80 bytes)

| Offset | Type | Meaning | Evidence |
| --- | --- | --- | --- |
| +0x00 | int | Weapon kind (row of the 20-row table `0x80087870`) | decomp; watch (player: kinds 5 and 13) |
| +0x08 | u16 | Damage per hit (Fazer 29 / 30, kind 12: 75, kind 17: 7, Optical 0) | trace (kind 17 took 7 armour); decomp (`Race_WeaponHit`) |
| +0x0A | s16 | Called ammo in the decomp; 5..31 by kind, unchanged when firing | watch |
| +0x13 | s8 | Charge 0..100: drops by the cost when fired, then refills about 17 per second | watch (Triangle fired kind 13: 100 -> 15, then back up; Square's Fazer refilled 95 -> 96) |
| +0x14 | s8 | Charge cost per use (Fazer 5, kind 12: 25, Optical 100) | watch |
| +0x20 | s8 | Owner's car slot | watch (equals the car's slot for every record) |

The BOMBACK's shop page lists its weapons package as "Fazer, Optical":
weapon 1 is kind 5 (Fazer), weapon 2 kind 13 (Optical, no damage; it spends
the whole charge). The AI cars in the test race carried kinds 2, 5, 12, 13
and 17. The kind table `0x80087870` (20 rows of 0x58 bytes) holds per kind
a lifetime in frames at +0x02 (90 for most, 150 Optical, 240 kinds 0 / 7 /
11, 15 kinds 17..19) and the handlers at +0x30 / +0x34 (decomp).

## Damage, wrecks, kills and deaths

Proved with a write trace on every car's armour while AI cars with 1
armour were shot at, then a trace of all race memory around one wreck:

1. `Race_WeaponHit` (`0x800832D8`, target body, weapon) does nothing when
   the target's flags have any of 0x10180. Otherwise it stores the pending
   hit: +0x30 weapon kind, +0x31 attacker slot, +0x34 damage.
2. `Race_CarUpdate` (`0x80065870`, every frame) subtracts +0x34 from the
   armour unless flag 0x10000 is set, copies the kind to +0x32 / +0x33 and
   clears +0x30. Flag 0x2000 takes 1 armour per frame.
3. At 0 armour it clamps the armour to 0 and calls `Race_CarWreck`
   (`0x80069A80`): flag 2 (wrecked), the explosion, +0x0E = 60.
4. `Race_CarWreckUpdate` (`0x80069B28`) counts the wreck down, spawns the
   car again (+0x0E = 30) and counts the event once. `func_8006A538`
   restores the armour to its maximum (848 for the test car, 90 frames
   after the wreck).

The counts, three s16 at `0x80098E18`:

| Address | Meaning | Evidence |
| --- | --- | --- |
| `0x80098E18` | Player 1's kills: a wreck whose attacker (+0x31) is player 1's slot | decomp; write (3 drew three tally marks after KILLS on the HUD and KILLS 3 on the results screen); demo (counted live, see below) |
| `0x80098E1A` | Player 2's kills (attacker is player 2's slot) | decomp |
| `0x80098E1C` | Player 1's deaths | decomp; write (2 gave DEATHS 2 on the results screen) |
| `0x80054AA0` | Player 1's car slot (0) | watch |
| `0x800549E8` | Player 2's car slot (1; empty in a one-player race) | watch |

Kills and deaths also change the chaos points: with 3 kills and 2 deaths
the same 1st place left 1,475,000 points to advance instead of 1,500,000.

`Race_StatsReset` (`0x80079BFC`) zeroes the race statistics
`0x80098E08..0x80098E21`, the three counts included, when a race starts
(traced at `0x80079C20..0x80079C30`).

**The first demo is a kill test.** OPTIONS > DEMO plays recorded races
(see Game flow). The first one is deterministic: the demo car (slot 0,
weapon kinds 1 and 12) wrecks slot 6 about 970 frames after the demo
starts and slot 2 about 1,860 frames in, both with kind 1 and attacker 0.
Each kill is counted 25..55 frames later, when the wreck respawns, by
`Race_CarWreckUpdate` at `0x80069D78` (a write trace on the counters
caught both increments; two runs gave the same frames). The demo ends by
itself after about 3,110 frames. The target byte (+0x40) stayed -1.

## Camera record (CamRec)

| Offset | Type | Meaning | Evidence |
| --- | --- | --- | --- |
| +0x000 | u8 | View: 1 near chase, 2 far chase, 0 bumper; Select cycles 1 -> 0 -> 2 | watch; decomp (`Race_CameraToggleView`) |
| +0x158 | ptr | Followed car body | decomp; write (an AI car's body moved the view to that car and kept following it) |
| +0x19C | int[3] | Eye point | decomp; watch |
| +0x196 | s16 | GTE screen distance (field of view): 250 chase views, 325 bumper | decomp (`CameraApplyProjection` passes it to SetGeomScreen); write (RA31 option) |
| +0x198 | s16 | Resting value of +0x196; the nitro zoom eases away from it and back | decomp |
| +0x1A8 | int[3] | Look-at point | decomp; watch |
| +0x1B4 | int | Roll (the GsRVIEW2 twist); nonzero in turns | decomp; watch |

## Chase camera (RA31)

`Race_CameraUpdate` (RACE `0x8006D7D8`, still assembly in the decomp) runs
every frame. In the chase views it places the eye at the car position minus
the chase distance along the camera direction, plus the chase height along
the car's up vector (body +0x4C4). The bumper view uses fixed offsets: 180
behind, 90 up, looking 7650 ahead.

| Parameter | Where | Near chase (1) | Far chase (2) | Bumper (0) | Set by |
| --- | --- | --- | --- | --- | --- |
| Distance | `0x80054BB4` | 399 | 720 | - | `Race_CameraSetDistance` (`0x8006F1B8`), every frame |
| Height | `0x80054BAC` | 130 | 180 | - | `Race_CameraSetView` (`0x8006F010`) |
| Screen distance | camera +0x196 | 250 (about 65 degrees across 4:3) | 250 | 325 (about 52) | `Race_CameraSetProjection` (`0x8006F198`) |

Evidence: the live eye was 400 behind and 130 above the car in the near
chase view, as the formula gives. Nitro (`Race_CameraNitroZoom`) eases the
screen distance and the chase distance in while boosting and back after.
Camera flag 0x800 adds 15 to the distance and 2 to the height per frame;
flag 0x80 replaces the distance with 765.

The Modernized options (`run.py --camera-distance / --camera-height /
--camera-fov`, `recomp/src/ra/camera.c`) wrap the three setters: the
original runs and its result is scaled, so the game's own effects keep
working. With `RA_CAM_LIVE=1` (`run.py --tweak`) the wraps are always on
and `mod_cmd name=ra_camera args="distance=130 height=110 fov=75"` changes
them at once (the tweak panel's camera sliders). Verified from a fresh boot: with 150 / 150 / 80 the values were
598 / 195 / 191 (bumper 248) from race start, and the view moved back, up
and wider.

## Controls

`Race_ApplyPad` (RACE `0x8006B094`) reads one of 11 button maps at
`0x80048E10`, picked by the control preset byte. The game's pad word is the
byte-swapped form of the debug server's button bits. Preset 0, the default
and the one in the test save:

| Action | Button | Evidence |
| --- | --- | --- |
| Accelerate | Cross | watch |
| Brake | R1 | decomp |
| Fire weapon 1 | Square | decomp; trace (Fazer charge dropped and refilled) |
| Fire weapon 2 | Triangle | decomp; watch (weapon 2 fired) |
| Nitro | Circle | decomp; watch (nitro 4 -> 3) |
| Next target, when the car has one (`func_8007E294`, body +0x40) | L1 | decomp; watch (no effect with the BOMBACK's weapons) |
| With Left / Right: drive flags 0x400 / 0x800 | L2 / R2 | decomp |
| Camera view | Select | decomp; watch (view toggled) |
| Pause | Start | decomp; RA20 |
| Steer | Left / Right | decomp |

Presets 0..4 are digital layouts; 5..10 leave accelerate and brake unmapped
(analog wheel and pad layouts).

Analog input comes from a NeGcon only (type 0x23): the pad converter
(main `0x80023264`, from the VBlank ring at `0x80093F0C`) sets the analog
flag (`0x80098DFC`), steer (`0x80098DFD`, twist, scaled by the profile's
wheel calibration `0x8009B3D4..D7` when present), gas (`0x80098DFE`, I) and
brake (`0x80098DFF`, II); a full I / II / L also sets Cross / Square / L1.
`Race_ApplyPad` steers from the steer byte when the flag is set (gas and
brake count from 0x10). Any other pad is digital. A NeGcon seen in the menus
without a stored calibration sends the game to CONTROLLER CONFIG (phase
0x11). Modernized presents a gamepad as a NeGcon in races (RA23).

## Career profile (game record, `0x80099948`)

One 0x98-byte record in main BSS holds the career: a header, then one
0x40-byte profile per player (player 1 at +0x0C, player 2 at +0x4C, same
layout). `GameModeReset` (`0x80011C98`) fills it at boot: $150,000 and 5
experience points per player, no driver, no car. MENUS reaches player 1's
profile through the pointer at `0x80054B2C` (= `0x80099954`).

Evidence for this section: **route** = the menu route of the test save
(buy the BOMBACK car, pick Jack Bloodwheel), recorded after every press;
**race** = one race finished in 1st place (record before, on the results
screen and after it); **screen** = the value matched what a screen showed.

| Record offset | Profile offset | Type | Meaning | Evidence |
| --- | --- | --- | --- | --- |
| +0x00 | - | int | World: 0 Los Angeles, 1 Hell, 2 Neo, 3 Cloud, 4 Arena (the damage code special-cases 4) | RA03 (the files each world's races load: LADR / HELLDR / NEODR / CLOUDDR / TRINITY) |
| +0x04 | - | s16 | Track within the world, 0..5 (T1..T6); advances to the next track when the results screens are left | race; RA03 (a demo record with track 0..5 loaded T1..T6.TK) |
| +0x0C | +0x00 | u16 | Cash in thousands (150 at the start, 50 after buying the $100,000 car, 120 after a $50,000 prize and a $20,000 lap bonus) | route; race; screen (CASH 150,000) |
| +0x0E | +0x02 | u16 | Experience points (5 at the start, 8 after a race that paid 3) | race; screen (EXPERIENCE POINTS 5); decomp (spent by `Menus_StatUpgradeBuy`) |
| +0x10 | +0x04 | u8 | Driving level 0..8 (screen shows level + 1) | route; screen; decomp |
| +0x11 | +0x05 | u8 | Aggression level 0..8 | route; screen; decomp |
| +0x12 | +0x06 | u8 | Tactical level 0..8 | route; screen; decomp |
| +0x14 | +0x08 | int | Chaos points (500,000 after a 1st place; TOTAL CHAOS POINTS) | race; screen |
| +0x18 | +0x0C | u32 | Chaos points, second copy (equal after one race; decomp compares it unsigned) | race |
| +0x1C | +0x10 | u8 | Selected car | decomp (`MENUS 0x8006EF50`) |
| +0x1E | +0x12 | u8 | Pause menu INDICATORS option (1 = ticked, the default) | decomp (`Race_PauseMenuInput`); flow run (ticked, value 1) |
| +0x1F | +0x13 | u8 | Pause menu RADAR option: radar shows every car on the track when nonzero (0 by default) | decomp (`Race_HudFill`, `Race_PauseMenuInput`); write (1 put the out-of-range AI cars on the radar) |
| +0x24 | +0x18 | int | Driver; -1 = none (0 = Handsome Jack Bloodwheel) | route; screen |
| +0x2C | +0x20 | int | Owned car; -1 = none (0 = BOMBACK) | route; screen |
| +0x30 | +0x24 | int[6] | Six option words, probably the car upgrade levels (0 in a new career; the demos carry 3, 3, 3, 3, 3, 0, and the shop text names three levels per part) | decomp; demo files |

Picking a driver writes the driver's starting levels (Jack: Driving 2,
Aggression 0, Tactical 1, shown as 3 / 1 / 2).

Stat levels cost experience points (`MENUS 0x80076F84`, price of the next
level): 1, 2, 4, 8, 12, 16, 25, 32; the maximum level is 8.
`Menus_StatUpgradeRefund` gives the price back. Each level has a title,
from tables in main data (level 0 is the last entry):

| Level | Driving (`0x80054B94`) | Aggression (`0x80054BFC`) | Tactical (`0x80054C4C`) |
| --- | --- | --- | --- |
| 0 | MISS DAISY | TENDER | FLATLINE |
| 1 | PATHETIC | PANSY | BRAIN DEAD |
| 2 | MEDIOCRE | WEAKLING | LOBOTIMIZED |
| 3 | LEADFOOT | MEAN | SLAPPY |
| 4 | FEARLESS | VIOLENT | STRATEGIST |
| 5 | CHAOTIC | FIERCE | TACTICIAN |
| 6 | BARBARIC | RAGIN | WARLORD |
| 7 | LEGENDARY | SCHIZO | DEMIGOD |
| 8 | BIBLICAL | OMNIPOTENT | DEITY |

The screen matched one entry per table (Jack: MEDIOCRE, TENDER, BRAIN
DEAD); the rest follow the table order.

The names in memory give the cast: six drivers (win movies JACKWIN,
HIROWIN, JACKLWIN, MOTORWIN, THULAWIN, JUNKWIN), the cars (BOMBACK, TIGER,
AZTEK, HFALCON, TORMENT, NITEMARE and others) and the worlds (Los Angeles,
NEO, HELL, CLOUD, ARENA).

## Results screen

After a race the results screen (MENUS) counts each row up to its value,
one row after another, while `AFTRMTH1.STR` plays in the right panel. The
counters live in MENUS-phase memory; during the race the same addresses
hold RACE pointers (writing them then hung the next load), so write them
only once the cash prize has appeared there.

| Address | Meaning | Evidence |
| --- | --- | --- |
| `0x80056280` | Counter of the results animation (frames) | race |
| `0x80056288` | CASH PRIZE shown, thousands (50 for 1st place) | race; screen |
| `0x8005628C` | CASH BONUS shown, thousands | write (9 showed $9,000) |
| `0x80056290` | LAP BONUS shown, thousands (counts 0 -> 20) | race; screen |
| `0x80056298` | KILLS shown; counts up to `0x80098E18` (written past it, it kept counting) | write |
| `0x8005629C` | DEATHS shown (counts up to `0x80098E1C`) | write |
| `0x800562A0` | EXP. POINTS earned (3) | race; screen |
| `0x800562A4` | POINTS NEEDED TO ADVANCE (1,500,000 in Los Angeles) | race; screen |
| `0x800562BC` | Lap bonus in dollars (20,000) | race |

Then a TOTAL CHAOS POINTS screen, then the world menu (CARS, CHARACTERS,
NEXT WORLD, TRIAL, RACE). The kill and death counts come from the race
(see Damage, wrecks, kills and deaths).

## Corrections to the decomp's labels

The live runs disagree with three decomp labels. These are worth reporting to
the decomp project:

- `race_800675BC.c` calls body +0x468 `hp` and its HUD percentage `health`.
  It behaves as engine revs (rises with throttle, falls when coasting, about
  0 at rest). Armour is body +0x008 / +0x00A, which the same function turns
  into its `ratio` value.
- The profile's +0x02 (record +0x0E) is called `cash` in the B31 notes.
  It is the experience points: the stat shop spends it, and it went
  5 -> 8 when the results screen paid 3 EXP. POINTS. Cash is +0x00, in
  thousands.
- `D_80056520` is described as the followed car. It is the HUD car: changing
  it changes the HUD only. The camera follows CamRec +0x158, set from it at
  race start.

## Open questions

- Career: the six option words (+0x30; the shop text lists upgrade
  categories with three named levels each, likely what they count), header +0x07 / +0x8C, profile
  +0x3C (4 for player 1), how the points threshold and the prizes are
  chosen.
- L1 with a weapon that sets a target (+0x40), and the L2 / R2 drive flags.
- Phases 7, 12, 14..16 and 20 (no route found) and the link phases 6, 18,
  19, which need a link cable (see Game flow).
- Which body flag +0x45C 0x10 is (it switches the sky test to bit 3), and
  which tracks use fog mode 2 (the cycling entries 1..3).
- Kind numbers for the other weapon names in the shop text; what makes
  the player's Fazer 29 and an AI car's 30; the record's +0x0A.
- Body flag bits 0x80 / 0x100 / 0x10000 (they block hits; 0x10000 also
  blocks damage), probably the respawn grace and shields.
- Body +0x508: a second engine value that also rises with throttle, scaled
  by +0x506 in the HUD record (the decomp calls it `boost`).
- The skull counter's meaning (it resets to about 120 at the start line).
- The lap clock's fraction of a second, the lap count and the lap bonus timer.
