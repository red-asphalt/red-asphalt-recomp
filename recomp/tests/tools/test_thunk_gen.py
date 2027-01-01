#!/usr/bin/env python3
"""thunk_gen.py and decomp_asm.py (RA38): register liveness, call sites and
argument origins on synthetic listings; the analysis of the RA37 pilot body
against its hand-traced thunks and the generated outputs being current
(both skipped without the decomp checkout). resume_xform.py (RA43, RA44):
the transform, its refusals and the record liveness on synthetic bodies.
C call tags (RA48): anchors and literals on synthetic C, two decomp bodies.
c_lower.py (RA81): the same calls and values as the body it rewrites (gcc).

  python recomp/tests/tools/test_thunk_gen.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

RECOMP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RECOMP / "tools" / "local"))
import c_flow  # noqa: E402
import c_lower  # noqa: E402
import decomp_asm as da  # noqa: E402
import thunk_gen as tg  # noqa: E402
import resume_xform as rx  # noqa: E402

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


def lui(rt, imm):
    return (15 << 26) | (rt << 16) | (imm & 0xFFFF)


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

    def test_full_unaligned_word_load_writes_its_register(self):
        # RA77: lwl rt, off+3(rs) / lwr rt, off(rs) (either order) write all
        # of rt, so rt before the pair is not read; one half alone, offsets
        # that are not 3 apart, or a pair into its own base still read it
        def ld(op, rt, off, rs):
            return (op << 26) | (rs << 21) | (rt << 16) | (off & 0xFFFF)
        LWL, LWR = 0x22, 0x26
        P = self.program({
            self.F: [ld(LWL, V0, 0x5B, A0), ld(LWR, V0, 0x58, A0), JR_RA, NOP],
            self.G: [ld(LWR, V0, 0x10, A1), ld(LWL, V0, 0x13, A1), JR_RA, NOP],
            self.H: [ld(LWL, V0, 0x5B, A0), JR_RA, NOP],
            self.B: [ld(LWL, V0, 0x17, A0), ld(LWR, V0, 0x10, A0), JR_RA, NOP],
        })
        self.assertNotIn(V0, P.callee_live(self.F))
        self.assertNotIn(V0, P.callee_live(self.G))
        self.assertIn(V0, P.callee_live(self.H))
        self.assertIn(V0, P.callee_live(self.B))

    def test_full_word_load_after_a_call_leaves_its_v0_dead(self):
        # RA77: race 0x80082898 loads $v0 by lwl / lwr at 0x80082A98 after
        # its call of 0x800835D4, so that callee's $v0 is dead; so are main
        # 0x8001B588's and 0x800270B0's, whose callers' $v0 reached such a load
        self.assertIs(tg._v0_dead_fn("race", 0x800835D4, ()), True)
        self.assertIs(tg._v0_dead_fn("main", 0x8001B588, ()), True)
        self.assertIs(tg._v0_dead_fn("main", 0x800270B0, ()), True)

    def test_function_inside_another_glabel_is_a_piece(self):
        # RA78: splat lists several library functions as one (main
        # func_8003A960 holds 0x8003AD90); a piece after a jr $ra, its slot
        # and nop padding that something calls is its own function; one
        # nothing names, one not after a return, or one whose branch leaves
        # it is not, nor a return's delay slot
        F = self.F
        P = self.program({
            F: [addu(V0, A0, ZERO), JR_RA, NOP, NOP,                        # F .. F+0xC
                addu(V0, A1, ZERO), JR_RA, NOP,                             # F+0x10: called
                addu(V0, A2, ZERO), JR_RA, NOP,                             # F+0x1C: uncalled
                addu(V0, A3, ZERO), beq(A0, ZERO, 0x40), NOP, JR_RA, NOP],  # F+0x28: leaves
            self.G: [jal(F + 0x10), NOP, jal(F + 0x18), NOP, jal(F + 0x28), NOP, JR_RA, NOP],
        })
        p = P.piece(F + 0x10)
        self.assertEqual([i.addr for i in p], [F + 0x10, F + 0x14, F + 0x18])
        self.assertEqual(P.callee_live(F + 0x10), {A1})
        self.assertIsNone(P.piece(F + 0x1C))                                # nothing names it
        self.assertIsNone(P.piece(F + 0x18))                                # a return's slot
        self.assertIsNone(P.piece(F + 0x28))                                # a branch leaves it
        self.assertIs(P.piece(F), P.funcs[F])                               # its own glabel

    def test_live_in_through_a_call_and_unknown_callee(self):
        P = self.program({
            self.F: [addu(V0, A1, ZERO), JR_RA, NOP],
            self.G: [jal(self.F), NOP, JR_RA, NOP],                         # a1 reaches F
            self.H: [jal(0x80020000), NOP, JR_RA, NOP],                     # no listing: all
        })
        self.assertEqual(P.callee_live(self.G), {A1})
        self.assertEqual(P.callee_live(self.H) & da.ALL_ARGS, da.ALL_ARGS)

    def test_printf_reads_its_format_arguments(self):
        # RA46: printf is variadic; a constant format string says how many
        # argument registers a call reads.
        pf, fmt0, fmt2 = 0x80028B60, 0x80010500, 0x80010510
        P = self.program({
            pf: [addu(V0, A1, A2), addu(V0, V0, A3), JR_RA, NOP],
            self.F: [lui(A0, 0x8001), jal(pf), addiu(A0, A0, 0x0500), JR_RA, NOP],
            self.G: [lui(A0, 0x8001), addiu(A0, A0, 0x0510), jal(pf), NOP, JR_RA, NOP],
            self.H: [jal(pf), NOP, JR_RA, NOP],                             # format unknown
        })
        d = P._root / "u" / "data.s"
        d.write_text(f'    /* 0 {fmt0:08X} */ .asciz "exit_cs err\\n"\n'
                     f'    /* 0 {fmt2:08X} */ .asciz "%d %% %s"\n', encoding="utf-8")
        self.assertEqual(P.callee_live(self.F), set())
        self.assertEqual(P.callee_live(self.G), {A1, A2})
        self.assertEqual(P.callee_live(self.H), {A1, A2, A3})
        self.assertEqual([da.format_args(s) for s in ("x\\n", "%d", "%5.2f %*d %%", "%s%c")], [0, 1, 3, 2])

    def test_printf_format_set_on_joined_paths(self):
        # RA57: libgpu's RECT check sets $a0 to "%s:bad RECT" or "%s:" on two
        # paths that join before its print call; the call reads one
        # argument register per conversion of the larger format
        pf, f1, f2 = 0x80028B60, 0x80010500, 0x80010510
        T0 = 8

        def fmt(lbl, other=None):
            hi = (lui(A0, 0x8001), "lui", f"$a0, %hi(D_{lbl:08X})")
            lo = (addiu(A0, A0, lbl & 0xFFFF), "addiu", f"$a0, $a0, %lo(D_{lbl:08X})")
            return hi, lo
        h1, l1 = fmt(f1)
        h2, l2 = fmt(f2)
        body = [beq(T0, ZERO, 4), NOP, h1, beq(ZERO, ZERO, 3), l1, h2, l2, jal(pf), NOP, JR_RA, NOP]
        bad = [beq(T0, ZERO, 4), NOP, h1, beq(ZERO, ZERO, 3), l1, addu(A0, A3, ZERO), NOP, jal(pf), NOP,
               JR_RA, NOP]
        P = self.program({
            pf: [addu(V0, A1, A2), addu(V0, V0, A3), JR_RA, NOP],
            self.F: body,
            self.G: bad,                                                    # one path unknown
        })
        d = P._root / "u" / "data.s"
        d.write_text(f'    /* 0 {f1:08X} */ .asciz "%s:bad RECT"\n'
                     f'    /* 0 {f2:08X} */ .asciz "%s:%d"\n', encoding="utf-8")
        self.assertEqual(P.callee_live(self.F), {A1, A2})
        self.assertEqual(P.callee_live(self.G), {A1, A2, A3})

    def test_for_init_call_is_a_resume_point(self):
        # RA60: menus 0x8006C590 waits with `for (r = func_80023224(); r <
        # 7; r++)`; the call in the first clause is a resume point
        b = tg.Body(DECOMP / "src_nonmatching" / "menus" / "menus_8006C590.c")
        a = tg.Analysis(b)
        self.assertTrue(a.ok, a.errors)
        pts = [p for p in a.plan.points if p.init]
        self.assertEqual([p.callee for p in pts], ["func_80023224"])

    def test_call_after_else_is_not_a_declaration(self):
        # RA58: menus 0x800710F0 ends an if with "else\n
        # func_800194C8_guest(0x28, 0x6A, ADDR_D_8005FB78);", which has the
        # shape of a declaration (type "else"); the real declaration wins
        b = tg.Body(DECOMP / "src_nonmatching" / "menus" / "menus_800710F0.c")
        p = b.callees["func_800194C8_guest"]
        self.assertTrue(p.ret.void)
        self.assertEqual(len(p.params), 3)
        self.assertTrue(all(x.known for x in p.params))
        a = tg.Analysis(b)
        self.assertTrue(a.ok, a.errors)

    def test_libgpu_rect_check_reads_its_name(self):
        # RA57: LoadImage (main 0x8003418C) reads only its RECT and data
        # pointers; its RECT check prints through D_8004E838 (printf) with a
        # one-conversion format on either path, so menus 0x80076404 does not
        # read the $a2 its caller leaves
        P = tg.program("menus")
        self.assertEqual(P.callee_live(0x80033F34), {A0, A1})
        self.assertEqual(P.callee_live(0x8003418C), {A0, A1})
        self.assertEqual(P.callee_live(0x80076404), {A0})
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "menus" / "menus_800765B0.c"))
        self.assertTrue(a.ok, a.errors)

    def test_bios_stub_reads_its_arguments(self):
        # RA46: a BIOS call stub reads the argument registers of its
        # function; one not in BIOS_ARGS still reads all four.
        def stub(vec, fn):
            return [addiu(10, ZERO, vec), (10 << 21) | 8, addiu(9, ZERO, fn)]
        P = self.program({
            self.F: stub(0xB0, 0x10),                                       # ChangeThread(a0)
            self.G: stub(0xB0, 0x35),                                       # write(a0, a1, a2)
            self.H: stub(0xB0, 0x7F),                                       # not listed
        })
        self.assertEqual(P.bios_stub(self.F), (0xB0, 0x10))
        self.assertEqual(P.callee_live(self.F), {A0})
        self.assertEqual(P.callee_live(self.G), {A0, A1, A2})
        self.assertEqual(P.callee_live(self.H) & da.ALL_ARGS, da.ALL_ARGS)
        # RA87: and counts as writing its argument home area, so a caller's
        # resume record starts above it
        self.assertEqual(tg.da_caller_area_stores(P, self.G), [0, 4, 8, 12])

    def test_stub_contract_reads_its_arguments(self):
        # RA63: a reviewed stub contract (the decomp's stub-contracts.json)
        # names the argument words a function reads, when the listing's bytes
        # at its address hash to the contract's; otherwise the listing says.
        import hashlib
        import json
        words = [beq(A0, ZERO, 2), NOP, addu(V0, A2, ZERO), addu(V0, A0, ZERO), JR_RA, NOP]
        P0 = self.program({self.F: words})
        self.assertEqual(P0.callee_live(self.F), {A0, A2})              # the listing: a2 too
        h = hashlib.sha256(b"".join(w.to_bytes(4, "little") for w in words)).hexdigest()

        def with_contract(sha, image="u", args=1):
            d = Path(tempfile.mkdtemp())
            (d / "u").mkdir()
            (d / "u" / "t.s").write_text(listing({self.F: words}), encoding="utf-8")
            c = d / "contracts.json"
            c.write_text(json.dumps({"contracts": [{
                "image": image, "address": f"0x{self.F:08X}", "size": 4 * len(words),
                "original_sha256": sha, "stub": {"args": args}}]}), encoding="utf-8")
            return da.Program(d, ["u"], contracts=c)
        self.assertEqual(with_contract(h).callee_live(self.F), {A0})
        self.assertEqual(with_contract("00" * 32).callee_live(self.F), {A0, A2})      # other bytes
        self.assertEqual(with_contract(h, image="race").callee_live(self.F), {A0, A2})  # other image
        self.assertEqual(with_contract(h, args=0).callee_live(self.F), set())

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
        P = self.program({self.F: [(lui(1, 0x8005), "lui", "$at, %hi(D_800564C8)"),
                                   (lw, "lw", "$a1, %lo(D_800564C8)($at)"), JR_RA, NOP]})
        fl = P.flow(self.F)
        self.assertEqual(da.def_value(fl.ins[1], fl, 1), ("lw", 0x800564C8))
        self.assertIsNone(da.def_value(fl.ins[1]))          # no flow: the base is unknown

    def test_indexed_symbol_load_has_no_value(self):
        # RA79, found by the checker (main 0x8001B55C): `lui $at, %hi(D_X);
        # addu $at, $at, $v0; lw $v0, %lo(D_X)($at)` reads D_X[i], not D_X
        lw = (0x23 << 26) | (1 << 21) | (V0 << 16) | 0x46F4
        P = self.program({self.F: [(lui(1, 0x8005), "lui", "$at, %hi(D_800546F4)"),
                                   (addu(1, 1, V0), "addu", "$at, $at, $v0"),
                                   (lw, "lw", "$v0, %lo(D_800546F4)($at)"), JR_RA, NOP]})
        fl = P.flow(self.F)
        self.assertIsNone(da.def_value(fl.ins[2], fl, 2))

    def test_load_written_before_its_use_has_no_value(self):
        # RA80, found by the checker (main 0x80018828): $v0 = D_X at the
        # return, but the function may clear D_X after the load; the thunk
        # reads D_X at the return
        lw = (0x23 << 26) | (28 << 21) | (V0 << 16) | 0x0484
        sw = (0x2B << 26) | (28 << 21) | 0x0484
        sh = (0x29 << 26) | (A1 << 21) | (3 << 16) | 0x0096       # sh $v1, 0x96($a1)
        swo = (0x2B << 26) | (28 << 21) | 0x0490                  # another symbol
        LW = (lw, "lw", "$v0, %gp_rel(D_80054818)($gp)")
        for body, taken, want in (
                ([LW, (sw, "sw", "$zero, %gp_rel(D_80054818)($gp)"), JR_RA, NOP], None, None),
                ([LW, JR_RA, (sw, "sw", "$zero, %gp_rel(D_80054818)($gp)")], None, None),  # slot
                ([LW, (swo, "sw", "$zero, %gp_rel(D_80054824)($gp)"), JR_RA, NOP], None, "lw"),
                ([LW, (sh, "sh", "$v1, 0x96($a1)"), JR_RA, NOP], None, None),
                ([LW, (sh, "sh", "$v1, 0x96($a1)"), JR_RA, NOP], lambda a: False, "lw"),
                ([LW, (sh, "sh", "$v1, 0x96($a1)"), JR_RA, NOP], lambda a: True, None)):
            fl = self.program({self.F: body}).flow(self.F)
            v = da.def_value(fl.ins[0], fl, 0, fl.exits, taken)
            self.assertEqual(v and v[0], want, body)
            self.assertEqual(da.def_value(fl.ins[0], fl, 0), ("lw", 0x80054818))   # no use point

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

    def test_v0_returned_to_a_caller(self):
        # RA54: G returns what F left in $v0, so G's callers decide
        H = 0x80010200
        tail = [jal(self.F), NOP, JR_RA, NOP]
        P = self.program({
            self.F: [addiu(V0, ZERO, 3), JR_RA, NOP],
            self.G: tail,
            H: [jal(self.G), NOP, addu(A0, V0, ZERO), JR_RA, NOP],         # reads it
        })
        self.assertFalse(P.v0_dead_after_calls(self.F))
        self.assertFalse(P.v0_dead_after_calls(self.F, outer=lambda a: False))
        self.assertTrue(P.v0_dead_after_calls(self.F, outer=lambda a: True))
        P = self.program({
            self.F: [addiu(V0, ZERO, 3), JR_RA, NOP],
            self.G: tail,
            H: [jal(self.G), NOP, addiu(V0, ZERO, 0), JR_RA, NOP],         # writes it first
        })
        self.assertTrue(P.v0_dead_after_calls(self.F))


def lw(rt, base, imm, ops=""):
    return ((0x23 << 26) | (base << 21) | (rt << 16) | (imm & 0xFFFF), "lw", ops)


def sw(rt, base, imm, ops=""):
    return ((0x2B << 26) | (base << 21) | (rt << 16) | (imm & 0xFFFF), "sw", ops)


def jalr(rs):
    return (rs << 21) | (RA << 11) | 9


V1 = 3


class Pointers(unittest.TestCase):
    """RA49: calls through a pointer whose targets the listings fix."""
    F, G, H = Synthetic.F, Synthetic.G, Synthetic.H
    program = Synthetic.program
    PTR, TAB, PT = 0x80010800, 0x80010810, 0x80010820
    C, S, K = 0x80010400, 0x80010500, 0x80010600

    def data(self, P, words):
        """Data words {address: (label or None, operand)}."""
        out = []
        for a, (label, op) in sorted(words.items()):
            if label:
                out.append(f"dlabel {label}")
            v = int(op.split("_")[-1], 16) if "_" in op else int(op, 0)
            le = "".join(f"{(v >> s) & 0xFF:02X}" for s in (0, 8, 16, 24))
            out.append(f"    /* 0 {a:08X} {le} */ .word {op}")
        (P._root / "u" / "data.s").write_text("\n".join(out) + "\n", encoding="utf-8")

    def call_through(self, sym, off=None):
        """lui/lw of D_sym, an optional lw at off through it, jalr."""
        hi = (lui(V0, 0x8001), "lui", f"$v0, %hi(D_{sym:08X})")
        body = [hi, lw(V0, V0, sym & 0xFFFF, f"$v0, %lo(D_{sym:08X})($v0)")]
        if off is not None:
            body.append(lw(V0, V0, off, f"$v0, 0x{off:X}($v0)"))
        return body + [NOP, jalr(V0), NOP, JR_RA, NOP]

    def test_pointer_variable_and_its_setter(self):
        # D_PTR starts as F; S stores G, called from K: the call reads what
        # F or G reads; the indexed load of the same variable is no pointer
        P = self.program({
            self.F: [addu(V0, A1, ZERO), JR_RA, NOP],
            self.G: [addu(V0, A2, ZERO), JR_RA, NOP],
            self.C: self.call_through(self.PTR),
            self.S: [(lui(V0, 0x8001), "lui", f"$v0, %hi(func_{self.G:08X})"),
                     (addiu(V0, V0, self.G & 0xFFFF), "addiu", f"$v0, $v0, %lo(func_{self.G:08X})"),
                     (lui(1, 0x8001), "lui", f"$at, %hi(D_{self.PTR:08X})"),
                     sw(V0, 1, self.PTR & 0xFFFF, f"$v0, %lo(D_{self.PTR:08X})($at)"), JR_RA, NOP],
            self.K: [jal(self.S), NOP, JR_RA, NOP],
        })
        self.data(P, {self.PTR: (f"D_{self.PTR:08X}", f"func_{self.F:08X}")})
        fl = P.flow(self.C)
        self.assertEqual(P.jalr_targets(fl, 3), {self.F, self.G})
        self.assertEqual(P.callee_live(self.C), {A1, A2})

    def test_setter_argument_and_dead_store(self):
        # S stores its argument; every caller passes G. A store in code
        # nothing reaches (after a jr $ra, never named) does not count.
        dead = self.S + 0x14
        P = self.program({
            self.F: [addu(V0, A1, ZERO), JR_RA, NOP],
            self.G: [addu(V0, A2, ZERO), JR_RA, NOP],
            self.C: self.call_through(self.PTR),
            self.S: [(lui(1, 0x8001), "lui", f"$at, %hi(D_{self.PTR:08X})"),
                     sw(A0, 1, self.PTR & 0xFFFF, f"$a0, %lo(D_{self.PTR:08X})($at)"), JR_RA, NOP,
                     NOP, sw(A1, 1, self.PTR & 0xFFFF, f"$a1, %lo(D_{self.PTR:08X})($at)"), JR_RA, NOP],
            self.K: [(lui(A0, 0x8001), "lui", f"$a0, %hi(func_{self.G:08X})"), jal(self.S),
                     (addiu(A0, A0, self.G & 0xFFFF), "addiu", f"$a0, $a0, %lo(func_{self.G:08X})"),
                     JR_RA, NOP],
        })
        self.data(P, {self.PTR: (f"D_{self.PTR:08X}", "0x00000000")})
        self.assertFalse(P.reachable(dead))
        self.assertEqual(P.pointer_values(self.PTR), {self.G})
        self.assertEqual(P.callee_live(self.C), {A2})

    def test_branch_to_a_piece_start_keeps_it_live(self):
        # RA50: the code after S's first jr $ra is entered by a branch to
        # its first instruction, so its store counts
        start = self.S + 0x10
        P = self.program({
            self.F: [addu(V0, A1, ZERO), JR_RA, NOP],
            self.G: [addu(V0, A2, ZERO), JR_RA, NOP],
            self.C: self.call_through(self.PTR),
            self.S: [(lui(1, 0x8001), "lui", f"$at, %hi(D_{self.PTR:08X})"),
                     sw(A0, 1, self.PTR & 0xFFFF, f"$a0, %lo(D_{self.PTR:08X})($at)"), JR_RA, NOP,
                     sw(A1, 1, self.PTR & 0xFFFF, f"$a1, %lo(D_{self.PTR:08X})($at)"), JR_RA, NOP],
            self.K: [beq(ZERO, ZERO, (start - (self.K + 4)) // 4), NOP, JR_RA, NOP],
        })
        self.data(P, {self.PTR: (f"D_{self.PTR:08X}", "0x00000000")})
        self.assertTrue(P.reachable(start))
        self.assertIsNone(P.pointer_values(self.PTR))

    def test_unknown_pointer_reads_everything(self):
        # the variable's address taken: anything may store to it
        P = self.program({
            self.F: [addu(V0, A1, ZERO), JR_RA, NOP],
            self.C: self.call_through(self.PTR),
            self.K: [(addiu(A0, A0, self.PTR & 0xFFFF), "addiu", f"$a0, $a0, %lo(D_{self.PTR:08X})"),
                     JR_RA, NOP],
        })
        self.data(P, {self.PTR: (f"D_{self.PTR:08X}", f"func_{self.F:08X}")})
        self.assertIsNone(P.jalr_targets(P.flow(self.C), 3))
        self.assertEqual(P.callee_live(self.C) & da.ALL_ARGS, da.ALL_ARGS)

    def test_table_through_a_pointer(self):
        # D_PT holds D_TAB; entry 4 starts empty and K stores G through the
        # loaded pointer; entry 0 is F
        P = self.program({
            self.F: [addu(V0, A1, ZERO), JR_RA, NOP],
            self.G: [addu(V0, A2, ZERO), JR_RA, NOP],
            self.C: self.call_through(self.PT, 4),
            self.H: self.call_through(self.PT, 0),
            self.K: [(lui(V1, 0x8001), "lui", f"$v1, %hi(D_{self.PT:08X})"),
                     lw(V1, V1, self.PT & 0xFFFF, f"$v1, %lo(D_{self.PT:08X})($v1)"),
                     (lui(V0, 0x8001), "lui", f"$v0, %hi(func_{self.G:08X})"),
                     (addiu(V0, V0, self.G & 0xFFFF), "addiu", f"$v0, $v0, %lo(func_{self.G:08X})"),
                     sw(V0, V1, 4, "$v0, 0x4($v1)"), JR_RA, NOP],
        })
        self.data(P, {self.TAB: (f"D_{self.TAB:08X}", f"func_{self.F:08X}"),
                      self.TAB + 4: (None, "0x00000000"),
                      self.PT: (f"D_{self.PT:08X}", f"D_{self.TAB:08X}")})
        self.assertEqual(P.table_values(self.PT), {0: {self.F}, 4: {self.G}})   # up to the next dlabel
        self.assertEqual(P.callee_live(self.C), {A2})
        self.assertEqual(P.callee_live(self.H), {A1})


class Callbacks(unittest.TestCase):
    """RA52: where a function's address goes (calls_of): a callback slot,
    a pointer table at a fixed offset, and the cases it refuses."""
    F, S, K, C, D, X = 0x80010000, 0x80010100, 0x80010200, 0x80010300, 0x80010400, 0x80010500
    SLOT, PTR, TAB = 0x80010800, 0x80010810, 0x80010820
    program = Synthetic.program

    def data(self, P, blocks):
        """dlabel blocks {start: [operand, ...]}, each with its enddlabel."""
        out = []
        for a, ops in sorted(blocks.items()):
            out.append(f"dlabel D_{a:08X}")
            for k, op in enumerate(ops):
                v = int(op.split("_")[-1], 16) if "_" in op else int(op, 0)
                le = "".join(f"{(v >> s) & 0xFF:02X}" for s in (0, 8, 16, 24))
                out.append(f"    /* 0 {a + 4 * k:08X} {le} */ .word {op}")
            out.append(f"enddlabel D_{a:08X}")
        (P._root / "u" / "data.s").write_text("\n".join(out) + "\n", encoding="utf-8")

    def register(self, sym):
        """K: pass F's address to S."""
        return [(lui(A0, 0x8001), "lui", f"$a0, %hi(func_{self.F:08X})"), jal(self.S),
                (addiu(A0, A0, self.F & 0xFFFF), "addiu", f"$a0, $a0, %lo(func_{self.F:08X})"), JR_RA, NOP]

    def dispatch(self, sym, off, after):
        """Load D_sym (and the word at off through it), call it, then after."""
        body = [(lui(V0, 0x8001), "lui", f"$v0, %hi(D_{sym:08X})"),
                lw(V0, V0, sym & 0xFFFF, f"$v0, %lo(D_{sym:08X})($v0)")]
        if off is not None:
            body.append(lw(V0, V0, off, f"$v0, 0x{off:X}($v0)"))
        return body + [NOP, jalr(V0), NOP, after, JR_RA, NOP]

    def slot_program(self, after, setter=None):
        P = self.program({
            self.F: [JR_RA, NOP],
            self.S: setter or [(lui(1, 0x8001), "lui", f"$at, %hi(D_{self.SLOT:08X})"),
                               sw(A0, 1, self.SLOT & 0xFFFF, f"$a0, %lo(D_{self.SLOT:08X})($at)"), JR_RA, NOP],
            self.K: self.register(self.SLOT),
            self.C: self.dispatch(self.SLOT, None, after),
        })
        self.data(P, {self.SLOT: ["0x00000000"]})
        return P

    def test_callback_slot(self):
        # F is passed to a setter that keeps it in a slot; the dispatcher
        # calls the slot and writes $v0 before reading it
        P = self.slot_program(addiu(V0, ZERO, 0))
        sites = P.calls_of(self.F)
        self.assertEqual([fl.ins[j].addr for _, fl, j in sites], [self.C + 12])
        self.assertTrue(P.v0_dead_after_calls(self.F))

    def test_callback_slot_caller_reads_v0(self):
        P = self.slot_program(addu(A0, V0, ZERO))
        self.assertFalse(P.v0_dead_after_calls(self.F))

    def test_refused_when_given_to_the_bios(self):
        # the setter hands the address to a BIOS function (B0:08 OpenEvent):
        # what calls it then is not shown
        T1, T2 = 9, 10
        stub = [addiu(T2, ZERO, 0xB0), (T2 << 21) | 8, addiu(T1, ZERO, 0x08)]
        P = self.program({
            self.F: [JR_RA, NOP],
            self.S: [jal(self.X), NOP, JR_RA, NOP],
            self.X: stub,
            self.K: self.register(None),
        })
        self.assertIsNone(P.calls_of(self.F))
        self.assertIn("BIOS", P.calls_why)
        self.assertFalse(P.v0_dead_after_calls(self.F))

    def test_pointer_table_offset(self):
        # D_PTR holds the table's address and is never written; S stores F
        # at +4 through it. Only the call through +4 can reach F: the call
        # through +0 reads $v0 afterwards and does not count
        P = self.program({
            self.F: [JR_RA, NOP],
            self.S: [(lui(V1, 0x8001), "lui", f"$v1, %hi(D_{self.PTR:08X})"),
                     lw(V1, V1, self.PTR & 0xFFFF, f"$v1, %lo(D_{self.PTR:08X})($v1)"), NOP,
                     sw(A0, V1, 4, "$a0, 0x4($v1)"), JR_RA, NOP],
            self.K: self.register(None),
            self.C: self.dispatch(self.PTR, 0, addu(A0, V0, ZERO)),
            self.D: self.dispatch(self.PTR, 4, addiu(V0, ZERO, 0)),
        })
        self.data(P, {self.PTR: [f"D_{self.TAB:08X}"], self.TAB: ["0x00000000", "0x00000000"]})
        sites = P.calls_of(self.F)
        self.assertEqual([fl.ins[j].addr for _, fl, j in sites], [self.D + 16])
        self.assertTrue(P.v0_dead_after_calls(self.F))

    def key_program(self, table, written=False):
        """D walks the key / handler table its $a2 gives (declared as a
        KEY_TABLES walk) and calls a handler; K passes D_TAB to D."""
        funcs = {
            self.F: [JR_RA, NOP],
            self.D: [lw(V1, A2, 4, "$v1, 0x4($a2)"), NOP, jalr(V1), NOP, addiu(V0, ZERO, 0), JR_RA, NOP],
            self.K: [(lui(A2, 0x8001), "lui", f"$a2, %hi(D_{self.TAB:08X})"), jal(self.D),
                     (addiu(A2, A2, self.TAB & 0xFFFF), "addiu", f"$a2, $a2, %lo(D_{self.TAB:08X})"),
                     JR_RA, NOP],
        }
        if written:
            funcs[self.S] = [(lui(1, 0x8001), "lui", f"$at, %hi(D_{self.TAB:08X} + 0x4)"),
                             sw(ZERO, 1, (self.TAB + 4) & 0xFFFF, f"$zero, %lo(D_{self.TAB:08X} + 0x4)($at)"),
                             JR_RA, NOP]
        P = self.program(funcs)
        self.data(P, {self.TAB: table})
        return P

    def key_targets(self, P):
        fl = P.flow(self.D)
        return P.jalr_targets(fl, 2)

    def test_key_table(self):
        # the walk's handlers are the table's, up to its zero key; F is
        # called only there and $v0 is written after
        with mock.patch.dict(da.KEY_TABLES, {self.D + 8: (self.D, A2, 8, 4)}):
            P = self.key_program(["0x00000001", f"func_{self.F:08X}", "0x00000000", "0x00000000"])
            self.assertEqual(self.key_targets(P), {self.F})
            self.assertEqual([fl.ins[j].addr for _, fl, j in P.calls_of(self.F)], [self.D + 8])
            self.assertTrue(P.v0_dead_after_calls(self.F))

    def test_key_table_refused(self):
        # no zero key inside the table, or a store into it: not shown
        with mock.patch.dict(da.KEY_TABLES, {self.D + 8: (self.D, A2, 8, 4)}):
            P = self.key_program(["0x00000001", f"func_{self.F:08X}"])
            self.assertIsNone(self.key_targets(P))
            self.assertIsNone(P.calls_of(self.F))
            P = self.key_program(["0x00000001", f"func_{self.F:08X}", "0x00000000", "0x00000000"],
                                 written=True)
            self.assertIsNone(self.key_targets(P))

    def test_halfword_holds_no_address(self):
        # RA54: a halfword read from the table that holds F and stored where
        # no object is found carries no address; a word would be refused
        def prog(load, store):
            P = self.program({
                self.F: [JR_RA, NOP],
                self.K: [(lui(V1, 0x8001), "lui", f"$v1, %hi(D_{self.TAB:08X})"),
                         (addiu(V1, V1, self.TAB & 0xFFFF), "addiu", f"$v1, $v1, %lo(D_{self.TAB:08X})"),
                         ((load << 26) | (V1 << 21) | (A0 << 16), "l", "$a0, 0x0($v1)"), NOP,
                         ((store << 26) | (A1 << 21) | (A0 << 16), "s", "$a0, 0x0($a1)"), JR_RA, NOP],
            })
            self.data(P, {self.TAB: [f"func_{self.F:08X}"]})
            return P
        self.assertEqual(prog(0x25, 0x29).calls_of(self.F), [])     # lhu / sh
        P = prog(0x23, 0x2B)                                        # lw / sw
        self.assertIsNone(P.calls_of(self.F))
        self.assertIn("no object", P.calls_why)

    def test_record_field(self):
        # RA54: a pointer plus an index that is a multiple of the record size
        # (8) stays on its field: F sits at +4 of each record, so a call
        # through +0 is not one of F's, a call through +4 is
        def prog(field):
            P = self.program({
                self.F: [JR_RA, NOP],
                self.X: [JR_RA, NOP],
                self.K: [((A0 << 16) | (V0 << 11) | (3 << 6), "sll", "$v0, $a0, 3"),
                         (lui(V1, 0x8001), "lui", f"$v1, %hi(D_{self.TAB:08X})"),
                         (addiu(V1, V1, self.TAB & 0xFFFF), "addiu", f"$v1, $v1, %lo(D_{self.TAB:08X})"),
                         addu(V0, V0, V1), lw(V0, V0, field, f"$v0, 0x{field:X}($v0)"), NOP,
                         jalr(V0), NOP, JR_RA, NOP],
            })
            self.data(P, {self.TAB: [f"func_{self.X:08X}", f"func_{self.F:08X}"] * 2})
            return P
        self.assertEqual(prog(0).calls_of(self.F), [])
        self.assertEqual([(f, fl.ins[j].addr) for f, fl, j in prog(4).calls_of(self.F)],
                         [(self.K, self.K + 0x18)])

    def test_offset_classes(self):
        # RA54: an offset is exact, unknown (None) or a class modulo m
        self.assertEqual(da._off_index(0x18, 0x14), (0x14, 4))
        self.assertEqual(da._off_index((0x14, 4), 0xC), (4, 0))
        self.assertIsNone(da._off_index(8, 1))
        self.assertEqual(da._off_index(8, 0), 8)
        self.assertEqual(da._off_add((0x14, 4), 0x10), (0x14, 0))
        self.assertTrue(da._off_meets(0x68, (0x14, 4)))
        self.assertFalse(da._off_meets(0x68, (0x14, 8)))
        self.assertTrue(da._off_meets((0xC, 8), (4, 0)))
        self.assertFalse(da._off_meets((0xC, 8), (8, 1)))

    def test_short_words(self):
        # RA54: a word written as two .short lines (low half first)
        text = ("    /* 0 80010820 */ .short 0x0000\n    /* 0 80010822 */ .short 0x8001\n"
                "    /* 0 80010826 */ .short 0x1234\n")
        self.assertEqual(da.short_words(text), [(0x80010820, 0x80010000)])

    def test_record_header_fits_the_small_frames(self):
        # RA67: the resume point is folded into the tag, so a record is the
        # tag, the entry $ra and the live words; main 0x8001FCA4 (one word,
        # 12 bytes of room) and race 0x80079C44 (seven, 36) now fit exactly
        self.assertEqual(tg.RECORD_HEADER, 8)
        for f, words in (("models/main_8001FCA4.c", 1), ("race/race_80079C44.c", 7)):
            a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / f))
            self.assertTrue(a.ok, a.errors)
            self.assertEqual(a.plan.record_words, words, f)
            self.assertEqual(a.rec_off + tg.RECORD_HEADER + 4 * words, a.frame + (16 if a.home else 0), f)

    def test_printf_format_and_a_callee_result(self):
        # RA67: main 0x8001294C (the heap's free) prints its error with
        # printf("%s", msg): the call reads $a0 / $a1 only (the format rule
        # of RA46 / RA57, now used for the site's arguments too); its $v0 at
        # the return is 0x80025248's, which writes $v0 on every path, so the
        # guest call leaves the same value in the port
        P = tg.program("main")
        self.assertIn(V0, P.callee_writes(0x80025248))
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "models" / "main_8001294C.c"))
        self.assertTrue(a.ok, a.errors)
        pf = next(s for s in a.sites if s.target == 0x80028B60)
        self.assertEqual(pf.live, {A0, A1})
        self.assertEqual(a.v0, ("keep",))

    def test_double_arguments_and_recursion(self):
        # RA67: race 0x80081DA0 calls 0x8007A160(int, unsigned char, double,
        # double) (the first double in $a2 / $a3, low word first, the second
        # in the stack words $sp+0x10 / +0x14) and itself; the self call is a
        # guest call through a thunk, so the nested call is a port call of
        # its own
        b = tg.Body(DECOMP / "src_nonmatching" / "race" / "race_80081DA0.c")
        self.assertEqual(b.self_calls, 1)
        self.assertIn("func_80081DA0__self", b.callees)
        a = tg.Analysis(b)
        self.assertTrue(a.ok, a.errors)
        self.assertTrue(tg.transformed(a))
        s = next(s for s in a.sites if s.target == 0x80081DA0)
        self.assertEqual(s.name, "func_80081DA0__self")
        self.assertTrue(s.resume)
        out = "\n".join(tg.emit_body(a, {"name": "DecompRace80081DA0"}, []))
        self.assertIn("cpu->gpr[6] = ra_dbody_f64_word(p2, 0u);", out)
        self.assertIn("cpu->gpr[7] = ra_dbody_f64_word(p2, 1u);", out)
        self.assertIn("ra_dbody_stack_arg(cpu, 0x10u, ra_dbody_f64_word(p3, 0u));", out)
        self.assertIn("ra_dbody_stack_arg(cpu, 0x14u, ra_dbody_f64_word(p3, 1u));", out)
        self.assertGreaterEqual(a.rec_off, 0x18)


class CSide(unittest.TestCase):
    def body(self, text):
        d = Path(tempfile.mkdtemp())
        p = d / "race_80010300.c"
        p.write_text(text, encoding="utf-8")
        return tg.Body(p)

    def test_sp_offsets(self):
        # RA66: a frame record's site forms an offset from $sp: addiu, or 0
        # as `move rd, $sp` (addu / or with $zero, either order)
        self.assertEqual(tg.sp_offset(0x27A60018), 0x18)        # addiu a2, sp, 0x18
        self.assertEqual(tg.sp_offset(0x27A6FFF0), -0x10)
        self.assertEqual(tg.sp_offset(0x03A03021), 0)           # addu a2, sp, zero
        self.assertEqual(tg.sp_offset(0x001D3025), 0)           # or a2, zero, sp
        self.assertIsNone(tg.sp_offset(0x03A43021))             # addu a2, sp, a0
        self.assertIsNone(tg.sp_offset(0x24A60018))             # addiu a2, a1, 0x18
        self.assertIsNone(tg.sp_offset(None))

    def test_argument_slots(self):
        # RA67: a double starts at an even word (o32)
        ps = tg.parse_params("int a, unsigned char b, double c, double d")
        self.assertEqual(tg.arg_slots(ps), ([0, 1, 2, 4], 6))
        ps = tg.parse_params("int a, double c, int e")
        self.assertEqual(tg.arg_slots(ps), ([0, 2, 4], 5))
        self.assertEqual(tg.to_words(ps[1], "x"), ["ra_dbody_f64_word(x, 0u)", "ra_dbody_f64_word(x, 1u)"])

    def test_self_calls_renamed(self):
        # RA67: calls renamed, the definition and a declaration kept
        text = ("int func_80010300(int n);\nint func_80010300(int n)\n{\n"
                "    if (n) return func_80010300(n - 1) + func_80010300 (0);\n    return 0;\n}\n")
        out, n = tg.rename_self_calls(text, "func_80010300")
        self.assertEqual(n, 2)
        self.assertIn("int func_80010300(int n);\nint func_80010300(int n)\n{", out)
        self.assertIn("return func_80010300__self(n - 1) + func_80010300__self (0);", out)

    def test_host_local_array_is_found(self):
        b = self.body("#ifdef NON_MATCHING\n#include \"psx_mem.h\"\nvoid func_80020000(void *a, void *b);\n"
                      "void func_80010300(psx_u32 x)\n{\n    psx_u32 d[3];\n    func_80020000(d, &d);\n}\n#endif\n")
        self.assertIn("func_80020000", b.callees)
        # RA64: by name (argument 0) or by address (no position: refused)
        self.assertEqual(set(b.host_local_args()), {("func_80020000", "d", 0), ("func_80020000", "d", None)})
        self.assertEqual(b.local_array("d"), ("psx_u32", 4, 3))
        self.assertIsNone(b.local_array("x"))

    def test_host_local_address_is_found(self):
        # RA71: the address of a scalar local (a cast before it too); not a
        # pointer local's value, an array (RA64), a parameter's value or a
        # global
        b = self.body("#ifdef NON_MATCHING\n#include \"psx_mem.h\"\nvoid func_80020000(void *a, void *b);\n"
                      "short g;\nvoid func_80010300(psx_u32 x)\n{\n    short off, k = 2;\n"
                      "    unsigned short d[3];\n    psx_u32 *p;\n"
                      "    func_80020000(&off, (void *)&k);\n    func_80020000(p, d);\n"
                      "    func_80020000(&g, x);\n}\n#endif\n")
        self.assertEqual(b.host_local_addrs(), [("func_80020000", "off", 0), ("func_80020000", "k", 1)])
        # RA76: declared alone (`T name;`) or not
        self.assertIsNone(b.local_scalar("off"))
        b = self.body("#ifdef NON_MATCHING\n#include \"psx_mem.h\"\nvoid func_80020000(void *a);\n"
                      "void func_80010300(psx_u32 x)\n{\n    unsigned short off;\n"
                      "    func_80020000(&off);\n}\n#endif\n")
        self.assertEqual(b.local_scalar("off"), ("unsigned short", 2))

    def test_c_call_anchors_and_literals(self):
        # RA48: an access before the call on every path bounds its jal from
        # below (arguments, earlier statements, an enclosing `if` condition),
        # one after it from above; a loop condition does neither (GCC puts it
        # below the body)
        text = ("void func_80010300(psx_u32 x)\n{\n    psx_u32 v;\n"
                "    v = psx_r32(0x80010304u, 0x80050000u);\n"
                "    if (v == 0u) {\n"
                "        func_80020000(1, psx_r32(0x80010310u, 0x80050004u));\n"
                "        psx_w8(0x80010320u, 0x80050008u, 0u);\n"
                "    } else {\n"
                "        func_80020000((int)2, 0);\n"
                "    }\n"
                "    psx_w32(0x80010340u, 0x8005000Cu, func_80020000(3, 4));\n"
                "    while (psx_r32(0x80010350u, 0x80050010u) != 0u)\n"
                "        func_80020000(-1, 5);\n"
                "}\n")
        cs = tg.c_calls(text, "func_80010300", {"func_80020000"})
        self.assertEqual([c.n for c in cs], [0, 1, 2, 3])
        self.assertEqual([(c.after, c.before) for c in cs],
                         [(0x80010310, 0x80010320), (0x80010304, 0x80010340),
                          (0x80010304, 0x80010340), (0x80010340, 1 << 32)])
        self.assertEqual([c.lits for c in cs],
                         [{0: 1}, {0: 2, 1: 0}, {0: 3, 1: 4}, {0: 0xFFFFFFFF, 1: 5}])

    def test_frame_record_site_is_no_anchor(self):
        text = ("void func_80010300(void)\n{\n    psx_u32 r;\n"
                "    r = psx_frame_record(0x80010390u, 8u, 4u);\n"
                "    func_80020000(r);\n}\n")
        (c,) = tg.c_calls(text, "func_80010300", {"func_80020000"})
        self.assertEqual(c.after, 0)

    def test_entry_site_is_no_anchor(self):
        # RA80: c_port.py translations give every access the function's own
        # address; an access after the call must not bound its jal from above
        text = ("void func_80010300(void)\n{\n"
                "    func_80020000(1);\n"
                "    psx_w32(0x80010300u, 0x80050000u, 0u);\n}\n")
        (c,) = tg.c_calls(text, "func_80010300", {"func_80020000"})
        self.assertEqual((c.after, c.before), (0, 1 << 32))

    def test_callee_in_the_other_overlay_is_refused(self):
        # RA80: main 0x80015FEC calls menus 0x80078B78; main's program holds
        # race, where that address is inside func_80078B50
        import c_port
        text, why = c_port.translate(DECOMP / "src" / "main" / "main_80015FEC.c")
        self.assertIsNotNone(text, why)
        d = Path(tempfile.mkdtemp())
        (d / "main_80015FEC.c").write_text(text, encoding="utf-8")
        a = tg.Analysis(tg.Body(d / "main_80015FEC.c"))
        self.assertTrue(any("callee 0x80078B78 starts no function of race" in x for x in a.errors), a.errors)

    def test_types(self):
        self.assertEqual(tg.CType("short").to_reg("x"), "(uint32_t)(int32_t)(x)")
        self.assertEqual(tg.CType("psx_u32").to_reg("x"), "(uint32_t)(x)")
        self.assertEqual(tg.CType("RaceBodyPace *").c(), "void *")
        self.assertTrue(tg.CType("float").float)


class Indirect(unittest.TestCase):
    """RA86: a call through a pointer, and a listing that holds more than
    its function."""
    F, G, H, B = Synthetic.F, Synthetic.G, Synthetic.H, Synthetic.B
    program = Synthetic.program
    data = Pointers.data
    TAB = 0x80010810

    def test_call_text(self):
        src = ('#include "race.h"\ntypedef unsigned int (*handler_t)(unsigned int o);\n#include "psx_mem.h"\n'
               "void func_80010000(void)\n{\n    ((handler_t)psx_indirect(0x800100A0u, f(h, 1)))(s0 + g(2));\n}\n")
        out = tg.indirect_calls(src)
        self.assertIn("unsigned int func_800100A0_indirect(unsigned int target, unsigned int o);", out)
        self.assertIn("    func_800100A0_indirect(f(h, 1), s0 + g(2));", out)
        self.assertNotIn("psx_indirect", out)
        self.assertNotIn("race.h", out)
        self.assertEqual(tg.indirect_calls("int a;"), "int a;")
        p = tg.Proto("unsigned int", "func_800100A0_indirect", tg.parse_params("unsigned int target, int o"))
        self.assertEqual(len(p.args), 1)

    def column(self, store=False, third=None):
        """B calls D_TAB[i * 2]: records of 8 bytes, the handler first."""
        t = f"D_{self.TAB:08X}"
        body = [(lui(1, 0x8001), "lui", f"$at, %hi({t})"), addu(1, 1, V0),
                lw(V0, 1, self.TAB & 0xFFFF, f"$v0, %lo({t})($at)"), NOP, jalr(V0), NOP, JR_RA, NOP]
        if store:
            body[6:6] = [sw(ZERO, 1, self.TAB & 0xFFFF, f"$zero, %lo({t})($at)")]
        P = self.program({self.F: [addu(V0, A1, ZERO), JR_RA, NOP], self.G: [addu(V0, A2, ZERO), JR_RA, NOP],
                          self.B: body})
        self.data(P, {self.TAB: (t, f"func_{self.F:08X}"), self.TAB + 4: (None, "0x5"),
                      self.TAB + 8: (None, f"func_{self.G:08X}"), self.TAB + 12: (None, "0x6"),
                      self.TAB + 16: (None, third or f"func_{self.F:08X}")})
        old = dict(da.TABLE_TARGETS)
        self.addCleanup(lambda: (da.TABLE_TARGETS.clear(), da.TABLE_TARGETS.update(old)))
        da.TABLE_TARGETS[self.B + 16] = (self.TAB, 8, 3)
        return P

    def test_table_column(self):
        P = self.column()
        self.assertEqual(P.jalr_targets(P.flow(self.B), 4), {self.F, self.G})
        self.assertEqual(P.jalr_reads(P.flow(self.B), 4), {A1, A2})
        P = self.column(store=True)                       # the table is written
        self.assertIsNone(P.jalr_targets(P.flow(self.B), 4))
        P = self.column(third="0x0")                      # not all code
        self.assertIsNone(P.jalr_targets(P.flow(self.B), 4))

    def test_own_code(self):
        # a routine nothing names after the return is not the function's
        tail = [jal(self.G), NOP, JR_RA, NOP]
        f = [(0x10800002, "beqz", "$a0"), NOP, addiu(V0, ZERO, 1), JR_RA, NOP]
        P = self.program({self.F: f + tail, self.G: f, self.H: [JR_RA, NOP, NOP, NOP],
                          self.B: [jal(self.F + 4 * len(f)), NOP, JR_RA, NOP]})
        self.assertIs(tg.own_code(P, P.funcs[self.F]), P.funcs[self.F])       # B calls the tail
        self.assertIs(tg.own_code(P, P.funcs[self.H]), P.funcs[self.H])       # only padding
        P = self.program({self.F: f + tail, self.G: f})
        self.assertEqual(len(tg.own_code(P, P.funcs[self.F])), len(f))
        self.assertIs(tg.own_code(P, P.funcs[self.G]), P.funcs[self.G])


class Capacity(unittest.TestCase):
    """RA65: lists that overflow a runtime table are refused, not truncated."""

    def run_capacity(self, resumes, ports, callees, rmax, fmax):
        d = Path(tempfile.mkdtemp())
        (d / "native").mkdir()
        (d / "patches").mkdir()
        (d / "native" / "decomp_bodies.c").write_text(f"#define RA_RESUME_MAX {rmax}u\n", encoding="utf-8")
        (d / "patches" / "red-asphalt-framework.patch").write_text(
            f"-#define FO_MAX_OVERRIDES   256\n+#define FO_MAX_OVERRIDES   {fmax}\n", encoding="utf-8")
        gen = f"const unsigned g_ra_dresume_count = {resumes}u;\n"
        pt = "RA_PORT(x)\n" * ports
        ct = "RA_CALLEE(x)\n" * callees
        with mock.patch.object(tg, "NATIVE", d / "native"), mock.patch.object(tg, "RECOMP", d):
            tg.capacity(gen, pt, ct)

    def test_fits(self):
        self.run_capacity(67, 98, 125, 256, 512)

    def test_resume_sites_past_the_limit(self):
        with self.assertRaises(SystemExit) as e:
            self.run_capacity(70, 10, 10, 64, 512)
        self.assertIn("RA_RESUME_MAX is 64", str(e.exception))

    def test_overrides_past_the_limit(self):
        with self.assertRaises(SystemExit) as e:
            self.run_capacity(60, 99, 126, 256, 256)
        self.assertIn("FO_MAX_OVERRIDES is 256", str(e.exception))


class Shadowed(unittest.TestCase):
    def test_hand_written_port_of_the_same_function(self):
        # RA66: a body whose function a hand-written port (outside the
        # generated region) already replaces is named, by any address mirror
        ports = ('RA_PORT(ra_main_x, 0x8001476Cu, "main", "SegPlaneIntersect",\n'
                 f'{tg.BEGIN}\nRA_PORT(ra_dbody_main_8001476C, 0x8001476Cu, "main", "DecompMain8001476C",\n'
                 f'{tg.END}\n')

        class A:
            def __init__(self, addr):
                self.body = type("B", (), {"addr": addr})()
        res = [({"name": "DecompMain8001476C"}, A(0x8001476C)), ({"name": "DecompMain80014374"}, A(0x80014374)),
               ({"name": "Mirror"}, A(0x0001476C))]
        self.assertEqual(tg.shadowed(ports, res), [("DecompMain8001476C", "SegPlaneIntersect"),
                                                   ("Mirror", "SegPlaneIntersect")])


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

    def test_rotation_inside_a960_is_wired(self):
        # RA78: main 0x8003AD90 has no glabel (its code is the third of
        # func_8003A960's three); the tool takes it from its piece
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "models" / "main_8003AD90.c"))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual((a.ins[0].addr, a.ins[-1].addr), (0x8003AD90, 0x8003AF24))
        self.assertEqual(a.sites, [])

    def test_grid_effects_update(self):
        # RA86: race 0x800841C4 calls one of 17 handlers through its table
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "race" / "race_800841C4.c"))
        self.assertTrue(a.ok, a.errors)
        s = {x.addr: x for x in a.sites}[0x800842A0]
        self.assertEqual((s.ra, len(s.targets), 0x800860F4 in s.targets), (0x800842A8, 17, True))
        self.assertEqual(s.regs[A0], ("carg", 0))
        self.assertEqual(len(a.plan.points), 7)

    def test_listing_with_a_second_routine(self):
        # RA86: main 0x80043CA4's listing ends at 0x80043D57, the function at 0x80043D27
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "models" / "main_80043CA4.c"))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual((a.ins[-1].addr, [s.addr for s in a.sites]), (0x80043D24, [0x80043CE8]))

    def test_c_call_tags_split_an_ambiguous_callee(self):
        # RA48: after the first call to 0x8007DDBC the next is one of two
        # sites (the branch on its result); no access lies between, so the
        # source order names them; the body is also resumable (RA43)
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "race" / "race_8007DAF4.c"))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual([(c.n, sorted(s.addr for s in c.cand), c.by_order) for c in a.tags],
                         [(n, [x], True) for n, x in enumerate(
                             (0x8007DB60, 0x8007DB78, 0x8007DB90, 0x8007DBB0, 0x8007DBC8, 0x8007DBE0))])
        self.assertTrue(a.plan)
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "x.c"
            self.assertEqual(tg.transform("race/race_8007DAF4.c", str(out)), 0)
            x = out.read_text(encoding="utf-8")
        # RA81: the call in the condition is a statement of its own
        self.assertRegex(x, r"(ra_rt_\d+) = func_8007DDBC__c0\(a, c\); ra_resume_2: (ra_lt_\d+) = \1; \}\n"
                            r"    if \(\2 >= 0\) \{")
        self.assertIn("int func_8007DDBC__c5(int, int);", x)
        self.assertIn("ra_dbody_resume_point", x)
        self.assertIn("func_8007DDBC__c3=rad_race_8007DAF4_func_8007DDBC__c3", tg.renames(a))

    def test_c_call_tags_from_anchors(self):
        # the accesses around each call to 0x800188A0 fix its site without
        # the source order
        b = tg.Body(DECOMP / "src_nonmatching" / "race" / "race_80071280.c")
        a = tg.Analysis(b)
        self.assertTrue(a.ok, a.errors)
        cs = tg.c_calls(tg.strip_comments(b.path.read_text(encoding="utf-8")), b.self_name, {"func_800188A0"})
        sites = [s.addr for s in a.sites if s.target == 0x800188A0]
        self.assertEqual([[x for x in sites if c.after <= x + 4 and x < c.before] for c in cs],
                         [[0x80071310], [0x80071330]])

    def test_thread_switching_body_is_resumable(self):
        # RA39: main 0x8001FE40 hung DEMO2 when run for real; its third callee
        # (0x80025248, an unlock) reaches ChangeThread. RA43: that call is a
        # resume point; the record (tag, $ra, point, voice) fits the frame.
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "main" / "main_8001FE40.c"))
        self.assertTrue(a.ok, a.errors)
        by = {s.addr: s for s in a.sites}
        self.assertTrue(by[0x8001FE9C].resume)
        self.assertIn("ChangeThread", by[0x8001FE9C].hazard)
        # RA81: so is every other call (an interrupt can switch in any callee)
        self.assertIsNone(by[0x8001FE64].hazard)
        self.assertTrue(all(s.resume for s in a.sites))
        self.assertTrue(a.lowered)                      # one is in a condition
        self.assertEqual(a.plan.live[3], [])            # RA44: voice is dead after the last call
        self.assertEqual((a.rec_off, a.home), (0, False))

    def test_records_in_tight_frames(self):
        # RA81: three ways to a record where the plain one does not fit
        A = lambda f: tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / f))
        # its words in the callee's register argument area, when the callees of
        # the points that have words leave it alone: here the lock (0x80025200)
        # does, the print call (0x80028B60) does not, but keeps nothing. The
        # header stays two words: a one-word one took the $s0 the original
        # saved there, a heap pointer, for a record (0x80109160).
        a = A("models/main_8001294C.c")
        self.assertTrue(a.ok, a.errors)
        self.assertEqual((a.rec_off, a.val_off, a.home), (16, 0, False))
        self.assertEqual(a.rec_off + tg.RECORD_HEADER, a.frame)
        self.assertEqual({p.callee for p in a.plan.points if a.plan.live[p.n]}, {"func_80025200"})
        P = tg.program("main")
        self.assertEqual(tg.da_caller_area_stores(P, 0x80025200), [])
        self.assertNotEqual(tg.da_caller_area_stores(P, 0x80028B60), [])
        # the addresses of its own frame records formed again, not spilled
        a = A("race/race_80061A78.c")
        self.assertTrue(a.ok, a.errors)
        self.assertTrue(a.again)
        self.assertEqual([(v.name, x) for v, x in a.plan.again[4]],
                         [("A", "psx_frame_record(0x80061C84u, 12u, 4u)"),
                          ("C", "psx_frame_record(0x80061BB4u, 4u, 4u)")])
        # home = true: the argument home area too, which every caller
        # reserves and leaves alone; a wired caller keeps its record above it
        self.assertIn(("race", 0x8007E3F0), tg.home_records())
        self.assertIsNone(tg.home_in_use("race", 0x8007E3F0))
        a = A("models/race_8007E3F0.c")
        self.assertTrue(a.ok, a.errors)
        self.assertTrue(a.home)
        self.assertEqual(A("models/race_8007E2F4.c").rec_off, 16)
        # called through a pointer: some function with such a call has no
        # frame the tool can read
        self.assertIsNotNone(tg.home_in_use("race", 0x80061A78))

    def test_callee_area_of_late_frames(self):
        # RA81: main 0x80038DE8 lowers $sp after a division, and 0x80029C24
        # follows a BIOS stub: neither stores above its own frame; 0x80034DD4
        # stores into its stack arguments
        P = tg.program("menus")
        self.assertEqual(tg.da_caller_area_stores(P, 0x80038DE8), [])
        self.assertEqual(tg.da_caller_area_stores(P, 0x80029C24), [])
        self.assertEqual(tg.da_caller_area_stores(P, 0x80034DD4), [16, 20, 24])

    def test_record_above_stack_arguments(self):
        # RA55: menus 0x80063B04 calls func_80021248 with seven arguments
        # (three at the lowered $sp + 0x10 .. 0x18), a resume point; the
        # record starts above them
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "menus" / "menus_80063B04.c"))
        self.assertTrue(a.ok, a.errors)
        by = {s.addr: s for s in a.sites}
        self.assertTrue(by[0x80063C88].resume)
        self.assertEqual(a.rec_off, 0x1C)
        self.assertLessEqual(a.rec_off + tg.RECORD_HEADER + 4 * a.plan.record_words, a.frame + (16 if a.home else 0))

    def test_record_above_frame_records(self):
        # RA56: main 0x80021CBC carves two caller-frame records (rect at
        # $sp + 0x10, 8 bytes; ofs at $sp + 0x18, 4 bytes); the resume record
        # starts above them
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "models" / "main_80021CBC.c"))
        self.assertTrue(a.ok, a.errors)
        by = {s.addr: s for s in a.sites}
        self.assertTrue(by[0x80021D08].resume)
        self.assertEqual(a.rec_off, 0x1C)
        self.assertLessEqual(a.rec_off + tg.RECORD_HEADER + 4 * a.plan.record_words, a.frame + (16 if a.home else 0))

    def test_record_holds_only_live_variables(self):
        # RA44: 18 variables (84 bytes) did not fit the 72-byte frame; the
        # loop's call spills only the 10 read after it (52 bytes).
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "main" / "main_80019950.c"))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual(a.plan.record_words, 10)
        self.assertEqual(sorted(v.name for v in a.plan.live[2]),
                         sorted(["src", "out", "owner", "flag", "n", "ins", "csz", "s3", "s7", "i"]))

    def test_v0_dead_through_callers_in_every_overlay(self):
        # RA44: main 0x80019698 is called only from menus (CALLERS: a main
        # body's callers include the menus overlay); one caller reads $v0
        # after a library call (0x80038EE4, no glabel) that writes it on
        # every path, so the body's own $v0 is dead.
        P = tg.program("menus")
        self.assertIn(V0, P.callee_writes(0x80038EE4))
        self.assertNotIn(V0, P.callee_live(0x80038EE4))
        b = tg.Body(DECOMP / "src_nonmatching" / "models" / "main_80019698.c")
        self.assertTrue(tg.v0_dead(b))
        a = tg.Analysis(b)
        self.assertTrue(a.ok, a.errors)
        self.assertEqual(a.v0, ("dead",))

    def test_printf_and_bios_narrow_the_critical_section_exit(self):
        # RA46: the critical-section exit 0x80025248 reaches printf("exit_cs
        # err\n") and ChangeThread; neither reads an argument register its
        # callers set, so main 0x8001F948's $v0 is dead.
        P = tg.program("menus")
        self.assertEqual(P.callee_live(0x800282BC), {A0})               # B0:10 ChangeThread
        self.assertEqual(P.callee_live(0x80025248), set())
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "main" / "main_8001F948.c"))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual(a.v0, ("dead",))

    def test_rsin_contract_lets_the_oscillator_callers_in(self):
        # RA63: rsin (main 0x80038EE4) reads $a1 / $a2 only on arms its
        # reviewed contract shows unreachable; 0x80067AC8 calls it with a
        # leftover $a2 from main 0x800171F8 and race 0x80064584.
        for unit in ("race", "main"):
            P = tg.program(unit)
            self.assertEqual(P.contract_args(0x80038EE4), 1)
            self.assertEqual(P.callee_live(0x80038EE4), {A0})
            self.assertEqual(P.callee_live(0x80067AC8), {A0, A1})
        for f in ("main/main_800171F8.c", "race/race_80064584.c"):
            a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / f))
            self.assertTrue(a.ok, a.errors)

    def test_local_arrays_become_frame_views(self):
        # RA64: a local array passed to a callee is a view of the original's
        # own-frame bytes at the `addiu rt, $sp, offset` that sets the
        # argument; the resume record starts above it (RA81: every call is a
        # resume point, so a view is live at one)
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "models" / "main_80014400.c"))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual(a.arrays, [("d", "psx_u32", 0x80014440, 12, 4), ("n", "psx_u32", 0x80014444, 16, 4)])
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "menus" / "menus_80066944.c"))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual(a.arrays, [("stamp", "unsigned char", 0x80066950, 8, 1)])
        self.assertEqual(a.rec_off, 0x28)
        text = tg.array_views(tg.strip_comments(a.body.path.read_text(encoding="utf-8")), a)
        self.assertNotIn("unsigned char stamp[8];", text)
        self.assertIn("#define stamp ((unsigned char *)ra_dbody_host_ptr(psx_frame_record(0x80066950u, 8u, 1u)))",
                      text)
        self.assertTrue(text.rstrip().endswith("#undef stamp"))

    def test_local_scalar_address_becomes_frame_view(self):
        # RA76: main 0x800171F8 passes &off to 0x80067AC8; the original
        # passes $sp+0x10 (`addiu $a0, $sp, 0x10` at 0x800172A0, the jal's
        # delay slot), so `off` is a view of that slot and the call no
        # longer stops (RA71 note gone)
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "main" / "main_800171F8.c"))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual(a.arrays, [("off", "short", 0x800172A0, 2, 2)])
        self.assertEqual(a.scalars, {"off"})
        self.assertEqual(a.notes, [])
        text = tg.array_views(tg.strip_comments(a.body.path.read_text(encoding="utf-8")), a)
        self.assertNotIn("short off;", text)
        self.assertIn("#define off (*(short *)ra_dbody_host_ptr(psx_frame_record(0x800172A0u, 2u, 2u)))", text)
        self.assertIn("func_80067AC8(&off, ", text)
        self.assertTrue(text.rstrip().endswith("#undef off"))
        self.assertTrue(tg.transformed(a))

    def test_frame_record_at_sp(self):
        # RA66: race 0x8005F2B0 keeps order[20] at $sp+0 (`move $a2, $sp` at
        # 0x8005F39C) and key[] in the 84 bytes from $sp+0x14 (addiu at 0x8005F408)
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "race" / "race_8005F2B0.c"))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual(sorted(a.frame_records), [(0x8005F39C, 0, 20), (0x8005F408, 0x14, 84)])

    def test_locals_against_the_listing(self):
        # RA87: race 0x8006856C keeps req at $sp+0x10, val at 0x20 and the slot
        # of req's initializers at 0x28; the resume record starts above them.
        # A place the listing contradicts refuses the body
        e = {"file": "race/race_8006856C.c", "matched": True}
        path = tg.entry_path(e)
        a = tg.Analysis(tg.Body(path))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual((a.locals_end, a.rec_off), (0x34, 0x34))
        text = path.read_text(encoding="utf-8")
        self.assertIn("/* frame: req 0x10 12, val 0x20 2, - 0x28 12 */", text)
        out = Path(tempfile.mkdtemp()) / "race" / path.name
        out.parent.mkdir()
        for old, new, why in ((" - 0x28 12", " - 0x34 12", "where c_port.py puts no local"),
                              (" - 0x28 12", " - 0x28 12, x 0x34 4", "nothing in the listing uses"),
                              (" - 0x28 12", " - 0x28 40", "the saved registers start"),
                              ("req 0x10 12", "req 0x8 20", "the area for its calls' arguments")):
            out.write_text(text.replace(old, new), encoding="utf-8")
            a = tg.Analysis(tg.Body(out))
            self.assertIn(why, " ".join(a.errors))

    def test_parameter_in_its_home_word(self):
        # RA87: race 0x8006B35C gives `&pos` away: the original stores $a0 at
        # $sp+0x20, its frame's size, and the record stays out of that area
        path = tg.entry_path({"file": "race/race_8006B35C.c", "matched": True})
        a = tg.Analysis(tg.Body(path))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual((a.param_homes, a.home, a.locals_end), ({0}, False, 0x14))

    def test_vsync_callback(self):
        # RA52: main 0x800239EC is registered with VSyncCallback 0x80031A88,
        # which hands it to the libetc setter 0x800322A8 (the table entry
        # +0x14); the setter keeps it in the slots D_8004DC08 that the VSync
        # handler calls at 0x80032278, which does not read $v0 afterwards.
        # The setter's result (the previous callback) is followed to its
        # callers too.
        P = tg.program("menus")
        self.assertEqual([fl.ins[j].addr for _, fl, j in P.calls_of(0x800239EC)], [0x80032278])
        self.assertEqual(sorted(fl.ins[j].addr for _, fl, j in P.calls_of(0x800322A8)), [0x80031AA4, 0x80031AD4])
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "main" / "main_800239EC.c"))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual(a.v0, ("dead",))

    def test_button_handler(self):
        # RA52: menus 0x800624C4 is a handler in the key / handler table
        # D_8007781C, one of the tables in D_80077944 that 0x80060480 passes
        # to the button dispatcher 0x80072E4C as $a2; the dispatcher calls
        # its handlers at 0x80072F0C and writes $v0 before reading it
        P = tg.program("menus")
        fl = P.flow(0x80072E4C)
        j = next(k for k, x in enumerate(fl.ins) if x.addr == 0x80072F0C)
        ts = P.jalr_targets(fl, j)
        self.assertEqual(len(ts), 46)
        self.assertIn(0x800624C4, ts)
        self.assertEqual([fl.ins[j].addr for _, fl, j in P.calls_of(0x800624C4)], [0x80072F0C])
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "menus" / "menus_800624C4.c"))
        self.assertTrue(a.ok, a.errors)
        self.assertEqual(a.v0, ("dead",))
        # its three refresh calls are written twice in the C (two paths to
        # one call site each): six resume points over three sites, and RA81
        # the other five calls, two of them also written twice
        self.assertEqual(sum(s.resume for s in a.sites), 8)
        self.assertEqual(len(a.plan.points), 13)

    def test_descriptor_words_in_halves(self):
        # RA54: the race spawn descriptors write their function words as two
        # .short lines; race 0x80061E54 and 0x800622F4 are held there (field
        # +4 of descriptors 1 and 5 of D_8008659C). Field +4 is called only at
        # 0x80061490 (the setter's last call, whose caller 0x80061210 writes
        # $v0 at once); field +8, stored in the object, is another field
        P = tg.program("race")
        P._scan()
        self.assertEqual(P._held[0x80061E54], {0x800865B4})
        self.assertEqual(P._held[0x800622F4], {0x80086604})
        self.assertEqual(P.word_at(0x80086604), 0x800622F4)
        for t in (0x80061E54, 0x800622F4):
            sites = P.calls_of(t)
            self.assertEqual([(f, fl.ins[j].addr) for f, fl, j in sites], [(0x80061384, 0x80061490)], hex(t))
            self.assertTrue(tg.v0_dead(tg.Body(DECOMP / "src_nonmatching" / "race" / f"race_{t:08X}.c")), hex(t))

    def test_descriptor_objects(self):
        # RA54: the declared objects have the shape OBJECTS says: types 0-9
        # in 0x14-byte records from D_8008659C, types 10-36 in 12-byte ones
        # from D_800865E4, each with an init function at +4 and an update
        # function at +8; nothing past the last record has one
        P = tg.program("race")
        fn = set(P.funcs)
        for label, (lo, hi), size, first in ((0x8008659C, (0x8008659C, 0x80086664), 0x14, 0),
                                             (0x800865E4, (0x8008665C, 0x800867A0), 0xC, 10)):
            self.assertEqual(da.OBJECTS[label], (lo, hi))
            self.assertEqual(label + first * size, lo)
            n = 10 if size == 0x14 else (hi - lo) // size
            self.assertEqual(lo + n * size, hi)
            for k in range(n):
                self.assertIn(P.word_at(lo + k * size + 4), fn, hex(lo + k * size))
                self.assertIn(P.word_at(lo + k * size + 8), fn, hex(lo + k * size))
        self.assertFalse(P.word_at(0x800867A0 + 4) in fn and P.word_at(0x800867A0 + 8) in fn)

    def test_gpu_queue_and_the_item_screen(self):
        # RA49 / RA50: the libgpu driver table entry +8 (the enqueue
        # function) is called only through the table; the command queue's
        # records hold what its callers pass; the executor's queue call and
        # the DrawSync callback are known, so menus 0x80070ADC is accepted
        P = tg.program("menus")
        self.assertEqual(P.pointer_values(0x8004E838), {0x80028B60})   # printf; 0x80032880 dead
        self.assertEqual(P.table_values(0x8004DBF4)[0x14], {0x800322A8})
        sites = {fl.ins[j].addr for fl, j in P.jalr_callers(0x80035F84)}
        self.assertEqual(sites, {0x800340C8, 0x800341D0, 0x80034234, 0x800342F4, 0x80034520, 0x800345C8})
        self.assertEqual(P.queue_values(0x80099BD0), {0x8003573C, 0x80035998, 0x80035BD4, 0x80035EE4})
        self.assertNotIn(A1, P.callee_live(0x80036264))
        a = tg.Analysis(tg.Body(DECOMP / "src_nonmatching" / "menus" / "menus_80070ADC.c"))
        self.assertTrue(a.ok, a.errors)


class ResumeXform(unittest.TestCase):
    """RA43: resume_xform.py on synthetic bodies."""
    H = {"func_80000100"}
    HEAD = "void func_80000000(psx_u32 a)\n"

    def plan(self, body):
        return rx.plan(self.HEAD + body, "func_80000000", self.H)

    def test_loop_body(self):
        src = "{\n    psx_u32 i;\n    for (i = 0u; i < a; i++) {\n        func_80000100(i);\n    }\n}\n"
        pl = self.plan(src)
        self.assertEqual([v.name for v in pl.vars], ["a", "i"])
        out = rx.rewrite(self.HEAD + src, pl, {}, {"func_80000100": "void"})
        self.assertIn("ra_dbody_rsave(1u, (const unsigned int[]){ (unsigned int)(a), (unsigned int)(i) }, 2u); "
                      "func_80000100(i); ra_resume_1: ;", out)
        self.assertIn("case 1u:\n                a = (psx_u32)ra_dbody_rvar(0u);\n"
                      "                i = (psx_u32)ra_dbody_rvar(1u);\n                goto ra_resume_1;", out)
        self.assertLess(out.index("psx_u32 i;"), out.index("ra_dbody_resume_point"))

    def live(self, body):
        pl = self.plan(body)
        return {n: [v.name for v in vs] for n, vs in pl.live.items()}

    def test_liveness(self):
        # RA44: a point spills only what is read after its call before
        # being written.
        cases = {
            # written after the call before any read: not spilled
            "{\n    psx_u32 b;\n    b = a;\n    func_80000100(b);\n    b = 2u;\n    psx_w32(1u, b, 0u);\n}\n": [],
            # read after the call
            "{\n    psx_u32 b;\n    b = a;\n    func_80000100(0u);\n    psx_w32(1u, b, 0u);\n}\n": ["b"],
            # the assigned variable of `x = f()` is written by the call's result
            "{\n    a = func_80000100(a);\n    psx_w32(1u, a, 0u);\n}\n": [],
            # read later in the same statement
            "{\n    psx_w32(1u, a, func_80000100(0u));\n}\n": ["a"],
            # loop-carried through the condition and the step
            "{\n    psx_u32 i;\n    for (i = 0u; i < 4u; i++)\n        func_80000100(i);\n}\n": ["i"],
            # read on one branch only, and through a while loop's back edge
            "{\n    psx_u32 b, c;\n    b = a; c = 1u;\n    while (c) {\n        func_80000100(0u);\n"
            "        if (a) c = b; else c = 0u;\n    }\n}\n": ["a", "b"],
            # after a break the loop's own variables are dead
            "{\n    psx_u32 i;\n    for (i = 0u; i < 4u; i++) {\n        func_80000100(0u);\n"
            "        break;\n    }\n    psx_w32(1u, a, 0u);\n}\n": ["a"],
            # a continue goes to the step, which reads i
            "{\n    psx_u32 i;\n    for (i = 0u; i < 4u; i++) {\n        func_80000100(0u);\n"
            "        continue;\n    }\n}\n": ["i"],
            # do-while: the condition after the body
            "{\n    psx_u32 b;\n    b = 1u;\n    do {\n        func_80000100(0u);\n    } while (b);\n}\n": ["b"],
            # a return reads only its own expression
            "{\n    psx_u32 b;\n    b = a;\n    func_80000100(0u);\n    return;\n    psx_w32(1u, b, 0u);\n}\n": [],
            # a compound assignment reads its variable
            "{\n    func_80000100(0u);\n    a += 1u;\n    psx_w32(1u, 0u, a);\n}\n": ["a"],
            # an address taken: live everywhere
            "{\n    psx_u32 b;\n    b = 1u;\n    func_80000100(0u);\n    b = 2u;\n    g(&b);\n}\n": ["b"],
        }
        for src, want in cases.items():
            self.assertEqual(self.live(src), {1: want}, src)

    def test_liveness_through_jumps(self):
        # RA88: switch, goto and labels
        V = "{\n    psx_u32 b, c;\n    b = a; c = a;\n    "
        cases = {
            # the next case reads b (it falls through), the default reads c
            "switch (a) { case 1: func_80000100(0u); case 2: psx_w32(1u, b, 0u); break; default: a = c; }\n}\n": ["b"],
            # a break leaves the switch: what follows it
            "switch (a) { case 1: func_80000100(0u); break; case 2: a = b; }\n    psx_w32(1u, c, 0u);\n}\n": ["c"],
            # a goto forward over the write, and back to a read
            "func_80000100(0u); if (a) goto out; b = 1u; out: psx_w32(1u, b, 0u);\n}\n": ["a", "b"],
            "again: if (c) psx_w32(1u, b, 0u); func_80000100(0u); if (a) goto again;\n}\n": ["a", "b", "c"],
            # a continue inside a switch is the loop's
            "for (c = 0u; c < 3u; c++) { switch (a) { case 1: func_80000100(0u); continue; } b = 1u; }\n}\n": ["a", "c"],
        }
        for src, want in cases.items():
            pl = rx.plan(self.HEAD + V + src, "func_80000000", self.H, False, True)
            self.assertEqual([v.name for v in pl.live[1]], want, src)
        with self.assertRaises(rx.Refused):
            rx.plan(self.HEAD + "{\n    func_80000100(a); goto x;\n}\n", "func_80000000", self.H, False, True)

    def test_record_per_point(self):
        src = ("{\n    psx_u32 b;\n    b = a;\n    func_80000100(0u);\n    psx_w32(1u, b, 0u);\n"
               "    func_80000100(0u);\n}\n")
        pl = self.plan(src)
        self.assertEqual({n: [v.name for v in vs] for n, vs in pl.live.items()}, {1: ["b"], 2: []})
        self.assertEqual(pl.record_words, 1)
        out = rx.rewrite(self.HEAD + src, pl, {}, {"func_80000100": "void"})
        self.assertIn("ra_dbody_rsave(2u, 0, 0u);", out)
        self.assertIn("case 1u:\n                b = (psx_u32)ra_dbody_rvar(0u);\n                goto ra_resume_1;",
                      out)
        self.assertIn("case 2u:\n                goto ra_resume_2;", out)

    def test_call_lifted_out_of_a_store(self):
        src = "{\n    if (a)\n        psx_w32(1u, a + 4u, func_80000100(a));\n}\n"
        pl = self.plan(src)
        out = rx.rewrite(self.HEAD + src, pl, {"func_80000100": "psx_u32"}, {"func_80000100": "unsigned"})
        self.assertIn("ra_rt_1 = func_80000100(a); ra_resume_1: psx_w32(1u, a + 4u, ra_rt_1); }", out)
        self.assertIn("ra_rt_1 = (psx_u32)ra_dbody_resume_v0();", out)

    def test_call_in_for_init(self):
        # RA60: the first clause of a for runs once, before the loop, so a
        # call there resumes like `{ I; } for (; C; S)`; i is written by
        # the call's result, a is read by the loop
        src = "{\n    psx_u32 i;\n    for (i = func_80000100(a); i < 7u; i++)\n        psx_w32(1u, a, i);\n}\n"
        pl = self.plan(src)
        self.assertTrue(pl.points[0].init)
        self.assertEqual([v.name for v in pl.live[1]], ["a"])
        out = rx.rewrite(self.HEAD + src, pl, {"func_80000100": "psx_u32"}, {"func_80000100": "unsigned"})
        self.assertIn("{ ra_dbody_rsave(1u, (const unsigned int[]){ (unsigned int)(a) }, 1u); "
                      "ra_rt_1 = func_80000100(a); ra_resume_1: i = ra_rt_1; } for (; i < 7u; i++)", out)
        src = "{\n    for (func_80000100(a); a < 3u; a++)\n        ;\n}\n"
        pl = self.plan(src)
        out = rx.rewrite(self.HEAD + src, pl, {}, {"func_80000100": "void"})
        self.assertIn("func_80000100(a); ra_resume_1: ; } for (; a < 3u; a++)", out)

    def test_refusals(self):
        cases = {
            "{\n    if (func_80000100(a)) a = 1u;\n}\n": "condition",
            "{\n    for (a = 0u; func_80000100(a); a++) ;\n}\n": "condition",
            "{\n    for (a = 0u; a < 3u; a = func_80000100(a)) ;\n}\n": "condition",
            "{\n    for (a = func_80000100(a), a++; a < 3u; ) ;\n}\n": "assigns or increments",
            "{\n    psx_w32(1u, psx_r32(2u, a), func_80000100(a));\n}\n": "also calls psx_r32",
            "{\n    a = func_80000100(a++);\n}\n": "assigns or increments",
            "{\n    a = 1u;\n    { psx_u32 b; func_80000100(b); }\n}\n": "nested block",
            "{\n    psx_u32 *p;\n    func_80000100(a);\n}\n": "only plain integer",
            "{\n    switch (a) { default: func_80000100(a); }\n}\n": "'switch'",
            "{\n    a = func_80000100(a) + func_80000100(a);\n}\n": "two calls",
        }
        for src, why in cases.items():
            with self.assertRaises(rx.Refused, msg=src) as cm:
                self.plan(src)
            self.assertIn(why, str(cm.exception), src)

    def test_frame_record_addresses_formed_again(self):
        # RA81: only a variable whose one write is the frame record
        src = ("{\n    psx_u32 r, q;\n    r = psx_frame_record(0x80000010u, 8u, 4u);\n"
               "    q = psx_frame_record(0x80000014u, 8u, 4u);\n    q += 4u;\n"
               "    func_80000100(r);\n    psx_w32(1u, r, q);\n}\n")
        pl = rx.plan(self.HEAD + src, "func_80000000", self.H, True)
        self.assertEqual([v.name for v in pl.live[1]], ["q"])
        out = rx.rewrite(self.HEAD + src, pl, {}, {"func_80000100": "void"})
        self.assertIn("q = (psx_u32)ra_dbody_rvar(0u);\n"
                      "                r = psx_frame_record(0x80000010u, 8u, 4u);", out)


class CallFlow(unittest.TestCase):
    """RA88: c_flow.py, and the switch of a listing."""

    def graph(self, body):
        toks = rx.tokenize(body)
        cg, callee = c_flow.call_graph(toks, rx.Parser(toks, True).compound(0), {"f", "g", "h"})
        order = {c: f"{callee[c]}{n}" for n, c in enumerate(sorted(callee))}
        nm = lambda x: order.get(x, x)  # noqa: E731
        return {nm(k): {nm(x) for x in v} for k, v in cg.items()}

    def test_call_graph(self):
        self.assertEqual(self.graph("{ if (a && f(b)) g(1); else h(2); }"),
                         {"entry": {"f0", "h2"}, "f0": {"g1", "h2"}, "g1": {"exit"}, "h2": {"exit"}})
        self.assertEqual(self.graph("{ while (f(a)) { if (b) break; g(1); } h(2); }"),
                         {"entry": {"f0"}, "f0": {"g1", "h2"}, "g1": {"f0"}, "h2": {"exit"}})
        self.assertEqual(self.graph("{ do { f(a); } while (0); for (;;) { g(1); if (a) return; } }"),
                         {"entry": {"f0"}, "f0": {"g1"}, "g1": {"g1", "exit"}})
        self.assertEqual(self.graph("{ switch (f(a)) { case 1: g(1); case 2: h(2); break; case 3: goto x; } g(3); x: ; }"),
                         {"entry": {"f0"}, "f0": {"g1", "h2", "g3", "exit"}, "g1": {"h2"}, "h2": {"g3"}, "g3": {"exit"}})

    def match(self, cg, sg, can):
        pairs = c_flow.match(cg, sg, lambda c, s: s in can[c])
        return pairs, c_flow.left_over(pairs, cg, sg)

    def test_match(self):
        E, X = c_flow.ENTRY, c_flow.EXIT
        # two calls of one callee, told apart by what follows them
        cg = {E: {"a", "b"}, "a": {"c"}, "b": {X}, "c": {X}}
        can = {"a": {1, 2}, "b": {1, 2}, "c": {3}}
        pairs, left = self.match(cg, {E: {1, 2}, 1: {3}, 2: {X}, 3: {X}}, can)
        self.assertEqual(pairs, {(E, E), ("a", 1), ("b", 2), ("c", 3)})
        self.assertEqual(left, [])
        # a merged tail: both calls are the one jal
        cg2 = {E: {"a", "b"}, "a": {X}, "b": {X}}
        pairs, left = self.match(cg2, {E: {1}, 1: {X}}, {"a": {1}, "b": {1}})
        self.assertEqual((pairs, left), ({(E, E), ("a", 1), ("b", 1)}, []))
        # a doubled loop test: one call, two jals, never both next
        cg3 = {E: {"a"}, "a": {"b", X}, "b": {"a"}}
        pairs, left = self.match(cg3, {E: {1}, 1: {2, X}, 2: {3}, 3: {2, X}}, {"a": {1, 3}, "b": {2}})
        self.assertEqual((pairs, left), ({(E, E), ("a", 1), ("b", 2), ("a", 3)}, []))
        # nothing tells these two apart
        _, left = self.match(cg2, {E: {1, 2}, 1: {X}, 2: {X}}, {"a": {1, 2}, "b": {1, 2}})
        self.assertEqual(len(left), 2)
        # a path the listing does not have
        self.assertEqual(self.match(cg, {E: {1}, 1: {3}, 3: {X}}, can)[0], set())

    def test_literal(self):
        for src, want in {"1": 1, "(int)(1)": 1, "(unsigned int)((int)(-2))": 0xFFFFFFFE, "((3u))": 3,
                          "(short)(1)": None, "(1) + (2)": None, "a": None, "(int)(a)": None}.items():
            self.assertEqual(tg.literal([t.text for t in rx.tokenize(src)]), want, src)

    def test_jump_table(self):
        F, J = 0x80010000, 0x80010100
        code = [((11 << 26) | (A0 << 21) | (V0 << 16) | 2, "sltiu", "$v0, $a0, 0x2"), beq(V0, ZERO, 8), NOP,
                (lui(1, 0x8001), "lui", "$at, %hi(jtbl_80010100)"), addu(1, 1, V0),
                ((35 << 26) | (1 << 21) | (V0 << 16) | 0x100, "lw", "$v0, %lo(jtbl_80010100)($at)"), NOP,
                (V0 << 21) | 8, NOP, NOP, JR_RA, NOP]

        def tables(words):
            d = Path(tempfile.mkdtemp())
            (d / "u").mkdir()
            (d / "u" / "t.s").write_text(listing({F: code}) + "dlabel jtbl_80010100\n" + "".join(
                f"    /* 0 {J + 4 * k:08X} {w.to_bytes(4, 'little').hex().upper()} */ .word 0x{w:08X}\n"
                for k, w in enumerate(words)), encoding="utf-8")
            P = da.Program(d, ["u"])
            return P, P.jump_tables(P.funcs[F])
        P, ts = tables([F + 36, F + 40, F + 44])
        self.assertEqual(ts, {7: [F + 36, F + 40]})         # as many words as the test lets through
        fl = da.Flow(P.funcs[F], ts)
        self.assertEqual((fl.unknown, fl.succ[8]), ([], [9, 10]))
        self.assertEqual(da.Flow(P.funcs[F]).unknown, [8])
        self.assertEqual(tables([F + 36, 0x80020000])[1], {})   # a word outside the function


class CLower(unittest.TestCase):
    """RA81: c_lower.py on synthetic bodies."""
    R = {"f": ("int", "signed"), "g": ("void", "void"), "h": ("void *", "pointer")}

    # each body calls f and g where resume_xform cannot place a resume point
    BODIES = [
        "{ int n; n = 0; if (f(a) > 2 && f(b) != 1) n = 1; else if (!(f(a + b) & 1) || b) { g(n); n += 2; } return n; }",
        "{ int n; n = 0; while (f(n) < a) { n++; if (n == 3) continue; if (n > 6) break; g(n); } return n; }",
        "{ int i, s; s = 0; for (i = f(a) & 3; f(i) < 9 && i < 12; i++) { if (i & 1) continue; s += i; } return s; }",
        "{ int i; for (i = 0; i < 9; i = f(i) + i + 1) g(i); return i; }",
        "{ int n; n = a & 7; do { g(n); n--; } while (n > 0 && f(n)); return n; }",
        "{ int n; n = a & 7; while (n--) g(n); g(n--); g(++n); return f(n++) + n; }",
        "{ int r; switch ((int)(f(a) & 7)) { case 0: g(1); break; case 1: case 2: r = f(b); return r; "
        "default: g(2); break; case 5: { g(5); } break; } return f(9); }",
        "{ return a > b ? (int)(f(a)) : (int)(f(b) + 1); }",
        "{ int r; r = (g(a), f(b)); return ({ int t = f(r); int u = t + f(a); g(u); u - t; }) + r; }",
        "{ int s; s = 1; { int k; k = f(s); s += k; } if (a) { int m = f(b), q; q = m; s ^= q; } return s; }",
        "{ int s; s = a; if ((s = f(s)) > 3) g(s); return f(f(s) + f(b)); }",
        "{ if (h(a) != 0) g(a); if (h(b) == 0) return f(b); return 7; }",
        "{ f(a) && f(b); a ? f(1) : f(2); (void)(f(3)); (a & 1) ? g(a) : g(b); return 0; }",
    ]

    # RA88: kept as they are with flow=True
    FLOW = [
        "{ int n; n = a; switch (f(a)) { case 0: g(n); case 1: case 2: n = f(b) + n; break; default: if (b) break; "
        "g(3); n++; case 9: return n + f(n); } g(n); return n; }",
        "{ int n, k; n = 0; k = b; again: n++; g(k); if (f(n) > 7 && n < 9) goto again; k += n; if (a) goto out; "
        "g(k); k = f(k); out: return n + k; }",
        "{ int i, s; s = a; for (i = 0; i < 5; i++) { switch (i & 3) { case 0: continue; case 1: s += f(i); break; "
        "case 2: if (s & 1) goto set; g(s); default: s ^= 5; set: s += i; } g(s); } return s; }",
        "{ int n; n = a & 7; do { if (n & 1) continue; g(n); } while (f(n) && n-- > 0); return n; }",
        "{ int i; for (i = 0; i < 9; i += f(i) + 1) { if (i & 2) continue; g(i); } return i; }",
        "{ int i, t; t = b; for (i = 0; ; i++) { if (i > 4) goto fail; if (f(i) == 3) { t = i; continue; } "
        "if (t & 1) break; g(t); } return t; fail: g(i); return t - 1; }",
        "{ int s; s = b; switch (a & 3) { case 2: { int q; q = f(s); s += q; } g(a); break; case 3: "
        "while (s < 9) { s += f(s) + 1; if (s == 5) goto end; } } end: g(s); return s; }",
        # needed only past the goto, forward and back
        "{ int k, n; k = b; n = f(a); if (n > 5) goto out; k = 3; g(n); return 1; out: g(k); return k; }",
        "{ int k, m, n; m = 0; k = b; goto in; top: g(k); m++; in: n = f(m); if (n > 5 && m < 4) goto top; "
        "k = 1; g(n); return k; }",
    ]

    def lower(self, body, name="t", flow=False):
        return c_lower.lower(f"int {name}(int a, int b)\n{body}\n", name, set(self.R), self.R, flow)

    LOG = ["#include <stdio.h>", "#include <setjmp.h>", "#include <string.h>",
           "static int st, lg[4096], nl; static void log_(int k, int v) "
           "{ if (nl < 4094) { lg[nl++] = k; lg[nl++] = v; } }",
           "static int f(int x) { log_(1, x); st = st * 69069 + x + 1; return (st >> 16) & 15; }",
           "static void g(int x) { log_(2, x); st ^= x * 40503; }",
           "static void *h(int x) { log_(3, x); return x & 1 ? &st : 0; }"]

    def same(self, n, src, run):
        """Bodies o0.. and l0.. (called by the expression run) make the same
        calls and give the same values."""
        src = src + [
            "typedef int (*fn)(int, int);",
            "static fn o[] = {" + ", ".join(f"o{i}" for i in range(n)) + "};",
            "static fn l[] = {" + ", ".join(f"l{i}" for i in range(n)) + "};",
            "int main(void) { static int k[4096]; for (int i = 0; i < %d; i++) for (int s = 0; s < 400; s++) {" % n,
            " int a = s % 11 - 2, b = s / 11 % 7 - 1; st = s * 7919; nl = 0; int r = o[i](a, b), m = nl, e = st;",
            " for (int j = 0; j < m; j++) k[j] = lg[j];",
            f" st = s * 7919; nl = 0; int q = {run}; int bad = q != r || nl != m || st != e;",
            " for (int j = 0; j < m && !bad; j++) bad = k[j] != lg[j];",
            ' if (bad) { printf("body %d a %d b %d: %d %d, %d %d log\\n", i, a, b, r, q, m, nl); return 1; } }',
            " return 0; }"]
        with tempfile.TemporaryDirectory() as d:
            c, x = Path(d) / "t.c", Path(d) / "t.exe"
            c.write_text("\n".join(src) + "\n", encoding="utf-8")
            gcc = shutil.which("gcc")          # its own directory first: it loads its libraries from PATH
            env = dict(os.environ, PATH=str(Path(gcc).parent) + os.pathsep + os.environ["PATH"])
            r = subprocess.run([gcc, "-std=gnu11", "-w", "-O1", "-o", str(x), str(c)], capture_output=True,
                               text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([str(x)], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout)

    def test_every_call_can_resume(self):
        for b in self.BODIES:
            out = self.lower(b)
            pl = rx.plan(out, "t", set(self.R))
            self.assertEqual(len(pl.points), len(re.findall(r"\b[fgh]\(", b)), out)
            rx.rewrite(out, pl, {k: v[0] for k, v in self.R.items()}, {k: v[1] for k, v in self.R.items()})

    @unittest.skipIf(shutil.which("gcc") is None, "no gcc")
    def test_same_calls_and_values(self):
        # the lowered body makes the same calls in the same order
        src = list(self.LOG)
        bodies = [(b, False) for b in self.BODIES] + [(b, True) for b in self.BODIES + self.FLOW]
        for i, (b, flow) in enumerate(bodies):
            src.append(f"static int o{i}(int a, int b) {b}")
            src.append(self.lower(b, f"l{i}", flow).replace(f"int l{i}(", f"static int l{i}(", 1))
        self.same(len(bodies), src, "l[i](a, b)")

    @unittest.skipIf(shutil.which("gcc") is None, "no gcc")
    def test_every_call_dropped(self):
        # RA88: each call ends in a longjmp out of the body, as a thread switch
        # does; the body runs on from its record, with other arguments and a
        # stack full of rubbish: a live variable left out would show
        src = self.LOG + [
            "static jmp_buf jb; static unsigned rec[32], rp, rv0, pt;",
            "void ra_dbody_rsave(unsigned n, const unsigned *v, unsigned k) { memset(rec, 0xA5, sizeof rec); "
            "if (k) memcpy(rec, v, 4 * k); pt = n; }",
            "unsigned ra_dbody_resume_point(void) { unsigned r = rp; rp = 0; return r; }",
            "unsigned ra_dbody_rvar(unsigned i) { return rec[i]; }",
            "unsigned ra_dbody_resume_v0(void) { return rv0; }",
            "static int df(int x) { rv0 = f(x); longjmp(jb, 1); }",
            "static void dg(int x) { g(x); longjmp(jb, 1); }",
            "static __attribute__((noinline)) void rubbish(void) { volatile int v[64]; for (int i = 0; i < 64; i++) "
            "v[i] = 0x5A5A0000 + i; }",
            "static int dropped(int (*fn)(int, int), int a, int b) { rp = 0; if (setjmp(jb)) { rp = pt; "
            "rubbish(); return fn(-77, 991); } return fn(a, b); }"]
        bodies = [b for b in self.BODIES if "h(" not in b] + self.FLOW
        R = {"df": self.R["f"], "dg": self.R["g"]}
        for i, b in enumerate(bodies):
            src.append(f"static int o{i}(int a, int b) {b}")
            text = f"int l{i}(int a, int b)\n" + re.sub(r"\b([fg])\(", r"d\1(", b) + "\n"
            out = c_lower.lower(text, f"l{i}", set(R), R, True)
            pl = rx.plan(out, f"l{i}", set(R), False, True)
            self.assertEqual(len(pl.points), len(re.findall(r"\b[fg]\(", b)), out)
            src.append(rx.rewrite(out, pl, {k: v[0] for k, v in R.items()}, {k: v[1] for k, v in R.items()}))
        self.same(len(bodies), src, "dropped(l[i], a, b)")

    def test_refusals(self):
        cases = {
            "{ switch (a) { case 1: g(1); case 2: g(2); break; } return 0; }": "falls through",
            "{ switch (a) { case 1: if (b) break; g(1); break; } return 0; }": "a break inside",
            "{ do { if (a) continue; g(1); } while (f(a)); return 0; }": "with a continue",
            "{ int i; for (i = 0; i < 3; i += f(i)) { if (i == b) continue; g(i); } return 0; }": "with a continue",
            "{ return a ? f(a) : b; }": "whose type the tool does not know",
            "{ return (int)h(a) + 1; }": "returns void *",
            "{ { int k; k = f(a); } { int k; k = f(b); } return 0; }": "two declarations of k",
            "{ int *p; p = 0; if (f(a)) g(1); return 0; }": "only integer variables",
        }
        for src, why in cases.items():
            with self.assertRaises(rx.Refused, msg=src) as cm:
                self.lower(src)
            self.assertIn(why, str(cm.exception), src)


if __name__ == "__main__":
    unittest.main(verbosity=1)
