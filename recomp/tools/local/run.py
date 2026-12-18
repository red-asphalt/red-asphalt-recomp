#!/usr/bin/env python3
"""Launch Red Asphalt Recompiled.

  python recomp/tools/local/run.py                 Modernized (default profile)
  python recomp/tools/local/run.py --vanilla       the faithful original, this launch only
  python recomp/tools/local/run.py --native off    Modernized without native ports
  python recomp/tools/local/run.py --check 1       differential-check every native call
  python recomp/tools/local/run.py --debug         enable the TCP debug server (port 4470)
  python recomp/tools/local/run.py --widescreen 16:9   wide races (16:9 | 16:10 | 21:9 | auto | off)
  python recomp/tools/local/run.py --resolution 1080p  internal resolution (native | 2x..8x | 720p |
                                                       1080p | 1440p | 4k | display; default 4x)
  python recomp/tools/local/run.py --texture-filter nearest  xbr (default) | nearest (original) | bilinear
  python recomp/tools/local/run.py --tweak          debug server + live camera + the tweak panel
  python recomp/tools/local/run.py --fast-loads off  authentic CD loading in Modernized (default: 8x reads)
  python recomp/tools/local/run.py --draw-distance 0  original view lists (Modernized default: 15 segments ahead)
  python recomp/tools/local/run.py --analog-steering off  gamepad as a digital pad in Modernized
  python recomp/tools/local/run.py --rumble off     no rumble in Modernized
  python recomp/tools/local/run.py --quick-restart off  no Select + Start race restart in Modernized
  python recomp/tools/local/run.py --catch-up off   AI cars keep their own pace (no rubber band) in Modernized
  python recomp/tools/local/run.py --car-display-fix off  the hidden car display freezes on Cross, as the original
  python recomp/tools/local/run.py --demo-file 0=drive.scr  play a built demo as OPTIONS > DEMO slot 0
                                   (demo_scr.py builds it; demo_run.py also drives the menus)
  python recomp/tools/local/run.py --camera-distance 130 --camera-height 120 --camera-fov 75
                                   chase camera: percent of the original distance / height,
                                   horizontal field of view in degrees at 4:3 (original about 65)

Extra arguments after `--` go to the runtime unchanged (e.g. -- --headless).
The runtime writes ra_native_report.json into recomp/build/ on exit.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

RECOMP = Path(__file__).resolve().parents[2]
# RA_BUILD_DIR selects another build tree (e.g. build-debug with PSX_DEBUG_TOOLS).
BUILD = Path(os.environ.get("RA_BUILD_DIR", RECOMP / "build"))


# PSX_TEXTURE_FILTER values ([video] texture_filtering in game.toml).
TEXTURE_FILTERS = {"nearest": 0, "bilinear": 1, "stable": 2, "xbr": 3}


def find_exe() -> Path:
    for name in ("Red_Asphalt_Recompiled.exe", "Red_Asphalt_Recompiled"):
        if (BUILD / name).exists():
            return BUILD / name
    sys.exit("[run] no build found: run python recomp/tools/local/build.py first")


def runtime_env(args) -> dict[str, str]:
    env = dict(os.environ)
    if os.name == "nt":
        for c in (os.environ.get("RA_MINGW", ""), "D:/Tools/msys64/mingw64", "C:/msys64/mingw64"):
            if c and Path(c, "bin", "gcc.exe").exists():
                # Overlay compiles at run time need gcc; append, never prepend
                # (the exe resolves its own DLLs first).
                env["PATH"] = env.get("PATH", "") + os.pathsep + str(Path(c, "bin"))
                break
    env["RA_PROFILE"] = "vanilla" if args.vanilla else "modern"
    if args.native is not None:
        env["RA_NATIVE"] = args.native
    if args.check is not None:
        env["RA_NATIVE_CHECK"] = str(args.check)
    if args.fault:
        env["RA_NATIVE_CHECK_FAULT"] = "1"
    if args.debug or args.tweak:
        env["PSX_DEBUG_SERVER"] = "1"
    # Vanilla always stays 4:3; the plugin also ignores it there.
    env["RA_WIDESCREEN"] = "off" if args.vanilla else args.widescreen
    # RA21. The environment wins over game.toml and the player's saved
    # settings, so Vanilla always presents the original 320x240 look: native
    # resolution, nearest textures, no PGXP corrections. Modernized keeps the
    # game.toml baseline (4x, xbr) unless the player saved other settings
    # or a flag below overrides them for this launch.
    if args.vanilla:
        env["PSX_INTERNAL_RESOLUTION"] = "native"
        env["PSX_TEXTURE_FILTER"] = "0"
        env["PSX_GEOMETRY_CORRECTION"] = "0"
        env["PSX_PERSPECTIVE_TEXTURING"] = "0"
    else:
        if args.resolution:
            env["PSX_INTERNAL_RESOLUTION"] = args.resolution
        if args.texture_filter:
            env["PSX_TEXTURE_FILTER"] = str(TEXTURE_FILTERS[args.texture_filter])
        if args.fast_loads == "off":
            env["RA_DISC_SPEED"] = "1"   # RA26; default 8x (src/ra/loading.c)
        if args.quick_restart == "off":
            env["RA_QUICK_RESTART"] = "0"  # RA27; default on (src/ra/restart.c)
        if args.catch_up == "off":
            env["RA_CATCH_UP"] = "0"     # RA29; default on, the original (src/ra/catchup.c)
        if args.car_display_fix == "off":
            env["RA_CAR_DISPLAY_FIX"] = "0"  # RA68; default on (src/ra/cardisplay.c)
        if args.draw_distance is not None:
            env["RA_DRAW_AHEAD"] = str(args.draw_distance)  # RA24; default 15 (src/ra/drawdist.c)
        if args.analog_steering == "off":
            env["RA_ANALOG_STEERING"] = "0"  # RA23; default on (src/ra/input.c)
        if args.rumble == "off":
            env["RA_RUMBLE"] = "0"
        if args.tweak:
            env["RA_CAM_LIVE"] = "1"      # camera wraps always on, ra_camera takes changes
        # RA31 chase camera (src/ra/camera.c); unset = the original camera.
        for flag, var in (("camera_distance", "RA_CAM_DISTANCE"), ("camera_height", "RA_CAM_HEIGHT"),
                          ("camera_fov", "RA_CAM_FOV")):
            if getattr(args, flag) is not None:
                env[var] = str(getattr(args, flag))
    # Custom demo files (src/ra/demo.c), any profile: SLOT=PATH, slot 0..2.
    for spec in args.demo_file or []:
        slot, _, path = spec.partition("=")
        if slot not in ("0", "1", "2") or not path:
            raise SystemExit(f"--demo-file wants SLOT=PATH with slot 0..2, got {spec!r}")
        env[f"RA_DEMO_FILE{slot}"] = str(Path(path).resolve())
    return env


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vanilla", action="store_true", help="original game for this launch")
    ap.add_argument("--native", help="native ports: all | off | comma list of addresses/names")
    ap.add_argument("--check", type=int, help="differential check: every Nth call after warm-up")
    ap.add_argument("--fault", action="store_true", help="checker negative control (corrupt native results)")
    ap.add_argument("--debug", action="store_true", help="enable the TCP debug server")
    ap.add_argument("--widescreen", default="16:9",
                    help="Modernized race aspect: 16:9 (default) | 16:10 | 21:9 | auto | off")
    ap.add_argument("--resolution",
                    help="Modernized internal resolution for this launch: native | 2x..8x | 720p | "
                         "1080p | 1440p | 4k | display (default: game.toml 4x or the saved setting)")
    ap.add_argument("--texture-filter", choices=sorted(TEXTURE_FILTERS),
                    help="Modernized texture sampling for this launch (default: xbr or the saved setting)")
    ap.add_argument("--camera-distance", type=int, metavar="PCT",
                    help="Modernized chase distance, percent of the original (50..300)")
    ap.add_argument("--camera-height", type=int, metavar="PCT",
                    help="Modernized chase height, percent of the original (0..400)")
    ap.add_argument("--camera-fov", type=int, metavar="DEG",
                    help="Modernized chase field of view, degrees at 4:3 (40..110; original about 65)")
    ap.add_argument("--fast-loads", choices=("on", "off"), default="on",
                    help="Modernized CD data reads 8x faster (default on; off = authentic)")
    ap.add_argument("--quick-restart", choices=("on", "off"), default="on",
                    help="Modernized: Select + Start restarts a race (default on)")
    ap.add_argument("--catch-up", choices=("on", "off"), default="on",
                    help="Modernized: off = AI cars keep their own pace instead of slowing when ahead "
                         "of you and speeding up behind (default on, the original)")
    ap.add_argument("--car-display-fix", choices=("on", "off"), default="on",
                    help="Modernized: the title's hidden car display can show a car (Cross) without "
                         "freezing (default on; off = the original)")
    ap.add_argument("--draw-distance", type=int, metavar="N",
                    help="Modernized: also draw the scenery of the next N track segments "
                         "(default 15; 0 = the original view)")
    ap.add_argument("--analog-steering", choices=("on", "off"), default="on",
                    help="Modernized: a gamepad steers with the left stick, RT / LT gas / brake (default on)")
    ap.add_argument("--rumble", choices=("on", "off"), default="on",
                    help="Modernized: rumble on damage and wrecks (default on)")
    ap.add_argument("--demo-file", action="append", metavar="SLOT=PATH",
                    help="play this .SCR (demo_scr.py build) as OPTIONS > DEMO slot 0..2; repeatable")
    ap.add_argument("--tweak", action="store_true",
                    help="debug server, live camera tuning and the tweak panel (tweak.py)")
    ap.add_argument("rest", nargs=argparse.REMAINDER)
    args = ap.parse_args()
    exe = find_exe()
    extra = [a for a in args.rest if a != "--"]
    cmd = [str(exe), "--game", str(BUILD / "game.toml"), *extra]
    print("[run] " + " ".join(cmd), flush=True)
    if not args.tweak:
        return subprocess.call(cmd, cwd=BUILD, env=runtime_env(args))
    # The panel waits for the debug server on its own; it closes with the game.
    panel = subprocess.Popen([sys.executable, str(Path(__file__).with_name("tweak.py"))])
    try:
        return subprocess.call(cmd, cwd=BUILD, env=runtime_env(args))
    finally:
        panel.terminate()


if __name__ == "__main__":
    sys.exit(main())
