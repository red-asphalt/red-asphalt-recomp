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
RETURN_RE = re.compile(r'RA_(EXACT|WRAP_RETURN)\((\w+),(?:\s*0x([0-9A-Fa-f]+)u,)?\s*0x([0-9A-Fa-f]+)u,\s*0x([0-9A-Fa-f]+)u,\s*0x([0-9A-Fa-f]+)u\)')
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
    for kind, unit, _fn, ra, g0, g1 in returns():
        out.append(("guest_returns.def", unit, ra, g0, g1))
    return out


def returns():
    """(kind, unit, wrapped function or None, return address, guards) (RA83)."""
    text = strip_comments((NATIVE / "guest_returns.def").read_text(encoding="utf-8"))
    return [(m.group(1), m.group(2), int(m.group(3), 16) if m.group(3) else None,
             *(int(m.group(k), 16) for k in (4, 5, 6))) for m in RETURN_RE.finditer(text)]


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
        self.assertTrue(any(w == "guest_returns.def" for w, *_ in found))

    def test_exact_sites_listed(self):
        """Every ra_call_exact site of a hand-written port has its line."""
        code = strip_comments((NATIVE / "race_calls.c").read_text(encoding="utf-8"))
        used = {int(a, 16) for a in re.findall(r"ra_call_exact\([^;]*?0x([0-9A-Fa-f]+)u\)", code)}
        self.assertEqual(used, {r[3] for r in returns() if r[0] == "EXACT"})
        self.assertNotRegex(code, r"\bra_call\(")

    def test_options_before_ports(self):
        """RA83: an option that wraps a guest function goes through
        ra_option_wrap and is registered before the ports, or a port of the
        same function shuts it out (quick restart, RA80 to RA82)."""
        src = NATIVE.parent
        main = strip_comments((src / "ra_main.c").read_text(encoding="utf-8"))
        ports = main.index("ra_native_register_all();")
        options = [f for f in src.glob("*.c") if f.name != "native_registry.c"
                   and "ra_option_wrap(" in f.read_text(encoding="utf-8")]
        self.assertEqual(len(options), 5)
        for f in options:
            text = strip_comments(f.read_text(encoding="utf-8"))
            with self.subTest(option=f.name):
                name = re.search(r"\nvoid (ra_\w+_register)\(void\)", text).group(1)
                self.assertLess(main.index(name + "();"), ports)
                self.assertNotIn("func_override_add", text)
                self.assertNotIn("func_override_call_original", text)

    @unittest.skipUnless(DECOMP.is_dir(), "decomp checkout not found (RA_DECOMP_ROOT)")
    def test_every_caller_of_a_wrap_listed(self):
        """RA83: the return addresses of all jals to each wrapped function."""
        want = {}
        for _kind, unit, fn, ra, *_ in returns():
            if fn is not None:
                want.setdefault((unit, fn), set()).add(ra)
        text = "".join(f.read_text(encoding="utf-8", errors="replace")
                       for unit in ("main", "race") for f in (DECOMP / unit).rglob("*.s"))
        for (unit, fn), ras in want.items():
            jals = re.findall(r"/\* [0-9A-F]+ ([0-9A-F]{8}) [0-9A-F]{8} \*/\s+jal\s+func_%08X\b" % fn, text)
            with self.subTest(function=f"{unit} 0x{fn:08X}"):
                self.assertEqual({int(a, 16) + 8 for a in jals}, ras)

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
