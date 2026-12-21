#!/usr/bin/env python3
"""Tests for tools/local/coverage.py on synthetic data (no disc, no run).

  python recomp/tests/tools/test_coverage.py
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

RECOMP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RECOMP / "tools" / "local"))
import coverage  # noqa: E402

PORTS_DEF = """/* RA_PORT(symbol, ...) in a comment is ignored */
RA_PORT(ra_a, 0x80011000u, "main", "Alpha",
        "decomp/src/main/main_80011000.c", 51u, RA_PORT_PURE, 0u,
        0x1u, 0x2u)
/* opt-in */
RA_PORT(ra_r, 0x8005E100u, "race", "RaceLeaf",
        "decomp/src/race/race_8005E100.c", 9u, RA_PORT_PURE | RA_PORT_OPT_IN, 0u,
        0x3u, 0x4u)
"""


def index_json() -> dict:
    row = lambda a, s: {"address": f"0x{a:08X}", "name": f"func_{a:08X}", "state": s}  # noqa: E731
    return {"schema_version": 1, "units": {
        "main": {"rows": [row(0x80011000, "matched"), row(0x80011100, "asm"), row(0x80011200, "port")]},
        "menus": {"rows": [row(0x8005E100, "matched")]},
        "race": {"rows": [row(0x8005E100, "matched"), row(0x8005E200, "asm")]},
    }}


def run_json(units: dict, total: int = 100) -> dict:
    return {"schema": "red-asphalt coverage v1", "profile": "modern", "entries_total": total,
            "entries_other_overlay": 1, "entries_outside": 2,
            "units": {u: {f"0x{a:08X}": n for a, n in d.items()} for u, d in units.items()}}


class Coverage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        (t / "index.json").write_text(json.dumps(index_json()), encoding="utf-8")
        (t / "ports.def").write_text(PORTS_DEF, encoding="utf-8")
        (t / "a.json").write_text(json.dumps(run_json(
            {"main": {0x80011000: 5, 0x80011010: 3, 0x80010000: 7}, "race": {0x8005E100: 4}})), encoding="utf-8")
        (t / "b.json").write_text(json.dumps(run_json(
            {"main": {0x80011000: 1}, "menus": {0x8005E100: 2}, "race": {0x8005E204: 6}})), encoding="utf-8")
        self.t = t

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        index = coverage.load_index(self.t / "index.json")
        ports = coverage.load_ports(self.t / "ports.def")
        counts, meta = coverage.merge_runs([self.t / "a.json", self.t / "b.json"])
        rows, unindexed = coverage.join(index, ports, counts, {0x80011100: "Named"})
        return {(r["unit"], r["addr"]): r for r in rows}, unindexed, meta

    def test_overlay_names_go_by_prefix(self):
        sym = self.t / "symbols.toml"
        sym.write_text('[[func]]\npc = 0x8005E200\nname = "Race_Thing"\n\n'
                       '[[func]]\npc = 0x8005E100\nname = "Menus_Screen"\n\n'
                       '[[func]]\npc = 0x80011200\nname = "MainThing"\n', encoding="utf-8")
        names = coverage.load_names(sym)
        index = coverage.load_index(self.t / "index.json")
        ports = coverage.load_ports(self.t / "ports.def")
        counts, _ = coverage.merge_runs([self.t / "a.json", self.t / "b.json"])
        rows = {(r["unit"], r["addr"]): r["name"] for r in coverage.join(index, ports, counts, names)[0]}
        self.assertEqual(rows[("race", 0x8005E200)], "Race_Thing")
        self.assertEqual(rows[("menus", 0x8005E100)], "Menus_Screen")    # same address as a RACE function
        self.assertEqual(rows[("race", 0x8005E100)], "RaceLeaf")          # a port's own name wins
        self.assertEqual(rows[("main", 0x80011200)], "MainThing")

    def test_ports_parse_and_skip_comments(self):
        ports = coverage.load_ports(self.t / "ports.def")
        self.assertEqual([(p["unit"], p["addr"], p["default_on"]) for p in ports],
                         [("main", 0x80011000, True), ("race", 0x8005E100, False)])

    def test_merge_maps_addresses_to_functions(self):
        rows, unindexed, meta = self.rows()
        a = rows[("main", 0x80011000)]
        self.assertEqual((a["calls"], a["entries"], a["port"]), (6, 9, "on"))  # entry 5+1, +3 inside
        self.assertEqual(rows[("main", 0x80011100)]["name"], "Named")         # symbols.toml wins
        self.assertEqual(rows[("main", 0x80011200)]["entries"], 0)
        self.assertEqual(unindexed["main"], 7)                                 # before the first function
        self.assertEqual(meta["entries_total"], 200)

    def test_overlay_units_stay_apart(self):
        rows, _, _ = self.rows()
        self.assertEqual(rows[("race", 0x8005E100)]["calls"], 4)
        self.assertEqual(rows[("race", 0x8005E100)]["port"], "opt-in")
        self.assertEqual(rows[("menus", 0x8005E100)]["calls"], 2)
        self.assertEqual(rows[("menus", 0x8005E100)]["port"], "")
        r = rows[("race", 0x8005E200)]
        self.assertEqual((r["calls"], r["entries"]), (0, 6))                   # reached, not at its entry

    def test_report_and_csv(self):
        rows, unindexed, meta = self.rows()
        md = coverage.render_md(list(rows.values()), unindexed, meta, top=5)
        self.assertIn("| main | 3 | 1 | 1 | 1 | 1 (33.3%) | 1 |", md)
        self.assertIn("| race | 2 | 1 | 0 | 1 | 2 (100.0%) | 1 |", md)
        coverage.write_csv(list(rows.values()), self.t / "out.csv")
        lines = (self.t / "out.csv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1 + 6)

    def test_port_missing_from_index_is_an_error(self):
        index = coverage.load_index(self.t / "index.json")
        ports = coverage.load_ports(self.t / "ports.def") + [
            dict(symbol="x", addr=0x80019999, unit="main", name="X", source="", default_on=True, pure=True)]
        with self.assertRaises(SystemExit):
            coverage.join(index, ports, {u: {} for u in coverage.UNITS}, {})

    def test_decomp_body_without_a_glabel_gets_its_row(self):
        # RA78: main 0x8003AD90 is listed inside another function's glabel
        index = coverage.load_index(self.t / "index.json")
        a = 0x80019999
        ports = coverage.load_ports(self.t / "ports.def") + [
            dict(symbol="x", addr=a, unit="main", name="X", default_on=False, pure=True,
                 source=f"decomp/src_nonmatching/models/main_{a:08X}.c")]
        rows, _ = coverage.join(index, ports, {u: {a: 3, a + 8: 2} for u in coverage.UNITS}, {})
        r = [r for r in rows if r["unit"] == "main" and r["addr"] == a]
        self.assertEqual([(x["name"], x["port"], x["entries"]) for x in r], [("X", "opt-in", 5)])

    def test_real_ports_def_matches_the_index(self):
        index = coverage.load_index(RECOMP / "decomp_index.json")
        ports = coverage.load_ports(RECOMP / "src" / "ra" / "native" / "ports.def")
        self.assertGreaterEqual(len(ports), 2)
        coverage.join(index, ports, {u: {} for u in coverage.UNITS}, {})


if __name__ == "__main__":
    unittest.main()
