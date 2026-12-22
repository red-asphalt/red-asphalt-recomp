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


def translate(src, name="race_80010000.c"):
    d = Path(tempfile.mkdtemp())
    (d / "race").mkdir()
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
            "call": "void func_80020000(void); void func_80010000(void) { func_80020000(); }",
            "local array": "int func_80010000(void) { int a[2]; a[0] = 1; return a[0]; }",
            "address of a local": "int func_80010000(void) { int x = 1; int *p = &x; return *p; }",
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

    def run_c(self, body_src, driver):
        text, why = translate(body_src)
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

    def test_division_by_zero_stops(self):
        src = "int func_80010000(int a, int b) { return a / b; }"
        drv = r"""
psx_u32 func_80010000(psx_u32, psx_u32);
int main(void) { printf("%d\n", (int)func_80010000(-7, 2)); func_80010000(1, 0); return 0; }
"""
        out = self.run_c(src, drv)
        self.assertEqual(out.stdout.split(), ["-3", "BREAK7"])


if __name__ == "__main__":
    unittest.main()
