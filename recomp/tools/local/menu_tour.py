#!/usr/bin/env python3
"""Scripted menu tour (RA35): drive the menu screens and the hidden phases.

Launches the runtime through run.py (headless, debug server, a scratch
memory-card directory, never the player's cards), walks the screens below
and writes a screenshot at every step plus tour.json (the phase / race state
changes with frames) to --out (default recomp/build/menu_tour/).

  python recomp/tools/local/menu_tour.py                  # Modernized
  python recomp/tools/local/menu_tour.py --vanilla
  python recomp/tools/local/menu_tour.py --route ending   # forced endings

Routes:
  menus   title, LOAD GAME (card screen), the TOTAL CHAOS screen (title
          code, phase 7) with every item, its CONTROLLER CONFIG (phase 17)
          and a race (phases 12 -> 14 -> 7), then a career: car shop,
          characters, OPTIONS (every item, CREDITS), EQUIPMENT, help,
          NEXT WORLD, a TRIAL and a RACE with results (13) and the pause
          menu.
  ending  a career race with the record written before it (Sissy Boy,
          Cloud City track 6, the points to advance): results, then the
          ending (phase 15) and the reboot to the title. The writes go
          through the debug server and are listed in tour.json.
  ending2 a career race in ARENA on the third difficulty (record byte
          +0x8C = 2) where the career ends by winning ARENA: the player's
          car knocked out to end the race and the place written as 1 on
          the results screen; the ending first shows the item screen of
          the record's +0x24 entry (menus 0x8007095C, a frame each
          0x80070ADC; RA50).
  arena   a career race in the fifth world, ARENA (record world 4, written
          as above): its opponents come one at a time, the next placed when
          one is out (race 0x8007A25C; RA46). The race runs until the
          placed-car count stops changing or the race ends.
  cards   a career, OPTIONS > SAVE > card slot 1: the block grid of the
          (empty) test card, the cursor moved over every row and column in
          each direction (menus 0x800761C8 / 0x800762C0; RA47), then backed
          out without saving.
  pause   a career race paused (Start): the VOLUME page (pause page 2,
          MUSIC / SOUND FX; race 0x80071280; RA48), each line selected and
          its level moved down and back up, Cross back to the menu, Start
          to race on.
  restart a career race: the camera view switched with Select, the quick
          restart (hold Select, press Start; RA27) three times, a plain
          pause, every camera view. Fails when a restart does not happen or
          a wrapped option was refused (RA83: both options and ports want
          one address). Modernized, no check runs: a checked caller runs
          the original without the options.
  equip   a career, the EQUIPMENT screen (each Cross is menus 0x800624C4;
          RA53): ARMOR levels 2 and 3 bought, ARMOR and ENGINE level 4
          refused (no cash left), CANCEL, ARMOR level 2 again, MAIN.
  codes   the title's other two codes (RA72): hold L1 + R1 for the movie
          player (func_8006C994 with length 12 calls func_8006BAA8(0),
          whose frame wait switches guest threads: the resume point of
          menus 0x8006C994), Triangle back to the title; then hold L2 + R1
          for the hidden car display (menus 0x80070D1C, a frame each
          0x800710F0), step the car name, Cross to show the car
          (Modernized: the RA68 fix; skipped with --vanilla and in check
          runs, where it freezes), Triangle twice back to the title. (After the display
          the title no longer takes the movie code, hence this order.)

Races are shortened: the player's laps to go is held at 1 and the lap time
limit kept from running out, so the first crossing of the line ends the
race. Timings are in guest frames; a missed step shows in the screenshots.
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rdbg  # noqa: E402

RECOMP = HERE.parents[1]
BUILD = Path(os.environ.get("RA_BUILD_DIR", RECOMP / "build"))

# Debug-server pad word: active low, PSX bit order.
BITS = {"select": 0, "start": 3, "up": 4, "right": 5, "down": 6, "left": 7, "l2": 8, "r2": 9,
        "l1": 10, "r1": 11, "tri": 12, "circle": 13, "cross": 14, "square": 15}
PHASE, RSTATE, REC = 0x800543A0, 0x800543A4, 0x80099948
PROFILE_PTR = 0x80054B2C           # MENUS: the career profile
CAR_TABLE, HUD_SLOT = 0x8005DB28, 0x80054AA0
LAP_TIME_LEFT = 0x80056404
RESULT_PLACE = 0x80098E20         # MENUS / RACE: the player's place in the last race
PLACED = 0x80054D5C                # RACE: cars placed so far (ARENA places them one at a time)
P7_CURSOR, P7_LABELS = 0x80056414, 0x80056418
CARD_MODE = 0x80056100             # MENUS card screen: 4 the list, 1 the block grid, 3 naming
CARD_ROW, CARD_COL = 0x80056120, 0x8005611C
CAMERA_VIEW = 0x800999F0                         # RACE camera record +0: the view (0..2)
PAUSE_PAGE, PAUSE_SEL = 0x80056494, 0x80056498   # RACE pause menu: page (7 the items, 2 VOLUME), selection
SHOP_STATE, MENU_MODE = 0x80054AB8, 0x80054AAC   # MENUS EQUIPMENT screen state, menu mode
# Title code for the TOTAL CHAOS screen: hold L2 + R2 and press these.
P7_CODE = ("down", "right", "down", "right", "circle", "circle", "circle")
# RA72: the hidden car display (hold L2 + R1; MENUS D_800785BC) and the
# movie player (hold L1 + R1; MENUS D_800785A4). Key bytes there: up 01,
# right 02, down 04, left 08, Triangle 10, Circle 20, Cross 40, Square 80.
CAR_CODE = ("tri", "tri", "up", "up", "left", "right", "down", "down", "cross", "cross")
MOVIE_CODE = ("down", "up", "cross", "tri", "up", "right", "down", "left", "tri", "circle", "cross", "square")


def pad(*names: str) -> int:
    w = 0xFFFF
    for n in names:
        w &= ~(1 << BITS[n])
    return w


class Tour:
    def __init__(self, c: rdbg.Client, out: Path):
        self.c, self.out = c, out
        self.lock = threading.Lock()
        self.events: list = []
        self.writes: list = []
        self.vanilla = False
        self.n = 0
        self.stop = False

    # -- debug server -------------------------------------------------
    def call(self, cmd, **kw):
        with self.lock:
            return self.c.call(cmd, **kw)

    def rdb(self, addr, n):
        r = self.call("read_ram", addr=f"0x{addr:08X}", len=n)
        return bytes.fromhex(r.get("hex") or r.get("data"))

    def rd32(self, a): return struct.unpack("<I", self.rdb(a, 4))[0]
    def rds32(self, a): return struct.unpack("<i", self.rdb(a, 4))[0]
    def rd8(self, a): return self.rdb(a, 1)[0]

    def wr(self, addr, data: bytes, note=""):
        self.call("write_bulk", addr=f"0x{addr:08X}", hex=data.hex().upper())
        if note:
            self.writes.append({"addr": f"0x{addr:08X}", "hex": data.hex(), "note": note})

    def frame(self):
        return int(self.call("frame").get("frame", 0))

    def wait(self, n):
        t = self.frame() + n
        while self.frame() < t:
            time.sleep(0.05)

    def press(self, *names, after=45, hold=4):
        self.call("press", buttons=pad(*names), frames=hold)
        self.wait(after)

    def shot(self, name):
        self.n += 1
        path = self.out / f"{self.n:03d}-{name}.png"
        try:
            rel = path.resolve().relative_to(BUILD.resolve()).as_posix()
        except ValueError:
            rel = path.as_posix()
        self.call("screenshot", path=rel)
        print(f"[tour] {self.n:03d} {name} (frame {self.frame()}, phase {self.rd32(PHASE)})", flush=True)

    def phase(self):
        return self.rd32(PHASE)

    def wait_phase(self, want, secs=180):
        want = want if isinstance(want, (tuple, list, set)) else (want,)
        t0 = time.time()
        while time.time() - t0 < secs:
            if self.phase() in want:
                return True
            time.sleep(0.2)
        print(f"[tour] timed out waiting for phase {want} (at {self.phase()})", flush=True)
        return False

    def watch(self):
        last = None
        while not self.stop:
            try:
                p, s, f = self.rd32(PHASE), self.rd32(RSTATE), self.frame()
            except Exception:
                time.sleep(0.2)
                continue
            if (p, s) != last:
                self.events.append({"frame": f, "phase": p, "race_state": s})
                last = (p, s)
            time.sleep(0.1)

    # -- shared steps -------------------------------------------------
    def boot_to_title(self):
        while self.frame() < 2400:           # intro movies and logos
            time.sleep(0.3)
        self.press("start", after=240)
        self.wait_phase(1)
        self.wait(120)
        self.shot("title")

    def skip_story(self):
        """The story movie after leaving the title: Cross skips it."""
        self.wait(120)
        self.press("cross", after=60)

    def short_race(self, phases=(10, 11, 12), name="race"):
        """Hold Cross; laps to go held at 1, lap time limit kept up."""
        self.wait_phase(phases)
        t0 = time.time()
        while self.rd32(RSTATE) != 1 and time.time() - t0 < 180:
            time.sleep(0.2)
        self.wait(90)
        self.shot(name)
        self.call("set_input", buttons=pad("cross"))
        elem = self.rd32(CAR_TABLE + 4 * self.rd32(HUD_SLOT))
        body = self.rd32(elem + 0x34) if elem else 0
        t0 = time.time()
        while time.time() - t0 < 900 and self.phase() in phases:
            if body and self.rd8(body + 0x1D) > 1:
                self.wr(body + 0x1D, b"\x01")
            self.wr(LAP_TIME_LEFT, struct.pack("<h", 100))
            time.sleep(0.3)
        self.call("clear_input")

    # -- routes -------------------------------------------------------
    def route_menus(self):
        self.boot_to_title()
        # LOAD GAME: the memory card screen (phase 4), Triangle back.
        self.press("down", after=40)
        self.shot("title-load-game")
        self.press("cross", after=240)
        self.wait_phase(4, 30)
        self.shot("card-screen")
        for i in range(3):
            self.press("down", after=40)
            self.shot(f"card-item{i + 1}")
        self.press("tri", after=240)
        self.wait_phase(1, 60)
        self.press("up", after=40)

        # TOTAL CHAOS (phase 7) from the title code.
        for d in P7_CODE:
            self.press("l2", "r2", d, after=20)
        self.wait_phase(7, 30)
        self.skip_story()
        for _ in range(80):
            if self.rd8(P7_LABELS):
                break
            time.sleep(0.25)
        self.wait(240)
        self.shot("p7")
        for item in range(7):                 # characters .. difficulty
            self.press("right", after=60)
            self.shot(f"p7-item{item}-right")
            self.press("left", after=60)
            self.press("down", after=40)
        self.shot("p7-controller-config")     # item 7
        self.press("cross", after=240)
        self.shot("p7-phase17")
        for i in range(3):
            self.press("down", after=40)
            self.shot(f"p7-config-item{i + 1}")
        # Triangle leaves CONTROLLER CONFIG. TOTAL CHAOS runs again while the
        # phase word still holds 17 (the main loop stores the phase only when
        # the screen returns), with its cursor back on item 0.
        self.press("tri", after=300)
        self.shot("p7-back")
        while self.rds32(P7_CURSOR) != 8:
            self.press("down", after=30)
        self.press("cross", after=60)
        self.short_race((12,), "p7-race")
        self.wait_phase(14, 60)
        for k in range(12):
            if self.phase() == 7:
                break
            self.shot(f"p7-results-{k}")
            self.press("cross", after=120)
        self.wait_phase(7, 120)
        self.wait(240)
        self.shot("p7-after-race")
        # Triangle opens RESET (Are you sure?); YES returns to the title.
        self.press("tri", after=60)
        self.shot("p7-reset")
        self.press("left", after=40)
        self.shot("p7-reset-yes")
        self.press("cross", after=60)
        self.wait_phase(1, 120)
        self.wait(120)

        # Career: ONE PLAYER, the world menu (phase 3).
        self.shot("title-again")
        self.press("start", after=600)
        self.press("cross", after=900)
        self.wait_phase(3, 60)
        self.shot("world-menu")
        self.career_screens()
        # TRIAL, then RACE with results.
        self.press("r1", after=90)
        self.press("down", after=75)
        self.shot("world-trial")
        self.press("cross", after=600)
        for _ in range(4):
            self.press("cross", after=360)
        self.short_race((10,), "trial")
        self.wait_phase(3, 120)
        self.wait(240)
        self.shot("world-after-trial")
        self.press("r1", after=90)
        self.press("down", after=75)
        self.press("down", after=75)
        self.shot("world-race")
        self.press("start", after=600)
        for _ in range(4):
            self.press("cross", after=360)
        self.wait_phase(11)
        t0 = time.time()
        while self.rd32(RSTATE) != 1 and time.time() - t0 < 180:
            time.sleep(0.2)
        self.wait(120)
        self.press("start", after=60)        # pause menu
        self.shot("pause")
        self.press("start", after=60)
        self.short_race((11,), "race")
        self.wait_phase(13, 60)
        for k in range(20):
            if self.phase() == 3:
                break
            if k % 2 == 0:
                self.shot(f"results-{k}")
            self.press("cross", after=180)
        self.wait(240)
        self.shot("world-after-race")

    def career_screens(self):
        # Car shop: browse, buy (Left = BUY), back to the menu.
        self.press("cross", after=150)
        self.shot("car-shop")
        for i in range(3):
            self.press("right", after=60)
            self.shot(f"car-shop-{i + 1}")
        for _ in range(3):
            self.press("left", after=40)
        self.press("left", after=60)
        self.press("cross", after=150)
        self.shot("car-bought")
        # Characters: browse, SELECT, driver.
        self.press("right", after=90)
        self.press("cross", after=150)
        self.shot("characters")
        self.press("right", after=60)
        self.shot("characters-next")
        self.press("left", after=60)
        self.press("left", after=60)
        self.press("cross", after=150)
        self.press("cross", after=150)
        self.shot("driver")
        # Help panel.
        self.press("circle", after=120)
        self.shot("help")
        self.press("circle", after=120)
        # Left panel (Left flips it): CHARACTERS -> CARS -> OPTIONS -> EQUIPMENT.
        self.press("left", after=90)
        self.press("left", after=90)
        self.shot("options-panel")
        self.press("cross", after=150)
        self.shot("options")                  # cursor on MAIN
        names = ("music", "sound-fx", "tunes", "difficulty", "load", "save",
                 "controller-config", "credits", "demo")
        for i, n in enumerate(names):
            self.press("down", after=40)
            self.shot(f"options-{n}")
            if n in ("music", "sound-fx", "tunes"):
                self.press("right", after=40)
                self.press("left", after=40)
            if n == "credits":
                self.press("cross", after=600)
                self.shot("credits")
                self.press("cross", after=300)
                self.shot("credits-after")
        self.press("tri", after=150)
        self.shot("options-exit")
        self.press("left", after=90)
        self.shot("equipment-panel")
        self.press("cross", after=150)
        self.shot("equipment")
        for i in range(3):
            self.press("down", after=40)
            self.shot(f"equipment-item{i + 1}")
        self.press("tri", after=150)
        self.press("left", after=90)
        self.shot("panel-after-equipment")
        # NEXT WORLD (locked).
        self.press("r1", after=90)
        self.shot("next-world")
        self.press("cross", after=150)
        self.shot("next-world-pressed")
        self.press("tri", after=150)
        self.press("l1", after=90)

    def route_ending(self):
        self.boot_to_title()
        self.press("start", after=600)
        self.press("cross", after=900)
        self.wait_phase(3, 60)
        self.career_quick()
        self.press("r1", after=90)
        self.press("down", after=75)
        self.press("down", after=75)
        prof = self.rd32(PROFILE_PTR)
        self.wr(REC + 0x00, struct.pack("<i", 3), "record world = 3 (Cloud City)")
        self.wr(REC + 0x04, struct.pack("<h", 5), "record track = 5 (the world's last)")
        self.wr(REC + 0x8C, b"\x00", "record difficulty = 0 (Sissy Boy)")
        self.wr(prof + 0x0C, struct.pack("<i", 2_000_000), "profile world points = 2,000,000")
        self.press("start", after=600)
        for _ in range(4):
            self.press("cross", after=360)
        self.short_race((11,), "race")
        self.watch_ending()

    def watch_ending(self, item=False):
        """Results (13), Cross on, until the ending (15) and the title."""
        self.wait_phase(13, 60)
        seen = set()
        t0 = time.time()
        while time.time() - t0 < 900:
            p = self.phase()
            if p not in seen:
                seen.add(p)
                self.shot(f"phase{p}")
                if p == 15 and item:
                    self.wait(240)
                    self.shot("item-screen")
            if p == 15 and item:
                self.press("cross", after=60)   # the item screen waits for a button
            if p == 1 and 15 in seen:
                break
            if p == 13:
                self.press("cross", after=120)
            time.sleep(2)
        self.wait(120)
        self.shot("title-after-ending")

    def route_arena(self):
        self.boot_to_title()
        self.press("start", after=600)
        self.press("cross", after=900)
        self.wait_phase(3, 60)
        self.career_quick()
        self.press("r1", after=90)
        self.press("down", after=75)
        self.press("down", after=75)
        self.wr(REC + 0x00, struct.pack("<i", 4), "record world = 4 (ARENA)")
        self.wr(REC + 0x04, struct.pack("<h", 0), "record track = 0")
        self.wr(REC + 0x8C, bytes(1), "record difficulty = 0 (Sissy Boy)")
        self.press("start", after=600)
        for _ in range(4):
            self.press("cross", after=360)
        self.wait_phase((10, 11, 12))
        t0 = time.time()
        while self.rd32(RSTATE) != 1 and time.time() - t0 < 180:
            time.sleep(0.2)
        self.wait(90)
        self.shot("arena")
        self.call("set_input", buttons=pad("cross"))
        # ARENA is a deathmatch: the next opponent is placed when one is
        # destroyed. Knock the newest opponent out (armor, body +8, to 0:
        # the race code's own destroyed-car path, race 0x80065870) and
        # wait for the next placement, up to `kills` times.
        kills, placed = 0, self.rd32(PLACED)
        self.writes.append({"frame": self.frame(), "note": f"placed {placed} at the start"})
        t0 = time.time()
        while kills < 8 and time.time() - t0 < 1500 and self.phase() in (10, 11, 12):
            elem = self.rd32(CAR_TABLE + 4 * placed) if placed >= 2 else 0
            body = self.rd32(elem + 0x34) if elem else 0
            if not body:
                break
            self.wr(body + 8, struct.pack("<h", 0), f"car {placed} armor = 0")
            t1 = time.time()
            while time.time() - t1 < 240 and self.phase() in (10, 11, 12):
                self.wr(LAP_TIME_LEFT, struct.pack("<h", 100))
                if self.rd32(PLACED) != placed:
                    break
                time.sleep(0.5)
            n = self.rd32(PLACED)
            if n == placed:
                break
            kills, placed = kills + 1, n
            self.writes.append({"frame": self.frame(), "note": f"placed {n}"})
            self.shot(f"arena-placed{n}")
        self.call("clear_input")
        self.shot("arena-end")

    def route_ending2(self):
        # Above the first difficulty the career goes on after Cloud City to
        # ARENA, and ARENA won ends it: after the results the career code
        # (menus 0x800689F8) reads the player's place, results word
        # 0x80098E20, and on 1 sets phase 15. On the third difficulty the
        # ending first shows the item screen of the record's +0x24 entry
        # (menus 0x8006C8AC -> 0x8007095C, a frame each 0x80070ADC).
        # Nothing ends ARENA in reach of the tour but the player's car out:
        # its armor is set to 0, and on the results screen the place to 1.
        self.boot_to_title()
        self.press("start", after=600)
        self.press("cross", after=900)
        self.wait_phase(3, 60)
        self.career_quick()
        self.press("r1", after=90)
        self.press("down", after=75)
        self.press("down", after=75)
        self.wr(REC + 0x00, struct.pack("<i", 4), "record world = 4 (ARENA)")
        self.wr(REC + 0x04, struct.pack("<h", 0), "record track = 0")
        self.wr(REC + 0x8C, bytes((2,)), "record difficulty = 2 (the third)")
        self.press("start", after=600)
        for _ in range(4):
            self.press("cross", after=360)
        self.wait_phase((10, 11, 12))
        t0 = time.time()
        while self.rd32(RSTATE) != 1 and time.time() - t0 < 180:
            time.sleep(0.2)
        self.wait(90)
        self.shot("arena")
        elem = self.rd32(CAR_TABLE + 4 * self.rd32(HUD_SLOT))
        body = self.rd32(elem + 0x34) if elem else 0
        t0 = time.time()
        while body and time.time() - t0 < 600 and self.phase() in (10, 11, 12):
            self.wr(body + 8, struct.pack("<h", 0), "player armor = 0")
            time.sleep(3)
        self.wait_phase(13, 120)
        self.wait(120)
        self.wr(RESULT_PLACE, struct.pack("<h", 1), "results: player place = 1")
        self.watch_ending(item=True)

    def route_cards(self):
        self.boot_to_title()
        self.press("start", after=600)
        self.press("cross", after=900)
        self.wait_phase(3, 60)
        self.career_quick()
        self.press("left", after=90)         # OPTIONS panel
        self.press("left", after=90)
        self.press("cross", after=150)
        for _ in range(6):                   # MAIN -> SAVE
            self.press("down", after=40)
        self.shot("options-save")
        self.press("cross", after=240)       # the card screen, SAVE
        for _ in range(4):                   # card slot 1 (mode 2), its blocks (mode 1)
            if self.rd32(CARD_MODE) == 1:
                break
            self.press("cross", after=240)
        self.shot("card-grid")
        # Five rows of three blocks: each direction past the edge (wraps).
        for d, n in (("down", 6), ("right", 4), ("up", 6), ("left", 4)):
            for i in range(n):
                self.press(d, after=30)
                self.writes.append({"frame": self.frame(), "note": f"{d}: mode {self.rd32(CARD_MODE)} row "
                                    f"{self.rd32(CARD_ROW)} col {self.rd32(CARD_COL)}"})
            self.shot(f"card-grid-{d}")
        self.press("tri", after=240)         # back to the list, then out
        self.shot("card-list")
        self.press("tri", after=240)
        self.shot("cards-end")

    def option(self, name):
        """An option's debug command reply ("a=1 b=2") as a dict."""
        reply = self.call("mod_cmd", name=name).get("reply", "")
        return dict(w.split("=", 1) for w in reply.split() if "=" in w)

    def route_restart(self):
        self.boot_to_title()
        self.press("start", after=600)
        self.press("cross", after=900)
        self.wait_phase(3, 60)
        self.career_quick()
        self.press("r1", after=90)
        self.press("down", after=75)
        self.press("down", after=75)
        self.press("start", after=600)
        for _ in range(4):
            self.press("cross", after=360)
        self.wait_phase((10, 11, 12))
        t0 = time.time()
        while self.rd32(RSTATE) != 1 and time.time() - t0 < 180:
            time.sleep(0.2)
        self.wait(120)
        view = self.rd8(CAMERA_VIEW)
        self.press("select", after=60)       # a tap switches the view on release
        if self.rd8(CAMERA_VIEW) == view:
            raise RuntimeError(f"Select did not switch the camera view ({view})")
        self.shot("racing")
        for n in range(1, 4):
            view = self.rd8(CAMERA_VIEW)
            self.call("set_input", buttons=pad("cross"))
            self.wait(240)
            self.call("set_input", buttons=pad("select"))
            self.wait(10)
            self.call("set_input", buttons=pad("select", "start"))
            self.wait(10)
            self.call("clear_input")
            self.wait(400)
            got = self.option("ra_restart")
            self.writes.append({"frame": self.frame(), "note": f"restart {n}: {got}"})
            self.shot(f"restart-{n}")
            if got.get("restarts") != str(n) or self.rd32(RSTATE) != 1:
                raise RuntimeError(f"quick restart {n}: {got}, race state {self.rd32(RSTATE)}")
            if self.rd8(CAMERA_VIEW) != view:
                raise RuntimeError("the combo switched the camera view")
        self.press("start", after=240)       # Start alone: stays paused
        self.shot("paused")
        if self.rd32(RSTATE) != 2 or self.option("ra_restart").get("restarts") != "3":
            raise RuntimeError(f"a plain pause: race state {self.rd32(RSTATE)}")
        self.press("start", after=120)
        for _ in range(4):                   # every camera view
            self.press("select", after=60)
        self.shot("views")
        self.writes.append({"frame": self.frame(), "note": f"camera: {self.option('ra_camera')}"})

    def route_pause(self):
        self.boot_to_title()
        self.press("start", after=600)
        self.press("cross", after=900)
        self.wait_phase(3, 60)
        self.career_quick()
        self.press("r1", after=90)
        self.press("down", after=75)
        self.press("down", after=75)
        self.press("start", after=600)
        for _ in range(4):
            self.press("cross", after=360)
        self.wait_phase((10, 11, 12))
        t0 = time.time()
        while self.rd32(RSTATE) != 1 and time.time() - t0 < 180:
            time.sleep(0.2)
        self.wait(120)
        self.shot("racing")
        self.press("start", after=90)        # PAUSED: CONTINUE, RESTART, VOLUME, ...
        self.shot("paused")
        self.press("down", after=40)
        self.press("down", after=40)
        self.press("cross", after=90)        # VOLUME (page 2)
        self.shot("volume")
        for d in ("left", "right", "down", "left", "right", "up"):
            self.press(d, after=40)
            self.writes.append({"frame": self.frame(), "note": f"{d}: page {self.rd32(PAUSE_PAGE)} "
                                f"selection {self.rd32(PAUSE_SEL)}"})
        self.shot("volume-moved")
        self.press("cross", after=90)        # back to the items
        self.shot("paused-again")
        self.press("start", after=120)       # race on
        self.wait(300)
        self.shot("pause-end")

    def route_equip(self):
        self.boot_to_title()
        self.press("start", after=600)
        self.press("cross", after=900)
        self.wait_phase(3, 60)
        self.career_quick()
        for _ in range(3):                   # Left panel: -> CARS -> OPTIONS -> EQUIPMENT
            self.press("left", after=90)
        self.shot("equipment-panel")
        self.press("cross", after=150)
        self.shot("equipment")               # ARMOR, the cursor on MAIN (state 0x17)
        self.shop_note("equipment")
        # Cross is menus 0x800624C4 on every step below (RA53): buy ARMOR
        # levels 2 and 3 (the cash runs out), ARMOR level 4 and ENGINE level 4
        # refused, CANCEL (ARMOR and the cash come back), ARMOR level 2
        # bought again, MAIN (back to the panel).
        for name, key, want in (("armor-2", "up", 0x22), ("armor-3", "up", 0x24), ("armor-4", "up", 0x26),
                                ("engine-4", "up", 0x26), ("cancel", "left", 0x16),
                                ("armor-2-again", "up", 0x22), ("main", None, 0x17)):
            if name == "engine-4":
                self.press("right", after=60)    # the next category
            for _ in range(6):
                if self.rd32(SHOP_STATE) == want or key is None:
                    break
                self.press(key, after=60)
            self.shop_note(f"{name} (want 0x{want:X})")
            self.shot(f"equipment-{name}")
            self.press("cross", after=150)
            self.shop_note(f"{name} cross")
            self.shot(f"equipment-{name}-cross")
        self.wait(120)
        self.shot("equipment-end")           # back on the panel

    def route_codes(self):
        self.boot_to_title()
        self.wait(120)
        for k in MOVIE_CODE:
            self.press("l1", "r1", k, after=20)
        self.wait(240)
        self.shot("movie-player")
        self.press("tri", after=300)
        self.shot("title-after-movie")
        for k in CAR_CODE:
            self.press("l2", "r1", k, after=20)
        self.wait(240)
        self.shot("car-display")
        for _ in range(3):
            self.press("right", after=30)
        self.shot("car-display-right")
        # Cross freezes without the RA68 fix: Vanilla, and check runs (they
        # record the allocator 0x80012704, which leaves the fix off).
        if not self.vanilla and not os.environ.get("RA_NATIVE_CHECK"):
            self.press("cross", after=600)
            self.shot("car-view")
            self.press("tri", after=240)
        self.press("tri", after=300)
        self.shot("title-after-car")
        self.writes.append({"frame": self.frame(), "note": f"end: phase {self.rd32(PHASE)}"})

    def shop_note(self, what):
        self.writes.append({"frame": self.frame(), "note": f"{what}: state 0x{self.rd32(SHOP_STATE):X} "
                            f"mode {self.rd32(MENU_MODE)}"})

    def career_quick(self):
        self.press("cross", after=150)       # car shop
        self.press("left", after=60)         # BUY
        self.press("cross", after=150)
        self.press("right", after=90)        # characters
        self.press("cross", after=150)
        self.press("left", after=60)         # SELECT
        self.press("cross", after=150)
        self.press("cross", after=150)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--route", choices=("menus", "ending", "ending2", "arena", "cards", "pause", "restart", "equip", "codes"), default="menus")
    ap.add_argument("--vanilla", action="store_true")
    ap.add_argument("--out", type=Path, default=BUILD / "menu_tour")
    args = ap.parse_args()

    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()
    cards = Path(tempfile.mkdtemp(prefix="ra-tour-cards-"))   # never the player's cards
    cmd = [sys.executable, str(HERE / "run.py"), "--debug"]
    if args.vanilla:
        cmd.append("--vanilla")
    cmd += ["--", "--headless", "--memcard-dir", str(cards)]
    log = open(out / "runtime.log", "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
    tour = None
    rc = 0
    try:
        tour = Tour(rdbg.connect(4470, wait=90), out)
        tour.vanilla = args.vanilla
        threading.Thread(target=tour.watch, daemon=True).start()
        getattr(tour, "route_" + args.route)()
    except Exception as ex:  # report, still write tour.json
        print(f"[tour] error: {ex!r}", flush=True)
        rc = 1
    finally:
        if tour:
            tour.stop = True
            time.sleep(0.3)
            phases = sorted({e["phase"] for e in tour.events if "phase" in e})
            (out / "tour.json").write_text(json.dumps(
                {"route": args.route, "phases_seen": phases, "events": tour.events, "writes": tour.writes},
                indent=1), encoding="utf-8")
            print(f"[tour] phases seen: {phases}", flush=True)
            try:
                tour.c.call("quit")
            except (ConnectionError, OSError):
                pass
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
    print(f"[tour] screenshots, tour.json and runtime log: {out}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
