#!/usr/bin/env python3
"""Tests for tools/local/demo_scr.py on synthetic data (no disc needed).

  python recomp/tests/tools/test_demo_scr.py
"""
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "local"))
import demo_scr  # noqa: E402


def synthetic_demo() -> bytes:
    record = bytearray(range(0x98))
    return demo_scr.serialise({"record": bytes(record).hex(), "counts": [2, 3, 0], "align": "ab",
                               "pads": [[i, i, 0, 0, 0, 0] for i in range(5)]})


class DemoScr(unittest.TestCase):
    def test_round_trip_keeps_every_byte(self):
        raw = synthetic_demo()
        self.assertEqual(demo_scr.serialise(json.loads(json.dumps(demo_scr.parse(raw)))), raw)
        self.assertEqual(raw[0x9C + 3:0x9C + 4], b"\xab")  # filler kept, not zeroed

    def test_script_steps_taps_and_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "base.scr"
            base.write_bytes(synthetic_demo())
            data = demo_scr.build_script(
                f"base file {base}\nset world 2\n0 hold Cross\n4 tap Square\n6 hold Cross Left\n10 end\n", None)
        d = demo_scr.parse(data)
        self.assertEqual(struct.unpack_from("<i", bytes.fromhex(d["record"]), 0)[0], 2)
        self.assertEqual(d["counts"], [2] * 5 + [0] * demo_scr.TAIL_FRAMES)
        cross, square, left = (demo_scr.BUTTONS[n] for n in ("Cross", "Square", "Left"))
        pressed = [p[0] for p in d["pads"]]
        held = [p[1] for p in d["pads"]]
        self.assertEqual(len(d["pads"]), 10)
        self.assertEqual(pressed[0], cross)                 # first step presses Cross
        self.assertEqual(held[4], cross | square)           # the tap step
        self.assertEqual(pressed[4], square)
        self.assertEqual(held[5], cross)                    # released after one step
        self.assertEqual(pressed[6], left)                  # new button only
        self.assertEqual(held[9], cross | left)

    def test_bad_script_reports_the_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "base.scr"
            base.write_bytes(synthetic_demo())
            with self.assertRaises(SystemExit) as cm:
                demo_scr.build_script(f"base file {base}\n0 hold Jump\n10 end\n", None)
        self.assertIn("line 2", str(cm.exception))
        with self.assertRaises(SystemExit) as cm:
            demo_scr.load_source("0", Path("missing.img"))
        self.assertIn("missing.img", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
