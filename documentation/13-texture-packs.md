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
    link --> cfg["config.yaml Aliases"]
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
   limits it), then links.
3. `link` writes an `Aliases:` block into the pack's `config.yaml` (between
   marker comments; other lines are kept) that maps each replacement to the
   identity the loader matches, and lists files in `replacements/` that
   name no texture.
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
Draws with a computed palette keep the original artwork.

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

## Open

- Computed palettes: a replacement drawn in its base palette could be
  recoloured at draw time to the palette the game uploaded (the
  per-channel function above, from the base palette's colours to the
  drawn palette's). That is a change to the framework's OpenGL HD path.
- Colourings that are not a tint of each other (`TIGER3` purple and
  `TIGERTIM` yellow) need one image per colouring, or a recolour by
  palette index.
- MDEC stills and movies (`.BS`, `.STR`, MDEC ANMs) are not textures; the
  loader's `vram-write` identities for them are not supported.
