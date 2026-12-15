#!/usr/bin/env python3
"""Tests for tools/local/texture_pack.py and xxh3.py on synthetic data (no disc needed).

  python recomp/tests/tools/test_texture_pack.py
"""
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "local"))
import disc_files as df  # noqa: E402
import texture_pack as tp  # noqa: E402
from xxh3 import words_hash, xxh3_64  # noqa: E402


def tim(bpp=4, w=8, h=2, clut=None, pix=None) -> bytes:
    """A TIM: 4 bpp (16-colour CLUT), 8 bpp (256) or 16 bpp (no CLUT)."""
    n = {4: 16, 8: 256}.get(bpp, 0)
    words = w // {4: 4, 8: 2, 16: 1}[bpp]
    pix = pix if pix is not None else bytes((i * 37) & 255 for i in range(words * 2 * h))
    out = struct.pack("<II", 0x10, {4: 0, 8: 1, 16: 2}[bpp] | (8 if n else 0))
    if n:
        clut = clut or [0] + [(i * 1537) & 0x7FFF for i in range(1, n)]
        out += struct.pack("<IHHHH", 12 + 2 * n, 0, 480, n, 1) + struct.pack(f"<{n}H", *clut)
    return out + struct.pack("<IHHHH", 12 + len(pix), 64, 0, words, h) + pix


def anm(*tims: bytes) -> bytes:
    return struct.pack("<HHh", 0, len(tims), -1) + b"\0" * (0x38 - 6) + b"\0" * (12 * len(tims)) + b"".join(tims)


def png_filtered(w: int, h: int, rgba: bytes, ftype: int) -> bytes:
    """An RGBA PNG whose every row uses PNG filter `ftype` (1 sub .. 4 Paeth)."""
    rows, prev = b"", bytes(w * 4)
    for y in range(h):
        line = rgba[y * w * 4:(y + 1) * w * 4]
        out = bytearray()
        for i, v in enumerate(line):
            a = line[i - 4] if i >= 4 else 0
            b, c = prev[i], prev[i - 4] if i >= 4 else 0
            if ftype == 1:
                pred = a
            elif ftype == 2:
                pred = b
            elif ftype == 3:
                pred = (a + b) >> 1
            else:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pred = a if pa <= pb and pa <= pc else b if pb <= pc else c
            out.append((v - pred) & 255)
        rows += bytes([ftype]) + out
        prev = line

    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class Hash(unittest.TestCase):
    def test_format_document_vectors(self):
        # recomp/psxrecomp/docs/DUCKSTATION_TEXTURE_FORMAT.md, "Independent validation"
        for count, want in ((0, "2D06800538D394C2"), (4, "3631D2A04EC85311"), (8, "000CA76CB9B329DC"),
                            (16, "9CBCDEA9305D7528"), (256, "0005D0B83A005F4E"), (8192, "C68A00DCCA652920")):
            words = struct.pack(f"<{count}H", *(((i * 7919) ^ 0xA51C) & 0xFFFF for i in range(count)))
            self.assertEqual(words_hash(words), want, count)

    def test_every_length_path(self):
        # 1..3, 4..8, 9..16, 17..128, 129..240, one block and several (xxHash 3.6 native wheel)
        for n, want in ((1, 0xC44BDFF4074EECDB), (3, 0x3698B80191E625F9), (5, 0x3E2847637B2924D1),
                        (12, 0xEB6097C8C38B66CD), (100, 0x10C6F5EFF4F45481), (200, 0xC56A3BC977E096FB),
                        (241, 0x18773C512B008A63), (1025, 0x7775793E9AE60F68), (2048, 0xAE9FE389B636A6C4)):
            self.assertEqual(xxh3_64(bytes(i * 31 & 255 for i in range(n))), want, n)


class Textures(unittest.TestCase):
    def test_identity_names_what_the_loader_matches(self):
        b = tim(4, 8, 2)
        t = df.tim_parse(b)
        tex = tp.Texture("FONT/X.TIM", t, tp.pixel_words(b, t), tp.palette_words(t))
        pal = words_hash(tp.palette_words(t))
        self.assertEqual(tex.identity(), f"texupload-P4-{tex.source}-{pal}-2x2-0-0-8x2-P0-15")
        self.assertEqual(tex.source, words_hash(b[-8:]))     # the image block's 4 words
        b16 = tim(16, 3, 2)
        t16 = df.tim_parse(b16)
        tex16 = tp.Texture("A/B.TIM", t16, tp.pixel_words(b16, t16), b"")
        self.assertEqual(tex16.identity(), f"texupload-C16-{tex16.source}-3x2-0-0-3x2")
        parsed = tp.parse_dump(tex.identity())
        self.assertEqual((parsed["lo"], parsed["hi"], parsed["w"]), (0, 15, 8))

    def test_image_names_follow_the_disc(self):
        self.assertEqual(tp.image_name("C_TIG/TIGER3.TIM"), "C_TIG/TIGER3.png")
        self.assertEqual(tp.image_name("LA123/T1.TX/1/07"), "LA123/T1.TX/1/07.png")
        self.assertEqual(tp.image_name("M_ANM/MENUS.TX/7/66"), "M_ANM/MENUS.TX/7/66.png")

    def test_pack_entry_with_sprite_anms_back_to_back(self):
        a, b = anm(tim(4, 8, 2), tim(8, 4, 2)), anm(tim(4, 16, 4))
        self.assertEqual([t["width"] for t in tp._tims_in(a + b)], [8, 4, 16])
        self.assertEqual(len(tp._tims_in(tim(8, 4, 2))), 1)
        with self.assertRaises(ValueError):
            tp._tims_in(b"\1\0\0\0" + b"\0" * 60)

    def test_rgba_uses_the_palette_and_colour_zero_is_clear(self):
        clut = [0, 31] + [0x7FFF] * 14
        b = tim(4, 4, 1, clut=clut, pix=bytes([0x10, 0x02]))   # indices 0, 1, 2, 0
        t = df.tim_parse(b)
        px = tp.rgba(t, tp.pixel_words(b, t), tp.palette_words(t))
        self.assertEqual([px[i:i + 4] for i in range(0, 16, 4)],
                         [b"\0\0\0\0", b"\xff\0\0\xff", b"\xff\xff\xff\xff", b"\0\0\0\0"])

    def test_read_png_undoes_every_filter(self):
        w, h = 5, 3
        rgba = bytes((i * 53 + 7) & 255 for i in range(w * h * 4))
        with tempfile.TemporaryDirectory() as tmp:
            for f in (1, 2, 3, 4):
                p = Path(tmp) / f"f{f}.png"
                p.write_bytes(png_filtered(w, h, rgba, f))
                self.assertEqual(tp.read_png(p), (w, h, rgba), f)
            p = Path(tmp) / "plain.png"
            df.write_png(p, w, h, rgba)
            self.assertEqual(tp.read_png(p), (w, h, rgba))

    def test_per_channel_function(self):
        base = struct.pack("<4H", 0, 1 | 2 << 5 | 3 << 10, 1 | 4 << 5 | 3 << 10, 5)
        self.assertTrue(tp.per_channel_function(base, {1: (9, 9, 9), 2: (9, 7, 9)}))
        self.assertFalse(tp.per_channel_function(base, {1: (9, 9, 9), 2: (8, 7, 9)}))  # red 1 -> 9 and 8


class Dumps(unittest.TestCase):
    def setUp(self):
        self.own = [0] + [(i * 1537) & 0x7FFF for i in range(1, 16)]
        self.other = [0] + [(i * 991 + 5) & 0x7FFF for i in range(1, 16)]
        self.pix = bytes(range(8))                             # indices 0..15 over 4 x 4
        b1, b2 = tim(4, 4, 4, self.own, self.pix), tim(4, 4, 4, self.other, self.pix)
        t1, t2 = df.tim_parse(b1), df.tim_parse(b2)
        tex = tp.Texture("C_X/A.TIM", t1, tp.pixel_words(b1, t1), tp.palette_words(t1))
        tex.also.append("C_X/B.TIM")
        self.tex = tex
        self.palettes = [("C_X/A.TIM", tp.palette_words(t1)), ("C_X/B.TIM", tp.palette_words(t2))]

    def dump(self, d: Path, clut: list[int], tint=None):
        pal = struct.pack("<16H", *clut)
        name = self.tex.identity(pal)
        cols = [list(tp.colour(c)) for c in clut]
        if tint:
            cols = [[min(255, v + tint) if i < 3 and c[3] else v for i, v in enumerate(c)] for c in cols]
        rgba = b"".join(bytes(cols[i]) for i in tp.indices(self.tex.t, self.tex.pix))
        df.write_png(d / ((name if not tint else name.replace(words_hash(pal), "0" * 16)) + ".png"),
                     4, 4, rgba)

    def test_base_palette_from_another_file_renames_the_texture(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            self.dump(d, self.other)                           # exact: B's palette
            self.dump(d, self.other, tint=40)                  # B's palette, brightened
            stats = tp.choose_palettes([self.tex], self.palettes, d)
        self.assertEqual(self.tex.name, "C_X/B.TIM")
        self.assertEqual(self.tex.also, ["C_X/A.TIM"])
        self.assertEqual(dict(self.tex.seen), {"exact": 1, "tinted": 1})
        self.assertEqual(stats["textures drawn with another file's palette"], 1)
        self.assertIn(words_hash(struct.pack("<16H", *self.other)), self.tex.identity())

    def test_no_dumps_keeps_the_own_palette(self):
        with tempfile.TemporaryDirectory() as tmp:
            stats = tp.choose_palettes([self.tex], self.palettes, Path(tmp) / "none")
        self.assertFalse(stats)
        self.assertEqual(self.tex.base_from, "C_X/A.TIM")


class Enhance(unittest.TestCase):
    def test_empty_upscale_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig, out = Path(tmp) / "o.png", Path(tmp) / "u.png"
            df.write_png(orig, 2, 1, bytes([10, 20, 30, 255, 0, 0, 0, 0]))
            df.write_png(out, 8, 4, bytes(8 * 4 * 4))                     # all transparent
            self.assertIn("transparent", tp.coverage_problem(orig, out))
            df.write_png(out, 8, 4, bytes([9, 9, 9, 255]) * 32)          # covers it
            self.assertIsNone(tp.coverage_problem(orig, out))
            half = (bytes([9, 9, 9, 255]) * 4 + bytes(4 * 4)) * 4         # left half opaque
            df.write_png(out, 8, 4, half)
            self.assertIsNone(tp.coverage_problem(orig, out))           # the opaque texel's area
            df.write_png(out, 8, 4, bytes([200, 220, 240, 255]) * 32)    # covered, wrong colour
            self.assertIn("colours", tp.coverage_problem(orig, out))
            half = bytes([9, 9, 9, 255]) * 16 + bytes(16 * 4)              # top half only
            df.write_png(out, 8, 4, half)
            self.assertIsNone(tp.coverage_problem(orig, out))           # block mean alpha 128


class Link(unittest.TestCase):
    def test_palette_words_are_the_hashed_words(self):
        pal = struct.pack("<4H", 0x0000, 0x7FFF, 0x8001, 0x03E0)
        self.assertEqual(tp.palette_hex(pal), "00007FFF800103E0")
        words = bytes.fromhex(tp.palette_hex(pal))
        # big-endian hex digits back to the little-endian words the hash reads
        self.assertEqual(tp.words_hash(b"".join(words[i:i + 2][::-1] for i in range(0, len(words), 2))),
                         tp.words_hash(pal))

    def test_config_keeps_user_lines_and_replaces_the_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp)
            (pack / "replacements" / "FONT").mkdir(parents=True)
            pal = {"hash": "00000000000000AA", "words": "0000" * 16}
            index = [{"image": "FONT/A.png", "identity": "texupload-P4-1-2-3", "palette": pal},
                     {"image": "FONT/B.png", "identity": "texupload-P4-4-5-6",
                      "palette": {"hash": "00000000000000BB", "words": "1111" * 16}}]
            (pack / "replacements" / "FONT" / "A.webp").write_bytes(b"x")
            (pack / "replacements" / "FONT" / "typo.png").write_bytes(b"x")
            (pack / "config.yaml").write_text("ReplacementScaleLinearFilter: true\n", encoding="utf-8")
            lines, palettes, stray = tp.aliases(pack, index)
            self.assertEqual(lines, ['  texupload-P4-1-2-3: "FONT/A.webp"'])
            self.assertEqual(palettes, ['  00000000000000AA: "' + "0000" * 16 + '"'])  # replaced ones only
            self.assertEqual(stray, ["FONT/typo.png"])
            tp.write_config(pack, lines, palettes)
            tp.write_config(pack, lines, palettes)             # idempotent
            text = (pack / "config.yaml").read_text(encoding="utf-8")
            self.assertEqual(text, "ReplacementScaleLinearFilter: true\n\n" + tp.BEGIN + "\nAliases:\n"
                             + lines[0] + "\nPalettes:\n" + palettes[0] + "\n" + tp.END + "\n")
            tp.write_config(pack, [])
            self.assertEqual((pack / "config.yaml").read_text(encoding="utf-8"),
                             "ReplacementScaleLinearFilter: true\n")
            (pack / "config.yaml").unlink()
            tp.write_config(pack, [])                          # nothing to keep: no file
            self.assertFalse((pack / "config.yaml").exists())


if __name__ == "__main__":
    unittest.main()
