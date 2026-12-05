#!/usr/bin/env python3
"""Read-only disc file tool (RA33): list, identify and decode the game's files.

Reads the player's own disc image (default: the prepared image under
recomp/disc/, made by build.py; or --disc PATH to a .img / .bin / .cue). It
never writes to the image. Extracted and decoded media go under the build
tree (default recomp/build/extract/) and are never committed.

  python recomp/tools/local/disc_files.py list                 # every file, LBA, size, format
  python recomp/tools/local/disc_files.py list --summary       # counts by directory and format
  python recomp/tools/local/disc_files.py info LA123/T1.TK     # parse one file and print its structure
  python recomp/tools/local/disc_files.py check                # parse every file of each known format
  python recomp/tools/local/disc_files.py extract SPLASH       # raw copies of the matching files
  python recomp/tools/local/disc_files.py decode FONT          # decoded media (PNG, WAV) of the matching files

documentation/12-file-formats.md describes the formats.
"""
from __future__ import annotations

import argparse
import glob
import os
import struct
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECOMP = HERE.parents[1]
BUILD = Path(os.environ.get("RA_BUILD_DIR", RECOMP / "build"))
RAW = 2352


# ---- disc access ------------------------------------------------------------
@dataclass
class Entry:
    path: str
    lba: int
    size: int


class Disc:
    """A MODE2/2352 image: Form 1 user data at offset 24 of each sector."""

    def __init__(self, path: Path):
        if path.suffix.lower() == ".cue":
            text = path.read_text(encoding="utf-8", errors="replace")
            name = next((ln.split('"')[1] for ln in text.splitlines()
                         if ln.strip().upper().startswith("FILE") and '"' in ln), None)
            if not name:
                raise SystemExit(f"{path}: no FILE line")
            path = path.parent / name
        self.path = path
        self.f = open(path, "rb")
        self.files = self._walk()

    def raw_sector(self, lba: int) -> bytes:
        self.f.seek(lba * RAW)
        return self.f.read(RAW)

    def sector(self, lba: int) -> bytes:
        return self.raw_sector(lba)[24:24 + 2048]

    def read(self, lba: int, size: int) -> bytes:
        out = b"".join(self.sector(lba + i) for i in range((size + 2047) // 2048))
        return out[:size]

    def data(self, e: Entry) -> bytes:
        return self.read(e.lba, e.size)

    def _walk(self) -> list[Entry]:
        pvd = self.sector(16)
        if pvd[1:6] != b"CD001":
            raise SystemExit(f"{self.path}: not an ISO 9660 image")
        root = pvd[156:156 + 34]
        out: list[Entry] = []

        def walk(lba: int, size: int, prefix: str) -> None:
            data = self.read(lba, size)
            pos = 0
            while pos < len(data):
                n = data[pos]
                if n == 0:
                    pos = (pos // 2048 + 1) * 2048
                    continue
                rec = data[pos:pos + n]
                elba, esz = struct.unpack_from("<I", rec, 2)[0], struct.unpack_from("<I", rec, 10)[0]
                flags, name = rec[25], rec[33:33 + rec[32]]
                if name not in (b"\x00", b"\x01"):
                    nm = name.decode("ascii", "replace").split(";")[0]
                    if flags & 2:
                        walk(elba, esz, prefix + nm + "/")
                    else:
                        out.append(Entry(prefix + nm, elba, esz))
                pos += n

        walk(struct.unpack_from("<I", root, 2)[0], struct.unpack_from("<I", root, 10)[0], "")
        return out

    def find(self, pattern: str) -> list[Entry]:
        p = pattern.upper().strip("/")
        exact = [e for e in self.files if e.path.upper() == p]
        if exact:
            return exact
        return [e for e in self.files if e.path.upper().startswith(p + "/") or p in e.path.upper()]


def default_disc() -> Path:
    hits = sorted(glob.glob(str(RECOMP / "disc" / "*.img"))) + sorted(glob.glob(str(RECOMP / "disc" / "*.bin")))
    if not hits:
        raise SystemExit("no prepared disc under recomp/disc (run build.py first) - pass --disc")
    return Path(hits[0])


# ---- small writers ----------------------------------------------------------
def write_png(path: Path, w: int, h: int, rgba: bytes) -> None:
    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
    rows = b"".join(b"\x00" + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


def write_wav(path: Path, rate: int, samples: list[int], channels: int = 1) -> None:
    pcm = struct.pack(f"<{len(samples)}h", *samples)
    hdr = (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt "
           + struct.pack("<IHHIIHH", 16, 1, channels, rate, rate * 2 * channels, 2 * channels, 16)
           + b"data" + struct.pack("<I", len(pcm)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(hdr + pcm)


def rgb555(c: int, stp_black_clear: bool = True) -> tuple[int, int, int, int]:
    r, g, b = (c & 31) << 3, ((c >> 5) & 31) << 3, ((c >> 10) & 31) << 3
    a = 0 if (c == 0 and stp_black_clear) else 255
    return r | r >> 5, g | g >> 5, b | b >> 5, a


# ---- the game's own file table (in the EXE) ----------------------------------
EXE_BASE, EXE_HDR = 0x80010000, 0x800
DIR_NAMES, DIR_BOUNDS, FILE_RECS, NDIRS = 0x80049190, 0x80049218, 0x80049260, 34


def file_table(disc: Disc) -> list[dict]:
    """The 510 records the game reads instead of the ISO directory."""
    exe = disc.data(disc.find("SLUS_002.82")[0])

    def at(a: int) -> int:
        return a - EXE_BASE + EXE_HDR

    def cstr(a: int) -> str:
        o = at(a)
        return exe[o:exe.index(0, o)].decode("ascii", "replace")

    names = [cstr(struct.unpack_from("<I", exe, at(DIR_NAMES) + 4 * i)[0]) for i in range(NDIRS)]
    bounds = struct.unpack_from(f"<{NDIRS + 1}h", exe, at(DIR_BOUNDS))
    out = []
    for k in range(NDIRS):
        for r in range(bounds[k], bounds[k + 1]):
            o = at(FILE_RECS) + 24 * r
            name = exe[o:o + 16].split(b"\0")[0].decode("ascii", "replace")
            lba, size = struct.unpack_from("<iI", exe, o + 16)
            out.append({"dir": names[k], "name": name, "lba": lba, "size": size})
    return out


# ---- containers --------------------------------------------------------------
def pack_entries(b: bytes) -> list[tuple[int, int]]:
    """Pack container (TK, TX, PAA, BA, BBA): u32 count, then (offset, size)."""
    if len(b) < 4:
        raise ValueError("too short")
    n = struct.unpack_from("<I", b, 0)[0]
    if n == 0 or 4 + 8 * n > len(b) or n > 64:
        raise ValueError(f"bad entry count {n}")
    ents = [struct.unpack_from("<II", b, 4 + 8 * i) for i in range(n)]
    pos = 4 + 8 * n
    for i, (off, size) in enumerate(ents):
        if off < pos or off - pos > 3 or off + size > len(b):
            raise ValueError(f"entry {i} at 0x{off:X}+0x{size:X} does not follow 0x{pos:X}")
        pos = off + size
    if len(b) - pos > 3:
        raise ValueError(f"{len(b) - pos} bytes after the last entry")
    return ents


# ---- TIM ---------------------------------------------------------------------
def tim_parse(b: bytes, off: int = 0) -> dict:
    magic, flags = struct.unpack_from("<II", b, off)
    if magic != 0x10 or (flags & ~0xB):
        raise ValueError(f"not a TIM (0x{magic:X}, 0x{flags:X})")
    t = {"bpp": (4, 8, 16, 24)[flags & 3], "clut": None, "off": off}
    pos = off + 8
    if flags & 8:
        ln, x, y, w, h = struct.unpack_from("<IHHHH", b, pos)
        t["clut"] = {"x": x, "y": y, "w": w, "h": h,
                     "colours": list(struct.unpack_from(f"<{w * h}H", b, pos + 12))}
        pos += ln
    ln, x, y, w, h = struct.unpack_from("<IHHHH", b, pos)
    t.update(x=x, y=y, w_half=w, h=h, pix_off=pos + 12, end=pos + ln)
    t["width"] = {4: w * 4, 8: w * 2, 16: w, 24: w * 2 // 3}[t["bpp"]]
    if t["end"] > len(b):
        raise ValueError("TIM runs past the end")
    return t


def tim_rgba(b: bytes, t: dict, palette: int = 0) -> bytes:
    w, h, p = t["width"], t["h"], t["pix_off"]
    out = bytearray()
    cl = t["clut"]["colours"] if t["clut"] else None
    if t["bpp"] in (4, 8) and cl:
        n = 16 if t["bpp"] == 4 else 256
        cl = cl[palette * n:(palette + 1) * n] or cl[:n]
        pal = [rgb555(c) for c in cl] + [(0, 0, 0, 0)] * (n - len(cl))
    for y in range(h):
        row = b[p + y * t["w_half"] * 2:p + (y + 1) * t["w_half"] * 2]
        if t["bpp"] == 4:
            for byte in row:
                for v in (byte & 15, byte >> 4):
                    out += bytes(pal[v]) if cl else bytes((v * 17,) * 3 + (255,))
        elif t["bpp"] == 8:
            for v in row:
                out += bytes(pal[v]) if cl else bytes((v, v, v, 255))
        elif t["bpp"] == 16:
            for i in range(0, len(row), 2):
                out += bytes(rgb555(row[i] | row[i + 1] << 8))
        else:
            for i in range(0, w * 3, 3):
                out += bytes(row[i:i + 3]) + b"\xff"
    return bytes(out[:w * h * 4])


def sprite_anm(b: bytes) -> list[dict]:
    """Sprite ANM: u16 0, u16 count, ..., count x 12 runtime words at 0x38, then TIMs."""
    z, n = struct.unpack_from("<HH", b, 0)
    if z != 0 or n == 0 or 0x38 + 12 * n > len(b):
        raise ValueError("not a sprite ANM")
    pos, tims = 0x38 + 12 * n, []
    for _ in range(n):
        t = tim_parse(b, pos)
        tims.append(t)
        pos = (t["end"] + 3) & ~3
    if len(b) - pos > 3:
        raise ValueError(f"{len(b) - pos} bytes after the last TIM")
    return tims


def chunk_anm(b: bytes) -> list[tuple[int, int, int]]:
    """Chunk ANM: u16 0, u16 count, ..., count x {u32 w | h << 16, u32 size, u32 ptr} at 0x34, then BS frames."""
    z, n = struct.unpack_from("<HH", b, 0)
    if z != 0 or n == 0 or 0x34 + 12 * n > len(b):
        raise ValueError("not a chunk ANM")
    pos, out = 0x34 + 12 * n, []
    for i in range(n):
        wh, size, _ = struct.unpack_from("<III", b, 0x34 + 12 * i)
        if pos + size > len(b) or struct.unpack_from("<H", b, pos + 2)[0] != 0x3800:
            raise ValueError(f"frame {i} is not a BS frame")
        out.append((wh & 0xFFFF, wh >> 16, pos))
        pos += size
    if len(b) - pos > 3:
        raise ValueError(f"{len(b) - pos} bytes after the last frame")
    return out


def anm_kind(b: bytes) -> str:
    for kind, fn in (("sprite", sprite_anm), ("chunk", chunk_anm)):
        try:
            fn(b)
            return kind
        except (ValueError, struct.error):
            pass
    raise ValueError("neither a sprite nor a chunk ANM")


# ---- models ------------------------------------------------------------------
STRIDE1 = (88, 112, 104, 136, 64, 80, 80, 104, 68, 84, 84, 108, 44, 52, 60, 76)
STRIDE2 = (4, 4, 12, 16, 4, 4, 12, 16)


def model_pack(b: bytes) -> dict:
    """Model pack (PMD, TK chunk 1, CDF body, MENUS.TX 0, PAA 0)."""
    hdr_end, tail, nobj = struct.unpack_from("<III", b, 4)
    pos, groups, prims = 0x10, 0, 0
    starts = []
    for _ in range(nobj):
        n = struct.unpack_from("<I", b, pos)[0]
        starts += struct.unpack_from(f"<{n}I", b, pos + 4)
        pos += 4 + 4 * n
    covered = 0
    for g in starts:
        word = struct.unpack_from("<I", b, g)[0]
        flags, count = word >> 16, word & 0xFFFF
        p = g + 4
        if flags & 0x200:
            p += 4 + 8 * struct.unpack_from("<I", b, p)[0]
        stride = STRIDE1[flags & 15] + (STRIDE2[flags & 7] if flags & 0x40 else 0)
        covered += p + count * stride - g
        groups += 1
        prims += count
    return {"objects": nobj, "groups": groups, "primitives": prims, "header_end": hdr_end,
            "tail": tail, "group_bytes": covered}


# ---- sound -------------------------------------------------------------------
def vab_header(vh: bytes) -> dict:
    if vh[:4] != b"pBAV":
        raise ValueError("no pBAV magic")
    ver, vab_id, fsize = struct.unpack_from("<III", vh, 4)
    ps, ts, vs = struct.unpack_from("<HHH", vh, 0x12)
    sizes_off = 0x820 + ps * 16 * 32
    sizes = [s << 3 for s in struct.unpack_from("<256H", vh, sizes_off)]
    return {"version": ver, "fsize": fsize, "programs": ps, "tones": ts, "vags": vs,
            "vag_sizes": sizes[1:vs + 1], "header_size": sizes_off + 512}


VAG_FILTERS = ((0, 0), (60, 0), (115, -52), (98, -55), (122, -60))


def vag_decode(data: bytes) -> list[int]:
    out, s1, s2 = [], 0, 0
    for blk in range(0, len(data) - 15, 16):
        sh, flt = data[blk] & 15, min(data[blk] >> 4, 4)
        if data[blk + 1] == 7:                 # end marker block
            break
        f0, f1 = VAG_FILTERS[flt]
        for byte in data[blk + 2:blk + 16]:
            for nib in (byte & 15, byte >> 4):
                v = (nib << 12) - (0x10000 if nib & 8 else 0)
                s = (v >> sh) + (s1 * f0 + s2 * f1 + 32) // 64
                s = max(-32768, min(32767, s))
                out.append(s)
                s2, s1 = s1, s
    return out


def cdf_parse(b: bytes) -> dict:
    """Car definition: flags, counts, a texture name, a model pack, an optional VAB header."""
    flags, n0, n1 = struct.unpack_from("<III", b, 0)
    pos = 12 + 16 * n1
    n2 = struct.unpack_from("<I", b, pos)[0]
    pos += 4 + 4 * n2
    tex = b[pos:pos + 20].split(b"\0")[0].decode("ascii", "replace")
    pos += 20
    msize = struct.unpack_from("<I", b, pos)[0]
    model = model_pack(b[pos + 4:pos + 4 + msize])
    pos += 4 + msize
    out = {"flags": flags, "count": n0, "records16": n1, "records4": n2, "texture": tex, "model": model}
    if flags & 0x80:
        out["vb"] = b[pos:pos + 20].split(b"\0")[0].decode("ascii", "replace")
        hsize = struct.unpack_from("<I", b, pos + 20)[0]
        out["vab"] = vab_header(b[pos + 24:pos + 24 + hsize])
        pos += 24 + hsize
    out["tail"] = len(b) - pos
    return out


def font_tbl(b: bytes) -> dict:
    flags = struct.unpack_from("<H", b, 0)[0]
    first, last = b[0xC], b[0xD]
    n = last - first + 1
    if len(b) - (0x28 + 3 * n) not in (0, 1):
        raise ValueError(f"size {len(b)} does not fit {n} glyphs")
    return {"flags": flags, "first": first, "last": last, "glyphs": n}


# ---- video -------------------------------------------------------------------
def str_scan(disc: Disc, e: Entry) -> dict:
    """MDEC STR: video sectors (0x0160 / 0x8001 header) and XA audio sectors."""
    frames, w, h, audio, video = 0, 0, 0, 0, 0
    nsec = (e.size + 2047) // 2048
    for i in range(nsec):
        raw = disc.raw_sector(e.lba + i)
        sub = raw[16:20]
        if sub[2] & 0x04:                    # audio
            audio += 1
            continue
        d = raw[24:24 + 32]
        if struct.unpack_from("<HH", d, 0) == (0x0160, 0x8001):
            video += 1
            frames = max(frames, struct.unpack_from("<I", d, 8)[0])
            w, h = struct.unpack_from("<HH", d, 0x10)
        if sub[2] & 0x80 and video:
            break
    return {"frames": frames, "width": w, "height": h, "video_sectors": video, "audio_sectors": audio}


def bs_header(b: bytes, off: int = 0) -> dict:
    n, magic, q, ver = struct.unpack_from("<HHHH", b, off)
    if magic != 0x3800 or ver not in (2, 3):
        raise ValueError("not a BS v2 / v3 frame")
    return {"codes": n, "qscale": q, "version": ver}


# ---- identification ----------------------------------------------------------
def ext_of(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[-1].upper() if "." in name else ""


def summary(disc: Disc, e: Entry, b: bytes | None = None) -> str:
    """One-line structural summary; raises ValueError when the file does not parse."""
    x = ext_of(e.path)
    if x == "WAV" and e.path.upper().startswith("MUSIC/"):
        return f"CD-DA audio track, {e.size // 2048 * 2352 / 176400:.1f} s"
    if x == "STR":
        s = str_scan(disc, e)
        return (f"MDEC STR {s['width']}x{s['height']}, {s['frames']} frames, "
                f"{'XA audio' if s['audio_sectors'] else 'no audio'}")
    b = b if b is not None else disc.data(e)
    if x in ("TK", "TX", "PAA", "BA", "BBA"):
        ents = pack_entries(b)
        if x == "TK":
            nseg, nmod = struct.unpack_from("<HH", b, ents[0][0] + 0x12)
            return f"track pack, {len(ents)} chunks, {nseg} segments, {nmod} models"
        return f"pack, {len(ents)} entries"
    if x == "TIM":
        t = tim_parse(b)
        return f"TIM {t['bpp']} bpp {t['width']}x{t['h']} at VRAM ({t['x']},{t['y']})"
    if x == "ANM":
        kind = anm_kind(b)
        n = len(sprite_anm(b)) if kind == "sprite" else len(chunk_anm(b))
        return f"{kind} ANM, {n} {'TIMs' if kind == 'sprite' else 'BS frames'}"
    if x == "PMD":
        m = model_pack(b)
        exact = m["header_end"] + m["group_bytes"] == len(b)
        return f"model pack, {m['objects']} objects, {m['primitives']} primitives{'' if exact else ' (does not tile)'}"
    if x == "CDF":
        c = cdf_parse(b)
        return (f"car definition, texture {c['texture']}, {c['model']['objects']} objects"
                + (f", sound {c['vb']} ({c['vab']['vags']} samples)" if "vab" in c else ""))
    if x == "VH":
        v = vab_header(b)
        return f"VAB header v{v['version']}, {v['programs']} programs, {v['tones']} tones, {v['vags']} samples"
    if x == "VB":
        return f"VAB sample body, {len(b)} bytes"
    if x == "BS":
        h = bs_header(b)
        return f"MDEC still (BS v{h['version']}, qscale {h['qscale']})"
    if x == "TBL" and e.path.upper().startswith("FONT/"):
        f = font_tbl(b)
        return f"font table, glyphs {f['first']}..{f['last']}, flags 0x{f['flags']:X}"
    if x == "TBL":
        return f"car equipment table, {len(b) // 50} x 50-byte records"
    if x == "BIN" and e.path.upper().startswith("OVRL/"):
        return "overlay image, loads at 0x8005DE90"
    if x == "SDA":
        return "overlay small data, loads at 0x80054AA8"
    if x == "SCR":
        return "demo file (demo_scr.py)"
    return "-"


def check_file(disc: Disc, e: Entry) -> str | None:
    """Deeper checks per format; returns an error string or None."""
    x = ext_of(e.path)
    try:
        if x in ("STR", "WAV", "SCR", "CNF", "82", "BIN", "SDA"):
            summary(disc, e)
            return None
        b = disc.data(e)
        summary(disc, e, b)
        if x == "VH":
            v = vab_header(b)
            vb = disc.find(e.path[:-2] + "VB")
            if len(b) != v["header_size"]:
                return f"header is {len(b)} bytes, expected {v['header_size']}"
            if vb and sum(v["vag_sizes"]) != vb[0].size:
                return f"samples sum to {sum(v['vag_sizes'])}, VB is {vb[0].size}"
        if x == "PMD":
            m = model_pack(b)
            if m["header_end"] + m["group_bytes"] != len(b):
                return "groups do not tile the file"
        if x == "TX":
            for i, (off, size) in enumerate(pack_entries(b)):
                part = b[off:off + size]
                if struct.unpack_from("<I", part, 0)[0] == 0x10:
                    tim_parse(part)
                elif e.path.upper().endswith("MENUS.TX") and i == 0:
                    model_pack(part)
                else:
                    anm_kind(part)
        if x == "TK":
            ents = pack_entries(b)
            for c in (2, 3):
                tim_parse(b[ents[c][0]:ents[c][0] + ents[c][1]])
        if x == "TIM":
            if tim_parse(b)["end"] != len(b):
                return "TIM shorter than the file"
    except (ValueError, struct.error, IndexError) as ex:
        return str(ex)
    return None


# ---- decoding ----------------------------------------------------------------
def out_name(out: Path, e: Entry, suffix: str) -> Path:
    return out / (e.path.replace("/", os.sep) + suffix)


def decode_tim(b: bytes, t: dict, path: Path) -> None:
    write_png(path, t["width"], t["h"], tim_rgba(b, t))


def decode_entry(disc: Disc, e: Entry, out: Path) -> list[Path]:
    x = ext_of(e.path)
    made: list[Path] = []
    if x == "WAV" and e.path.upper().startswith("MUSIC/"):
        nsec = e.size // 2048
        pcm = b"".join(disc.raw_sector(e.lba + i) for i in range(nsec))
        p = out_name(out, e, ".cdda.wav")
        p.parent.mkdir(parents=True, exist_ok=True)
        hdr = (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt "
               + struct.pack("<IHHIIHH", 16, 1, 2, 44100, 176400, 4, 16) + b"data" + struct.pack("<I", len(pcm)))
        p.write_bytes(hdr + pcm)
        return [p]
    if x == "STR":
        return []
    b = disc.data(e)
    if x == "TIM":
        p = out_name(out, e, ".png")
        decode_tim(b, tim_parse(b), p)
        made.append(p)
    elif x == "ANM":
        if anm_kind(b) == "sprite":
            for i, t in enumerate(sprite_anm(b)):
                p = out_name(out, e, f".{i:02d}.png")
                decode_tim(b, t, p)
                made.append(p)
        else:
            frames = chunk_anm(b)
            for i, (w, h, off) in enumerate(frames):
                end = frames[i + 1][2] if i + 1 < len(frames) else len(b)
                p = out_name(out, e, f".{i:02d}.{w}x{h}.bs")
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b[off:end])
                made.append(p)
    elif x in ("TX", "TK", "PAA", "BA", "BBA"):
        for i, (off, size) in enumerate(pack_entries(b)):
            part = b[off:off + size]
            sub = Entry(f"{e.path}.{i}", 0, size)
            try:
                if len(part) >= 8 and struct.unpack_from("<I", part, 0)[0] == 0x10:
                    p = out_name(out, sub, ".png")
                    decode_tim(part, tim_parse(part), p)
                    made.append(p)
                elif anm_kind(part) == "sprite":
                    for j, t in enumerate(sprite_anm(part)):
                        p = out_name(out, sub, f".{j:02d}.png")
                        decode_tim(part, t, p)
                        made.append(p)
            except (ValueError, struct.error):
                pass                               # models, chunk 0, fonts: not images
    elif x in ("VH", "CDF"):
        if x == "VH":
            v = vab_header(b)
            vb = disc.find(e.path[:-2] + "VB")
        else:
            c = cdf_parse(b)
            if "vab" not in c:
                return []
            v = c["vab"]
            vb = disc.find(e.path.rsplit("/", 1)[0] + "/" + c["vb"])
        if not vb:
            return []
        body, pos = disc.data(vb[0]), 0
        for i, size in enumerate(v["vag_sizes"]):
            p = out_name(out, e, f".{i:03d}.wav")
            write_wav(p, 22050, vag_decode(body[pos:pos + size]))
            made.append(p)
            pos += size
    elif x == "BS":
        p = out_name(out, e, "")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b)
        made.append(p)
    return made


# ---- commands ----------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--disc", type=Path, help="disc image or .cue (default: the prepared recomp/disc image)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("pattern", nargs="?", default="")
    p.add_argument("--summary", action="store_true")
    sub.add_parser("table", help="the game's own file table compared with the ISO directory")
    p = sub.add_parser("info")
    p.add_argument("pattern")
    sub.add_parser("check")
    for name in ("extract", "decode"):
        p = sub.add_parser(name)
        p.add_argument("pattern")
        p.add_argument("--out", type=Path, default=BUILD / "extract")
    args = ap.parse_args()
    disc = Disc(args.disc or default_disc())

    if args.cmd == "list":
        files = disc.find(args.pattern) if args.pattern else disc.files
        if args.summary:
            by: dict[tuple[str, str], list[int]] = {}
            for e in files:
                d = e.path.rsplit("/", 1)[0] if "/" in e.path else "(root)"
                by.setdefault((d, ext_of(e.path)), [0, 0])
                by[(d, ext_of(e.path))][0] += 1
                by[(d, ext_of(e.path))][1] += e.size
            for (d, x), (n, s) in sorted(by.items()):
                print(f"{d:10} {x:4} {n:4} {s:12,}")
            return 0
        for e in files:
            try:
                s = summary(disc, e)
            except (ValueError, struct.error) as ex:
                s = f"(does not parse: {ex})"
            print(f"{e.lba:7} {e.size:11,}  {e.path:26} {s}")
        return 0
    if args.cmd == "table":
        iso = {e.path.upper(): e for e in disc.files}
        rows = file_table(disc)
        same = 0
        for r in rows:
            path = (r["dir"] + "/" + r["name"]).strip("/").upper()
            e = iso.get(path)
            if e and e.lba == r["lba"] and e.size == r["size"]:
                same += 1
                continue
            note = "not in the ISO" if not e else (f"ISO lba {e.lba}" if e.lba != r["lba"] else f"ISO size {e.size:,}")
            print(f"{r['lba']:7} {r['size']:11,}  {path:26} {note}")
        listed = {(r["dir"] + "/" + r["name"]).strip("/").upper() for r in rows}
        for e in disc.files:
            if e.path.upper() not in listed:
                print(f"{e.lba:7} {e.size:11,}  {e.path:26} ISO only (not in the game's table)")
        print(f"{len(rows)} table records, {same} identical to the ISO entry; {len(disc.files)} ISO files")
        return 0
    if args.cmd == "info":
        for e in disc.find(args.pattern):
            print(f"{e.path}: {summary(disc, e)}")
            x = ext_of(e.path)
            b = disc.data(e) if x not in ("STR", "WAV") else b""
            if x in ("TK", "TX", "PAA", "BA", "BBA"):
                for i, (off, size) in enumerate(pack_entries(b)):
                    part = b[off:off + size]
                    kind = "?"
                    for k, fn in (("TIM", lambda d: tim_parse(d) and "TIM"), ("ANM", anm_kind),
                                  ("model pack", lambda d: model_pack(d) and "model pack"),
                                  ("font table", lambda d: font_tbl(d) and "font table")):
                        try:
                            r = fn(part)
                            kind = r if isinstance(r, str) and k == "ANM" else k
                            break
                        except (ValueError, struct.error, IndexError):
                            pass
                    print(f"  entry {i}: 0x{off:06X} {size:9,}  {kind}")
            elif x == "CDF":
                c = cdf_parse(b)
                print(f"  flags 0x{c['flags']:X}, model {c['model']}, tail {c['tail']} bytes")
            elif x == "VH":
                v = vab_header(b)
                print(f"  sample sizes: {v['vag_sizes']}")
        return 0
    if args.cmd == "check":
        bad, n = 0, 0
        for e in disc.files:
            n += 1
            err = check_file(disc, e)
            if err:
                bad += 1
                print(f"{e.path}: {err}")
        print(f"{n} files checked, {n - bad} parse, {bad} do not")
        return 0
    files = disc.find(args.pattern)
    if not files:
        raise SystemExit(f"no file matches {args.pattern!r}")
    out = args.out.resolve()
    total = 0
    for e in files:
        if args.cmd == "extract":
            p = out_name(out / "raw", e, "")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(disc.data(e))
            total += 1
        else:
            made = decode_entry(disc, e, out / "decoded")
            total += len(made)
            print(f"{e.path}: {len(made)} file(s)")
    print(f"wrote {total} file(s) under {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
