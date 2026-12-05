"""Print Red Asphalt's live race state from a running game (RA30).

Reads the race state map (documentation/06-game-state-map.md,
recomp/src/ra/ra_state.h) through the debug server: every car's rank, laps,
armour, nitro, speed, gear and position, the weapons of the HUD car, and the
camera. The game must run with the debug server (run.py --debug).

usage:
  python recomp/tools/local/race_state.py            # one snapshot
  python recomp/tools/local/race_state.py --watch 30 # every 30 frames
"""
from __future__ import annotations

import argparse
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rdbg  # noqa: E402

RACE_STATE, LAP_CLOCK, LAP_LIMIT = 0x800543A4, 0x80056444, 0x80056404
HUD_CAR, CAR_TABLE, CAMERA = 0x80056520, 0x8005DB28, 0x800999F0
RACE_INPUT_FN = 0x8007D764
RACE_GUARD = (0x93820A8E, 0x27BDFFC8, 0xAFB40030, 0x3C148005)  # RACE resident
STATES = {1: "racing", 2: "paused", 4: "time out", 5: "over", 6: "over"}


class Game:
    def __init__(self, port: int) -> None:
        self.c = rdbg.connect(port, wait=10)

    def rd(self, addr: int, n: int) -> bytes:
        r = self.c.call("read_ram", addr=f"0x{addr:08X}", len=n)
        return bytes.fromhex(r.get("hex") or r.get("data"))

    def u32(self, addr: int) -> int:
        return struct.unpack("<I", self.rd(addr, 4))[0]

    def frame(self) -> int:
        return int(self.c.call("frame").get("frame", 0))


def snapshot(g: Game) -> str:
    if struct.unpack("<4I", g.rd(RACE_INPUT_FN, 16)) != RACE_GUARD:
        return f"frame {g.frame()}: not in a race (RACE overlay not resident)"
    state = g.u32(RACE_STATE)
    clock = g.rd(LAP_CLOCK, 4)              # +1 minutes, +2 seconds, +3 frames (0..59)
    left = struct.unpack("<h", g.rd(LAP_LIMIT, 2))[0]
    out = [f"frame {g.frame()}  state {state} ({STATES.get(state, '?')})  "
           f"lap {clock[1]}:{clock[2]:02d}.{clock[3]:02d}  time left {left} s"]
    hud = g.u32(HUD_CAR)
    out.append(" slot  who     rank laps-to-go armour   nitro speed gear  position (x, y, z)")
    for slot, elem in enumerate(struct.unpack("<7I", g.rd(CAR_TABLE, 28))):
        if not elem:
            continue
        e = g.rd(elem, 0x38)
        body = struct.unpack_from("<I", e, 0x34)[0]
        human = struct.unpack_from("<I", e, 0x04)[0] != 0
        b = g.rd(body, 0x510)
        armour, armour_max, nitro = struct.unpack_from("<hhh", b, 0x08)
        speed = struct.unpack_from("<h", b, 0x466)[0]
        pos = struct.unpack_from("<3i", b, 0x47C)
        who = ("HUD " if elem == hud else "") + ("human" if human else "AI")
        out.append(f" {slot:4d}  {who:9s} {b[0x1C]:2d} {b[0x1D]:6d}      {armour:4d}/{armour_max:<4d}"
                   f" {nitro:4d} {speed * 360000 // 369600:5d} {b[0x50A]:4d}  {pos}")
    hb = g.rd(g.u32(hud + 0x34), 0x30)
    for n, off in (("weapon 1", 0x28), ("weapon 2", 0x2C)):
        w = g.rd(struct.unpack_from("<I", hb, off)[0], 0x20)
        out.append(f" {n}: kind {struct.unpack_from('<i', w, 0)[0]}, shot delay "
                   f"{struct.unpack_from('<h', w, 0x0A)[0]}, charge {struct.unpack_from('<b', w, 0x13)[0]}")
    cam = g.rd(CAMERA, 0x1C0)
    out.append(f" camera: view {'chase' if cam[0] == 1 else 'bumper' if cam[0] == 0 else cam[0]}, "
               f"car body 0x{struct.unpack_from('<I', cam, 0x158)[0]:08X}, "
               f"eye {struct.unpack_from('<3i', cam, 0x19C)}, at {struct.unpack_from('<3i', cam, 0x1A8)}")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=4470)
    ap.add_argument("--watch", type=int, metavar="FRAMES", help="repeat every N frames until Ctrl+C")
    args = ap.parse_args()
    g = Game(args.port)
    print(snapshot(g))
    if args.watch:
        try:
            while True:
                target = g.frame() + args.watch
                while g.frame() < target:
                    time.sleep(0.05)
                print(snapshot(g))
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
