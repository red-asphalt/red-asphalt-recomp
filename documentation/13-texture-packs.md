# HD texture packs from the disc (RA61)

The framework's **HD Texture Packs** mod
([recomp/psxrecomp/docs/HD_TEXTURE_PACKS.md](../recomp/psxrecomp/docs/HD_TEXTURE_PACKS.md))
replaces textures by DuckStation-style identities: a hash of the uploaded
pixels, a hash of the palette the draw uses, and the used rectangle. Its
dumper writes one PNG per identity it sees while playing, so one texture
comes out many times: once per palette the game computes for it (the car
skin `C_TIG/TIGER3` gave 36 tinted copies in one race) and again whenever a
larger part of it is used (crop sizes). The names are hashes.

`texture_pack.py` builds a pack from the disc instead. Every texture the
game draws is a TIM image on the disc (all 87 textures behind 189 dumped
images were found there), so one image per distinct texture, named after
its file, covers them, with no gameplay needed.

```mermaid
flowchart LR
    disc["player's disc"] --> extract["texture_pack.py extract"]
    dumps["dumps/ (optional, Dump textures)"] -. palette evidence .-> extract
    extract --> orig["originals/DIR/FILE.png + textures.json"]
    orig --> edit["edit or upscale (enhance --cmd)"]
    edit --> rep["replacements/ (same names)"]
    rep --> link["texture_pack.py link"]
    link --> cfg["config.yaml Aliases + Palettes"]
    cfg --> game["game: HD Texture Packs, OpenGL"]
```

## Use

```text
python recomp/tools/local/texture_pack.py extract   # originals/ + textures.json
python recomp/tools/local/texture_pack.py link      # after adding replacements
python recomp/tools/local/texture_pack.py enhance --cmd "upscaler -i {in} -o {out}"
python recomp/tools/local/texture_pack.py status    # replaced textures per folder
```

The pack folder defaults to `recomp/build/mods/texture-packs/SLUS-00282`,
the folder the launcher's **Texture pack folder** opens (`--pack DIR` for
another, for example a release's `mods/texture-packs/SLUS-00282`).

1. `extract` writes `originals/` (822 textures: 299 P8, 269 P4, 254 C16)
   and `textures.json`, and creates `replacements/`. It never writes the
   disc or `dumps/`.
2. Put an enhanced image in `replacements/` under the same relative name
   (`originals/C_TIG/TIGERTIM.png` -> `replacements/C_TIG/TIGERTIM.png`;
   PNG, JPEG or WebP). Any size works; keep the aspect ratio. Alpha below
   128 is cut out, as in the originals (colour 0 is transparent).
   `enhance --cmd` runs an upscaler of your choice on every original that
   has no replacement yet (`{in}`, `{out}` are the paths; `--only 'C_*/*'`
   limits it), then links. It removes and reports a result that is
   transparent where the original is opaque, or whose colours (averaged
   back to the original's size) differ by more than 48 of 255 per channel:
   such an image would make the texture vanish or turn to noise, so the
   original art stays. Real-ESRGAN produces them for images a few texels
   high. For example, with Real-ESRGAN's ncnn build:
   `enhance --cmd "realesrgan-ncnn-vulkan -i {in} -o {out} -n realesrgan-x4plus -s 4 -m <models>"`
   ([Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN)).
3. `link` writes an `Aliases:` block into the pack's `config.yaml` (between
   marker comments; other lines are kept) that maps each replacement to the
   identity the loader matches, a `Palettes:` block with the palette each
   replaced image is drawn in (see Palettes), and lists files in
   `replacements/` that name no texture. A pack extracted before palettes
   were listed needs `extract` once more (`link` says so).
4. In the launcher: enable **HD Texture Packs**, keep **Load replacements**
   on, select **OpenGL**, Play. Restart the game after changing the pack.

Names follow the disc: `C_TIG/TIGERTIM.png` (a TIM file),
`M_ANM/MENUS.TX/7/66.png` (pack entry 7, sprite 66),
`LA123/T1.TK/7/03.png` (a track's sprite chunk). `textures.json` lists for
each image its disc location, other files with the same pixels (`also`),
mode, size, upload hash, the palette it is drawn in (`palette.from`) and
the identity `link` writes.

## Palettes

A replacement is matched per palette, and the game draws many textures with
palettes other than their own file's:

- Several files can hold the same pixels with different palettes: the
  Tiger's `TIGER3.TIM`, `TIGER4.TIM` and `TIGERTIM.TIM` are one skin in
  three colourings. The image is named after one of them.
- The game computes palettes at run time. Of the 189 dumped images of one
  play session, 36 used a disc palette exactly, 152 a palette whose every
  colour is a fixed function of a disc palette's colour, channel by channel
  (a tint: brighter, redder, faded), and 1 neither.

With dumps in the pack (`dumps/`, from the mod's **Dump textures** switch),
`extract` chooses for each dumped texture the disc palette its draws used,
exactly or as the base of a tint, draws the original in it and names the
image after that file (`C_TIG/TIGERTIM.png`, yellow, rather than
`TIGER3.png`, purple). Without dumps each texture uses its own file's
palette.

An alias matches draws whose palette is exactly the image's disc palette.
For the computed palettes, `link` lists each replaced image's palette words
in `config.yaml` (`Palettes:`, an extension of the framework's loader,
[DUCKSTATION_TEXTURE_FORMAT.md](../recomp/psxrecomp/docs/DUCKSTATION_TEXTURE_FORMAT.md)).
When the game draws the texture with another palette, the loader compares
the two palettes at every colour the texture uses. If each drawn colour is
a fixed function of the listed colour, channel by channel, the replacement
is recoloured with that function (values between the texture's own colours
interpolate, values outside keep the nearest one's offset) and drawn. So
one image also covers the tinted, faded and depth-shaded copies the game
computes. The rule ignores the STP bit unless the draw is semi-transparent:
the game sets it in its computed palettes, and it only selects which texels
blend. A replacement named for the drawn palette itself (a dumped name)
still wins.

## Checked

- `xxh3.py` (XXH3-64 in plain Python, no compiled module) gives the format
  document's six vectors and agrees with the xxHash 3.6 native wheel on every
  length 0..299 and longer inputs. Tool tests: `test_texture_pack.py`.
- In the game (OpenGL window, a scratch pack with every one of the 822
  textures replaced by a magenta / green checkerboard through `link`'s
  aliases): the title screen's menu item and the player's car were drawn
  with the checkerboard (1,432 replaced draws by the title, 132,236 by
  600 frames into a race); the track scenery, the HUD and the menu screens
  kept their original artwork (computed palettes, or not drawn from a TIM).
- The pack's `replacement_count` equals the alias count (2, 29, 822 in the
  runs), so the loader accepted every alias.
- Recolour (same route, same 822 checkerboards, 475 palettes listed): the
  track, walls, signs, armor gauge and speedometer are now drawn with the
  checkerboard as well, shaded with distance like the original art.
  Replaced draws 600 frames into the race: 1,525,873 (was 132,236), of
  them 1,399,245 recoloured; 10,985 draws were not a channel function and
  kept their art; no other rejection reason occurred.
- Colour fidelity: with every replacement the original image at 2x, a
  race frame with replacements and the next native frame look the same
  (track, walls, HUD, car; mean difference 5 of 765 per pixel, from the
  frames being a few ticks apart and the texture filter).
- Real upscales: `enhance` with Real-ESRGAN (`realesrgan-x4plus`, 4x, ncnn
  build) over all 822 textures took about 50 minutes on a GTX 1060.
  19 results were empty or noise, all images 1 to 11 texels high (sprite
  pieces, menu glyphs, `FONT/ATTRINUM`); the check removes exactly those
  19, and no other result comes near its limits (largest colour
  difference at most 40). With the other 803 in a race: 1,775,728 replaced
  draws by 600 frames, 1,626,881 recoloured; colours match the native
  frame, the art is sharper. Seen artefact: a faint seam where a model is
  textured from two separately upscaled images (the car's grille).
- Switching replacements in a running game (TCP `hd_textures
  replacements=0/1`, a development control; players set them on Play) used
  to rebuild the session and stop upload tracking, so after switching back
  on only textures uploaded again were replaced (230 draws in 40 frames).
  The switch now works in place and tracking continues while replacements
  are off: three off / on cycles in a race each resumed at about 46,000
  replaced draws per 40 frames, and every on / off pair differs as little
  as the first (mean 5.2 to 5.5 of 765).
- `hd_textures` reports `recoloured_draws` and `recolour_rejects` by reason
  (`no_base`, `range`, `transparency`, `stp`, `not_function`). Before the
  STP rule ignored opaque draws, every candidate was an `stp` rejection.
- Framework test `duckstation_texture_pack_test` (recolour cases: listed and
  unlisted base palette, stale palette entry, tint, clash, transparency,
  STP in semi-transparent and opaque draws, own-palette replacement wins,
  reject counts); a build of it with the matcher's function and STP checks
  removed fails.

## Open

- Colourings that are not a tint of each other (`TIGER3` purple and
  `TIGERTIM` yellow) need one image per colouring, or a recolour by
  palette index (the race's `not_function` draws).
- MDEC stills and movies (`.BS`, `.STR`, MDEC ANMs) are not textures; the
  loader's `vram-write` identities for them are not supported.
