#!/usr/bin/env python3
"""Play a custom demo and report how the race ended (repeatable races).

Builds the demo when given a script (demo_scr.py format), launches the game
with it as OPTIONS > DEMO slot 0 (run.py --demo-file 0=...), drives the
menus to that entry, follows the race and prints the end state: every car's
rank, laps, armour and position, kills / deaths, and a digest of it all so
that two runs can be compared at a glance.

  python recomp/tools/local/demo_run.py drive.txt                # build + play once
  python recomp/tools/local/demo_run.py drive.scr --runs 2       # determinism check
  python recomp/tools/local/demo_run.py 0                        # the original DEMO0 (no swap)
  python recomp/tools/local/demo_run.py drive.txt --vanilla --hidden-window

Route: attract loop, Start, Start (One Player), Cross (main menu), Left
(OPTIONS), Cross, Down x9 (DEMO), Cross. The first DEMO selection plays
slot 0, which is why custom files go there.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD = Path(os.environ.get("RA_BUILD_DIR", HERE.parents[1] / "build"))
sys.path.insert(0, str(HERE))
import rdbg  # noqa: E402
import demo_scr  # noqa: E402

START, CROSS, LEFT, DOWN = 0xFFF7, 0xBFFF, 0xFF7F, 0xFFBF
RACE_GUARD_ADDR, RACE_GUARD_WORD = 0x8007D764, 0x93820A8E
PHASE, RACE_STATE, DEMO_ACTIVE = 0x800543A0, 0x800543A4, 0x80054E22
DEMO_FRAME_INDEX = 0x800566C8


def prepare(src: str) -> tuple[Path | None, str]:
    if src in ("0", "1", "2"):
        return None, f"original DEMO{src}.SCR"
    p = Path(src)
    if p.suffix.lower() == ".scr":
        demo_scr.parse(p.read_bytes())
        return p, p.name
    out = BUILD / "demo_custom.scr"
    out.write_bytes(demo_scr.build_script(p.read_text(encoding="utf-8"), None))
    return out, f"{p.name} -> {out.name}"


def parse_end_state(reply: str) -> dict[str, str]:
    """`mod_cmd name=ra_demo args=end`: key=value fields (src/ra/demo.c)."""
    return dict(item.split("=", 1) for item in reply.split() if "=" in item)


def start_demo(c) -> int:
    """Drive the menus from boot to OPTIONS > DEMO (slot 0) and wait until
    the demo race is loaded. Returns the frame the DEMO entry was chosen."""
    frame = lambda: int(c.call("frame").get("frame", 0))
    rd = lambda a, n: bytes.fromhex(c.call("read_ram", addr=f"0x{a:08X}", len=n).get("hex", ""))

    def wait(n):
        t = frame() + n
        while frame() < t:
            time.sleep(0.03)

    def press(b, after):
        c.call("press", buttons=b, frames=4)
        wait(after)

    while frame() < 2400:
        time.sleep(0.3)
    press(START, 240); press(START, 600); press(CROSS, 900)
    press(LEFT, 60); press(CROSS, 120)
    for _ in range(9):
        press(DOWN, 20)
    press(CROSS, 30)
    t0 = frame()
    while not (struct.unpack("<I", rd(RACE_GUARD_ADDR, 4))[0] == RACE_GUARD_WORD and rd(DEMO_ACTIVE, 1)[0] == 1):
        if frame() - t0 > 3000:
            raise SystemExit("the demo did not start (menu route failed?)")
        wait(10)
    return t0


def one_run(args, scr: Path | None, run_no: int) -> str:
    cmd = [sys.executable, str(HERE / "run.py"), "--debug"]
    if args.vanilla:
        cmd.append("--vanilla")
    if scr:
        cmd += ["--demo-file", f"0={scr}"]
    cmd += ["--", "--hidden-window" if args.hidden_window else "--headless"]
    log = open(BUILD / f"demo_run{run_no}.log", "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
    try:
        c = rdbg.connect(4470, wait=90)
        frame = lambda: int(c.call("frame").get("frame", 0))
        rd = lambda a, n: bytes.fromhex(c.call("read_ram", addr=f"0x{a:08X}", len=n).get("hex", ""))
        s32 = lambda a: struct.unpack("<i", rd(a, 4))[0]

        def wait(n):
            t = frame() + n
            while frame() < t:
                time.sleep(0.03)

        if args.turbo:
            c.call("turbo", on=1)
        t0 = start_demo(c)
        if scr:
            print(f"[demo] plugin: {c.call('mod_cmd', name='ra_demo').get('reply', '?')}", flush=True)
        racing_at, shot_done = None, not args.shot
        half = struct.unpack("<h", rd(0x800566AC, 2))[0] // 2  # frame total / 2
        while True:
            st = s32(RACE_STATE)
            if st == 1 and racing_at is None:
                racing_at = frame()
            if st in (5, 8) and racing_at is not None:
                break
            if frame() - t0 > 12000:
                raise SystemExit("the demo did not end within 12,000 frames")
            if not shot_done and struct.unpack("<h", rd(DEMO_FRAME_INDEX, 2))[0] >= half:
                c.call("present_shot" if args.hidden_window else "screenshot", path=f"demo_mid{run_no}.png")
                shot_done = True
            wait(5)
        # The end state comes from the demo plugin, which copies it on every
        # racing VBlank inside the emulation (exact last racing frame); reading
        # guest memory from here after the race ends raced the teardown.
        wait(10)
        end = parse_end_state(c.call("mod_cmd", name="ra_demo", args="end").get("reply", ""))
        if end.get("racing") != "0" or not end.get("races") or end["races"] == "0":
            raise SystemExit(f"the demo plugin reported no finished demo race: {end}")
        fi, ei = int(end["frame"]), int(end["entries"])
        kills = tuple(int(x) for x in end["kills"].split(","))
        cars = []
        for key in sorted(k for k in end if k.startswith("car")):
            v = [int(x) for x in end[key].split(",")]
            cars.append((int(key[3:]), v[0], v[1], v[2], v[3], tuple(v[4:7])))
        if scr:
            want = len(demo_scr.parse(scr.read_bytes())["pads"])
            if ei != want:
                raise SystemExit(f"the game did not play {scr.name}: {ei} entries used, the file has {want}")
        digest = hashlib.sha1(repr((fi, ei, kills, cars)).encode()).hexdigest()[:16]
        print(f"[demo] run {run_no}: racing {end['racing_vblanks']} frames, demo frame {fi}, entries {ei}, "
              f"kills / P2 kills / deaths {kills}")
        for slot, rank, laps, armour, to_finish, pos in cars:
            print(f"[demo]   slot {slot}: rank {rank}, laps to go {laps}, armour {armour}, "
                  f"segments to finish {to_finish}, position {pos}")
        print(f"[demo]   digest {digest}", flush=True)
        return digest
    finally:
        try:
            c.call("quit")
        except Exception:
            pass
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("demo", help="a demo script (.txt), a built .scr, or 0..2 for an original demo")
    ap.add_argument("--runs", type=int, default=1, help="play it this many times and compare the digests")
    ap.add_argument("--vanilla", action="store_true")
    ap.add_argument("--hidden-window", action="store_true", help="OpenGL in a hidden window (default headless)")
    ap.add_argument("--turbo", action="store_true", help="run faster than real time (guest timing unchanged; headless only, a window stays at 60 frames/s)")
    ap.add_argument("--shot", action="store_true", help="screenshot halfway through the demo (build/demo_midN.png)")
    a = ap.parse_args()
    scr, label = prepare(a.demo)
    if a.demo in ("1", "2"):
        raise SystemExit("only slot 0 plays on the first DEMO selection; pass 0 or a custom file")
    print(f"[demo] {label}", flush=True)
    digests = [one_run(a, scr, i + 1) for i in range(a.runs)]
    if a.runs > 1:
        same = len(set(digests)) == 1
        print(f"[demo] {a.runs} runs: {'identical' if same else 'DIFFERENT'} ({', '.join(digests)})")
        return 0 if same else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
