#!/usr/bin/env python3
"""Tests for tools/local/disc_files.py on synthetic data (no disc needed).

  python recomp/tests/tools/test_disc_files.py
"""
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "local"))
import disc_files as df  # noqa: E402


def tim4(w=4, h=2, x=10, y=20) -> bytes:
    """A 4 bpp TIM with a 16-colour CLUT: colour 1 is pure red."""
    clut = [0] * 16
    clut[1] = 31
    clut_blk = struct.pack("<IHHHH", 12 + 32, 0, 480, 16, 1) + struct.pack("<16H", *clut)
    pix = bytes([0x10] * (w // 2 * h))           # nibbles 0, 1, 0, 1, ...
    img_blk = struct.pack("<IHHHH", 12 + len(pix), x, y, w // 4, h) + pix
    return struct.pack("<II", 0x10, 8) + clut_blk + img_blk


def pack(*parts: bytes) -> bytes:
    n = len(parts)
    pos, table, body = 4 + 8 * n, b"", b""
    for p in parts:
        table += struct.pack("<II", pos, len(p))
        pad = (-len(p)) % 4
        body += p + b"\0" * pad
        pos += len(p) + pad
    return struct.pack("<I", n) + table + body


class DiscFiles(unittest.TestCase):
    def test_pack_entries_and_bad_tables(self):
        b = pack(b"abcd", b"xyz", b"12345678")
        self.assertEqual([s for _, s in df.pack_entries(b)], [4, 3, 8])
        with self.assertRaises(ValueError):
            df.pack_entries(b + b"\0" * 8)            # bytes after the last entry
        with self.assertRaises(ValueError):
            df.pack_entries(struct.pack("<III", 1, 100, 4))

    def test_tim_decodes_through_the_clut(self):
        b = tim4()
        t = df.tim_parse(b)
        self.assertEqual((t["bpp"], t["width"], t["h"], t["x"], t["y"], t["end"]), (4, 4, 2, 10, 20, len(b)))
        rgba = df.tim_rgba(b, t)
        self.assertEqual(rgba[:4], b"\0\0\0\0")       # colour 0 (black) is transparent
        self.assertEqual(rgba[4:8], b"\xff\0\0\xff")  # colour 1: red

    def test_sprite_anm_lists_its_tims(self):
        tims = tim4() + tim4(8, 4)
        anm = struct.pack("<HHh", 0, 2, -1) + b"\0" * (0x38 - 6) + b"\0" * 24 + tims
        self.assertEqual([t["width"] for t in df.sprite_anm(anm)], [4, 8])
        self.assertEqual(df.anm_kind(anm), "sprite")

    def test_vab_header_and_vag(self):
        ps, vs = 1, 2
        vh = bytearray(0x820 + ps * 16 * 32 + 512)
        vh[:4] = b"pBAV"
        struct.pack_into("<III", vh, 4, 7, 0, len(vh) + 48)
        struct.pack_into("<HHH", vh, 0x12, ps, 1, vs)
        struct.pack_into("<3H", vh, 0x820 + ps * 512, 0, 2, 4)   # sizes >> 3: 16 and 32 bytes
        v = df.vab_header(bytes(vh))
        self.assertEqual((v["programs"], v["vags"], v["vag_sizes"], v["header_size"]), (1, 2, [16, 32], len(vh)))
        block = bytes([0x00, 0x00]) + bytes([0x77] * 14)          # shift 0, filter 0, nibble 7
        self.assertEqual(df.vag_decode(block)[:2], [7 << 12, 7 << 12])
        self.assertEqual(df.vag_decode(bytes([0, 7]) + b"\0" * 14), [])   # end block

    def test_png_and_wav_writers(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a" / "x.png"
            df.write_png(p, 2, 1, b"\xff\0\0\xff\0\xff\0\xff")
            data = p.read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            idat = data.index(b"IDAT")
            n = struct.unpack(">I", data[idat - 4:idat])[0]
            self.assertEqual(zlib.decompress(data[idat + 4:idat + 4 + n]), b"\0\xff\0\0\xff\0\xff\0\xff")
            w = Path(tmp) / "x.wav"
            df.write_wav(w, 22050, [1, -1])
            self.assertEqual(w.read_bytes()[-4:], struct.pack("<hh", 1, -1))


if __name__ == "__main__":
    unittest.main()
