#!/usr/bin/env python3
"""c_port.py (RA79): matched C as a modeled-memory body. Synthetic sources
are translated, and (with a C compiler) the translations are compiled with
a byte-array guest memory and run: the guest layout (MIPS o32), pointer
scaling, plain char unsigned, division and shift forms. Refusals. Skipped
without pycparser or a C compiler.

  python recomp/tests/tools/test_c_port.py
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RECOMP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RECOMP / "tools" / "local"))
import c_port  # noqa: E402

HAVE = c_port.c_parser is not None

# A guest memory of 64 KiB at 0x80010000 for the compiled translations.
MEM = r"""
#include <stdio.h>
#include <string.h>
#include "psx_mem.h"
static unsigned char g[0x10000];
static unsigned at(psx_u32 a, unsigned n) {
    if (a < 0x80010000u || a + n > 0x80020000u || (a & (n - 1u))) { printf("STOP %08X\n", a); _Exit(3); }
    return a - 0x80010000u;
}
psx_u32 psx_r8(psx_u32 s, psx_u32 a) { (void)s; return g[at(a, 1)]; }
psx_u32 psx_r16(psx_u32 s, psx_u32 a) { unsigned i = at(a, 2); (void)s; return g[i] | g[i + 1] << 8; }
psx_u32 psx_r32(psx_u32 s, psx_u32 a) { unsigned i = at(a, 4); (void)s;
    return g[i] | g[i + 1] << 8 | g[i + 2] << 16 | (psx_u32)g[i + 3] << 24; }
void psx_w8(psx_u32 s, psx_u32 a, psx_u32 v) { (void)s; g[at(a, 1)] = (unsigned char)v; }
void psx_w16(psx_u32 s, psx_u32 a, psx_u32 v) { unsigned i = at(a, 2); (void)s; g[i] = v; g[i + 1] = v >> 8; }
void psx_w32(psx_u32 s, psx_u32 a, psx_u32 v) { unsigned i = at(a, 4); (void)s;
    g[i] = v; g[i + 1] = v >> 8; g[i + 2] = v >> 16; g[i + 3] = v >> 24; }
psx_u32 psx_div_s32(psx_u32 s, psx_u32 n, psx_u32 d) { (void)s; if (!d) { puts("BREAK7"); _Exit(4); }
    return (psx_u32)((int)n / (int)d); }
psx_u32 psx_rem_s32(psx_u32 s, psx_u32 n, psx_u32 d) { (void)s; if (!d) _Exit(4); return (psx_u32)((int)n % (int)d); }
psx_u32 psx_divu_u32(psx_u32 s, psx_u32 n, psx_u32 d) { (void)s; if (!d) _Exit(4); return n / d; }
psx_u32 psx_remu_u32(psx_u32 s, psx_u32 n, psx_u32 d) { (void)s; if (!d) _Exit(4); return n % d; }
"""


def translate(src, name="race_80010000.c", tree="src"):
    d = Path(tempfile.mkdtemp()) / tree
    (d / "race").mkdir(parents=True)
    p = d / "race" / name
    p.write_text(src, encoding="utf-8")
    return c_port.translate(p)


@unittest.skipUnless(HAVE, "pycparser not installed")
class Translate(unittest.TestCase):
    REC = """
typedef struct { short a; char c; int w; struct R *next; } R;
"""

    def test_layout_and_scaling(self):
        # MIPS o32: R is {short @0, char @2, int @4, ptr @8}, 12 bytes
        text, why = translate(self.REC + """
int func_80010000(R *r, int i)
{
    return r[i].w + r[-1].a + (r + 2)->c;
}
""")
        self.assertIsNone(why)
        self.assertIn("(psx_u32)(i) * 12u", text)
        self.assertIn("(psx_u32)((-(int)(1))) * 12u", text)
        self.assertIn("(psx_u32)(2) * 12u", text)
        self.assertIn("+ 4u)", text)
        self.assertIn("psx_r16", text)

    def test_globals_by_name(self):
        text, why = translate("""
extern short D_80012344;
void func_80010000(void) { D_80012344 += 3; }
""")
        self.assertIsNone(why)
        self.assertIn("0x80012344u", text)
        self.assertIn("psx_w16", text)

    def test_division_and_shift_forms(self):
        text, why = translate("""
int func_80010000(int a, int b, unsigned u) { return a / b + a / 4 + (a << b) + (u >> 3) + u % b; }
""")
        self.assertIsNone(why)
        self.assertIn("psx_div_s32", text)
        self.assertIn("psx_remu_u32", text)          # u % b: unsigned
        self.assertIn("/ (int)(4)", text)            # nonzero constant: plain
        self.assertIn("& 31", text)

    def test_refusals(self):
        cases = {
            "call through a pointer": "void func_80010000(void (*f)(void)) { f(); }",
            "variadic": "int func_80020000(int, ...); void func_80010000(void) { func_80020000(1, 2); }",
            "a call in a conditional operator and a guest access around it":
                "extern int D_80012000; int func_80020000(void);"
                " int func_80010000(int a) { return D_80012000 + (a && func_80020000()); }",
            "record or array in a register": "int func_80010000(void) { struct { int a; } s; s.a = 1; return s.a; }",
            "initializer list without inner braces":
                "int func_80010000(int a) { struct { int v[2]; int n; } s = { a, 2, 3 }; return s.n; }",
            "compound assignment to a bitfield":
                "typedef struct { int a : 4; } B; void func_80010000(B *b) { b->a <<= 1; }",
            "call returning a record": "typedef struct { int a, b; } R; R func_80020000(void);"
                " int func_80010000(void) { R r; r = func_80020000(); return r.a; }",
            "memcpy of 8 bytes": "int func_80010000(char *a) { int x; __builtin_memcpy(&x, a, 8); return x; }",
            "address of a parameter that is not a word":
                "void func_80020000(short *); void func_80010000(short s) { func_80020000(&s); }",
            "floating point": "float func_80010000(float f) { return f; }",
            "string literal": "char *func_80010000(void) { return \"x\"; }",
            "no known address": "extern int Named; int func_80010000(void) { return Named; }",
        }
        for what, src in cases.items():
            text, why = translate(src)
            self.assertIsNone(text, what)
            self.assertIn(what, why, what)


@unittest.skipUnless(HAVE, "pycparser not installed")
class Run(unittest.TestCase):
    """Compiled with a guest memory and run (needs a C compiler)."""

    def run_c(self, body_src, driver, tree="src"):
        text, why = translate(body_src, tree=tree)
        self.assertIsNone(why)
        cc = c_port.compiler()
        d = Path(tempfile.mkdtemp())
        inc = c_port.DECOMP / "include_port"
        if not (inc / "psx_mem.h").exists():
            self.skipTest("no decomp checkout (psx_mem.h)")
        (d / "body.c").write_text(text, encoding="utf-8")
        (d / "main.c").write_text(MEM + driver, encoding="utf-8")
        exe = d / "t.exe"
        env = dict(__import__("os").environ)
        if Path(cc).parent != Path("."):
            env["PATH"] = str(Path(cc).parent) + __import__("os").pathsep + env.get("PATH", "")
        r = subprocess.run([cc, "-fwrapv", "-DNON_MATCHING", f"-I{inc}", str(d / "body.c"), str(d / "main.c"),
                            "-o", str(exe)], capture_output=True, text=True, env=env)
        if r.returncode:
            if "not found" in r.stderr or r.returncode == 127:
                self.skipTest("no C compiler")
            self.fail(r.stderr)
        return subprocess.run([str(exe)], capture_output=True, text=True, env=env)

    def test_record_walk_and_char_signedness(self):
        src = """
typedef struct Node { struct Node *next; char c; signed char s; unsigned short h; } Node;
int func_80010000(Node *n)
{
    int sum = 0;
    while (n != 0) {
        sum += n->c + n->s + n->h;
        n->h++;
        n = n->next;
    }
    return sum;
}
"""
        drv = r"""
psx_u32 func_80010000(psx_u32);
int main(void) {
    /* two nodes at 0x80010100 and 0x80010200: c = 0xF0 (240 unsigned), s = -2, h */
    psx_w32(0, 0x80010100u, 0x80010200u); psx_w8(0, 0x80010104u, 0xF0); psx_w8(0, 0x80010105u, 0xFE);
    psx_w16(0, 0x80010106u, 7);
    psx_w32(0, 0x80010200u, 0); psx_w8(0, 0x80010204u, 1); psx_w8(0, 0x80010205u, 0x80);
    psx_w16(0, 0x80010206u, 0xFFFF);
    int r = (int)func_80010000(0x80010100u);
    printf("%d %u %u\n", r, psx_r16(0, 0x80010106u), psx_r16(0, 0x80010206u));
    return 0;
}
"""
        out = self.run_c(src, drv)
        # 240 - 2 + 7 + 1 - 128 + 65535 = 65653; h incremented (wraps to 0)
        self.assertEqual(out.stdout.split(), ["65653", "8", "0"])

    def test_calls_declared_with_guest_addresses(self):
        # RA80: a pointer argument or result is a guest address (psx_u32);
        # the callee declared after psx_mem.h, as thunk_gen.py reads it
        text, why = translate(Translate.REC + """
R *func_80020000(R *r, short n);
void func_80020010(void);
int func_80010000(R *r)
{
    func_80020010();
    return func_80020000(r + 1, 3)->w;
}
""")
        self.assertIsNone(why)
        self.assertIn("extern psx_u32 func_80020000(psx_u32, short);", text)
        self.assertIn("extern void func_80020010(void);", text)
        self.assertIn("func_80020000((psx_u32)(((psx_u32)(r) + (psx_u32)(1) * 12u)), (short)(3))", text)
        self.assertLess(text.index("psx_mem.h"), text.index("extern void func_80020010"))

    def test_call_without_a_prototype(self):
        # RA88: not declared (int f()) or declared as `f()`: the arguments'
        # promoted types; an argument's own call is made once
        text, why = translate(Translate.REC + """
extern void func_80020000();
int func_80010000(R *r, short n)
{
    func_80020000(r, n);
    return func_80020010(func_80020020(n));
}
""")
        self.assertIsNone(why)
        self.assertIn("extern void func_80020000(psx_u32, int);", text)
        self.assertIn("extern int func_80020010(int);", text)
        self.assertEqual(text.count("func_80020020("), 2)       # its declaration and the call
        _, why = translate("int func_80010000(int *p) { return func_80020000(1) + func_80020000(p); }")
        self.assertIn("two argument lists", why)

    def test_division_by_zero_stops(self):
        src = "int func_80010000(int a, int b) { return a / b; }"
        drv = r"""
psx_u32 func_80010000(psx_u32, psx_u32);
int main(void) { printf("%d\n", (int)func_80010000(-7, 2)); func_80010000(1, 0); return 0; }
"""
        out = self.run_c(src, drv)
        self.assertEqual(out.stdout.split(), ["-3", "BREAK7"])

    def test_call_order(self):
        # RA80: an expression's calls run first (gcc 2.x preexpand_calls):
        # the callee bumps D_80012000 and moves the pointer D_80012004, so
        # every read after the call sees its writes; && keeps its order
        src = """
extern int D_80012000;
extern int *D_80012004;
int func_80020000(int k);
int func_80010000(int a)
{
    int x = D_80012000 + func_80020000(a);
    *D_80012004 = func_80020000(1);
    if (D_80012000 > 100 && func_80020000(5))
        x += 1000;
    return x;
}
"""
        drv = r"""
int calls;
int func_80020000(int k) {
    calls++;
    psx_w32(0, 0x80012000u, psx_r32(0, 0x80012000u) + k);
    psx_w32(0, 0x80012004u, 0x80012100u + 4u * (psx_u32)calls);
    return 10 * k;
}
psx_u32 func_80010000(psx_u32);
int main(void) {
    psx_w32(0, 0x80012000u, 5); psx_w32(0, 0x80012004u, 0x80012100u);
    int r = (int)func_80010000(2);
    printf("%d %d %u %u\n", r, calls, psx_r32(0, 0x80012000u), psx_r32(0, 0x80012108u));
    return 0;
}
"""
        out = self.run_c(src, drv)
        # x = (5 + 2) + 20 = 27; the store goes where the second call left
        # the pointer (0x80012108); D_80012000 = 8, not > 100: no third call
        self.assertEqual(out.stdout.split(), ["27", "2", "8", "10"])

    PLAIN = """
#ifdef NON_MATCHING
void func_80020000(int k);
int func_80010000(void *p, void *q, int n)
{
    char *c = p;
    char *link;
    short h;
    int v[3], zero = 0;
    long t[2];
    __builtin_memcpy(&link, c + 4, 4);
    __builtin_memcpy(&h, c + 2, sizeof h);
    __builtin_memcpy(v, p, 12);
    __builtin_memcpy(c + 4, v, sizeof v);
    func_80020000(v[2]);
    __builtin_memcpy(t, q, sizeof t);
    v[1] += t[1];
    if (n) {
        int v[2];
        v[0] = 9;
        __builtin_memcpy(link, &zero, 4);
        n = v[0];
    }
    return h + v[1] + n;
}
#endif
"""

    def test_plain_c_body(self):
        # RA85: memcpy between guest memory and locals; the overlapping copy
        # p -> v -> p + 4 reads all three words first; NON_MATCHING is
        # defined only for a file of src_nonmatching/
        self.assertEqual(translate(self.PLAIN)[0], None)
        drv = r"""
void func_80020000(int k) { printf("call %d\n", k); psx_w32(0, 0x80010204u, 1000); }
psx_u32 func_80010000(psx_u32, psx_u32, psx_u32);
int main(void) {
    psx_w32(0, 0x80010100u, 0xFFFE0005u); psx_w32(0, 0x80010104u, 0x80010300u); psx_w32(0, 0x80010108u, 7);
    psx_w32(0, 0x80010204u, 1); psx_w32(0, 0x80010300u, 77);
    unsigned r = func_80010000(0x80010100u, 0x80010200u, 1);
    printf("%u %08X %08X %u %u\n", r - 0x80010300u, psx_r32(0, 0x80010104u), psx_r32(0, 0x80010108u),
           psx_r32(0, 0x8001010Cu), psx_r32(0, 0x80010300u));
    return 0;
}
"""
        out = self.run_c(self.PLAIN, drv, tree="src_nonmatching")
        # h = -2, v[1] = the link + 1000 (read after the call), n = 9
        self.assertEqual(out.stdout.split("\n")[:2], ["call 7", "1007 FFFE0005 80010300 7 0"])

    def test_plain_c_link_walk(self):
        # the local read is the one the address comes from: read, then set
        src = ("int func_80010000(char *p) { __builtin_memcpy(&p, p + 4, 4);"
               " __builtin_memcpy(&p, p + 4, 4); return p[0]; }")
        drv = r"""
psx_u32 func_80010000(psx_u32);
int main(void) { psx_w32(0, 0x80010104u, 0x80010200u); psx_w32(0, 0x80010204u, 0x80010300u);
    psx_w8(0, 0x80010300u, 42); printf("%d\n", (int)func_80010000(0x80010100u)); return 0; }
"""
        self.assertEqual(self.run_c(src, drv, tree="src_nonmatching").stdout.split(), ["42"])

    def test_plain_c_body_without_calls(self):
        # the locals stay where they are declared
        src = "int func_80010000(int *p) { int a[2]; __builtin_memcpy(a, p, 8); return a[0] - a[1]; }"
        drv = r"""
psx_u32 func_80010000(psx_u32);
int main(void) { psx_w32(0, 0x80010100u, 5); psx_w32(0, 0x80010104u, 9);
    printf("%d\n", (int)func_80010000(0x80010100u)); return 0; }
"""
        self.assertEqual(self.run_c(src, drv, tree="src_nonmatching").stdout.split(), ["-4"])

    def with_options(self, **opts):
        c_port.options(Path("race/none.c"))          # the real entries read once
        entries = c_port._options[c_port.CONFIG]
        entries["race/race_80010000.c"] = opts
        self.addCleanup(entries.pop, "race/race_80010000.c", None)

    FRAME = """
typedef struct { unsigned short w, h; unsigned char f4, pad[3]; unsigned char *rgb; int angle; } Spec;
int func_80020000(void *o, Spec *s);
int func_80010000(char *o) {
    Spec spec;
    unsigned char rgb[4];
    int k = o[1];
    rgb[0] = 0xFF; rgb[k] = 3;
    spec.rgb = rgb;
    spec.h = 43 * k + 180;
    spec.w = spec.h;
    spec.angle = -4 * k;
    return func_80020000(o + 4, &spec) + spec.w;
}
"""

    def test_frame_locals(self):
        # RA86: a local record whose address goes to a callee lives in the
        # guest frame: the callee reads it there and what it writes is seen
        self.with_options(frame={"spec": 0x80010040, "rgb": 0x80010044})
        drv = r"""
psx_u32 psx_frame_record(psx_u32 site, psx_u32 n, psx_u32 al) {
    printf("%X %u %u\n", site & 0xFF, n, al); return site == 0x80010040u ? 0x80010800u : 0x80010820u; }
void ra_dbody_frame(unsigned a, unsigned n) { printf("%X+%u\n", a & 0xFFF, n); }
int func_80020000(psx_u32 o, psx_u32 s) { psx_u32 c = psx_r32(0, s + 8);
    printf("%X %u %u %d %X %X\n", o & 0xFFF, psx_r16(0, s), psx_r16(0, s + 2), (int)psx_r32(0, s + 12),
           psx_r8(0, c), psx_r8(0, c + 2)); psx_w16(0, s, 7); return 100; }
int func_80010000(psx_u32);
int main(void) { psx_w8(0, 0x80010101u, 2); printf("%d\n", func_80010000(0x80010100u)); return 0; }
"""
        self.assertEqual(self.run_c(self.FRAME, drv).stdout.split("\n")[:6],
                         ["40 16 4", "800+16", "44 4 1", "820+4", "104 266 266 -8 FF 3", "107"])

    # RA87: the places are the original compiler's (gcc 2.x)
    def places(self, src):
        text, why = translate(src)
        self.assertIsNone(why)
        return text.split("/* frame: ")[1].split(" */")[0]

    def test_places_of_locals(self):
        dcl = "typedef struct { int a, b, c; } R; void func_80020000(R *r, int *i); void func_80030000(int, int, int, int, int);\n"
        # a scalar takes its slot at its first `&`, above the 8 byte units of r
        self.assertEqual(self.places(dcl + "void func_80010000(void) { int i; R r; func_80020000(&r, &i); }"),
                         "r 0x10 12, i 0x20 4")
        # five arguments push the locals up; two scalars share a unit
        self.assertEqual(self.places(dcl + "void func_80010000(R *r) { short s, t; int i; short *p = &s; p = &t;"
                                     " func_80020000(r, &i); func_80030000(*p, 1, 2, 3, 4); }"),
                         "s 0x18 2, t 0x1A 2, i 0x1C 4")
        # a list with a value that is not constant is built in a slot of its
        # own; a constant one is copied from rodata
        self.assertEqual(self.places(dcl + "void func_80010000(int n) { R r = { 1, n, 0 }; R q; func_80020000(&r, &q.a); }"),
                         "r 0x10 12, - 0x20 12, q 0x20 12")
        self.assertEqual(self.places(dcl + "void func_80010000(int n) { R r = { 1, 2 }; R q; func_80020000(&r, &q.a); }"),
                         "r 0x10 12, q 0x20 12")
        # the end of a block gives no slot back, a list's own slot is free after
        # it; a function that calls none starts at 0
        self.assertEqual(self.places(dcl + "void func_80010000(int n) { if (n) { R r; func_80020000(&r, &r.a); }"
                                     " if (!n) { int v[2]; func_80020000((R *)n, v); } }"),
                         "r 0x10 12, v 0x20 8")
        self.assertEqual(self.places(dcl + "void func_80010000(int n) { R r = { n, n, n }; int v[4]; func_80020000(&r, v); }"),
                         "r 0x10 12, - 0x20 12, v 0x20 16")
        # `&p[i]` of a pointer is no address of p; a local the C never names
        # takes its room unseen
        self.assertEqual(self.places(dcl + "void func_80010000(R *p, int n) { R s; int spare[2]; int k; p = &p[n];"
                                     " func_80020000(&s, &k); }"), "s 0x10 12, k 0x28 4")
        self.assertEqual(self.places("int func_80010000(int n) { int v[3]; v[n] = 1; return v[0]; }"), "v 0x0 12")

    LOCAL = r"""
unsigned ra_dbody_local(unsigned off) { return 0x80010800u + off; }
unsigned ra_dbody_home(unsigned arg) { return 0x80010900u + 4 * arg; }
void ra_dbody_frame(unsigned a, unsigned n) { printf("%X+%u ", a & 0xFFF, n); }
"""

    def test_locals_at_their_places(self):
        # the callee reads the list and the record it names, and writes both
        src = """
typedef struct { short id; char k; int *p; int rest[2]; } M;
extern M D_80010200;
void func_80020000(M *m);
int func_80010000(int n, int s) {
    int v = n + 1;
    M m = { 7, n, &v };
    M c, *q = &m;
    int *t = &s;
    func_80020000(&m);
    c = *q;
    D_80010200 = c;
    return v * 1000 + c.id + *t;
}
"""
        drv = self.LOCAL + r"""
void func_80020000(psx_u32 m) { psx_u32 p = psx_r32(0, m + 4);
    printf("%d %d %d %d %d\n", (int)psx_r16(0, m), (int)psx_r8(0, m + 2), (int)psx_r32(0, p),
           (int)psx_r32(0, m + 8), (int)psx_r32(0, m + 12)); psx_w32(0, p, 5); psx_w16(0, m, 9); }
int func_80010000(int, int);
int main(void) { memset(g + 0x800, 0xEE, 0x100); printf("%d ", func_80010000(40, -3));
    printf("%d %d %d\n", (int)psx_r16(0, 0x80010200u), (int)psx_r8(0, 0x80010202u), (int)psx_r32(0, 0x8001020Cu)); return 0; }
"""
        self.assertEqual(self.run_c(src, drv).stdout.split("\n")[:2], ["810+40 7 40 41 0 0", "5006 9 40 0"])

    def test_bitfields(self):
        # little endian, a field never across a unit of its type; signed ones
        # extend; the other bits stay
        src = """
typedef struct { unsigned a : 24, b : 8; int c : 5; unsigned d : 28; short e : 9; char f; } B;
int func_80010000(B *p, int v) { p->b = v; p->c = v; p->d |= 1; p->e = -2;
    return p->a * 10 + (p->c < 0) + sizeof(B) * 100000000; }
"""
        drv = r"""
int func_80010000(psx_u32, int);
int main(void) { psx_w32(0, 0x80010100u, 0x11000003u); psx_w32(0, 0x80010104u, 0xFFFFFFE0u);
    psx_w16(0, 0x8001010Cu, 0xFE00u); printf("%d ", func_80010000(0x80010100u, 0x1F2));
    printf("%X %X %X %X\n", psx_r32(0, 0x80010100u), psx_r32(0, 0x80010104u), psx_r32(0, 0x80010108u),
           psx_r16(0, 0x8001010Cu)); return 0; }
"""
        self.assertEqual(self.run_c(src, drv).stdout.split(), ["1600000031", "F2000003", "FFFFFFF2", "1", "FFFE"])

    def test_function_as_a_value(self):
        text, why = translate("void func_80020000(int); void func_80030000(void (*f)(int));"
                              " void func_80010000(void) { func_80030000(func_80020000); func_80030000(&func_80020000); }")
        self.assertIsNone(why)
        self.assertEqual(text.count("func_80030000((psx_u32)(0x80020000u))"), 2)

    def test_frame_names_a_local(self):
        self.with_options(frame={"spec": 0x80010040, "rgb": 0x80010044, "other": 0x80010048})
        self.assertIn("no local other", translate(self.FRAME)[1])

    def test_stored_v0(self):
        # RA86: the word the last statement stores is $v0; an early return
        # leaves it alone
        src = "void func_80010000(int *l) { if (l[1]) return; l[0] = 3; l[2]--; }"
        self.assertNotIn("ra_dbody_v0", translate(src)[0])
        self.with_options(v0="stored")
        drv = r"""
void ra_dbody_v0(unsigned v) { printf("v0 %d\n", (int)v); }
void func_80010000(psx_u32);
int main(void) { func_80010000(0x80010100u); psx_w32(0, 0x80010104u, 1); func_80010000(0x80010100u); return 0; }
"""
        self.assertEqual(self.run_c(src, drv).stdout.split("\n"), ["v0 -1", ""])
        for bad in ("void func_80010000(int *l) { l[2] = 1; l = 0; }", "void func_80010000(short *l) { l[2]--; }",
                    "int func_80010000(int *l) { l[2]--; return 0; }"):
            self.assertIn("v0 = ", translate(bad)[1], bad)


if __name__ == "__main__":
    unittest.main()
