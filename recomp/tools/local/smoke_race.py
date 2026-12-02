#!/usr/bin/env python3
"""Scripted smoke run: boot, start a new One Player game, race L.A. Track 1.

Launches the runtime (through run.py, so profiles and check flags apply),
drives the menus with the debug server, holds accelerate with some steering
for --race-secs, then quits and prints ra_native_report.json and the race
frame rate. Screenshots of each milestone go to --shots (default
recomp/build/smoke/).

  python recomp/tools/local/smoke_race.py                    # Modernized, native ports on
  python recomp/tools/local/smoke_race.py --check 1          # differential check every call
  python recomp/tools/local/smoke_race.py --check 1 --fault  # negative control
  python recomp/tools/local/smoke_race.py --vanilla

Route (USA disc, fresh profile, no memory card needed): wait for the
attract loop, Start (title), Start (One Player), Cross (skip story),
Cross (car shop), Left + Cross (buy the Bomback; back to the main menu),
Right (Characters), Cross, Left, Cross, Cross (pick driver), R1 (right
column), Down, Down (RACE), Start, Cross x4 (pre-race screens).
Timings are generous; a failed step shows up in the screenshots.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rdbg  # noqa: E402

RECOMP = HERE.parents[1]
BUILD = Path(os.environ.get("RA_BUILD_DIR", RECOMP / "build"))

# Active-low PS1 pad words.
START, CROSS, LEFT, RIGHT, DOWN, R1 = 0xFFF7, 0xBFFF, 0xFF7F, 0xFFDF, 0xFFBF, 0xF7FF
NEUTRAL = 0xFFFF
ACCEL = 0xBFFF                       # Cross held
ACCEL_LEFT, ACCEL_RIGHT = 0xBF7F, 0xBFDF


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vanilla", action="store_true")
    ap.add_argument("--native")
    ap.add_argument("--check", type=int)
    ap.add_argument("--fault", action="store_true")
    ap.add_argument("--race-secs", type=float, default=60.0)
    ap.add_argument("--window", action="store_true", help="show the window instead of headless")
    ap.add_argument("--hidden-window", action="store_true",
                    help="OpenGL renderer in a hidden window (headless uses the software renderer)")
    ap.add_argument("--capture", action="store_true",
                    help="capture one race frame's GP0 stream with attribution (gpu_frame_capture.py) into --shots")
    ap.add_argument("--widescreen", help="pass --widescreen to run.py (16:9 | off | ...)")
    ap.add_argument("--shots", default=str(BUILD / "smoke"))
    args = ap.parse_args()

    shots = Path(args.shots)
    shots.mkdir(parents=True, exist_ok=True)
    report = BUILD / "ra_native_report.json"
    if report.exists():
        report.unlink()
    cmd = [sys.executable, str(HERE / "run.py"), "--debug"]
    if args.vanilla:
        cmd.append("--vanilla")
    if args.native:
        cmd += ["--native", args.native]
    if args.check is not None:
        cmd += ["--check", str(args.check)]
    if args.fault:
        cmd.append("--fault")
    if args.widescreen:
        cmd += ["--widescreen", args.widescreen]
    if args.hidden_window:
        cmd += ["--", "--hidden-window"]
    elif not args.window:
        cmd += ["--", "--headless"]
    log = open(shots / "runtime.log", "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
    try:
        c = rdbg.connect(4470, wait=90)

        def call(cmd, **kw):
            r = c.call(cmd, **kw)
            if not r.get("ok", False):
                print(f"[smoke] {cmd} {kw} -> {r}", flush=True)
            return r

        def frame():
            return int(c.call("frame").get("frame", 0))

        def wait_frames(n):
            # Guest frames, not wall time: the route then does not depend on
            # host speed (interpreted vs native overlays, check overhead).
            target = frame() + n
            while frame() < target:
                time.sleep(0.05)

        def press(b, frames_after, hold=4):
            call("press", buttons=b, frames=hold)
            wait_frames(frames_after)

        def shot(name):
            # The runtime resolves paths against its working directory (build/).
            try:
                rel = (shots / f"{name}.png").resolve().relative_to(BUILD.resolve()).as_posix()
            except ValueError:
                rel = (shots / f"{name}.png").as_posix()
            if args.hidden_window or args.window:
                # The composed window image: carries the presented aspect
                # (widescreen, pillarbox), unlike the VRAM screenshot.
                seq = int(c.call("present_shot_seq").get("seq", 0))
                call("present_shot", path=rel)
                for _ in range(100):
                    if int(c.call("present_shot_seq").get("seq", 0)) != seq:
                        break
                    time.sleep(0.05)
            else:
                call("screenshot", path=rel)
            print(f"[smoke] {name} (frame {frame()})", flush=True)

        while frame() < 2400:          # intro FMV and logos
            time.sleep(0.5)
        press(START, 240); shot("01-title")
        press(START, 600)              # One Player: story movie
        press(CROSS, 900); shot("02-main-menu")   # skip; MENUS loads
        press(CROSS, 150)              # car shop
        press(LEFT, 60)                # BUY
        press(CROSS, 150); shot("03-bought")   # buying returns to the main menu
        press(RIGHT, 90)               # Characters
        press(CROSS, 150)
        press(LEFT, 60)                # SELECT
        press(CROSS, 150)
        press(CROSS, 150); shot("04-driver")
        press(R1, 90)                  # right column
        press(DOWN, 75)                # TRIAL
        press(DOWN, 75); shot("05-race-button")
        press(START, 600)
        for _ in range(4):             # pre-race screens
            press(CROSS, 360)
        shot("06-race-start")

        f0, t0 = frame(), time.time()
        call("set_input", buttons=ACCEL)
        end = t0 + args.race_secs
        step = 0
        while time.time() < end:
            step += 1
            if step % 6 == 0:
                call("set_input", buttons=ACCEL_LEFT if (step // 6) % 2 else ACCEL_RIGHT)
                time.sleep(1.5)
                call("set_input", buttons=ACCEL)
            time.sleep(1.0)
            if step % 15 == 0:
                shot(f"07-race-{step:03d}")
            if args.capture and step == 8:
                fw = RECOMP / "psxrecomp" / "tools"
                subprocess.call([sys.executable, str(fw / "gpu_frame_capture.py"), "--port", "4470",
                                 "--frames", "6", "--tag", "race", "--out", str(shots)])
        fps = (frame() - f0) / max(0.001, time.time() - t0)
        # The game's own frame rate: count display-buffer flips (GPU display
        # start changes) against guest VBlanks, sampling much faster than 60 Hz.
        flips, last, fa, ts = 0, None, frame(), time.time()
        while time.time() - ts < 5.0:
            y = c.call("gpu_state").get("display_y")
            if last is not None and y != last:
                flips += 1
            last = y
        fb = frame() - fa
        game_fps = flips * 59.94 / max(1, fb)
        print(f"[smoke] game frame rate: {flips} flips in {fb} VBlanks = {game_fps:.1f} frames/s", flush=True)
        for probe in ("gl_interp", "gpu_state", "video_info", "ws_tag_stats"):
            print(f"[smoke] {probe}: {json.dumps(c.call(probe))[:1200]}", flush=True)
        shot("08-race-end")
        call("clear_input")
        stats = c.call("mod_cmd", name="ra_native").get("reply", "")
        stats += "\n" + c.call("mod_cmd", name="ra_hud").get("reply", "")
        try:
            c.call("quit")         # the server closes without replying
        except (ConnectionError, OSError):
            pass
    finally:
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
    print(f"race VBlank rate: {fps:.1f}/s over {args.race_secs:.0f} s; game draws {game_fps:.1f} frames/s")
    print(stats.strip())
    if report.exists():
        data = json.loads(report.read_text(encoding="utf-8"))
        for p in data["ports"]:
            oc = p["original_cycles"]
            print(f"{p['unit']} {p['address']} {p['name']}: calls {p['calls']} handled {p['handled']} "
                  f"declined {p['declined']} checked {p['checked']} match {p['check_match']} "
                  f"diverged {p['check_diverged']} orig_cycles avg {oc['avg']:.1f} "
                  f"[{oc['min']}..{oc['max']}]")
    print(f"screenshots and runtime log: {shots}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
