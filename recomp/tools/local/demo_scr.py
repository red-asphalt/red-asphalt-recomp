#!/usr/bin/env python3
"""Red Asphalt demo files (SPLASH/DEMOn.SCR): decode, export, build.

The game plays three recorded races from OPTIONS > DEMO. Each .SCR file is
(documentation/06-game-state-map.md, Demos):

  +0x00  0x98-byte game record image, copied over 0x80099948 for the demo
         (world, track, driver, car, stats, upgrades)
  +0x98  s16 frame count
  +0x9A  s16 pad entry count
  +0x9C  s8 per race frame: pad entries applied in that frame (padded to 4)
  then   8-byte pad entries: u16 pressed, u16 held, u8 analog flag, steer,
         gas, brake (the game's active-high button word)

Race_FeedPads hands each frame's entries to Race_ApplyPad for the demo car;
the demo ends when either list runs out. The race runs 30 frames a second;
the recorded demos use mostly 2 entries per frame, and this tool's scripts
always use 2 (one entry = one step = 1/60 s of racing), followed by
TAIL_FRAMES empty frames, as the disc's demos end.

Commands (from the repository root):

  python recomp/tools/local/demo_scr.py info 0              # summary of DEMO0.SCR on the disc
  python recomp/tools/local/demo_scr.py info my.scr
  python recomp/tools/local/demo_scr.py export 0 demo0.json # lossless JSON
  python recomp/tools/local/demo_scr.py build demo0.json -o demo0.scr
  python recomp/tools/local/demo_scr.py build drive.txt -o drive.scr
  python recomp/tools/local/demo_scr.py verify             # export/build round trip of all three

Play a built file: python recomp/tools/local/run.py --demo-file 0=drive.scr,
then OPTIONS > DEMO (or demo_run.py, which does the menus and reports).

Script format (text; '#' starts a comment; times are steps, or seconds
with an 's' suffix, counted from the start of racing):

  base demo0            # record image from DEMO0.SCR on the disc (or: base file x.scr)
  set world 0           # optional record fields: world (0 LA, 1 Hell, 2 Neo, 3 Cloud,
                        # 4 Arena), track (0..5; arena 0), driver, car
  0      hold Cross     # from here on, hold these buttons (replaces the set)
  2.0s   tap Square     # press for one step, then back to the held set
  3.0s   hold Cross Left
  3.5s   hold Cross
  40s    end            # length of the demo (required)

Buttons: Up Down Left Right Cross Circle Square Triangle L1 L2 R1 R2 Start
Select. Disc files are read, never written; a built file holds the record
image of a retail demo, so keep built files out of the repository.
"""
from __future__ import annotations

import argparse
import glob
import json
import re
import struct
import sys
from pathlib import Path

RECOMP = Path(__file__).resolve().parents[2]
RECORD_SIZE = 0x98
STEPS_PER_FRAME = 2
STEPS_PER_SECOND = 60
# Frames with no entries after the last input. The demo ends when the
# entries run out, but Race_FeedPads keeps reading one count per frame until
# the race state reaches 8; without these it reads pad bytes as counts and
# replays garbage. The disc's demos carry 79..237 such frames.
TAIL_FRAMES = 120
BUTTONS = {
    "Select": 0x0100, "L2": 0x0001, "R2": 0x0002, "L1": 0x0004, "R1": 0x0008,
    "Triangle": 0x0010, "Circle": 0x0020, "Cross": 0x0040, "Square": 0x0080,
    "Start": 0x0800, "Up": 0x1000, "Right": 0x2000, "Down": 0x4000, "Left": 0x8000,
}
RECORD_FIELDS = {  # name -> (offset, struct format); see the game state map
    "world": (0x00, "<i"), "track": (0x04, "<h"), "driver": (0x24, "<i"), "car": (0x2C, "<i"),
}


# ---- disc access (read-only ISO 9660 walk) --------------------------------
class Disc:
    def __init__(self, path: Path):
        if not Path(path).is_file():
            raise SystemExit(f"{path}: no such disc image")
        self.f = open(path, "rb")
        head = self.f.read(16)
        self.raw = head[:12] == b"\x00" + b"\xff" * 10 + b"\x00"
        self.sector = 2352 if self.raw else 2048

    def read_sector(self, lba: int) -> bytes:
        self.f.seek(lba * self.sector)
        s = self.f.read(self.sector)
        if not self.raw:
            return s
        return s[24:24 + 2048] if s[15] == 2 else s[16:16 + 2048]

    def read(self, lba: int, size: int) -> bytes:
        out = b"".join(self.read_sector(lba + i) for i in range((size + 2047) // 2048))
        return out[:size]

    def find(self, path: str) -> tuple[int, int]:
        pvd = self.read_sector(16)
        if pvd[1:6] != b"CD001":
            raise SystemExit("not an ISO 9660 disc image")
        lba, size = struct.unpack_from("<I", pvd, 156 + 2)[0], struct.unpack_from("<I", pvd, 156 + 10)[0]
        for part in path.strip("/").upper().split("/"):
            data = self.read(lba, size)
            pos, found = 0, None
            while pos < len(data):
                n = data[pos]
                if n == 0:
                    pos = (pos // 2048 + 1) * 2048
                    continue
                name = data[pos + 33:pos + 33 + data[pos + 32]].decode("ascii", "replace").split(";")[0]
                if name.upper() == part:
                    found = struct.unpack_from("<I", data, pos + 2)[0], struct.unpack_from("<I", data, pos + 10)[0]
                    break
                pos += n
            if not found:
                raise SystemExit(f"{path}: not on the disc")
            lba, size = found
        return lba, size


def default_disc() -> Path:
    hits = sorted(glob.glob(str(RECOMP / "disc" / "*.img"))) + sorted(glob.glob(str(RECOMP / "disc" / "*.bin")))
    if not hits:
        raise SystemExit("no prepared disc under recomp/disc (run build.py first) - pass --disc")
    return Path(hits[0])


def load_source(src: str, disc: Path | None) -> bytes:
    if re.fullmatch(r"[0-2]", src):
        d = Disc(disc or default_disc())
        return d.read(*d.find(f"SPLASH/DEMO{src}.SCR"))
    return Path(src).read_bytes()


# ---- file format ------------------------------------------------------------
def parse(b: bytes) -> dict:
    if len(b) < RECORD_SIZE + 4:
        raise ValueError("too short for a demo file")
    frames, entries = struct.unpack_from("<hh", b, RECORD_SIZE)
    if frames <= 0 or entries <= 0:
        raise ValueError(f"bad counts {frames} / {entries}")
    counts = list(struct.unpack_from(f"<{frames}b", b, 0x9C))
    off = 0x9C + (frames + 3) // 4 * 4
    if off + 8 * entries > len(b):
        raise ValueError("pad entries run past the end of the file")
    pads = [list(struct.unpack_from("<HHBBBB", b, off + 8 * i)) for i in range(entries)]
    # The game stops at whichever list ends first, so the totals need not agree.
    # "align" keeps the original filler bytes after the counts (not always zero).
    return {"record": b[:RECORD_SIZE].hex(), "counts": counts,
            "align": b[0x9C + frames:off].hex(), "pads": pads,
            "tail": b[off + 8 * entries:].hex()}


def serialise(demo: dict) -> bytes:
    record = bytes.fromhex(demo["record"])
    if len(record) != RECORD_SIZE:
        raise ValueError("record image must be 0x98 bytes")
    counts, pads = demo["counts"], demo["pads"]
    out = bytearray(record)
    out += struct.pack("<hh", len(counts), len(pads))
    out += struct.pack(f"<{len(counts)}b", *counts)
    align = bytes.fromhex(demo.get("align", ""))
    if len(align) != (-len(counts)) % 4:
        align = b"\0" * ((-len(counts)) % 4)
    out += align
    for p in pads:
        out += struct.pack("<HHBBBB", *p)
    out += bytes.fromhex(demo.get("tail", ""))
    return bytes(out)


def names(mask: int) -> str:
    return " ".join(n for n, bit in BUTTONS.items() if mask & bit) or "-"


def summary(b: bytes) -> str:
    d = parse(b)
    rec = bytes.fromhex(d["record"])
    lines = [f"frames {len(d['counts'])}, pad entries {len(d['pads'])} "
             f"(about {len(d['pads']) / STEPS_PER_SECOND:.1f} s of racing), {len(b)} bytes"]
    fields = ", ".join(f"{k} {struct.unpack_from(t, rec, o)[0]}" for k, (o, t) in RECORD_FIELDS.items())
    lines.append(f"record: {fields}, cash {struct.unpack_from('<H', rec, 0x0C)[0]}k, "
                 f"EXP {struct.unpack_from('<H', rec, 0x0E)[0]}, stats {rec[0x10]}/{rec[0x11]}/{rec[0x12]}, "
                 f"upgrades {list(struct.unpack_from('<6i', rec, 0x30))}")
    presses: dict[str, int] = {}
    for p in d["pads"]:
        for n, bit in BUTTONS.items():
            if p[0] & bit:
                presses[n] = presses.get(n, 0) + 1
    lines.append("presses: " + (", ".join(f"{n} {c}" for n, c in sorted(presses.items(), key=lambda x: -x[1])) or "none"))
    return "\n".join(lines)


# ---- text scripts -------------------------------------------------------------
def parse_time(tok: str) -> int:
    return round(float(tok[:-1]) * STEPS_PER_SECOND) if tok.endswith("s") else int(tok)


def build_script(text: str, disc: Path | None) -> bytes:
    base, sets, events, end = None, [], [], None
    for no, line in enumerate(text.splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        tok = line.split()
        try:
            if tok[0] == "base":
                src = tok[1][4:] if tok[1].startswith("demo") else (tok[2] if tok[1] == "file" else tok[1])
                base = load_source(src, disc)
            elif tok[0] == "set":
                if tok[1] not in RECORD_FIELDS:
                    raise ValueError(f"unknown field {tok[1]} (known: {', '.join(RECORD_FIELDS)})")
                sets.append((tok[1], int(tok[2], 0)))
            else:
                t, verb, args = parse_time(tok[0]), tok[1], tok[2:]
                for a in args:
                    if a not in BUTTONS:
                        raise ValueError(f"unknown button {a}")
                if verb == "end":
                    end = t
                elif verb in ("hold", "tap"):
                    events.append((t, verb, args))
                else:
                    raise ValueError(f"unknown action {verb}")
        except (IndexError, ValueError) as exc:
            raise SystemExit(f"line {no}: {exc}: {line}")
    if base is None:
        raise SystemExit("script needs a 'base' line")
    if end is None or end <= 0:
        raise SystemExit("script needs an 'end' line")
    record = bytearray(base[:RECORD_SIZE])
    for name, value in sets:
        off, fmt = RECORD_FIELDS[name]
        struct.pack_into(fmt, record, off, value)
    end += (-end) % STEPS_PER_FRAME
    events.sort(key=lambda e: e[0])
    held, taps, pads, prev, k = 0, {}, [], 0, 0
    for step in range(end):
        while k < len(events) and events[k][0] <= step:
            t, verb, args = events[k]
            mask = 0
            for a in args:
                mask |= BUTTONS[a]
            if verb == "hold":
                held = mask
            else:
                taps[step] = taps.get(step, 0) | mask
            k += 1
        cur = held | taps.get(step, 0)
        pads.append([cur & ~prev, cur, 0, 0, 0, 0])
        prev = cur
    counts = [STEPS_PER_FRAME] * (end // STEPS_PER_FRAME) + [0] * TAIL_FRAMES
    demo = {"record": bytes(record).hex(), "counts": counts, "pads": pads}
    return serialise(demo)


# ---- commands -----------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--disc", type=Path, help="disc image (default: the prepared recomp/disc image)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("info"); p.add_argument("src", help="0..2 (DEMOn.SCR on the disc) or a .scr file")
    p = sub.add_parser("export"); p.add_argument("src"); p.add_argument("out", type=Path)
    p = sub.add_parser("build"); p.add_argument("src", type=Path, help="a .json export or a text script")
    p.add_argument("-o", "--out", type=Path, required=True)
    sub.add_parser("verify", help="round-trip the three disc demos through export / build")
    a = ap.parse_args()

    if a.cmd == "info":
        print(summary(load_source(a.src, a.disc)))
    elif a.cmd == "export":
        a.out.write_text(json.dumps(parse(load_source(a.src, a.disc))), encoding="utf-8")
        print(f"wrote {a.out}")
    elif a.cmd == "build":
        text = a.src.read_text(encoding="utf-8")
        data = serialise(json.loads(text)) if a.src.suffix.lower() == ".json" else build_script(text, a.disc)
        parse(data)
        a.out.write_bytes(data)
        print(f"wrote {a.out}\n{summary(data)}")
    elif a.cmd == "verify":
        bad = 0
        for n in range(3):
            raw = load_source(str(n), a.disc)
            same = serialise(json.loads(json.dumps(parse(raw)))) == raw
            print(f"DEMO{n}.SCR: {len(raw)} bytes, round trip {'identical' if same else 'DIFFERENT'}")
            bad += not same
        return 1 if bad else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
