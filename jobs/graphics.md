# Graphics jobs

## RA20 - Widescreen 16:9

The race world is GTE-projected 3D. The framework's generic widescreen squash
is a starting point, but a complete treatment needs title research:
- the projection setup (H register / screen offsets) for both race views;
- polygon culling at the old 4:3 edges;
- sprite-based HUD elements (tachometer, radar, weapon panel, lap/rank text)
  anchored to the new edges;
- 2P split-screen.

Acceptance: 16:9 races without edge pop-in or stretched HUD; 4:3 and
Vanilla unchanged.

Stage 1 (2026-11-30, Review): native-wide through the framework.
- `game.toml [widescreen] gte_game_mode = true`; package
  `mods/preloaded/packages/redasphalt.presentation.widescreen` enables the
  `ra.widescreen` activation plugin (`src/ra/presentation.c`), which calls
  `psx_mod_set_fixed_display_aspect` from `RA_WIDESCREEN` (Modernized only).
- `run.py --widescreen 16:9|16:10|21:9|auto|off`; Modernized default 16:9.
- Evidence (`smoke_race.py --hidden-window --widescreen 16:9`, `present_shot`):
  the race fills 960x540 with real side columns (no squash, `ws.mode` 2,
  `nw_extra` 106); the HUD keeps its 4:3 positions at native proportions;
  front-end menus present 4:3 pillarboxed. Window: Vanilla 960x720,
  `off` 960x720, 21:9 960x411.
- Open: an edge pop-in audit over whole laps and other tracks; menus (2D)
  need their own per-screen layout; 2P split-screen.

Stage 2 (2026-11-30, Review): race HUD at the wide edges.
- Evidence: GP0 attribution capture (debug-tools build, `smoke_race.py
  --capture`, six frames). Every HUD packet is in OT rank 1 and in fixed RAM
  buffers 0x56478..0x592A0, 0x86B48..0x871E4 and the double-buffered number
  glyphs 0x9077C.. / 0x920CC..; world primitives are above 0xD0000 (the
  sky dome at 0x11C590.. also sits in rank 1, outside the range).
- `src/ra/presentation.c` wraps libgpu DrawOTag (main 0x800344C8, found by
  its debug string), walks the OT it is about to submit and anchors every
  packet in 0x56000..0x94000 with `psx_mod_anchor_hud_primitive`: left half
  to the left edge, right half to the right edge; the armour gauge and
  anything centred on the screen stay centred. Guest RAM and timing are
  unchanged (the wrap calls the original; FO_CREDIT_SELF).
- Result (75 s race, 16:9): rank/nitro/kills, lap bonus, lap time, kill
  counter, speedometer, radar, weapon lamps and side gauges sit at the wide
  edges in every sampled frame; `ws_tag_stats` hud stale 0, guard_mismatch
  0. `RA_WS_HUD=0` keeps the 4:3 HUD; debug command `ra_hud`.
- Not yet checked: pre-race and results screens over the race, pop-up
  messages, weapon lock-on markers, other tracks.

Stage 3 (2026-11-30, Review): edge culling and the pause menu.
- Edge flicker (owner report): the main-EXE mesh renderer func_8001D8F8
  rejects a polygon when every projected vertex is left of x 0
  (`bgez`/`bgez`/`bgez`/`bltz` on lh'd SX) or right of x 320
  (`slti v0,v0,0x140` chain). Quads 0x8001DEE4..0x8001DF60, triangles
  0x8001E454..0x8001E4AC. Listed under `game.toml [widescreen.cull]`
  (`bgez_sites`, `bltz_sites`, `slti_sites`; identity at 4:3, main-EXE word
  check at generation). Evidence: generated C calls `psx_ws_cull_bgez` /
  `psx_ws_cull_bltz` at those sites; eight consecutive race frames have
  0.2-0.8% black in the 120-px side columns. Owner playtest pending; per-
  object culls (cars, pickups) not yet audited.
- Pause (owner report: pause showed 4:3, resume wide): D_800543A4 is the race
  state (1 racing, 2 paused, 5/6 over; RACE 0x8006B094 sets 2 on Start). While
  paused the game projects nothing, so `gte_game_mode` fell back to 4:3 after
  its 45-frame hysteresis. The activation plugin now sets a retained-scene
  predicate (`psx_mod_set_retained_scene_predicate`, session-owned: set at
  activation) that holds the wide classification while the state is 2,
  guarded by the first four words of RACE func_8007D764. The DrawOTag HUD
  wrap skips paused frames: the pause menu text uses the same packet
  buffers and was being split to the edges. Evidence: `gpu_state.ws`
  `present_native_43` 0 throughout a 120-frame pause; the pause menu draws
  centred over the wide race; resume keeps the HUD at the edges.
- Explosion flash (owner report: centre of the white flash cut): the flash is
  four translucent Gouraud quads, one per screen quarter (x 0..160 /
  160..320, y 4..132 / 132..260, opcode 0x3A, from the HUD packet buffers;
  found with a scripted race that polls screen brightness and logs large
  packets in `ra_hud`). The HUD wrap anchored the left quarters left and the
  right quarters right, leaving an unlit 106-px band. Now any piece at least
  half the display wide or tall is an overlay: not anchored; its outer side
  on the canonical edge gets a reveal-edge tag. Framework patch: reveal-edge
  accepts Gouraud quads and draws the band with the edge colours (unit and
  GP0 exec tests). Evidence: explosion and boost flashes cover the whole
  16:9 frame evenly; the full-screen fade quad (0x93E28, flat, 0..320) is
  widened by the runtime.
- Front-end help boxes (owner report: Circle help text garbled on menu
  screens; Vanilla fine): the DrawOTag HUD wrap also ran in the front end,
  because the configured margin stays nonzero and the MENUS overlay builds
  its help box in the same RAM range; menu frames with 3D content count as
  gameplay, so the anchors split the text runs to the edges. The wrap now
  requires the RACE overlay (func_8007D764 guard words). Evidence: main menu
  and character selection help match Vanilla; a 20 s race still anchors the
  HUD (left 7, right 16).
- End-of-race fade (owner report, 2026-12-02: cropped at the race end): once
  the race is over (race state 8) the game draws only one full-screen
  subtractive flat quad per frame (0x80093E28, abr 2, 0x29 then 0x1F per
  draw) over the retained frames, so the GTE detector fell back to 4:3: the
  frame pillarboxed and the HUD, still anchored to the wide edges, was cut
  off. The retained-scene hold now also covers race states 5 and 8 (as for
  the pause menu); full-screen pieces are no longer reveal-edge tagged (the
  runtime widens them; the tag drew the side bands twice). Evidence: DEMO0
  end at 16:9 stays wide and the centre fades to black in about 16 frames as
  at 4:3. The fade task (main 0x8002290C) copies the 320x240 front buffer
  into the back buffer (MoveImage) before each quad, so the margins, which
  canonical VRAM does not hold, kept stale content and fell out of step (HUD
  remnants up to 111 of 255 for about 0.3 s). Framework patch item 6: a VRAM
  copy of a whole display buffer also copies its wide-surface rows
  (`ws_wide_copy_rows_test`). Evidence: side and centre brightness equal in
  every captured fade frame (207, 159, 111, 63, 15, 0); smoke race and
  diffcheck unchanged.

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, after testing the v0.1.0 release and the
run.py options.

Follow-up (2026-12-14): WRONG WAY banner (owner report: "WR" and "AY!" at
the sides at 16:9). The banner is one packet per glyph in the HUD buffers
(x 90..237, y 70..82 at 320x240); by its own centre each glyph went to the
nearer edge, so the word was torn into WR / ONG W / AY!. The HUD wrap now
groups pieces into rows (vertical overlap, gaps of 16 px or less); a row of
two or more pieces that crosses the screen centre and is centred on it
(within 24 px) stays centred whole. The armour gauge does not join rows.
Evidence: scripted U-turn race at 16:9 shows "WRONG WAY!" whole and centred
with the HUD at the edges (`ra_hud` run_centred 5, left 6, right 17); a
normal 60 s race has run_frames 0. `ra_hud pieces` lists last frame's
pieces.
Status: Done (2026-12-14). User accepted after a playtest.

## RA21 - Internal resolution and filtering presets

Expose and test the framework's internal-resolution presets and texture
filtering for Red Asphalt. Choose a default for the Modernized profile.
Check 2D screens (menus, FMV) for seams.

Done 2026-11-30 (Review).
- Before: no title baseline, no saved player setting, so both profiles ran
  the framework default 4x (960 lines), nearest, no PGXP; Vanilla was not
  the original 1x.
- Evidence (one scripted route per setting: intro, title, main menu, car
  shop, driver, three race moments; `video_info`, `geom_correction`; all
  hold about 60 VBlanks/s on the desktop):
  - 4x vs 1x: race polygon edges much cleaner; 2D screens identical in
    content, no seams at 4x in menus, car shop, driver screen.
  - bilinear: smooths race textures but blurs the 2D menus and HUD text.
  - stable (2): same as nearest here; it filters only polygons with proven
    PGXP provenance, which this build lacks.
  - xbr (3): sharp, smoothed edges on race textures and menu lettering, no
    blur; a matter of taste, offered as an option.
  - PGXP geometry/perspective correction: 510k of 3.8M vertex lookups hit
    (84% ambiguous), 35.7k of 1.27M textured triangles armed. Patchy, so
    off. It would need PGXP-built renderers (as Duke does for its mesh
    functions) before it is worth a default.
- Shipped: `game.toml [video] internal_resolution = "4x"`, `texture_filtering
  = "nearest"` (Modernized baseline; saved player settings still win).
  `run.py --vanilla` forces native 1x, nearest, PGXP off through the
  environment (it wins over saved settings). `run.py --resolution` and
  `--texture-filter nearest|xbr|bilinear|stable` override one Modernized
  launch. `launch/Play xBR textures.bat` and Menu entry X.
- Verified per launch mode (`video_info` after boot): Modernized 4x/960
  lines/nearest; Vanilla 1x/240/nearest; `--texture-filter xbr` filter 3;
  `--resolution 1080p` 5x/1200 lines (integer scale at or above the target);
  `--resolution native` 1x.
- Not covered: FMV at 4x versus 1x side by side (intro capture only), 2P
  split screen, weaker GPUs.
- Owner compared xBR with nearest in play and preferred xBR (2026-11-30):
  Modernized baseline is now `texture_filtering = "xbr"`; the original look
  is `--texture-filter nearest` (`launch/Play sharp textures.bat`, Menu X).

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, after testing the v0.1.0 release and the
run.py options.

## RA22 - High-refresh presentation

Measured 2026-11-30: races draw 30 frames/s (149 display flips in 300
VBlanks, `smoke_race.py` flip sampler); the window presents at 60.

Race loop timing (RACE func_8007A6FC, from the decomp's assembly):
- VSync is main func_80031804 (uses the libetc GPU-status/Rcnt1 pointers
  0x8004CB04/0x8004CB08). D_800996A4 is the VBlank counter, D_80056578 the
  previous frame's stamp.
- 0x8007B858..0x8007B8A0: if fewer than 2 VBlanks passed since the last
  frame, call VSync(0) until 2 have. This is the 30 frames/s cap.
- 0x8007B8A4..0x8007B8C8: the elapsed count goes to D_80054A64.
  0x8007BAEC..0x8007BB38 raises it to D_8009942E (the link peer's frame
  length; 0 in one-player races, set at 0x8007B3F4).
- D_80054A64's only other reader copies it to D_800549EC (func_8007D764),
  which nothing reads. The race loop's other VBlank reads are a 60-VBlank
  link-wait countdown (0x8007BD10..0x8007BE10).
- Conclusion: the simulation advances one fixed step per drawn frame. Lifting
  the cap would run races twice as fast (and a slow frame on hardware slows
  the game down). 60 frames/s therefore needs presentation interpolation
  (framework FRAME_GENERATION.md; Duke's frame_replay), not a cap change.

Research separating presentation rate from simulation rate (framework
FRAME_RATE / frame generation docs). The game logic must not run faster.

Parked 2026-11-30 by the owner: the game stays at its original 30 frames/s;
no interpolation for now. For reference if it is ever reopened: Duke's D17
keeps its simulation untouched and redraws in-between images with the
game's own renderer on a frozen machine copy, camera and objects
interpolated between two game frames (render-replay framework patch plus a
title `frame_replay.cpp`; redraw worker processes are POSIX-only).

## RA24 - Draw distance and fog

Find the far-clip and fog parameters in RACE. Evaluate extending them in
Modernized and measure the cost.

### Research (2026-12-02, RA30 track pass)

- Fog: per track, in the track header (+0x80 + 4k: colour index, distance;
  colours at +0x20). `Race_RenderFrame` (`0x8007ECFC`) passes entry k to
  `FogSet` (`0x8001B3D0`) every frame: GTE far colour + fog start. L.A.
  track 1: distance 40,000 (about 26 segments), colour (25, 20, 15).
  Header writes of 2,000 / 300 darkened the scenery as expected.
- Draw range: not found. `Race_RenderFrame` builds one list per frame for
  `MeshRender` (`0x8001D8F8`); the cut-off is in that list building.
- Tweak panel Track group can change the fog distance live.

### Status (2026-12-02): Review

- The draw range is a precomputed visibility list, not a distance:
  `Race_RenderFrame(camera segment, view)` draws the models listed for the
  camera's segment in table `D_800565E0[view]` (four views; L.A. track 1:
  170..188 entries per view, about 13 of the 146 models each; entry =
  segment range, then groups {flag, count, model indices}; flag 1 ->
  `MeshRender`, flag 0 -> `0x8001B764`, both `(model list, count)`).
  Looking ahead 10 / 20 segments adds 5.3 / 10.5 models on average.
- The lists cut scenery off: screenshots of the same frames showed road,
  walls, a billboard and buildings ahead missing in the original.
- Shipped `src/ra/drawdist.c` (Modernized, default 15 segments;
  `run.py --draw-distance N`, 0 = original): after the original draws, the
  models of the next N segments (segment next links) not yet drawn are
  drawn with the game's own functions, in zero guest time
  (`psx_mod_call_guest_uncharged`). `mod_cmd name=ra_drawdist` reports.
- Checked: same-frame comparisons with the camera on the leading AI car,
  5 frames + a full lap at N 0 / 15 / 30: scenery filled in, no visible
  ordering errors; about 8 / 15 extra models a frame; wall time and race
  simulation unchanged (AI at the same segments; DEMO0 digest unchanged);
  scripted race 30.0 frames/s, differential check 3,817 / 3,817.
- Owner check (2026-12-02): draw distance looks right in play.
- Open: other worlds and tracks (RA03); fog stays as the track sets it
  (40,000 units on L.A. 1, beyond the 15-segment reach, so the new scenery
  is not darkened); whether the segment flags select the fog entry
  (`func_8007F964` zone check; header +0x0C animates the fog index).

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, after testing the v0.1.0 release and the
run.py options.

## RA61 - HD texture pack from the disc

The HD Texture Packs mod's dumper (framework,
`recomp/psxrecomp/docs/HD_TEXTURE_PACKS.md`) writes one PNG per texture
identity it sees: the same texture comes out once per palette the game
computes and once per crop size, under hash names. A pack built from the
disc's own images instead needs no gameplay and has one readable image per
texture.

Acceptance: a tool that writes every disc texture once, named after its
file, and makes replacements with those names load in the game.

Status: Done (2026-12-15). User accepted.

### Findings

- All 87 textures behind 189 dumped images of one session are TIMs on the
  disc (standalone, sprite ANM frames, `.TX` / `.TK` pack entries, a
  track's back-to-back sprite ANMs in TK chunk 7). 0 of the 189 PNGs are
  byte-identical: they differ in palette (`C_TIG/TIGER3`: 36 palettes) or
  crop size (`FONT/COPYFONT`: 244 x 39, 256 x 26, 256 x 39).
- Palettes of those dumps: 36 exactly a disc palette, 152 a per-channel
  function of a disc palette's colours (tints computed at run time), 1
  neither. `TIGER3.TIM`, `TIGER4.TIM` and `TIGERTIM.TIM` share pixels with
  different palettes; the race drew them in tints of `TIGERTIM`'s.

### Change

- `recomp/tools/local/xxh3.py`: XXH3-64 in plain Python (the loader's
  hash), from xxHash v0.8.3's algorithm and default secret.
- `recomp/tools/local/texture_pack.py`: `extract` (originals/ and
  textures.json from the disc; dumps, when present, pick each texture's
  palette and name), `link` (an Aliases block in the pack's config.yaml for
  every replacement with an original's name; other lines kept), `enhance
  --cmd` (run an upscaler into replacements/, then link), `status`.
- documentation/13-texture-packs.md: the workflow and the palette limits.
- Tool tests: `test_texture_pack.py` (11: the format document's hash
  vectors and every length path, identities, names, ANM chunks, palette
  choice from dumps, PNG filters, config.yaml block).

### Results

- `extract` on the disc: 822 textures (299 P8, 269 P4, 254 C16) in about
  10 s; with the session's dumps, 87 textures have a palette from their
  draws, one from another file (`C_TIG/TIGERTIM.png`).
- In game (OpenGL window, `--no-launcher`, a scratch pack; the player's mod
  state restored afterwards): with every texture replaced by a checkerboard
  through the aliases, the title screen's menu item and the player's car
  drew the checkerboard (1,432 replaced draws by the title, 132,236 by
  600 frames into a race); the track scenery, the HUD and the menu screens
  kept their original art. `replacement_count` matched the alias count in
  every run (2, 29, 822).

### Recolour at draw time (2026-12-15)

Most race art (track, walls, signs, HUD) is drawn with palettes the game
computes from a disc palette, so step 1's aliases left it native.

- Framework (`recomp/patches/red-asphalt-framework.patch`):
  `duckstation_texture_pack.cpp` reads a `Palettes:` block in config.yaml
  (an extension: palette hash -> its 16 or 256 words; an entry whose words
  do not hash to its key is ignored). A full-range upload replacement whose
  palette is listed also matches a draw of its texture with another
  palette when every colour the texture uses maps from base to drawn by
  one function per 5-bit channel, colour 0 stays 0, and, in a
  semi-transparent draw only, STP bits stay. A replacement for the drawn
  palette itself wins. `gpu_hd_textures.cpp` recolours the image with that
  function (piecewise linear between the known values, the nearest offset
  outside) for whole-texture draws (own cache, 256 MiB; GL key per image
  and drawn palette) and inside compositions. `hd_textures` reports
  `recoloured_draws` and `recolour_rejects` by reason. Framework docs:
  DUCKSTATION_TEXTURE_FORMAT.md, HD_TEXTURE_PACKS.md, TCP_COMMANDS.md.
- `texture_pack.py`: `extract` stores each texture's palette words in
  textures.json; `link` writes the `Palettes:` block for replaced
  textures; `link` no longer creates an empty config.yaml.
- First in-game run: 0 recoloured draws. The new reject counters showed
  every candidate failing the STP check: the game sets STP in its
  computed palettes, also for opaque draws, where it has no effect. The
  STP check now applies to semi-transparent draws only.
- Results (same route and checkerboard pack, 475 palettes listed): the
  track, walls, signs, armor gauge and speedometer draw the checkerboard,
  shaded with distance like the original art; 1,525,873 replaced draws by
  600 frames into the race (was 132,236), 1,399,245 of them recoloured;
  10,985 `not_function` rejections, no other reason. With the originals at
  2x as replacements, a replaced race frame and the next native frame look
  the same (mean difference 5 of 765 per pixel: frames a few ticks apart,
  texture filter).
- Tests: framework `duckstation_texture_pack_test` passes with the
  recolour cases (built standalone against the build's decode library;
  `BUILD_TESTING` is off in recomp/build) and fails with the function and
  STP checks removed; tool tests 87; host tests 5 / 5; framework patch
  applies to the pinned psxrecomp.

### Open

- Colourings that are not tints of each other need one image each, or a
  recolour by palette index (the race's `not_function` draws).
- Seams where two separately upscaled images meet on one model (the car's
  grille): upscale each texture with a border of its neighbours.

### Real upscales (2026-12-15)

- `enhance` with Real-ESRGAN (`realesrgan-x4plus`, 4x) over all 822
  textures: about 50 minutes on a GTX 1060; 19 results were empty or
  noise, all from images 1 to 11 texels high. `enhance` now removes and
  reports a result that is transparent where the original is opaque or
  whose block-averaged colours differ by more than 48 of 255 per channel
  (Pillow when installed, else its own PNG reader); it catches exactly
  those 19. Tool tests: 2 new cases.
- Race with the other 803 (scratch pack, mod state restored): 1,775,728
  replaced draws by 600 frames, 1,626,881 recoloured, colours as native,
  sharper art; a faint seam where two separately upscaled images meet on
  one model (the car's grille).

### Replacements switch keeps tracking (2026-12-15)

- The TCP `hd_textures replacements=0/1` control rebuilt the session; with
  replacements off the renderer went back to GPU authority and stopped
  tracking uploads, so switching on again replaced only textures uploaded
  afterwards (230 draws in 40 race frames instead of about 46,000).
- Framework: `gpu_hd_textures_set_replacements_enabled` switches in place;
  once replacements were on, a session keeps tracking (and native
  authority) while they are off. Reload carries that state. Players are
  unaffected: the launcher sets replacements on Play.
- Check: three off / on cycles in a race, each on window about 46,000
  replaced draws, off windows none; on / off frame pairs differ as little
  after a cycle as before (mean 5.2 to 5.5 of 765).
