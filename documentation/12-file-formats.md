# Disc layout and file formats (RA33)

What is on the disc, how the game finds it, and the layout of each file
format. Every format was read from the game's loader in the matching
decomp and then checked against every file of that type on the disc.
`[code]` marks a field read from the loader, `[data]` one inferred from the
files only.

The read-only tool `recomp/tools/local/disc_files.py` does the same checks
and decodes the media (see Tool, at the end). Decoded files go under the
build tree and are never committed.

## The disc

One MODE2/2352 data track (ISO 9660, 518 files) and nine CD audio tracks
(tracks 2..10, the race music).

| Directory | Contents |
| --- | --- |
| root | `SYSTEM.CNF`, `SLUS_002.82` (the executable) |
| `OVRL` | `MENUS.BIN`, `RACE.BIN` (overlays) and `MENUS.SDA`, `RACE.SDA` (their small data) |
| `SPLASH` | 21 MDEC stills (`.BS`: loading screens, NOTRACK, LSMENUS), the 3 demo files (`.SCR`) |
| `M_STR` | 28 movies (`.STR`) |
| `M_PMD` | `MENUCUBE.PMD`, `TITLE.PAA`, `PALTITLE.PAA` |
| `M_BSA` | 11 MDEC animations (`.ANM`), `CC.BA`, `TC.BBA` |
| `M_ANM` | 18 sprite animations (`.ANM`), `MENUS.TX` |
| `FONT` | 12 fonts (`.TBL` + `.TIM`) |
| `SOUND`, `CH_VAB1`..`CH_VAB4` | sound banks (`.VH` + `.VB`) |
| `C_AZT`, `C_BOM`, `C_HFA`, `C_NIT`, `C_TIG`, `C_TOR` | the six player cars: `.CDF`, `.VB`, `.PMD`, `.ANM`, `.TIM` |
| `C_LA`, `C_HEL`, `C_NEO`, `C_CLO`, `C_ARE` | each world's computer cars: `.CDF`, `.PMD`, `.ANM`, `.TIM` |
| `C_SFX` | `CAR_EQ_1.TBL`, `CAR_EQ_2.TBL`, weapon models and sprites |
| `LA123`, `LA456`, `HELL123` .. `CLOUD456` | per three tracks: `T<n>.TK`, `T<n>.TX`, a loading still, sound banks |
| `ARENA123` | the Arena: `T1.TK`, `T1.TX`, `BG.TIM`, a still, sound banks |
| `MUSIC` | 9 `.WAV` entries that point at the CD audio tracks |

### How the game finds files

The game never reads the ISO 9660 directory. The executable carries its own
table `[code]`:

| Address | Content |
| --- | --- |
| `0x80049190` | 34 directory name pointers (index 0 = `""`, the root) |
| `0x80049218` | 35 `s16` bounds: directory k owns records `b[k]` .. `b[k+1] - 1` |
| `0x80049260` | 510 records of 24 bytes: `char name[16]`, `s32 lba`, `u32 size` |

`func_80023FF4(dir)` selects a directory (it returns the index and stores
it in `0x80093F58`; NULL deselects), `func_80023EE0` finds a name in it,
`func_800240DC(name)` loads a whole file into a new heap block and
`func_8002409C(name, dst)` into a given buffer. Both read through
`func_80024410` with libds (`DsPacket` ReadN, 5 retries, a 360-vblank
timeout, "CD timeout."). There is no cache.

Checked: 509 of the 510 records point at the same sector as the ISO
directory (`disc_files.py table`). The differences:

- `M_STR/INTRO.TXT` is in the table only (its sector is zero).
- The 24 movies with audio are listed with sizes counted in 2,336-byte
  sectors (the ISO counts 2,048); only the start sector is used to stream.
- `SLUS_002.82` (288,768 in the table, 282,624 on the disc) and
  `FONT/COPYFONT.TBL` (311 / 310) differ by a few bytes.
- The `MUSIC` entries are not in the table: the music is played as CD audio
  tracks by number (documentation/06-game-state-map.md, Race music).
- A dead path selects an `XA` directory that does not exist
  (`func_80020BC4`, no callers).

## Containers

### Pack

Used by `.TK`, `.TX`, `.PAA`, `.BA`, `.BBA`.

| Offset | Type | Meaning |
| --- | --- | --- |
| 0 | u32 | entry count `[code]` |
| 4 + 8i | u32 | entry i offset from the start `[code]` |
| 8 + 8i | u32 | entry i size `[data]` |

`func_80024110(pack, i)` returns `pack + (offset & ~3)`. Its bound test
accepts `i == count`, which reads the first data word as an offset `[code]`.
Checked on all 31 packs: entries follow the table, ascend, touch (0..3 pad
bytes) and the last one ends at the file's end.

### Overlays

`MENUS.BIN` (181,888 bytes) and `RACE.BIN` (172,568) are headerless images
loaded at `0x8005DE90`; `MENUS.SDA` / `RACE.SDA` are their small-data
blocks, loaded at `0x80054AA8` by `OverlayLoad` (`0x8001F8AC`). The SDA
holds strings such as the movie names and file suffixes.

## Tracks

### `T<n>.TK` (25)

Loaded by RACE `func_800805C0(world, track)` (name `<dir>T<n>.TK`) and kept
for the race. A pack of 8 chunks:

| Chunk | Content | Reader |
| --- | --- | --- |
| 0 | header (0x188 bytes), segments and tables, below | `func_800805C0` `[code]` |
| 1 | model pack (header +0x14 models) | `func_80019950` `[code]` |
| 2 | 8 bpp TIM, 3,248 bytes, the same in every track; use unknown | `func_8006F704` `[code]` |
| 3 | 8 bpp TIM, 52 x 52, at VRAM (960, 144), different per track (likely the track map) | `[code]` / `[data]` |
| 4..6 | font tables (glyphs already in VRAM), the same in every track | `func_80018714` `[code]` |
| 7 | sprite ANMs back to back, sized by the table in chunk 0 (may be empty) | `func_800214AC` `[code]` |

Chunk 0, in order `[code: the pointer walk in func_800805C0]`:

| Part | Size | Meaning |
| --- | --- | --- |
| header | 0x188 | +0 flags (bit 2: the Arena tables), +0x12 u16 segment count, +0x14 u16 model count, +0x20 the fog entries (06-game-state-map.md, Fog) |
| segments | count x 0x3C | 06-game-state-map.md, Track data |
| ranges | u32 n + n x 8 | `{u16 lo, u16 hi, s32 value}` per segment range |
| links | u32 n + n x 4 | `{s16, s16}` segment pairs |
| pickups | u32 n + n x 0x40 | pickup / trigger records |
| records | u32 n + n x 0x28 | byte +0xC cleared by `func_8007F758` |
| animated objects | u32 n + n x 0x10 | +4 kind, +8 id |
| visibility | 4 tables, each led by its length in words | 06-game-state-map.md, What is drawn |
| sprite packs | u32 n + n x 8 | `{runtime pointer, u32 size}` per pack in chunk 7 |
| Arena | if flags & 4: segments x 4, then u32 n + n x 0x48 | Arena only |
| tail | rest | records led by a u16 length |

Checked on all 25: chunk 0 walks exactly to its end; chunk 1's object
count equals header +0x14 (54..182); chunks 2 and 3 are exact TIMs; the
sprite-pack sizes sum to chunk 7. Most header fields and the segment-range
and record meanings are open.

### `T<n>.TX` (25)

Loaded by `func_800805C0` before the TK, uploaded to VRAM and freed `[code]`. Contents from `disc_files.py decode LA123/T1.TX` `[data]`:

| Entry | Content |
| --- | --- |
| 0 | sprite ANM, 7 TIMs: the pickup icons (the cash $ among them) |
| 1 | sprite ANM, 16..48 TIMs: track sprites (signs, scenery) |
| 2..4 | 4 bpp TIMs: the pause menu text, the armour gauge, a font |
| 5 | 8 bpp TIM, CLUT at (320, 511): the HUD (radar, NITRO / KILLS, digits, RANK / LAP, DEMO MODE) |

`M_ANM/MENUS.TX` (9 entries): 0 a model pack (13 menu panels), 1..6 MDEC
ANMs, 7..8 sprite ANMs (70 and 4 TIMs).

## Images and animations

### `.TIM` (44)

Standard Sony TIM (`u32 0x10`, `u32 flags`: bits 0..1 depth, bit 3 CLUT;
CLUT block and image block, each `u32 length, u16 x, y, w, h`). Checked
44 / 44 exact.

- 31 car skins: 8 bpp, 256 x 256.
- `ARENA123/BG.TIM`: 8 bpp.
- 12 fonts: 4 bpp. `func_80018650(name)` reads `FONT/<name>.TBL` and then the
  `.TIM` unless the table's flags have 0x800; `func_80018714` uploads it to
  x 0x3C0 at a running y, ignoring the TIM's own position `[code]`.

### `.ANM` (78): two formats, both starting `u16 0, u16 count`

Sprite ANM (67: every `C_*` file, 15 of `M_ANM`), loaded by
`func_800163A4` / `func_800214AC`, uploaded by `func_80016750`:

| Offset | Type | Meaning |
| --- | --- | --- |
| 2 | u16 | frame count `[code]` |
| 4 | s16 | current frame (-1 on the disc) |
| 0x10 | POLY_FT4 | working quad `[code]` |
| 0x38 | count x 12 | runtime pointers (TIM, pixels, CLUT), zero on the disc `[code]` |
| 0x38 + 12 x count | TIMs | each padded to 4 bytes `[code]` |

MDEC ANM (11: `M_BSA`, and inside `MENUS.TX`, `TC.BBA`, the PAA), loaded by
`func_80016440` / `func_8001649C`:

| Offset | Type | Meaning |
| --- | --- | --- |
| 2 | u16 | frame count `[code]` |
| 8 | u32 | VRAM position (x, y << 16) `[data]` |
| 0x34 | count x 12 | `{u32 w | h << 16, u32 size, runtime pointer}` `[code]` / `[data]` |
| then | BS frames | each `size` bytes |

Checked: 67 / 67 sprite ANMs end at their last TIM, 11 / 11 MDEC ANMs at
their last frame.

### `.BS` (46) and movie frames

Standard MDEC bitstream, version 2: `u16 code count, u16 0x3800, u16
qscale, u16 2` (46 / 46). `func_80022A40(name, flag)` loads a still and
decodes it full screen at VRAM (0x280, 0).

### `.STR` (28): movies

Standard MDEC STR, version 2. A video sector holds `u16 0x0160, u16 0x8001,
u16 chunk, u16 chunks per frame, u32 frame (from 1), u32 frame bytes, u16
width, u16 height`, then the BS data from +0x20. 24 movies interleave XA
ADPCM audio (stereo, 37.8 kHz, about one sector in eight; video submode
0x42, audio 0x64, file 1 channel 1) at 15 frames/s; 18 are 320 x 240 and
the 6 car introductions 160 x 112. The four `AFTRMTH` clips (80 x 112, the
results screen's panel) are plain Form 1 data without audio.

The player is in MENUS: `Menus_PlayMovie` (`0x8006ABA8`) takes the name
from the table at `0x800781F8` and the last frame from `0x80078268`, then
streams with libpress `StSetStream` and libds `DsRead2`.

| # | Movie | # | Movie | # | Movie | # | Movie |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | INTRPLAY | 7 | AVARENA | 14 | WIN1 | 21 | HFALCON |
| 1 | STARTUP | 8 | JACKWIN | 15 | WIN2 | 22 | TORMENT |
| 2 | INTRO | 9 | HIROWIN | 16 | LOSE | 23 | NITEMARE |
| 3 | AVLAWRLD | 10 | JACKLWIN | 17 | CREDITS | 24 | AFTRMTH1 |
| 4 | AVHELL | 11 | MOTORWIN | 18 | BOMBACK | 25 | AFTRMTH2 |
| 5 | AVTOKYO | 12 | THULAWIN | 19 | TIGER | 26 | AFTRMTH3 |
| 6 | AVCLOUD | 13 | JUNKWIN | 20 | AZTEK | 27 | AFTRMTH4 |

The ending (06-game-state-map.md, Game flow) plays 8 + driver (the
driver's win movie), 14 / 15 (WIN1, WIN2), 16 (LOSE) and 17 (CREDITS). The
table's last frame is the movie's own except AVCLOUD (649 for 639 frames)
and THULAWIN (571 for 511).

## Models and cars

### Model pack: `.PMD` (63), TK chunk 1, the CDF body, `MENUS.TX` 0, the PAA

Built by `func_80019950` into 0x18-byte objects, drawn by `func_8001AD28`.

| Offset | Type | Meaning |
| --- | --- | --- |
| 4 | u32 | end of the header (the first group) `[data]` |
| 8 | u32 | offset of a trailing block (object +0x10) `[code]` |
| 0xC | u32 | object count `[code]` |
| 0x10 | per object: u32 n, u32 offset[n] | primitive groups `[code]` |
| group | u32 | `flags << 16 | count` `[code]` |
| | if flags & 0x200: u32 m + m x 8 | vertex list `[code]` |
| | count x stride | stride `T1[flags & 15]` (+ `T2[flags & 7]` when flags & 0x40) `[code]` |

`T1 = 88, 112, 104, 136, 64, 80, 80, 104, 68, 84, 84, 108, 44, 52, 60, 76`,
`T2 = 4, 4, 12, 16, 4, 4, 12, 16` (main's stride tables). Checked: 62 of 63
PMDs tile exactly. `C_NIT/NITMIS2.PMD` does not (no flag 0x400, gaps, 248
spare bytes): probably an older version, not used.

### `.CDF` (36): car definitions

Read by `func_80017924` from the car loader `func_80016C64` `[code]`:

| Part | Meaning |
| --- | --- |
| u32 | flags (0x80: a sound section follows the model) |
| u32 | count for `func_80017C08` (0..4) |
| u32 n + n x 16, u32 n + n x 4 | records for `func_80017FB4` |
| char[20] | texture name (`BOMBACK.TIM`, `LANPC.ANM`; a world digit is patched in) |
| u32 size + model pack | the car's model |
| if flags & 0x80: char[20], u32 size, VAB header | the car's sound bank: the named `.VB` plus this header |
| tail | weapon block (kind words, 20-byte ANM / PMD names); not decoded |

Checked: all 36 models tile; the six player cars carry a `pBAV` header for
their `.VB` (which has no `.VH` file). `POD.CDF` has the computer cars'
layout.

## Sound

### `.VH` / `.VB` (65 / 71): VAB banks

Standard Sony VAB, version 7: `pBAV`, version, id, file size, program /
tone / sample counts at +0x12, 128 program records from +0x20, 16 tone
records of 32 bytes per program from +0x820, then 256 `u16` sample sizes
(divided by 8). The `.VB` is the samples back to back (Sony 4-bit ADPCM).
`func_8001FB0C(base, bank)` loads `base.VH` and `base.VB` and opens them
with libsnd (`func_80027B64`: SpuMalloc, then calls that look like
SsVabOpenHeadSticky, SsVabTransBody and SsVabTransCompleted by their
arguments; only SpuMalloc is a confirmed library match). Checked 65 / 65: the header size, the samples summing to the `.VB`
size, the file size and the tone count.

### Tables

- `FONT/*.TBL` (12): font descriptors, read by `func_80018650` /
  `func_80018714`: +0 u16 flags (0x800 no TIM, 0x400 semi-transparent),
  +0xC first and +0xD last character, +0x28 one `{u8 u, u8 v, u8 width}`
  per character. Checked 12 / 12.
- `C_SFX/CAR_EQ_1.TBL`, `CAR_EQ_2.TBL` (1,500 bytes): 30 records of 50
  bytes, loaded by `func_80016BB8`; RACE reads signed bytes at +0x30 and
  +0x31. File 2 is the versus (link, not cooperative) table. Fields open.

### Other containers

`TITLE.PAA` / `PALTITLE.PAA` (model pack, MDEC ANM, sprite ANM; PALTITLE
is unused), `CC.BA` (BS still, sprite ANM; the link-mode screen) and
`TC.BBA` (BS still, MDEC ANM, sprite ANM; TOTAL CHAOS) are packs.

## Open

- TK chunk 0: most header fields, the segment-range, record and tail
  meanings; what draws chunk 2.
- The model pack's words +0 and +4 and its trailing block.
- The CDF weapon tail and its two record lists; the CAR_EQ fields.
- How DsPacket mode 0xA0 reads 2,048-byte sectors (by LIBDS.H it selects
  the 2,340-byte size).

## Tool

```text
python recomp/tools/local/disc_files.py list [PATTERN] [--summary]
python recomp/tools/local/disc_files.py table        # the game's file table against the ISO
python recomp/tools/local/disc_files.py info LA123/T1.TK
python recomp/tools/local/disc_files.py check        # parse every file
python recomp/tools/local/disc_files.py extract C_BOM
python recomp/tools/local/disc_files.py decode FONT
```

It reads the prepared image under `recomp/disc/` (made by `build.py`) or
`--disc PATH`, never writes to it, and puts files under
`recomp/build/extract/` (`raw/` for copies, `decoded/` for media) unless
`--out` says otherwise. `decode` writes PNGs for TIMs, sprite ANMs and the
images in packs; WAVs for VAB samples (at 22,050 Hz: the bank's tone
records hold the real pitch) and for the CD audio tracks; and raw `.bs`
frames for stills and MDEC animations (MDEC decoding is not built in).
`check` on the USA disc: 518 files, 517 parse (`NITMIS2.PMD`, above).
Tests: `python recomp/tests/tools/test_disc_files.py` (synthetic data).
