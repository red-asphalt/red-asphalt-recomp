#!/usr/bin/env python3
"""HD texture pack from the disc (RA61): one readable image per game texture.

Every texture the game draws is a TIM image on the disc (a standalone .TIM,
a frame of a sprite .ANM, or an entry of a .TX / .TK pack). This tool reads
them from the player's own disc and writes one PNG per distinct texture,
named after where it lives on the disc, so a pack needs no gameplay dumps
and has no copies:

  python recomp/tools/local/texture_pack.py extract   # originals/ + textures.json
  python recomp/tools/local/texture_pack.py link      # config.yaml aliases for replacements/
  python recomp/tools/local/texture_pack.py enhance --cmd "upscaler -i {in} -o {out}"
  python recomp/tools/local/texture_pack.py status

The pack folder (default: <build>/mods/texture-packs/SLUS-00282, the folder
the launcher's HD Texture Packs mod opens) gets:

  originals/<DIR>/<FILE>[/<entry>].png   the disc textures (never read by the game)
  replacements/<same name>.png            your enhanced images, same names
  textures.json                           what each name is (sizes, hashes, palette)
  config.yaml                             generated Aliases and Palettes blocks (link)

`link` maps each replacement to the name the loader matches
(recomp/psxrecomp/docs/DUCKSTATION_TEXTURE_FORMAT.md): the texture's upload
hash, its palette's hash and its full size. A replacement then covers every
draw of that texture with that palette.

Palettes: several files can hold the same pixels with different palettes (a
car's skin variants), so a texture is named after one of them; the game
draws with the palette it uploads, and also with palettes it computes
(tinted copies of a disc palette). If the pack has gameplay dumps (dumps/, from the mod's
Dump textures switch), `extract` picks for each texture the disc palette its
dumped draws used, exactly or as the base of a tint, and draws the original
in it. Without dumps each texture uses its own file's palette. `link` also
lists each replaced texture's palette (config.yaml Palettes, a runtime
extension), so the runtime recolours the one replacement for draws in tinted
palettes: every colour the texture uses must be a fixed function of its
palette colour, channel by channel.

documentation/13-texture-packs.md describes the workflow.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import struct
import subprocess
import sys
import zlib
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import disc_files as df  # noqa: E402
from xxh3 import words_hash  # noqa: E402

GAME_ID = "SLUS-00282"
DEFAULT_PACK = df.BUILD / "mods" / "texture-packs" / GAME_ID
INDEX = "textures.json"
BEGIN = "# --- texture_pack.py link: generated aliases (do not edit) ---"
END = "# --- texture_pack.py link: end ---"
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")
MODES = {4: "P4", 8: "P8", 16: "C16"}


# ---- the disc's textures -----------------------------------------------------
def _tims_in(b: bytes) -> list[dict]:
    """TIMs of a pack entry: one TIM, or the frames of one or more sprite ANMs
    back to back (a track's chunk 7)."""
    if len(b) >= 8 and struct.unpack_from("<I", b, 0)[0] == 0x10:
        return [df.tim_parse(b)]
    pos, out = 0, []
    while len(b) - pos > 3:
        z, n = struct.unpack_from("<HH", b, pos)
        if z != 0 or n == 0 or pos + 0x38 + 12 * n > len(b):
            raise ValueError("not a sprite ANM")
        pos += 0x38 + 12 * n
        for _ in range(n):
            t = df.tim_parse(b, pos)
            out.append(t)
            pos = (t["end"] + 3) & ~3
    if not out:
        raise ValueError("no TIMs")
    return out


def disc_tims(disc: df.Disc) -> list[tuple[str, bytes, dict]]:
    """(name, container bytes, parsed TIM) for every TIM on the disc, in path order."""
    out = []
    for e in sorted(disc.files, key=lambda e: e.path):
        x = df.ext_of(e.path)
        if x not in ("TIM", "ANM", "TX", "TK", "PAA", "BA", "BBA"):
            continue
        b = disc.data(e)
        try:
            if x == "TIM":
                out.append((e.path, b, df.tim_parse(b)))
            elif x == "ANM":
                if df.anm_kind(b) == "sprite":
                    out += [(f"{e.path}/{i:02d}", b, t) for i, t in enumerate(df.sprite_anm(b))]
            else:
                for i, (off, size) in enumerate(df.pack_entries(b)):
                    part = b[off:off + size]
                    try:
                        ts = _tims_in(part)
                    except (ValueError, struct.error):
                        continue                    # models, tables, fonts: not images
                    if len(ts) == 1 and struct.unpack_from("<I", part, 0)[0] == 0x10:
                        out.append((f"{e.path}/{i}", part, ts[0]))
                    else:
                        out += [(f"{e.path}/{i}/{j:02d}", part, t) for j, t in enumerate(ts)]
        except (ValueError, struct.error):
            continue
    return out


def pixel_words(b: bytes, t: dict) -> bytes:
    return b[t["pix_off"]:t["pix_off"] + t["w_half"] * 2 * t["h"]]


def palette_words(t: dict) -> bytes:
    """The TIM's first palette (16 or 256 words); b"" for none or a direct TIM."""
    n = {4: 16, 8: 256}.get(t["bpp"])
    if not n or not t["clut"] or len(t["clut"]["colours"]) < n:
        return b""
    return struct.pack(f"<{n}H", *t["clut"]["colours"][:n])


def indices(t: dict, pix: bytes) -> list[int]:
    """Palette index of every texel, row by row (a P4 word holds 4, a P8 word 2)."""
    if t["bpp"] == 8:
        return list(pix)
    out: list[int] = []
    for v in pix:
        out += (v & 15, v >> 4)
    return out


def colour(c: int) -> tuple[int, int, int, int]:
    """Native 15-bit colour to RGBA; colour 0 is the PSX transparent texel."""
    r, g, b = c & 31, (c >> 5) & 31, (c >> 10) & 31
    return ((r * 255 + 15) // 31, (g * 255 + 15) // 31, (b * 255 + 15) // 31, 0 if c == 0 else 255)


def rgba(t: dict, pix: bytes, pal: bytes) -> bytes:
    if t["bpp"] == 16:
        words = struct.unpack(f"<{len(pix) // 2}H", pix)
        return b"".join(bytes(colour(c)) for c in words)
    cols = [bytes(colour(c)) for c in struct.unpack(f"<{len(pal) // 2}H", pal)]
    return b"".join(cols[i] for i in indices(t, pix))


class Texture:
    def __init__(self, name: str, t: dict, pix: bytes, pal: bytes):
        self.name, self.t, self.pix = name, t, pix
        self.own = pal
        self.base, self.base_from = pal, name
        self.also: list[str] = []
        self.seen = Counter()
        self.source = words_hash(pix)

    @property
    def key(self) -> tuple:
        return (self.t["bpp"], self.t["w_half"], self.t["h"], self.source)

    def identity(self, pal: bytes | None = None) -> str:
        t = self.t
        size = f"{t['w_half']}x{t['h']}-0-0-{t['width']}x{t['h']}"
        if t["bpp"] == 16:
            return f"texupload-C16-{self.source}-{size}"
        pal = self.base if pal is None else pal
        n = len(pal) // 2
        return f"texupload-{MODES[t['bpp']]}-{self.source}-{words_hash(pal)}-{size}-P0-{n - 1}"


def textures(disc: df.Disc) -> tuple[list[Texture], list[tuple[str, bytes]]]:
    """Distinct textures (first disc location names each) and every disc palette."""
    seen: dict[tuple, Texture] = {}
    order: list[Texture] = []
    palettes: list[tuple[str, bytes]] = []
    pal_seen: set[bytes] = set()
    for name, b, t in disc_tims(disc):
        if t["bpp"] not in MODES or not t["w_half"] or not t["h"]:
            continue
        pix, pal = pixel_words(b, t), palette_words(t)
        if t["bpp"] != 16 and not pal:
            continue                                # no palette of its own: nothing to show
        if pal and pal not in pal_seen:
            pal_seen.add(pal)
            palettes.append((name, pal))
        tex = Texture(name, t, pix, pal)
        if tex.key in seen:
            seen[tex.key].also.append(name)
            continue
        seen[tex.key] = tex
        order.append(tex)
    return order, palettes


# ---- gameplay dumps as palette evidence --------------------------------------
def read_png(path: Path) -> tuple[int, int, bytes]:
    """8-bit RGB / RGBA PNG to (w, h, RGBA); enough for the mod's own dumps."""
    d = path.read_bytes()
    if d[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, w = 8, b"", 0
    while pos < len(d):
        n = struct.unpack_from(">I", d, pos)[0]
        kind, body = d[pos + 4:pos + 8], d[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or ctype not in (2, 6) or interlace:
                raise ValueError("unsupported PNG layout")
            bpp = 4 if ctype == 6 else 3
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    raw, stride = zlib.decompress(idat), w * bpp
    out, prev, p = bytearray(), bytearray(stride), 0
    for _ in range(h):
        f, line = raw[p], bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            c = prev[i - bpp] if i >= bpp else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + prev[i]) & 255
            elif f == 3:
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 255
            elif f == 4:
                pa, pb, pc = abs(prev[i] - c), abs(a - c), abs(a + prev[i] - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else prev[i] if pb <= pc else c)) & 255
        out += line
        prev = line
    if bpp == 3:
        out = bytearray(b"".join(bytes(out[i:i + 3]) + b"\xff" for i in range(0, len(out), 3)))
    return w, h, bytes(out)


def load_rgba(path: Path) -> tuple[int, int, bytes]:
    """Any image as (w, h, RGBA): Pillow when installed, else PNGs via read_png."""
    try:
        from PIL import Image
    except ImportError:
        return read_png(path)
    with Image.open(path) as im:
        return im.width, im.height, im.convert("RGBA").tobytes()


def shrink(w: int, h: int, px: bytes, ow: int, oh: int) -> bytes:
    """RGBA scaled down to ow x oh, each texel the mean of its block (Pillow's
    box filter when installed, else 4 x 4 samples per texel)."""
    try:
        from PIL import Image
        return Image.frombytes("RGBA", (w, h), px).resize((ow, oh), Image.BOX).tobytes()
    except ImportError:
        pass
    out = bytearray()
    for y in range(oh):
        for x in range(ow):
            acc = [0, 0, 0, 0]
            for j in range(4):
                sy = min(h - 1, int((y + (j + 0.5) / 4) * h / oh))
                for i in range(4):
                    sx = min(w - 1, int((x + (i + 0.5) / 4) * w / ow))
                    for c in range(4):
                        acc[c] += px[(sy * w + sx) * 4 + c]
            out += bytes(v // 16 for v in acc)
    return bytes(out)


MAX_COLOUR_DIFF = 48    # mean |difference| per channel; real upscales stayed at 40 or less


def coverage_problem(original: Path, output: Path) -> str | None:
    """Why an enhanced image would spoil its texture, or None. An upscaler can
    return an empty or noise image (Real-ESRGAN does for images a few texels
    high); the texture would vanish or turn to noise in the game."""
    try:
        ow, oh, orig = load_rgba(original)
        w, h, px = load_rgba(output)
    except (ValueError, OSError, zlib.error):
        return None                                 # a format this check cannot read
    small = shrink(w, h, px, ow, oh)
    opaque = covered = diff = 0
    for i in range(0, len(orig), 4):
        if orig[i + 3] < 128:
            continue
        opaque += 1
        if small[i + 3] >= 128:
            covered += 1
            diff += sum(abs(orig[i + c] - small[i + c]) for c in range(3))
    if opaque and covered * 2 < opaque:
        return f"transparent where the original is opaque ({covered} of {opaque} texels covered)"
    if covered and diff / (3 * covered) > MAX_COLOUR_DIFF:
        return f"colours far from the original (mean difference {diff / (3 * covered):.0f} of 255)"
    return None


def parse_dump(name: str) -> dict | None:
    """A paletted texupload dump name; None for anything else."""
    parts = name.split("-")
    if len(parts) != 10 or parts[0] != "texupload" or parts[1].lstrip("ST") not in ("P4", "P8"):
        return None
    try:
        ww, sh = map(int, parts[4].split("x"))
        cw, ch = map(int, parts[7].split("x"))
        return {"source": parts[2].upper(), "palette": parts[3].upper(), "words": ww, "height": sh,
                "x": int(parts[5]), "y": int(parts[6]), "w": cw, "h": ch,
                "lo": int(parts[8][1:]), "hi": int(parts[9])}
    except ValueError:
        return None


def per_channel_function(base: bytes, used: dict[int, tuple]) -> bool:
    """Is each used colour a fixed function of the base colour, channel by channel?"""
    words = struct.unpack(f"<{len(base) // 2}H", base)
    maps: list[dict] = [{}, {}, {}]
    for i, rgb in used.items():
        if i >= len(words):
            return False
        c = words[i]
        for ch, v in enumerate(((c & 31), (c >> 5) & 31, (c >> 10) & 31)):
            if maps[ch].setdefault(v, rgb[ch]) != rgb[ch]:
                return False
    return True


def choose_palettes(texs: list[Texture], palettes: list[tuple[str, bytes]], dumps: Path) -> dict:
    """Set each texture's base palette from the dumped draws; returns counts."""
    stats = Counter()
    if not dumps.is_dir():
        return stats
    by_source = {t.source: t for t in texs if t.t["bpp"] != 16}
    prefix: dict[int, dict[str, list]] = {}

    def by_prefix(n: int) -> dict[str, list]:
        if n not in prefix:
            m = defaultdict(list)
            for nm, p in palettes:
                if len(p) >= 2 * n:
                    m[words_hash(p[:2 * n])].append((nm, p))
            prefix[n] = m
        return prefix[n]

    votes: dict[str, Counter] = defaultdict(Counter)
    for f in sorted(dumps.iterdir()):
        if f.suffix.lower() != ".png":
            continue
        d = parse_dump(f.stem)
        tex = by_source.get(d["source"]) if d else None
        if not tex or d["words"] != tex.t["w_half"] or d["height"] != tex.t["h"]:
            stats["dumps not from a disc texture"] += 1
            continue
        stats["dumps"] += 1
        exact = [(nm, p) for nm, p in by_prefix(d["hi"] - d["lo"] + 1).get(d["palette"], [])
                 if len(p) == len(tex.own)]
        if exact:
            nm, p = next(((nm, p) for nm, p in exact if p == tex.own), exact[0])
            votes[tex.name][(nm, p)] += 2
            tex.seen["exact"] += 1
            continue
        try:
            w, h, px = read_png(f)
        except (ValueError, OSError, zlib.error, struct.error):
            stats["unreadable dumps"] += 1
            continue
        idx = indices(tex.t, tex.pix)
        tw = tex.t["width"]
        used: dict[int, tuple] = {}
        clash = False
        for y in range(min(h, d["h"])):
            for x in range(min(w, d["w"])):
                o = (y * w + x) * 4
                if px[o + 3] == 0:
                    continue
                i = idx[(d["y"] + y) * tw + d["x"] + x]
                if used.setdefault(i, px[o:o + 3]) != px[o:o + 3]:
                    clash = True
        if clash or not used:
            tex.seen["unexplained"] += 1
            continue
        cands = [(tex.name, tex.own)] + [(nm, p) for nm, p in palettes if len(p) == len(tex.own)]
        hit = next(((nm, p) for nm, p in cands if per_channel_function(p, used)), None)
        if hit:
            votes[tex.name][hit] += 1
            tex.seen["tinted"] += 1
        else:
            tex.seen["unexplained"] += 1
    for tex in texs:
        if votes[tex.name]:
            (nm, p), _ = max(votes[tex.name].items(), key=lambda kv: (kv[1], kv[0][1] == tex.own))
            tex.base, tex.base_from = p, nm
            if nm in tex.also:                      # name it after the file whose palette it uses
                tex.also[tex.also.index(nm)] = tex.name
                tex.name = nm
            stats["textures seen"] += 1
            if p != tex.own:
                stats["textures drawn with another file's palette"] += 1
    return stats


# ---- commands ----------------------------------------------------------------
def palette_hex(pal: bytes) -> str:
    """Palette words as config.yaml Palettes writes them: 4 hex digits each, in order."""
    return "".join(f"{w:04X}" for w in struct.unpack(f"<{len(pal) // 2}H", pal))


def image_name(name: str) -> str:
    """Disc location to a relative image path: C_TIG/TIGER3.TIM -> C_TIG/TIGER3.png."""
    head, _, last = name.rpartition("/")
    stem = last[:-4] if last.upper().endswith(".TIM") else last
    return (head + "/" if head else "") + stem + ".png"


def cmd_extract(args) -> int:
    pack = Path(args.pack)
    disc = df.Disc(Path(args.disc) if args.disc else df.default_disc())
    texs, palettes = textures(disc)
    stats = choose_palettes(texs, palettes, Path(args.dumps) if args.dumps else pack / "dumps")
    orig = pack / "originals"
    index = []
    for tex in texs:
        rel = image_name(tex.name)
        df.write_png(orig.joinpath(*rel.split("/")), tex.t["width"], tex.t["h"], rgba(tex.t, tex.pix, tex.base))
        entry = {"image": rel, "disc": tex.name, "mode": MODES[tex.t["bpp"]],
                 "width": tex.t["width"], "height": tex.t["h"], "source": tex.source,
                 "identity": tex.identity()}
        if tex.t["bpp"] != 16:
            entry["palette"] = {"from": tex.base_from, "hash": words_hash(tex.base),
                                "words": palette_hex(tex.base)}
        if tex.also:
            entry["also"] = tex.also
        if tex.seen:
            entry["seen"] = dict(tex.seen)
        index.append(entry)
    (pack / "replacements").mkdir(parents=True, exist_ok=True)
    (pack / INDEX).write_text(json.dumps({"game": GAME_ID, "textures": index}, indent=1) + "\n",
                              encoding="utf-8", newline="\n")
    modes = Counter(e["mode"] for e in index)
    print(f"{len(index)} textures ({', '.join(f'{v} {k}' for k, v in sorted(modes.items()))}) "
          f"-> {orig}")
    print(f"index: {pack / INDEX}")
    if stats:
        seen = Counter()
        for tex in texs:
            seen.update(tex.seen)
        print(f"dumps: {stats['dumps']} from disc textures ({seen['exact']} with a disc palette, "
              f"{seen['tinted']} with a tinted one, {seen['unexplained']} unexplained), "
              f"{stats['dumps not from a disc texture']} other; {stats['textures seen']} textures "
              f"seen, {stats['textures drawn with another file\'s palette']} drawn with another "
              f"file's palette")
    else:
        print("no dumps: every texture uses its own file's palette")
    return 0


def load_index(pack: Path) -> list[dict]:
    p = pack / INDEX
    if not p.is_file():
        raise SystemExit(f"{p}: missing; run `texture_pack.py extract` first")
    return json.loads(p.read_text(encoding="utf-8"))["textures"]


def replacement_for(rep: Path, image: str) -> Path | None:
    stem = rep.joinpath(*image.split("/")).with_suffix("")
    for ext in IMAGE_EXT:
        p = stem.with_suffix(ext)
        if p.is_file():
            return p
    return None


def aliases(pack: Path, index: list[dict]) -> tuple[list[str], list[str], list[str]]:
    """Alias lines for every replacement present, Palettes lines for their base
    palettes, and replacement files no texture names."""
    rep = pack / "replacements"
    lines, named, palettes = [], set(), {}
    for e in index:
        p = replacement_for(rep, e["image"])
        if p:
            rel = p.relative_to(rep).as_posix()
            named.add(rel.lower())
            lines.append(f"  {e['identity']}: \"{rel}\"")
            pal = e.get("palette", {})
            if pal.get("words"):
                palettes[pal["hash"]] = pal["words"]
    stray = []
    if rep.is_dir():
        for p in sorted(rep.rglob("*")):
            rel = p.relative_to(rep).as_posix()
            if (p.is_file() and p.suffix.lower() in IMAGE_EXT and rel.lower() not in named
                    and not p.name.startswith(("texupload-", "texpage-", "vram-write-"))):
                stray.append(rel)
    return lines, [f"  {h}: \"{w}\"" for h, w in sorted(palettes.items())], stray


def write_config(pack: Path, lines: list[str], palettes: list[str] = ()) -> None:
    """Replace only the generated block of config.yaml; keep everything else."""
    path = pack / "config.yaml"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    kept, skip = [], False
    for ln in text.splitlines():
        if ln.strip() == BEGIN:
            skip = True
        elif ln.strip() == END:
            skip = False
        elif not skip:
            kept.append(ln)
    while kept and not kept[-1].strip():
        kept.pop()
    block = ([BEGIN, "Aliases:"] + lines + (["Palettes:"] + list(palettes) if palettes else [])
             + [END] if lines else [])
    out = "\n".join(kept + ([""] if kept and block else []) + block)
    if out or path.is_file():
        path.write_text(out + "\n" if out else "", encoding="utf-8", newline="\n")


def cmd_link(args) -> int:
    pack = Path(args.pack)
    index = load_index(pack)
    lines, palettes, stray = aliases(pack, index)
    write_config(pack, lines, palettes)
    print(f"{len(lines)} of {len(index)} textures have a replacement; aliases in {pack / 'config.yaml'}")
    if lines:
        print(f"{len(palettes)} base palettes listed: tinted draws recolour the replacement")
    if any("palette" in e and "words" not in e["palette"] for e in index):
        print("textures.json predates palette words: run `extract` again to list palettes")
    for s in stray[:20]:
        print(f"  not a texture name: replacements/{s}")
    if len(stray) > 20:
        print(f"  ... {len(stray) - 20} more")
    return 0


def cmd_enhance(args) -> int:
    pack = Path(args.pack)
    index = load_index(pack)
    rep, orig = pack / "replacements", pack / "originals"
    todo = [e for e in index if (args.overwrite or not replacement_for(rep, e["image"]))
            and (not args.only or any(Path(e["image"]).match(g) for g in args.only))]
    failed = 0
    for n, e in enumerate(todo, 1):
        src = orig.joinpath(*e["image"].split("/"))
        dst = rep.joinpath(*e["image"].split("/"))
        dst.parent.mkdir(parents=True, exist_ok=True)
        cmd = args.cmd.format(**{"in": shlex.quote(str(src)) if os.name != "nt" else f'"{src}"',
                                 "out": shlex.quote(str(dst)) if os.name != "nt" else f'"{dst}"'})
        r = subprocess.run(cmd, shell=True)
        problem = None if r.returncode or not dst.is_file() else coverage_problem(src, dst)
        if problem:
            dst.unlink()                            # keep the original art instead
        if r.returncode or not dst.is_file():
            failed += 1
            print(f"[{n}/{len(todo)}] failed: {e['image']}" + (f": {problem}" if problem else ""))
    print(f"enhanced {len(todo) - failed} of {len(todo)}")
    cmd_link(args)
    return 1 if failed else 0


def cmd_status(args) -> int:
    pack = Path(args.pack)
    index = load_index(pack)
    lines, _, stray = aliases(pack, index)
    by_dir = Counter(e["image"].split("/")[0] for e in index)
    done = Counter(ln.split('"')[1].split("/")[0] for ln in lines)
    for d in sorted(by_dir):
        print(f"{d:10s} {done[d]:4d} / {by_dir[d]:4d}")
    print(f"total      {len(lines):4d} / {len(index):4d} replaced; {len(stray)} files with no texture name")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", default=str(DEFAULT_PACK), help=f"pack folder (default {DEFAULT_PACK})")
    sub = ap.add_subparsers(dest="cmd_name", required=True)
    x = sub.add_parser("extract", help="write originals/ and textures.json from the disc")
    x.add_argument("--disc", help="disc image or .cue (default: the prepared recomp/disc image)")
    x.add_argument("--dumps", help="gameplay dumps for palette evidence (default: <pack>/dumps)")
    x.set_defaults(fn=cmd_extract)
    sub.add_parser("link", help="write config.yaml aliases for replacements/").set_defaults(fn=cmd_link)
    e = sub.add_parser("enhance", help="run an upscaler on each original into replacements/, then link")
    e.add_argument("--cmd", required=True, help='command template with {in} and {out}')
    e.add_argument("--only", nargs="*", help="only images matching these patterns (e.g. 'C_*/*')")
    e.add_argument("--overwrite", action="store_true", help="also redo existing replacements")
    e.set_defaults(fn=cmd_enhance)
    sub.add_parser("status", help="replaced textures per folder").set_defaults(fn=cmd_status)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
