#!/usr/bin/env python3
"""thunk_gen.py and decomp_asm.py (RA38): register liveness, call sites and
argument origins on synthetic listings; the analysis of the RA37 pilot body
against its hand-traced thunks and the generated outputs being current
(both skipped without the decomp checkout).

  python recomp/tests/tools/test_thunk_gen.py
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

RECOMP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RECOMP / "tools" / "local"))
import decomp_asm as da  # noqa: E402
import thunk_gen as tg  # noqa: E402

DECOMP = Path(os.environ.get("RA_DECOMP_ROOT", "D:/Projects/RED-ASPHALT-PSX-decomp")) / "decomp"

A0, A1, A2, A3, V0, ZERO, SP, RA = 4, 5, 6, 7, 2, 0, 29, 31


def addiu(rt, rs, imm):
    return (9 << 26) | (rs << 21) | (rt << 16) | (imm & 0xFFFF)


def ori(rt, rs, imm):
    return (13 << 26) | (rs << 21) | (rt << 16) | (imm & 0xFFFF)


def addu(rd, rs, rt):
    return (rs << 21) | (rt << 16) | (rd << 11) | 0x21


def jal(t):
    return (3 << 26) | ((t >> 2) & 0x3FFFFFF)


def beq(rs, rt, words):
    return (4 << 26) | (rs << 21) | (rt << 16) | (words & 0xFFFF)


JR_RA = (RA << 21) | 8
NOP = 0


def listing(funcs):
    """Listing text for {address: [word | (word, mnemonic, operands)]}."""
    out = []
    for a, words in funcs.items():
        out.append(f"glabel func_{a:08X}")
        for k, w in enumerate(words):
            w, mn, ops = (w, "op", "") if isinstance(w, int) else w
            le = "".join(f"{(w >> s) & 0xFF:02X}" for s in (0, 8, 16, 24))
            out.append(f"    /* 0 {a + 4 * k:08X} {le} */  {mn} {ops}")
        out.append(f"endlabel func_{a:08X}")
    return "\n".join(out) + "\n"


class Synthetic(unittest.TestCase):
    F, G, H, B = 0x80010000, 0x80010100, 0x80010200, 0x80010300

    def program(self, funcs):
        d = Path(tempfile.mkdtemp())
        (d / "u").mkdir()
        (d / "u" / "t.s").write_text(listing(funcs), encoding="utf-8")
        return da.Program(d, ["u"])

    def test_live_in_reads_and_writes(self):
        P = self.program({
            self.F: [addu(V0, A1, ZERO), JR_RA, NOP],                       # reads a1
            self.G: [addiu(A0, ZERO, 1), addu(V0, A0, A2), JR_RA, NOP],     # a0 written first
        })
        self.assertEqual(P.callee_live(self.F), {A1})
        self.assertEqual(P.callee_live(self.G), {A2})

    def test_live_in_through_a_call_and_unknown_callee(self):
        P = self.program({
            self.F: [addu(V0, A1, ZERO), JR_RA, NOP],
            self.G: [jal(self.F), NOP, JR_RA, NOP],                         # a1 reaches F
            self.H: [jal(0x80020000), NOP, JR_RA, NOP],                     # no listing: all
        })
        self.assertEqual(P.callee_live(self.G), {A1})
        self.assertEqual(P.callee_live(self.H) & da.ALL_ARGS, da.ALL_ARGS)

    def test_site_graph_and_ambiguity(self):
        # beq skips the first call: after the entry the next call to F is
        # either site, so a thunk could not tell them apart
        P = self.program({
            self.F: [JR_RA, NOP],
            self.B: [beq(A0, ZERO, 2), NOP, jal(self.F), NOP, jal(self.F), NOP, JR_RA, NOP],
        })
        fl = P.flow(self.B)
        g = da.site_graph(fl, da.call_sites(P.funcs[self.B]))
        self.assertEqual(g[None], {2, 4})
        self.assertEqual(g[2], {4})
        self.assertEqual(g[4], set())

    def test_origins_at_a_call(self):
        P = self.program({
            self.F: [JR_RA, NOP],
            self.B: [ori(A1, ZERO, 5), jal(self.F), addiu(A2, ZERO, -2), jal(self.F), NOP, JR_RA, NOP],
        })
        fl = P.flow(self.B)
        o = da.at_call(fl, 1, A1)
        self.assertEqual(o, {("def", 0)})
        self.assertEqual(da.def_value(fl.ins[0]), ("const", 5))
        self.assertEqual(da.at_call(fl, 1, A2), {("def", 2)})               # the delay slot
        self.assertEqual(da.def_value(fl.ins[2]), ("const", 0xFFFFFFFE))
        self.assertEqual(da.at_call(fl, 1, A3), {("entry", None)})
        self.assertEqual(da.at_call(fl, 3, A1), {("call", 1)})              # carried over a call

    def test_delay_slot_definition_before_an_earlier_call(self):
        # RA38, found by the checker (race 0x80064A30): $a2 set in the first
        # call's delay slot runs before that call; at the second call it is
        # what the first callee left, not the constant
        P = self.program({
            self.F: [JR_RA, NOP],
            self.B: [jal(self.F), ori(A2, ZERO, 0x10), jal(self.F), NOP, JR_RA, NOP],
        })
        fl = P.flow(self.B)
        self.assertEqual(da.at_call(fl, 0, A2), {("def", 1)})
        self.assertEqual(da.at_call(fl, 2, A2), {("call", 0)})

    def test_symbol_load_value(self):
        lw = (0x23 << 26) | (1 << 21) | (A1 << 16) | 0x64C8
        P = self.program({self.F: [(lw, "lw", "$a1, %lo(D_800564C8)($at)"), JR_RA, NOP]})
        self.assertEqual(da.def_value(P.funcs[self.F][0]), ("lw", 0x800564C8))

    def test_thread_hazard(self):
        # RA39: a guest thread switch drops a port's host frame (main
        # 0x8001FE40 hung DEMO2: its unlock helper calls ChangeThread through
        # the BIOS B0 stub). Critical sections (syscall 1 / 2) and break error
        # traps return normally; other syscalls, the switching BIOS calls,
        # indirect calls and code with no listing do not count as safe.
        SYSCALL, BREAK, T1, T2 = 0x0000000C, 0x0000000D, 9, 10
        JR_T2 = (T2 << 21) | 8
        X, Y, Z = 0x80010400, 0x80010500, 0x80010600
        P = self.program({
            self.F: [addiu(A0, ZERO, 1), SYSCALL, JR_RA, NOP],                    # EnterCriticalSection
            self.G: [jal(self.F), NOP, BREAK, JR_RA, NOP],
            self.H: [addiu(T2, ZERO, 0xB0), JR_T2, addiu(T1, ZERO, 0x10)],        # ChangeThread
            self.B: [jal(self.F), NOP, jal(self.H), NOP, JR_RA, NOP],             # unlock: reaches it
            X: [addiu(T2, ZERO, 0xB0), JR_T2, addiu(T1, ZERO, 0x0B)],             # TestEvent
            Y: [addiu(A0, ZERO, 3), SYSCALL, JR_RA, NOP],
            Z: [(0x0040F809, "jalr", "$v0"), NOP, JR_RA, NOP],
        })
        self.assertIsNone(P.thread_hazard(self.G))
        self.assertIsNone(P.thread_hazard(X))
        self.assertIn("ChangeThread", P.thread_hazard(self.B))
        self.assertIn(f"0x{self.H:08X}", P.thread_hazard(self.B))                 # the call path
        self.assertIn("syscall 3", P.thread_hazard(Y))
        self.assertIn("indirect call", P.thread_hazard(Z))
        self.assertIn("no code", P.thread_hazard(0x80020000))

    def test_thread_hazard_through_a_call_cycle(self):
        # A recursive cache once could store a cycle member as safe while its
        # caller was still being analysed; the walk must see the hazard from
        # any entry of the cycle.
        T1, T2 = 9, 10
        JR_T2 = (T2 << 21) | 8
        P = self.program({
            self.F: [jal(self.G), NOP, JR_RA, NOP],
            self.G: [jal(self.F), NOP, jal(self.H), NOP, JR_RA, NOP],
            self.H: [addiu(T2, ZERO, 0xB0), JR_T2, addiu(T1, ZERO, 0x10)],
        })
        self.assertIsNotNone(P.thread_hazard(self.G))
        self.assertIsNotNone(P.thread_hazard(self.F))

    def test_v0_dead_after_calls(self):
        P = self.program({
            self.F: [addiu(V0, ZERO, 3), JR_RA, NOP],
            self.G: [jal(self.F), NOP, addiu(V0, ZERO, 0), JR_RA, NOP],    # writes $v0 first
        })
        self.assertTrue(P.v0_dead_after_calls(self.F))
        P = self.program({
            self.F: [addiu(V0, ZERO, 3), JR_RA, NOP],
            self.G: [jal(self.F), NOP, addu(A0, V0, ZERO), JR_RA, NOP],    # reads it
        })
        self.assertFalse(P.v0_dead_after_calls(self.F))
        self.assertFalse(P.v0_dead_after_calls(self.F, data_text=f".word func_{self.F:08X}"))


class CSide(unittest.TestCase):
    def body(self, text):
        d = Path(tempfile.mkdtemp())
        p = d / "race_80010300.c"
        p.write_text(text, encoding="utf-8")
        return tg.Body(p)

    def test_host_local_array_is_found(self):
        b = self.body("#ifdef NON_MATCHING\n#include \"psx_mem.h\"\nvoid func_80020000(void *a, void *b);\n"
                      "void func_80010300(psx_u32 x)\n{\n    psx_u32 d[3];\n    func_80020000(d, &d);\n}\n#endif\n")
        self.assertIn("func_80020000", b.callees)
        self.assertEqual(sorted(set(b.host_local_args())), [("func_80020000", "d")])

    def test_types(self):
        self.assertEqual(tg.CType("short").to_reg("x"), "(uint32_t)(int32_t)(x)")
        self.assertEqual(tg.CType("psx_u32").to_reg("x"), "(uint32_t)(x)")
        self.assertEqual(tg.CType("RaceBodyPace *").c(), "void *")
        self.assertTrue(tg.CType("float").float)


class Accept(unittest.TestCase):
    """RA40: accepted bodies are pinned to their source; a changed source is
    reported (and left opt-in by the build)."""

    def setUp(self):
        d = Path(tempfile.mkdtemp())
        (d / "src_nonmatching" / "race").mkdir(parents=True)
        self.src = d / "src_nonmatching" / "race" / "race_80010000.c"
        self.src.write_bytes(b"int x;\n")
        self.toml = d / "calls.toml"
        self.toml.write_text('# list\n[[body]]\nfile = "race/race_80010000.c"\nname = "A"\ncredit = 3\n\n'
                             '[[body]]\nfile = "race/race_80010000.c"\nname = "B"\ncredit = 4\n',
                             encoding="utf-8")
        self.saved = tg.CONFIG, tg.DECOMP
        tg.CONFIG, tg.DECOMP = self.toml, d

    def tearDown(self):
        tg.CONFIG, tg.DECOMP = self.saved

    def test_accept_pins_and_replaces(self):
        h = tg.source_hash(self.src)
        self.assertEqual(len(h), 16)
        self.assertEqual(tg.accept(["B", "A"]), 0)
        self.assertEqual(tg.accept(["A"]), 0)                               # again: one pin
        text = self.toml.read_text(encoding="utf-8")
        self.assertEqual(text.count(f'accepted = "{h}"'), 2)
        self.assertIn(f'credit = 3\naccepted = "{h}"\n\n', text)
        self.assertTrue(text.endswith(f'credit = 4\naccepted = "{h}"\n'))
        self.assertEqual(tg.changed_pins(tg.load_config()), [])
        self.assertEqual(tg.accept(["C"]), 2)

    def test_changed_source_is_reported(self):
        tg.accept(["A"])
        self.src.write_bytes(b"int y;\n")
        self.assertEqual(tg.changed_pins(tg.load_config()), ["A"])

    def test_leaf_bodies_are_pinned_too(self):
        # RA41: hand-wired leaves are listed as [[leaf]] for their pins only
        with open(self.toml, "a", encoding="utf-8", newline="\n") as f:
            f.write('\n[[leaf]]\nfile = "race/race_80010000.c"\nname = "L"\n')
        self.assertEqual(tg.accept(["L"]), 0)
        self.assertEqual([e["name"] for e in tg.load_leaves()], ["L"])
        self.assertTrue(tg.load_leaves()[0]["accepted"])
        self.assertEqual(len(tg.load_config()), 2)                          # not a body
        self.src.write_bytes(b"int z;\n")
        self.assertEqual(tg.changed_pins(tg.load_leaves()), ["L"])


@unittest.skipUnless((DECOMP / "asm").is_dir(), "decomp checkout not found")
class Decomp(unittest.TestCase):
    def test_pilot_matches_the_hand_traced_thunks(self):
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "race" / "race_80077C40.c"))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual(a.frame, 0x30)
        by = {s.addr: s for s in a.sites}
        self.assertEqual(sorted(by), [0x80077CA8, 0x80077DAC, 0x80077E78])
        self.assertEqual(by[0x80077DAC].regs[A1], ("lw", 0x800564C8))      # RA37: D_800564C8
        self.assertEqual(by[0x80077E78].regs[A2], ("lw", 0x800564C8))
        self.assertEqual(by[0x80077CA8].regs[A2], ("keep",))                # the entry value

    def test_thread_switching_body_is_rejected(self):
        # RA39: main 0x8001FE40 hung DEMO2 when run for real; its third callee
        # (0x80025248, an unlock) reaches ChangeThread
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "main" / "main_8001FE40.c"))
        self.assertFalse(a.ok)
        self.assertTrue(any("0x80025248" in e and "ChangeThread" in e for e in a.errors), a.errors)

    @unittest.skipUnless(tg.CONFIG.exists(), "no decomp_calls.toml")
    def test_outputs_are_current(self):
        self.assertEqual(tg.generate(check=True), 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)
