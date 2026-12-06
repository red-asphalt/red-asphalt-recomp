#!/usr/bin/env python3
"""Residency guard words in native/ports.def and native/callees.def must be
the original's first two instruction words, as the matching decomp's
assembly listings give them (skipped without the decomp checkout).

A wrong guard makes a port or a callee recorder decline silently: RA14 found
one (a listing word copied without swapping its bytes).

  python recomp/tests/tools/test_guards.py
"""
import os
import re
import unittest
from pathlib import Path

RECOMP = Path(__file__).resolve().parents[2]
NATIVE = RECOMP / "src" / "ra" / "native"
DECOMP = Path(os.environ.get("RA_DECOMP_ROOT", "D:/Projects/RED-ASPHALT-PSX-decomp")) / "decomp" / "asm"

PORT_RE = re.compile(r'RA_PORT\(\w+,\s*0x([0-9A-Fa-f]+)u,\s*"(\w+)".*?0x([0-9A-Fa-f]+)u,\s*0x([0-9A-Fa-f]+)u\)', re.S)
CALLEE_RE = re.compile(r'RA_CALLEE\((\w+),\s*0x([0-9A-Fa-f]+)u,\s*0x([0-9A-Fa-f]+)u,\s*0x([0-9A-Fa-f]+)u\)')


def strip_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def entries():
    """(where, unit, address, guard0, guard1) for every port and callee."""
    out = []
    ports = strip_comments((NATIVE / "ports.def").read_text(encoding="utf-8"))
    for m in PORT_RE.finditer(ports):
        out.append(("ports.def", m.group(2), int(m.group(1), 16), int(m.group(3), 16), int(m.group(4), 16)))
    callees = strip_comments((NATIVE / "callees.def").read_text(encoding="utf-8"))
    for m in CALLEE_RE.finditer(callees):
        unit = m.group(1).split("_")[0]
        out.append(("callees.def", unit, int(m.group(2), 16), int(m.group(3), 16), int(m.group(4), 16)))
    return out


def listing_words(unit: str, addr: int, cache: dict):
    """First two instruction words at addr from the unit's listings. The
    listings print each word's bytes in memory (little-endian) order."""
    if unit not in cache:
        text = {}
        for f in (DECOMP / unit).rglob("*.s"):
            text[f] = f.read_text(encoding="utf-8", errors="replace")
        cache[unit] = text
    swap = lambda h: int(h[6:8] + h[4:6] + h[2:4] + h[0:2], 16)  # noqa: E731
    for t in cache[unit].values():
        if f"glabel func_{addr:08X}" not in t:
            continue
        a = re.search(r"/\* [0-9A-F]+ %08X ([0-9A-F]{8}) \*/" % addr, t)
        b = re.search(r"/\* [0-9A-F]+ %08X ([0-9A-F]{8}) \*/" % (addr + 4), t)
        if a and b:
            return swap(a.group(1)), swap(b.group(1))
    # RA38: library code is listed in blocks without a glabel per function
    # (thunk_gen.py callees); take the instruction lines themselves.
    for t in cache[unit].values():
        a = re.search(r"/\* [0-9A-F]+ %08X ([0-9A-F]{8}) \*/" % addr, t)
        b = re.search(r"/\* [0-9A-F]+ %08X ([0-9A-F]{8}) \*/" % (addr + 4), t)
        if a and b:
            return swap(a.group(1)), swap(b.group(1))
    return None


class GuardWords(unittest.TestCase):
    def test_entries_parse(self):
        found = entries()
        self.assertTrue(any(w == "ports.def" for w, *_ in found))
        self.assertTrue(any(w == "callees.def" for w, *_ in found))

    @unittest.skipUnless(DECOMP.is_dir(), "decomp checkout not found (RA_DECOMP_ROOT)")
    def test_guards_match_listings(self):
        cache = {}
        for where, unit, addr, g0, g1 in entries():
            with self.subTest(where=where, address=f"0x{addr:08X}"):
                words = listing_words(unit, addr, cache)
                self.assertIsNotNone(words, f"0x{addr:08X} not found in decomp/asm/{unit}")
                self.assertEqual((g0, g1), words,
                                 f"{where} 0x{addr:08X}: guard 0x{g0:08X} 0x{g1:08X}, "
                                 f"listing 0x{words[0]:08X} 0x{words[1]:08X}")


if __name__ == "__main__":
    unittest.main()
