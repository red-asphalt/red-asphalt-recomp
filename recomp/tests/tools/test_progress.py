"""progress.py: counts, pace and finish dates (no decomp checkout needed)."""
import datetime as dt
import sys
import unittest
from pathlib import Path

RECOMP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RECOMP / "tools" / "local"))
import progress as pg  # noqa: E402

D = dt.date


class Progress(unittest.TestCase):
    def test_accepted_by_function(self):
        toml = ('[[body]]\nfile = "models/main_8001476C.c"\nname = "A"\naccepted = "AB"\n'
                '[[body]]\nfile = "main/main_8001476C.c"\nname = "B"\naccepted = "CD"\n'
                '[[body]]\nfile = "race/race_8007E610.c"\nname = "C"\n'
                '[[leaf]]\nfile = "models/main_800288F0.c"\nname = "D"\naccepted = "EF"\n'
                # RA85: a plain C port body counts, the decomp's matched C does not
                '[[matched]]\nfile = "main/main_80014184.c"\nname = "E"\nplain = true\naccepted = "01"\n'
                '[[matched]]\nfile = "main/main_80011FD8.c"\nname = "F"\naccepted = "02"\n')
        # the same function in two folders counts once; unpinned bodies are wired, not accepted
        self.assertEqual(pg.accepted_count(toml), (3, 4))

    def test_native_by_address(self):
        ports = ('RA_PORT(a, 0x8001476Cu, "main", "Hand", "decomp/src/main/x.c", 0u, RA_PORT_PURE, 0x0u,\n'
                 '        0x1u, 0x2u)\n'
                 'RA_PORT(b, 0x8001476Cu, "main", "Body", "decomp/src_nonmatching/m.c", 5u, RA_PORT_CALLS, 0x0u,\n'
                 '        0x1u, 0x2u)\n'
                 'RA_PORT(c, 0x80020000u, "race", "Opt", "decomp/src_nonmatching/r.c", 5u, '
                 'RA_PORT_CALLS | RA_PORT_OPT_IN, 0x0u,\n        0x1u, 0x2u)\n')
        self.assertEqual(pg.native_count(ports), 1)

    def test_pace_is_the_slope_of_the_window(self):
        series = [(D(2026, 12, 1), 10), (D(2026, 12, 11), 30)]
        # days before the first point are left out; each day carries its last value
        r = pg.pace(series, D(2026, 12, 11), 10)
        self.assertGreater(r, 0)
        self.assertIsNone(pg.pace([(D(2026, 12, 11), 5)], D(2026, 12, 11), 10))
        self.assertEqual(pg.pace([(D(2026, 11, 1), 7)], D(2026, 12, 11), 10), 0)

    def test_finish(self):
        today = D(2026, 12, 20)
        self.assertEqual(pg.finish(0, 1.0, today), "done")
        self.assertEqual(pg.finish(10, 2.0, today), "2026-12-25 (5 days)")
        self.assertEqual(pg.finish(10, 0, today), "no progress in the window")
        self.assertIn("over 10 years", pg.finish(10_000, 1.0, today))

    def test_bar(self):
        self.assertEqual(pg.bar(1, 4, 8), "[##------]  25.0%")
        self.assertEqual(pg.bar(0, 0, 4), "[----]   0.0%")


if __name__ == "__main__":
    unittest.main()
