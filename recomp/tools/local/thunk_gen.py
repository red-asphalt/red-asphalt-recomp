#!/usr/bin/env python3
"""thunk_gen.py - guest-call thunks for decomp NON_MATCHING bodies (RA38).

A decomp body compiled in place (RA13 / RA37) calls other game functions by
their C prototypes. Each such call becomes a thunk that makes the original's
`jal` through ra_call(), with the argument registers the original has at that
call site. This tool derives everything a thunk needs from the matching
decomp's assembly listings instead of by hand:

  site       which `jal` a C call is. The site graph (decomp_asm.site_graph)
             gives, for the previous site (or the entry), the sites that can
             come next; a body is accepted only if the next site is unique for
             every callee address. The thunk follows that graph at run time.
  registers  for each site, where $v0 and $a0-$a3 come from: a C argument;
             a constant or a load from a fixed address in the body (replayed);
             or unchanged since the entry or the previous call (left as is,
             equal by induction). Anything else is unresolved.
  compare    the checker compares every argument register at a call except an
             unresolved one that the callee never reads (its live-in set,
             decomp_asm.Program.callee_live); an unresolved register the
             callee reads, or one carried into a later call that reads it,
             rejects the body.
  $v0        a void body's $v0 at its return must be resolved the same way
             (the checker compares $v0 strictly).

Bodies to wire are listed in src/ra/native/decomp_calls.toml. Outputs:

  src/ra/native/decomp_calls.gen.c      site tables, thunks, wrappers
  src/ra/native/decomp_calls.gen.cmake  sources and their per-file renames
  ports.def / callees.def               the regions between the
                                        "thunk_gen.py: begin/end" markers

  python recomp/tools/local/thunk_gen.py report [file...]  analyse bodies (no writes)
  python recomp/tools/local/thunk_gen.py write             regenerate the outputs
  python recomp/tools/local/thunk_gen.py check             outputs are current (exit 1 if not)
  python recomp/tools/local/thunk_gen.py accept NAME...    pin bodies as accepted (RA40)

Accepted bodies (RA40). A body whose `accepted` key in the toml is the hash
of its source (source_hash) is on by default (no RA_PORT_OPT_IN); others
are opt-in. The build compares the pins with the checkout (the list
RA_DECOMP_ACCEPTED in the generated CMake): a body whose source changed is
left opt-in until it is checked again and re-accepted with `accept`.
"""
import argparse
import hashlib
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decomp_asm as da  # noqa: E402
import c_flow  # noqa: E402
import c_lower  # noqa: E402
import resume_xform as rx  # noqa: E402

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None

RECOMP = Path(__file__).resolve().parents[2]
NATIVE = RECOMP / "src" / "ra" / "native"
DECOMP = Path(os.environ.get("RA_DECOMP_ROOT", "D:/Projects/RED-ASPHALT-PSX-decomp")) / "decomp"
UNITS = {"race": ["race", "main"], "menus": ["menus", "main"], "main": ["main", "race"]}

# ---- C side -----------------------------------------------------------------
FUNC = r"func_([0-9A-F]{8})(_guest|_indirect)?"
DECL = re.compile(r"(?:^|[;}\n])\s*(?:extern\s+)?([A-Za-z_][\w\s\*]*?)\b" + FUNC + r"\s*\(([^()]*)\)\s*;")
DEFN = re.compile(r"(?:^|\n)\s*([A-Za-z_][\w\s\*]*?)\b" + FUNC + r"\s*\(([^()]*)\)\s*\{")
CALL = re.compile(r"\b" + FUNC + r"\s*\(")
STMT_KEYWORDS = frozenset({"else", "return", "do", "case", "goto", "default"})
SIGNED = {"int", "short", "signed char", "long", "s32", "s16", "s8", "signed", "signed int",
          "signed short", "short int", "long int", "psx_s32", "int32_t", "int16_t", "int8_t"}
UNSIGNED = {"psx_u32", "unsigned", "unsigned int", "unsigned short", "unsigned char", "char",
            "u32", "u16", "u8", "u_long", "u_short", "u_char", "uint32_t", "uint16_t", "uint8_t",
            "unsigned long", "u_int", "uint"}


def strip_comments(t: str) -> str:
    t = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), t, flags=re.S)
    return re.sub(r"//[^\n]*", "", t)


def nonmatching(text: str) -> str:
    """The NON_MATCHING part of a body file (comments stripped)."""
    t = strip_comments(text)
    i = t.find("#ifdef NON_MATCHING")
    return t[i:] if i >= 0 else t


INDIRECT = "_indirect"
_IND_CALL = re.compile(r"\(\s*\(\s*(\w+)\s*\)\s*psx_indirect\s*\(\s*0x([0-9A-Fa-f]{8})[uU]?\s*,")


def indirect_calls(text):
    """RA86: text with each call through a pointer the decomp declares,
    `((handler_t)psx_indirect(SITE, target))(args)`, written as a call of
    func_<SITE>_indirect(target, args): a callee like any other for the
    analysis and the resume points, whose thunk calls the address `target`
    holds. Its declaration (from the handler typedef) goes before the
    definition. The decomp's own headers go: such a body includes one for the
    old compiler's build (race.h does not compile on the host) and uses only
    psx_mem.h. The text itself when it has no such call."""
    text = strip_comments(text)
    decls, pos = [], 0
    while True:
        m = _IND_CALL.search(text, pos)
        if not m:
            break

        def close(i):
            depth = 1
            while depth and i < len(text):
                depth += (text[i] == "(") - (text[i] == ")")
                i += 1
            return i
        end = close(m.end())
        target = text[m.end():end - 1].strip()
        rest = re.match(r"\s*\)\s*\(", text[end:])
        td = re.search(r"typedef\s+([\w\s\*]+?)\s*\(\s*\*\s*" + m.group(1) + r"\s*\)\s*\(([^()]*)\)\s*;", text)
        if not rest or not td:
            raise SystemExit(f"psx_indirect at 0x{m.group(2)}: not a call through a handler typedef")
        a = end + rest.end()
        b = close(a)
        args = text[a:b - 1].strip()
        name = f"func_{m.group(2).upper()}{INDIRECT}"
        params = td.group(2).strip()
        d = f"{td.group(1)} {name}(unsigned int target{'' if params in ('', 'void') else ', ' + params});\n"
        if d not in decls:
            decls.append(d)
        call = f"{name}({target}{', ' if args else ''}{args})"
        text = text[:m.start()] + call + text[b:]
        pos = m.start() + len(name) + 1
    if not decls:
        return text
    text = re.sub(r'(?m)^[ \t]*#[ \t]*include[ \t]+"(?!psx_mem\.h")[^"\n]*"[^\n]*$', "", text)
    inc = re.search(r'#include "psx_mem.h"[^\n]*\n', text)
    return text[:inc.end()] + "".join(decls) + text[inc.end():]


class CType:
    def __init__(self, text):
        self.text = " ".join(text.replace("*", " * ").split())
        self.pointer = "*" in self.text
        base = " ".join(w for w in self.text.split() if w not in ("const", "volatile", "*", "extern", "static"))
        self.base = base
        self.void = base == "void" and not self.pointer
        self.signed = base in SIGNED
        self.float = base == "float" and not self.pointer
        # RA67: a double argument is two words (o32: an even register pair,
        # low word first, or two stack words); never a result here
        self.double = base == "double" and not self.pointer
        self.words = 2 if self.double else 1
        self.known = self.pointer or self.void or self.float or self.double or \
            base in SIGNED or base in UNSIGNED

    def c(self):
        """The type a thunk declares (pointers as void *: one ABI)."""
        if self.pointer:
            return "void *"
        return {"psx_u32": "unsigned int", "u_long": "unsigned long", "u_short": "unsigned short",
                "u_char": "unsigned char", "u32": "unsigned int", "u16": "unsigned short",
                "u8": "unsigned char", "s32": "int", "s16": "short", "s8": "signed char",
                "psx_s32": "int", "uint": "unsigned int", "u_int": "unsigned int"}.get(self.base, self.base)

    def to_reg(self, expr):
        """A guest register value from a C value of this type."""
        if self.pointer:
            return f"ra_psx_guest_of({expr})"
        if self.float:
            return f"ra_dbody_f32_bits({expr})"
        if self.double:
            raise ValueError("a double is two words (to_words)")
        if self.signed:
            return f"(uint32_t)(int32_t)({expr})"
        return f"(uint32_t)({expr})"


def sp_offset(w):
    """The offset from $sp the instruction word w forms: `addiu rt, $sp,
    offset`, or (RA66) 0 for `move rd, $sp` (addu / or with $zero, either
    order); None otherwise. decomp_bodies.c psx_frame_record decodes the
    same."""
    if w is None:
        return None
    if w >> 26 == 9 and (w >> 21) & 31 == 29:
        return (w & 0xFFFF) - (0x10000 if w & 0x8000 else 0)
    rs, rt, fn = (w >> 21) & 31, (w >> 16) & 31, w & 0x3F
    if w >> 26 == 0 and (w >> 6) & 31 == 0 and fn in (0x21, 0x25) and {rs, rt} == {29, 0}:
        return 0
    return None


def arg_slots(params):
    """RA67: the o32 argument word each parameter starts at (a double at an
    even one), and the words they take: slots 0-3 are $a0-$a3, slot n >= 4
    the stack word at $sp + 0x10 + 4 (n - 4)."""
    slots, n = [], 0
    for p in params:
        if p.double:
            n = (n + 1) & ~1
        slots.append(n)
        n += p.words
    return slots, n


def to_words(p, expr):
    """The guest words of a C argument of type p (RA67: two for a double)."""
    if p.double:
        return [f"ra_dbody_f64_word({expr}, 0u)", f"ra_dbody_f64_word({expr}, 1u)"]
    return [p.to_reg(expr)]


def parse_params(s: str):
    s = s.strip()
    if s in ("", "void"):
        return []
    out = []
    for p in s.split(","):
        p = p.strip()
        if p == "...":
            return None
        m = re.match(r"(.*?)(\w+)\s*$", p)
        if not m or not m.group(1).strip():
            out.append(CType(p))
        else:
            out.append(CType(m.group(1)))
    return out


class Proto:
    def __init__(self, ret, name, params):
        self.ret, self.name, self.params = CType(ret), name, params
        # RA86: the guest arguments (an indirect call's first parameter is its target)
        self.args = params[1:] if params and name.endswith(INDIRECT) else params


SELF = "__self"


def _is_decl(text, at):
    """A name at `at` is declared there (a type just before it on its line),
    not called."""
    line_start = text.rfind("\n", 0, at) + 1
    before = text[line_start:at]
    return bool(re.search(r"(?:^|\s)(?:extern\s+)?[A-Za-z_][\w\s\*]*$", before) and
                re.match(r"^\s*(?:extern\s+)?(?:const\s+)?(?:unsigned\s+|signed\s+)?\w+[\s\*]+$", before))


def rename_self_calls(text, self_name):
    """RA67: the body's calls to itself (recursion) renamed self_name +
    SELF: they go to the guest through a thunk like any callee, so the
    nested call is a port call of its own (its own context, journal level
    and resume record) instead of host recursion inside this one. The
    definition and declarations keep the name. Also the count renamed."""
    out, n, pos = [], 0, 0
    for m in re.finditer(r"\b" + re.escape(self_name) + r"\s*\(", text):
        rest = text[m.end() - 1:]
        d = re.match(r"\([^()]*\)\s*\{", rest)
        if d or _is_decl(text, m.start()):
            continue
        out.append(text[pos:m.start()] + self_name + SELF)
        pos = m.start() + len(self_name)
        n += 1
    out.append(text[pos:])
    return "".join(out), n


_header_cache = {}


def header_decls():
    if not _header_cache:
        for h in list((DECOMP / "include").glob("*.h")) + list((DECOMP / "include_port").glob("*.h")):
            for m in DECL.finditer(strip_comments(h.read_text(encoding="utf-8", errors="replace"))):
                name = f"func_{m.group(2)}{m.group(3) or ''}"
                _header_cache.setdefault(name, Proto(m.group(1), name, parse_params(m.group(4))))
    return _header_cache


class Body:
    """One body file: its definition, the callees it names and their
    prototypes."""

    def __init__(self, path: Path):
        self.path = path
        self.unit, a = path.stem.split("_")[:2]
        self.addr = int(a, 16)
        text = path.read_text(encoding="utf-8", errors="replace")
        self.modeled = "psx_mem.h" in text
        self.indirect = "psx_indirect" in strip_comments(text)
        if self.indirect:
            text = indirect_calls(text)
        nm = nonmatching(text)
        self.nm = nm
        full = strip_comments(text)
        self.self_name, self.proto = None, None
        for m in DEFN.finditer(nm):
            if int(m.group(2), 16) == self.addr:
                self.self_name = f"func_{m.group(2)}{m.group(3) or ''}"
                self.proto = Proto(m.group(1), self.self_name, parse_params(m.group(4)))
                break
        self.self_calls = 0
        if self.self_name:
            nm, self.self_calls = rename_self_calls(nm, self.self_name)
            self.nm = nm
        decls = {}
        for m in DECL.finditer(full):
            # RA58: a call statement after a keyword ("else\n f(1, 2);") has
            # the shape of a declaration; a type never starts with one
            if m.group(1).split()[0] in STMT_KEYWORDS:
                continue
            name = f"func_{m.group(2)}{m.group(3) or ''}"
            decls[name] = Proto(m.group(1), name, parse_params(m.group(4)))
        hd = header_decls()
        self.callees = {}          # C name -> Proto (None: undeclared)
        for m in CALL.finditer(nm):
            name = f"func_{m.group(1)}{m.group(2) or ''}"
            if name == self.self_name or int(m.group(1), 16) == self.addr:
                continue
            # skip declarations: a call has no type keyword just before the name
            line_start = nm.rfind("\n", 0, m.start()) + 1
            before = nm[line_start:m.start()]
            if re.search(r"(?:^|\s)(?:extern\s+)?[A-Za-z_][\w\s\*]*$", before) and \
                    re.match(r"^\s*(?:extern\s+)?(?:const\s+)?(?:unsigned\s+|signed\s+)?\w+[\s\*]+$", before):
                continue
            self.callees.setdefault(name, decls.get(name) or hd.get(name))
        if self.self_calls:
            self.callees[self.self_name + SELF] = self.proto

    def target_of(self, name):
        return int(name[5:13], 16)

    def source(self):
        """The body file, comments stripped, its self calls renamed (RA67)."""
        text = strip_comments(self.path.read_text(encoding="utf-8", errors="replace"))
        if self.indirect:
            text = indirect_calls(text)
        return rename_self_calls(text, self.self_name)[0] if self.self_calls else text

    def host_local_args(self):
        """Callee calls that pass a local array of the body (a host object:
        the original passes an address in its own guest frame, which a thunk
        cannot reproduce; psx_frame_record is the decomp's way)."""
        arrays = set(re.findall(r"^\s*(?:const\s+)?(?:unsigned\s+|signed\s+)?\w+\s+(\w+)\s*\[", self.nm, re.M))
        found = []
        for name, args in self.callee_args():
            for j, a in enumerate(args):
                base = re.sub(r"^[&(].*?\b", "", a) if a.startswith("(") else a.lstrip("&")
                if re.fullmatch(r"\w+", base) and base in arrays:
                    found.append((name, base, j if a == base else None))
        return found

    def callee_args(self):
        """(callee name, [argument text]) of each call to a callee."""
        for m in CALL.finditer(self.nm):
            name = f"func_{m.group(1)}{m.group(2) or ''}"
            if name not in self.callees:
                continue
            depth, i, start, args = 1, m.end(), m.end(), []
            while i < len(self.nm) and depth:
                ch = self.nm[i]
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                if (ch == "," and depth == 1) or depth == 0:
                    args.append(self.nm[start:i].strip())
                    start = i + 1
                i += 1
            yield name, args

    def host_local_addrs(self):
        """RA71: callee calls that pass the address of a scalar local of the
        body (`&name`): a host object, so the thunk cannot give the callee a
        guest address (PSX_ADDR argument stop) and the body declines whenever
        it gets there. (name, local, argument index) triples; RA76 maps
        such a local onto the original's frame slot (Analysis._scalars)."""
        m = re.search(r"\b" + re.escape(self.self_name or "") + r"\s*\([^()]*\)\s*\{", self.nm) \
            if self.self_name else None
        if m is None:
            return []
        scalars = set()
        for d in re.finditer(r"^[ \t]*([A-Za-z_][^;{}]*);", self.nm[m.end():], re.M):
            toks = re.findall(r"\w+|[^\w\s]", d.group(1))
            i = 0
            while i < len(toks) and toks[i] in rx.TYPE_WORDS:
                i += 1
            if i == 0:
                continue
            depth, cur = 0, []
            for tk in toks[i:] + [","]:
                if tk == "," and depth == 0:
                    if cur and re.fullmatch(r"[A-Za-z_]\w*", cur[0]) and cur[1:2] != ["["]:
                        scalars.add(cur[0])
                    cur = []
                    continue
                depth += (tk in "([") - (tk in ")]")
                cur.append(tk)
        found = []
        for name, args in self.callee_args():
            for j, a in enumerate(args):
                a = re.sub(r"^(?:\(\s*[\w\s\*]+\)\s*)+", "", a)
                v = re.fullmatch(r"&\s*([A-Za-z_]\w*)", a)
                if v and v.group(1) in scalars and (name, v.group(1), j) not in found:
                    found.append((name, v.group(1), j))
        return found

    def local_scalar(self, var):
        """RA76: (type, size) of a scalar local the body declares alone
        (`T name;`), or None."""
        m = re.search(r"^[ \t]*((?:unsigned\s+|signed\s+)?\w+)[ \t]+" + re.escape(var) +
                      r"\s*;[ \t]*$", self.nm, re.M)
        if not m or m.group(1) not in ELEM_SIZE:
            return None
        return m.group(1), ELEM_SIZE[m.group(1)]

    def local_array(self, arr):
        """RA64: (element type, element size, count) of a local array the
        body declares alone (`T name[N];`), or None."""
        m = re.search(r"^[ \t]*((?:unsigned\s+|signed\s+)?\w+)[ \t]+" + re.escape(arr) +
                      r"\s*\[\s*(\d+)[uU]?\s*\]\s*;[ \t]*$", self.nm, re.M)
        if not m or m.group(1) not in ELEM_SIZE:
            return None
        return m.group(1), ELEM_SIZE[m.group(1)], int(m.group(2))


# RA64: element sizes of the local arrays a body may pass to a callee
ELEM_SIZE = {
    "char": 1, "unsigned char": 1, "signed char": 1, "psx_u8": 1, "psx_s8": 1,
    "short": 2, "unsigned short": 2, "signed short": 2, "psx_u16": 2, "psx_s16": 2,
    "int": 4, "unsigned int": 4, "signed int": 4, "unsigned": 4, "long": 4,
    "unsigned long": 4, "psx_u32": 4, "psx_s32": 4,
}


def array_views(text, a):
    """RA64: text with each local array a body passes to a callee
    (Analysis.arrays) declared as a view of the original's own-frame bytes:
    the declaration goes and a macro before the definition names the frame
    record (psx_frame_record at the site's `addiu rt, $sp, offset`, through
    the host pointer of that guest address), so element accesses read and
    write the frame as the original does and the callee gets its address."""
    b = a.body
    defs = []
    for arr, typ, site, size, align in a.arrays:
        one = arr in a.scalars                 # RA76: a scalar local, not an array
        d = re.compile(r"^[ \t]*" + re.escape(typ) + r"[ \t]+" + re.escape(arr) +
                       (r"\s*;[ \t]*\n" if one else r"\s*\[\s*\d+[uU]?\s*\]\s*;[ \t]*\n"), re.M)
        if len(d.findall(text)) != 1:
            raise SystemExit(f"transform {b.path.name}: the declaration of `{arr}` changed since the analysis")
        text = d.sub("", text, count=1)
        ptr = f"({typ} *)ra_dbody_host_ptr(psx_frame_record(0x{site:08X}u, {size}u, {align}u))"
        defs.append(f"#define {arr} (*{ptr})   /* RA76 frame view */\n" if one else
                    f"#define {arr} ({ptr})   /* RA64 frame view */\n")
    m = re.search(r"(?:^|\n)[^\n;{}]*\b" + re.escape(b.self_name) + r"\s*\([^()]*\)\s*\{", text)
    i = m.start() + (1 if text[m.start()] == "\n" else 0)
    head = "void *ra_dbody_host_ptr(unsigned int guest);   /* RA64 */\n" + "".join(defs)
    tail = "".join(f"#undef {arr}\n" for arr, *_ in a.arrays)
    return text[:i] + head + text[i:].rstrip("\n") + "\n" + tail


# ---- analysis -----------------------------------------------------------------
def da_caller_area_stores(P, addr):
    """RA43: offsets above the function's own frame (from its entry $sp) that
    it stores to: its argument home area (0..15) and the caller's frame.
    RA87: a BIOS call counts as storing to all of its home area. The stub's
    code shows nothing of the kernel function, `open` stores there, and what
    the others do depends on the BIOS."""
    if P.bios_stub(addr):
        return [0, 4, 8, 12]
    ins = P.piece(addr) or P._raw_body(addr)     # RA81: library code after a BIOS stub has no piece
    if not ins:
        return [0x7FFF]
    fr = da.frame_size(ins)
    late = fr == 0                      # RA81: $sp lowered past the prologue (0x80038DE8), or never
    out = []
    for k, i in enumerate(ins):
        if late and i.op == 9 and i.rs == 29 and i.rt == 29 and i.word & 0x8000:
            fr = 0x10000 - (i.word & 0xFFFF)
        elif late and k >= 2 and da.is_jr_ra(ins[k - 2]):
            fr = 0
        if (i.word >> 26) in (0x28, 0x29, 0x2B) and ((i.word >> 21) & 31) == 29:
            off = i.word & 0xFFFF
            off = off - 0x10000 if off & 0x8000 else off
            if off >= fr:
                out.append(off - fr)
    return out


_homes = {}


def home_records():
    """RA81: (unit, address) of the entries with `home = true`: their resume
    record also uses their argument home area, so a wired caller keeps its own
    record out of it."""
    if CONFIG not in _homes:
        out = set()
        for e in load_config() + load_matched():
            m = re.search(r"(main|race|menus)_([0-9A-Fa-f]{8})", Path(e["file"]).stem)
            if e.get("home") and m:
                out.add((m.group(1), int(m.group(2), 16)))
        _homes[CONFIG] = out
    return _homes[CONFIG]


def home_in_use(unit, addr):
    """RA81: None when every caller of the function reserves its argument home
    area (the 16 bytes at the caller's lowered $sp) and keeps nothing there;
    else why not. When the function's address is taken, every function with a
    call through a register counts as a caller."""
    for u in CALLERS[unit]:
        P = program(u)
        by_ptr = P.escapes(addr)
        callers = set()
        for i in P.insns().values():
            if i.op == 2 and da.branch_target(i) == addr and P.func_start(i.addr) != addr:
                return f"0x{i.addr:08X} jumps to it"
            ptr = by_ptr and i.op == 0 and i.funct == 9
            if ptr:
                w = P.word_at(i.addr - 4) or 0
                if w >> 16 == 0x2400 | i.rs and w & 0xFFFF in (0xA0, 0xB0, 0xC0):
                    ptr = False                 # a BIOS call
            if ptr or (da.is_jal(i) and da.branch_target(i) == addr):
                callers.add(P.func_start(i.addr))
        for c in sorted(callers):
            ins = P.piece(c)
            # a late prologue counts too: a home offset used before it is seen below
            if ins is None or not any(i.op == 9 and i.rs == 29 and i.rt == 29 and
                                      0x8000 <= (i.word & 0xFFFF) <= 0xFFF0 for i in ins):
                return f"its caller 0x{c:08X} has no frame the tool can read"
            for i in ins:
                low = (i.word & 0xFFFF) < 16 and i.rs == 29
                if low and (i.op >= 0x20 or (i.op in (8, 9) and i.rt != 29)):
                    return f"its caller 0x{c:08X} uses the home area at 0x{i.addr:08X}"
    return None


def resume_plan(text, b, names, again=False):
    """(the text to rewrite or None for text itself, its resume_xform.Plan):
    the C as it is when resume_xform takes it, else with its calls put in
    statements of their own (RA81, c_lower.py). RA88: then the same two with
    switch, goto and labels kept; last, so that the bodies the first two take
    keep their text."""
    for flow in (False, True):
        try:
            return None, rx.plan(text, b.self_name, names, again, flow)
        except rx.Refused as e:
            why = str(e)
        try:
            low = c_lower.lower(text, b.self_name, names, call_returns(b, names), flow)
            return low, rx.plan(low, b.self_name, names, again, flow)
        except rx.Refused as e:
            why = f"{why}; {e}" if str(e) != why else why
    raise rx.Refused(why)


def call_returns(b, names):
    """callee name (with its RA48 tag) -> (C return type, kind)."""
    out = {}
    for n in names:
        r = b.callees[n.split("__c")[0]].ret
        out[n] = (r.text, "void" if r.void else "pointer" if r.pointer else "signed" if r.signed else "unsigned")
    return out


_programs = {}
_data = []


def data_words():
    """Every `.word` line of the listings naming a function (addresses in data),
    and every pair of `.short` lines that forms one (RA54)."""
    if not _data:
        lines, texts = [], []
        for f in (DECOMP / "asm").rglob("*.s"):
            text = f.read_text(encoding="utf-8", errors="replace")
            texts.append(text)
            for line in text.splitlines():
                if ".word" in line and "func_" in line:
                    lines.append(line)
        funcs = {int(x, 16) for t in texts for x in re.findall(r"^\s*glabel func_([0-9A-F]{8})", t, re.M)}
        for t in texts:                 # RA54: a function's address as two .short halves
            lines += [f"/* {h:08X} */ .word func_{w:08X}" for h, w in da.short_words(t) if w in funcs]
        _data.append("\n".join(lines))
    return _data[0]



_taken = []


def addr_taken(a):
    """RA80: True when some listing may hold the address of the variable
    holding a: an addiu / ori / addu of its %lo or %gp_rel (the address,
    not a load or store), or a .word naming it. The variable is the
    nearest symbol at or below a; with none, True."""
    if not _taken:
        syms, took = set(), set()
        for f in (DECOMP / "asm").rglob("*.s"):
            text = f.read_text(encoding="utf-8", errors="replace")
            syms |= {int(x, 16) for x in re.findall(r"\bD_([0-9A-F]{8})\b", text)}
            took |= {int(x, 16) for x in re.findall(
                r"\b(?:addiu|ori|addu)\s[^\n]*%(?:lo|gp_rel)\(D_([0-9A-F]{8})", text)}
            took |= {int(x, 16) for x in re.findall(r"\.word\s+D_([0-9A-F]{8})", text)}
        _taken.append((sorted(syms), took))
    syms, took = _taken[0]
    import bisect
    j = bisect.bisect_right(syms, a) - 1
    return j < 0 or syms[j] in took


def program(unit):
    if unit not in _programs:
        _programs[unit] = da.Program(DECOMP / "asm", UNITS[unit])
    return _programs[unit]


def program_of(unit):
    """RA80: the listings of unit alone (program() adds the units it calls)."""
    key = (unit,)
    if key not in _programs:
        _programs[key] = da.Program(DECOMP / "asm", [unit])
    return _programs[key]


# The programs whose code can call a function of a unit: a main function is
# called from main and from both overlays (race and menus share an address
# range, so they are separate programs); an overlay's only from itself and
# main, which its own program lists.
CALLERS = {"main": ["main", "menus"], "race": ["race"], "menus": ["menus"]}
# RA43 / RA67: a resume record is a tag word and the entry $ra (the resume
# point is folded into the tag, decomp_bodies.c), then one word per live variable
RECORD_HEADER = 8


def v0_dead(b):
    """True when no caller in any program that can reach the body reads its
    $v0 (decomp_asm.Program.v0_dead_after_calls over each of them: its jal
    callers and, when its address is taken, the jalr sites its address can
    reach, RA52; a program with no reference to it is no evidence either
    way, but at least one must have a caller)."""
    return _v0_dead_fn(b.unit, b.addr, ()) is True


def _v0_dead_fn(unit, addr, seen):
    """v0_dead for function addr of unit: True, False, or None when no
    program names it. Where a caller returns the value as its own result,
    that caller's callers are asked the same way (RA54)."""
    data, found = data_words(), None
    for u in CALLERS[unit]:
        P = program(u)

        def outer(a, P=P):
            if a in seen + (addr,):
                return False
            return _v0_dead_fn(P.unit_of[a], a, seen + (addr,))
        r = P.v0_dead_after_calls(addr, data, outer)
        if r is False:
            return False
        if r is True:
            found = True
    return found


# ---- RA48: C call tags --------------------------------------------------------
# Where the site graph leaves two jal sites to the same callee possible after
# one state, the C call itself says which: each C call to such a callee gets
# its own thunk (the build-time copy names it func_X__c<n>) with the set of
# sites it can be. The set comes from the decomp's own evidence:
#   anchors   every psx_* load and store names the original instruction it
#             stands for (a frame record's site does not order anything). An access that runs before the call on every path (in the
#             call's arguments, an earlier statement of an enclosing block, or
#             the condition of an enclosing `if`) puts the jal after it (its
#             delay slot at most); one that runs after it (an enclosing
#             access, a later statement) puts the jal before it.
#   constants a literal C argument must equal the constant the original
#             loads into that register at the site, where it loads one.
#   order     when a callee has as many C calls as jal sites and the source
#             order fits every set, the n-th call is the n-th site.
# The thunk narrows the graph's candidates with its set only when the graph
# leaves more than one; a body where some state still leaves two is refused.
# The differential check compares $ra strictly, so a wrong set shows up there.
ACCESS = re.compile(r"psx_(?:[rw](?:8|16|32)|lw[lr]|sw[lr])|PSX_R(?:8|16)S")   # loads and stores only


def _num(text):
    m = re.fullmatch(r"(0[xX][0-9A-Fa-f]+|\d+)[uUlL]*", text)
    return int(m.group(1), 0) if m else None


class CCall:
    """One C call to a tagged callee."""

    def __init__(self, name, start, end, n):
        self.name, self.start, self.end, self.n = name, start, end, n
        self.after = 0             # the jal comes after this access (its slot at most)
        self.before = 1 << 32      # the jal comes before this access
        self.lits = {}             # argument index -> literal value
        self.inner = {}            # RA88: the same, seen through brackets too (`(int)(1)`)
        self.cand = set()          # the sites it can be (Site objects)
        self.by_order = False


def literal(ts):
    """RA88: the value of an argument (its token texts) that is a number in
    casts and brackets, as c_port.py writes one; else None."""
    while len(ts) > 2 and ts[0] == "(":
        depth, j = 1, 0
        while depth:
            j += 1
            depth += {"(": 1, ")": -1}.get(ts[j], 0)
        if j == len(ts) - 1:
            ts = ts[1:-1]
        elif all(w in rx.TYPE_WORDS or w == "*" for w in ts[1:j]) and not {"char", "short"} & set(ts[1:j]):
            ts = ts[j + 1:]
        else:
            return None
    neg = ts[:1] == ["-"]
    v = _num(ts[-1]) if len(ts) == 1 + neg else None
    return None if v is None else (-v if neg else v) & 0xFFFFFFFF


def c_calls(text, fn_name, names):
    """The calls to `names` in fn_name's body (text: comments stripped), in
    source order, with their anchors and literal arguments. Raises
    resume_xform.Refused for C the statement parser does not take."""
    return c_calls_graph(text, fn_name, names)[0]


def c_calls_graph(text, fn_name, names, every=None):
    """(c_calls' list, c_flow.call_graph of the calls to `every` or None). RA88:
    C with switch or goto is read too."""
    m = re.search(r"(?:^|\n)[^\n;{}]*\b" + re.escape(fn_name) + r"\s*\(([^()]*)\)\s*\{", text)
    if not m:
        raise rx.Refused(f"definition of {fn_name} not found")
    ob, depth, i = m.end() - 1, 0, m.end() - 1
    while i < len(text):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            break
        i += 1
    toks = rx.tokenize(text[ob:i + 1], ob)
    try:
        body = rx.Parser(toks).compound(0)
    except rx.Refused:
        body = rx.Parser(toks, True).compound(0)
    # an access before a label may not run before what follows it
    labels = any(s.kind == "label" for s in rx.walk(body))
    parent = {}
    for s in rx.walk(body):
        for k in s.kids:
            parent[id(k)] = s

    # RA80: a site at the function's own entry orders nothing (it is before
    # every jal); c_port.py's translations give it to every access
    entry = int(fn_name[5:13], 16) if re.match(r"func_[0-9A-Fa-f]{8}", fn_name) else None

    def anchors(lo, hi):
        out = []
        for name, a, b in rx.calls_in(toks, lo, hi):
            if ACCESS.fullmatch(name) and a + 2 < len(toks):
                v = _num(toks[a + 2].text)
                if v is not None and v >= 0x80000000 and v != entry:
                    out.append(v)
        return out

    def always(s):
        """Accesses a statement makes whenever it runs (a loop's or a
        branch's body may not run: only an `if` condition counts)."""
        if s.kind in ("expr", "decl", "return"):
            return anchors(s.first, s.last + 1)
        if s.kind == "if":
            _, lo, hi = s.exprs[0]
            return anchors(lo, hi)
        if s.kind == "compound":
            return [x for k in s.kids for x in always(k)]
        return []

    out = []
    for s in rx.walk(body):
        for kind, lo, hi in s.exprs:
            for name, a, b in rx.calls_in(toks, lo, hi):
                if name not in names:
                    continue
                c = CCall(name, toks[a].start, toks[a].end, len(out))
                pre, post = anchors(a + 2, b), []
                for n2, a2, b2 in rx.calls_in(toks, lo, hi):
                    if a2 < a and b2 > b and ACCESS.fullmatch(n2):
                        post += anchors(a2, a2 + 3)
                if kind != "cond" or s.kind == "if":
                    cur = s
                    while id(cur) in parent:
                        p = parent[id(cur)]
                        if p.kind == "compound":
                            at = next(j for j, k in enumerate(p.kids) if k is cur)
                            pre += [x for k in p.kids[:at] for x in always(k)]
                            post += [x for k in p.kids[at + 1:] for x in always(k)]
                        elif p.kind == "if" and cur is not None:
                            _, clo, chi = p.exprs[0]
                            pre += anchors(clo, chi)
                        cur = p
                # literal arguments
                args, depth, start = [], 0, a + 2
                for j in range(a + 2, b + 1):
                    t = toks[j].text
                    if t in "([" and j < b:
                        depth += 1
                    elif t in ")]" and j < b:
                        depth -= 1
                    if (t == "," and depth == 0) or j == b:
                        args.append(toks[start:j])
                        start = j + 1
                for k, arg in enumerate(args[:4]):
                    ts = [t.text for t in arg]
                    while len(ts) > 2 and ts[0] == "(" and ")" in ts[1:-1] and \
                            all(w in rx.TYPE_WORDS or w == "*" for w in ts[1:ts.index(")")]):
                        ts = ts[ts.index(")") + 1:]
                    neg = ts[:1] == ["-"]
                    v = _num(ts[-1]) if len(ts) == 1 + neg else None
                    if v is not None:
                        c.lits[k] = (-v if neg else v) & 0xFFFFFFFF
                    v = literal([t.text for t in arg])
                    if v is not None:
                        c.inner[k] = v
                if not labels:
                    c.after = max(pre, default=0)
                    c.before = min(post, default=1 << 32)
                out.append(c)
    out.sort(key=lambda c: c.start)
    for n, c in enumerate(out):
        c.n = n
    return out, None if every is None else c_flow.call_graph(toks, rx.Parser(toks, True).compound(0), every)


class Site:
    def __init__(self, k, ins):
        self.k = k
        self.addr = ins[k].addr
        self.ra = ins[k].addr + 8
        # RA86: a jalr stands for itself (its own address, no function's), its
        # possible callees in targets
        self.indirect = not da.is_jal(ins[k])
        self.target = ins[k].addr if self.indirect else da.branch_target(ins[k])
        self.targets = () if self.indirect else (self.target,)
        self.regs = {}             # reg -> ('carg', j) | ('const', v) | ('lw', a) | ('keep',) | ('unres', why)
        self.live = frozenset()
        self.cmp = set()           # argument registers the checker compares
        self.name = None           # the C callee name
        self.hazard = None         # RA43: why the callee can switch threads (None: it cannot)
        self.resume = False        # RA43: a resume point of a resumable body


class Analysis:
    def __init__(self, body: Body):
        self.body = body
        self.errors = []
        self.notes = []            # RA71: wired, but some of its calls decline
        self.sites = []
        self.frame = 0
        self.param_homes = set()   # RA87: parameters kept in their home words
        self.locals_end = 0        # RA87: the end of the locals c_port.py placed in the frame
        self.v0 = None             # void body: ('keep',) | ('const', v) | ('lw', a)
        self.guards = None
        self.plan = None           # RA43: resume_xform.Plan of a resumable body
        self.val_off = 0           # RA81: where the record's words are, from the lowered $sp
        self.home = False          # RA43: the record also uses the argument home area
        self.again = False         # RA81: a resume forms the frame records' addresses again
        self.lowered = False       # RA81: the C goes through c_lower.py first
        self.rec_off = 0           # RA43: the record's offset from the lowered $sp
        P = program(body.unit)
        ins = P.piece(body.addr)        # RA78: also a function inside another's glabel
        whole = ins
        if ins is not None:
            ins = own_code(P, ins)      # RA86: without a function listed after it
        if not body.modeled:
            self.errors.append("not a modeled-memory body (no psx_mem.h)")
            return
        if ins is None:
            self.errors.append("no listing for the function")
            return
        if body.proto is None:
            self.errors.append("definition not found")
            return
        if body.proto.params is None or not body.proto.ret.known or body.proto.ret.pointer or \
                body.proto.ret.float or body.proto.ret.double or \
                any(p.pointer or p.float or p.double or not p.known for p in body.proto.params):
            self.errors.append(f"unsupported signature of {body.self_name}")
            return
        self.ins = ins
        self.guards = (ins[0].word, ins[1].word)
        fl = P.flow(body.addr) if ins is whole else da.Flow(ins)
        if fl.unknown:
            fl = da.Flow(ins, P.jump_tables(ins))       # RA88
        self.fl = fl
        if fl.unknown:
            self.errors.append("jump through a register (table) in the body")
        self.frame = da.frame_size(ins) or self._late_frame(ins)
        ks = da.call_sites(ins)
        named = {body.target_of(n) for n in body.callees if n.endswith(INDIRECT)}
        ptrs = {}
        for k, i in enumerate(ins):
            if i.op == 0 and i.funct == 9:
                ts = P.jalr_targets(fl, k) if i.addr in named else None
                if not ts:
                    self.errors.append("indirect call (jalr) in the body" if i.addr not in named else
                                       f"the callees of the indirect call at 0x{i.addr:08X} are not known")
                    return
                ptrs[k] = tuple(sorted(ts))
        ks = sorted(ks + list(ptrs))
        self.sites = [Site(k, ins) for k in ks]
        for s in self.sites:
            s.targets = ptrs.get(s.k, s.targets)
        by_k = {s.k: s for s in self.sites}
        graph = da.site_graph(fl, ks)
        self.graph = {(None if a is None else by_k[a]): [by_k[b] for b in sorted(v)] for a, v in graph.items()}
        self.tags = []             # RA48: CCall per C call to an ambiguous callee
        amb = set()
        for st, nxt in self.graph.items():
            seen = set()
            for s in nxt:
                if s.target in seen:
                    amb.add(s.target)
                seen.add(s.target)
        # callee names and prototypes
        names_by_target = {}
        for name, proto in body.callees.items():
            names_by_target.setdefault(body.target_of(name), []).append(name)
            if proto is None:
                self.errors.append(f"{name}: no prototype found")
            elif proto.params is None or not proto.ret.known or proto.ret.float or proto.ret.double or \
                    not all(p.known for p in proto.params):
                self.errors.append(f"{name}: unsupported prototype")
        targets = {s.target for s in self.sites}
        for t in names_by_target:
            if t not in targets:
                self.errors.append(f"C calls func_{t:08X} but the listing has no jal to it")
        for s in self.sites:
            ns = names_by_target.get(s.target)
            if not ns:
                self.errors.append(f"jal 0x{s.target:08X} at 0x{s.addr:08X} has no C call")
                continue
            s.name = ns[0]
            # RA67: printf with a constant format reads only the words the
            # format consumes (decomp_asm.call_reads, RA46 / RA57)
            s.live = (P.jalr_reads(fl, s.k) if s.indirect else P.call_reads(fl, s.k)) & da.ALL_ARGS
            lost = [t for t in s.targets if P.word_at(t) is None or P.word_at(t + 4) is None]
            if lost:
                self.errors.append(f"callee 0x{lost[0]:08X} is in no listing (no residency guard)")
            elif s.indirect:
                s.hazard = "a call through a pointer"
            elif body.unit == "main" and program_of("main").word_at(s.target) is None and \
                    P.piece(s.target) is None:
                # RA80: a main body's call into the overlay range that starts
                # no race function is the other overlay's (main 0x80015FEC
                # calls menus 0x80078B78, mid-function in race): its guard
                # words would never match
                self.errors.append(f"callee 0x{s.target:08X} starts no function of race "
                                   f"(the menus overlay's code; no residency guard)")
            elif P.thread_hazard(s.target):
                # RA39: a thread switch in a guest call drops the port's host
                # frame (the HLE scheduler keeps no host stack) and the thread
                # resumes in the original function's code (decomp_asm.py
                # SWITCHING_BIOS). RA43: such a site is a resume point of a
                # resumable body (_resumable below), or the body is refused.
                s.hazard = P.thread_hazard(s.target)
        self.arrays = []           # RA64: (name, type, site, size, align) of frame views
        self.scalars = set()       # RA76: the frame views that are scalar locals
        self._arrays(P, body)
        self._scalars(P, body)
        self._frame_records(P, body)
        self._locals(body)
        if self.errors:
            return
        if amb:
            self._tags(amb)
            if self.errors:
                self._tags_by_flow(amb)
            if self.errors:
                return
        if self.sites:
            self._resumable(P)
            if self.errors:
                return
        self._registers(P)

    @staticmethod
    def _late_frame(ins):
        """RA88: the frame of a function that lowers $sp past its first
        instructions (after an early test, or behind a long first block): its
        one `addiu $sp, $sp, -N`, when it comes before every call; else 0."""
        at = [k for k, i in enumerate(ins) if i.op == 9 and i.rs == 29 and i.rt == 29 and i.word & 0x8000]
        ks = da.call_sites(ins)
        return 0x10000 - (ins[at[0]].word & 0xFFFF) if len(at) == 1 and ks and at[0] < ks[0] else 0

    def _tags(self, amb):
        """RA48: the sites each C call to an ambiguous callee can be (see
        c_calls); refused where a state still leaves two."""
        b = self.body
        names = {n for n in b.callees if b.target_of(n) in amb}
        try:
            calls = c_calls(b.source(),
                            b.self_name, names)
        except rx.Refused as e:
            self.errors.append(f"ambiguous call sites and the C cannot be tagged: {e}")
            return
        for t in sorted(amb):
            sites = sorted((s for s in self.sites if s.target == t), key=lambda s: s.addr)
            cs = [c for c in calls if b.target_of(c.name) == t]
            for c in cs:
                c.cand = set()
                for s in sites:
                    if not (c.after <= s.addr + 4 and s.addr < c.before):
                        continue
                    bad = False
                    for j, v in c.lits.items():
                        r = self._resolve(da.at_call(self.fl, s.k, 4 + j), (s.k + 1,))
                        if r[0] == "const" and r[1] != v:
                            bad = True
                    if not bad:
                        c.cand.add(s)
                if not c.cand:
                    self.errors.append(f"C call {c.n} ({c.name}) fits no jal to 0x{t:08X}")
            if len(cs) == len(sites) and all(s in c.cand for c, s in zip(cs, sites)):
                for c, s in zip(cs, sites):
                    c.cand, c.by_order = {s}, True
            for st, nxt in self.graph.items():
                for c in cs:
                    left = [s for s in nxt if s.target == t and s in c.cand]
                    if len(left) > 1:
                        where = "the entry" if st is None else f"0x{st.addr:08X}"
                        self.errors.append(f"after {where} the next call to 0x{t:08X} from C call {c.n} "
                                           f"may be " + " or ".join(f"0x{s.addr:08X}" for s in left))
            self.tags += cs
        self.tags.sort(key=lambda c: c.start)

    def _tags_by_flow(self, amb):
        """RA88: the same from the control flow (c_flow.py), for a body _tags
        refused: its errors stay when this does not settle it either."""
        b = self.body
        amb_names = {n for n in b.callees if b.target_of(n) in amb}
        try:
            calls, (cg, callee) = c_calls_graph(b.source(), b.self_name, amb_names, set(b.callees))
        except rx.Refused as e:
            self.errors.append(f"no call graph: {e}")
            return
        by_start = {c.start: c for c in calls}
        ends = da.site_returns(self.fl, [s.k for s in self.sites])
        sg = {(c_flow.ENTRY if a is None else a.addr):
              {s.addr for s in v} | ({c_flow.EXIT} if (None if a is None else a.k) in ends else set())
              for a, v in self.graph.items()}
        site = {s.addr: s for s in self.sites}

        def const_fits(c, s):
            if not (c.after <= s.addr + 4 and s.addr < c.before):
                return False
            for j, v in c.inner.items():
                r = self._resolve(da.at_call(self.fl, s.k, 4 + j), (s.k + 1,))
                if r[0] == "const" and r[1] & 0xFFFFFFFF != v:
                    return False
            return True

        can = {(c, a) for c in cg if c != c_flow.ENTRY for a, s in site.items()
               if b.target_of(callee[c]) == s.target and (c not in by_start or const_fits(by_start[c], s))}
        pairs = c_flow.match(cg, sg, lambda c, s: (c, s) in can)
        if not pairs:
            self.errors.append("the C's calls do not fit the listing's control flow")
            return
        left = c_flow.left_over(pairs, cg, sg)
        ordered = set()
        if left:
            # alike as far as the flow tells (two cases with the same calls):
            # the source order decides, where it fits what the flow says
            for t in sorted(amb):
                cs = [c.start for c in calls if b.target_of(c.name) == t]
                ss = sorted(s.addr for s in self.sites if s.target == t)
                if len(cs) == len(ss) and all(p in pairs for p in zip(cs, ss)):
                    ordered |= set(cs)
                    can = {p for p in can if p[0] not in cs} | set(zip(cs, ss))
            pairs = c_flow.match(cg, sg, lambda c, s: (c, s) in can)
            left = c_flow.left_over(pairs, cg, sg) if pairs else left
        if left:
            at, c, ss = left[0]
            self.errors.append(f"by the control flow, after {at if at == c_flow.ENTRY else f'0x{at:08X}'} C call "
                               f"{by_start[c].n if c in by_start else callee[c]} may be "
                               + (" or ".join(f"0x{x:08X}" for x in ss) or "no site"))
            return
        for c in calls:
            c.cand, c.by_order = {site[s] for x, s in pairs if x == c.start}, c.start in ordered
            if not c.cand:
                self.errors.append(f"C call {c.n} ({c.name}) is never reached")
                return
        self.errors.clear()
        self.tags = calls

    def _resumable(self, P):
        """RA43: plan the resume points (resume_xform.py) and place the
        record: in the original's frame from the lowered $sp, plus the
        caller-allocated argument home area above the entry $sp when the
        original itself writes there (so the caller reserved it). A switching
        callee whose original writes into its caller's area (our frame bottom)
        moves the record up past that home area.
        RA81: every call is a resume point, not only those whose callee can
        switch threads: an interrupt handler can ask for a switch, and the
        framework makes it at the next interrupt poll, inside any callee."""
        b = self.body
        names = {s.name for s in self.sites}
        # RA56: a caller-frame record is the original's bytes at the lowered
        # $sp plus the offset of the addiu at its site (psx_frame_record reads
        # the same resident instruction); the resume record starts above it
        frecs = []
        for site, off, size in self.frame_records:
            if off < 0x10:
                self.errors.append(f"a frame record at $sp+{off:#x} (in the callees' home area)")
                return
            frecs.append((off + size + 3) & ~3)
        if self.locals_end:                                 # RA87
            frecs.append(self.locals_end)
        for arr, typ, site, size, align in self.arrays:     # RA64: frame views
            if not self._view_dead_at_resume(arr, names):
                w = P.word_at(site)
                frecs.append(((w & 0xFFFF) + size + 3) & ~3)
        try:
            text = array_views(b.source(), self) if self.arrays else b.source()
            low, pl = resume_plan(text, b, names)
            self.lowered = low is not None
        except rx.Refused as e:
            self.errors.append(f"not resumable: {e}")
            return
        own = da_caller_area_stores(P, b.addr)
        self.home = bool(own) and all(o < 16 for o in own) and not self.param_homes
        if own and not self.home and not (self.param_homes and all(o < 16 for o in own)):
            self.errors.append("the original writes above its argument home area")
            return
        homes = home_records()
        if (b.unit, b.addr) in homes:
            # RA81: a record that does not fit in the frame also takes the
            # home area the original leaves alone
            why = home_in_use(b.unit, b.addr)
            if why:
                self.errors.append(f"home = true, but {why}")
                return
            self.home = True
        self.rec_off = 0
        taken = set()               # callees that write the lowest 16 bytes of the frame
        for s in self.sites:
            st = [o for t in s.targets for o in da_caller_area_stores(P, t)]
            if st or arg_slots(b.callees[s.name].args)[1] > 4:
                taken.add(s.name)
            if st:
                # RA81: also past its home area, into its own stack arguments
                self.rec_off = max(self.rec_off, 16, (max(st) + 4 + 3) & ~3)
            if any((u, t) in homes for t in s.targets for u in (b.unit, "main") + (("race",) if b.unit == "main" else ())):
                self.rec_off = max(self.rec_off, 16)
                taken.add(s.name)
        # RA55: a callee's arguments past $a3 go to the lowered $sp + 0x10 on;
        # the record starts above the largest such area
        args = [0x10 + 4 * (arg_slots(b.callees[s.name].args)[1] - 4) for s in self.sites
                if arg_slots(b.callees[s.name].args)[1] > 4]
        self.rec_off = max([self.rec_off] + args + frecs)
        room = self.frame + (16 if self.home else 0) - self.rec_off
        need = RECORD_HEADER + 4 * pl.record_words
        if need > room:
            # RA81: the addresses of its own frame records need no word
            self.again = True
            pl = resume_plan(text, b, names, True)[1]
            need = RECORD_HEADER + 4 * pl.record_words
        self.val_off = self.rec_off + RECORD_HEADER
        if need > room >= RECORD_HEADER and self.rec_off >= 16 and pl.record_words <= 4 and \
                not any(pl.live[pt.n] and pt.callee in taken for pt in pl.points):
            # RA81: the words of the points that have any go to the area for
            # the callee's register arguments, which those callees leave alone
            self.val_off = 0
            need = RECORD_HEADER
        if need > room:
            self.errors.append(f"not resumable: the record needs {need} bytes ({pl.record_words} live "
                               f"variables of {len(pl.vars)}), "
                               f"the frame has {room}")
            return
        self.plan = pl
        for s in self.sites:
            s.resume = True

    def _resolve(self, origins, ends=None):
        """ends: where the value is used (RA80, da.def_value)."""
        vals = set()
        keep = False
        for kind, k in origins:
            if kind in ("entry", "call"):
                keep = True
                continue
            v = da.def_value(self.ins[k], self.fl, k, ends, addr_taken)
            if v is None:
                return ("unres", f"set at 0x{self.ins[k].addr:08X} ({self.ins[k].mn})")
            vals.add(v)
        if keep and vals:
            return ("unres", "differs by path")
        if len(vals) > 1:
            return ("unres", "differs by path")
        return vals.pop() if vals else ("keep",)

    def _registers(self, P):
        b = self.body
        raw = {}                    # (site, reg) -> origins
        for s in self.sites:
            proto = b.callees[s.name]
            nargs = arg_slots(proto.args)[1]
            for r in da.TRACKED:
                o = da.at_call(self.fl, s.k, r)
                raw[(s, r)] = o
                if r in da.ARGS and r - 4 < nargs:
                    s.regs[r] = ("carg", r - 4)
                else:
                    s.regs[r] = self._resolve(o, (s.k + 1,))
        # trust: a kept register is equal only if every call it is carried
        # from had it equal (greatest fixpoint over the sites)
        by_k = {s.k: s for s in self.sites}
        trusted = {(s, r): s.regs[r][0] != "unres" for s in self.sites for r in da.TRACKED}
        changed = True
        while changed:
            changed = False
            for (s, r), t in trusted.items():
                if not t or s.regs[r][0] != "keep":
                    continue
                for kind, k in raw[(s, r)]:
                    if kind == "call" and not trusted[(by_k[k], r)]:
                        trusted[(s, r)] = False
                        changed = True
                        break
        for s in self.sites:
            for r in da.ARGS:
                if trusted[(s, r)]:
                    s.cmp.add(r)
                elif r in s.live:
                    why = s.regs[r][1] if s.regs[r][0] == "unres" else "carried from an unresolved call"
                    self.errors.append(f"0x{s.addr:08X} -> 0x{s.target:08X}: ${da.REG[r]} is read "
                                       f"by the callee but not reproducible ({why})")
        if b.proto.ret.void:
            o = da.at_return(self.fl, 2)
            if "ra_dbody_v0(" in b.nm:
                o = self._stored_v0(o)
            v = self._resolve(o, self.fl.exits)
            # $v0 after a call is the callee's result when its prototype
            # returns one; after a void callee it is whatever came before
            written = False
            carried = [by_k[k] for kind, k in o if kind == "call" and not trusted[(by_k[k], 2)] and
                       b.callees[by_k[k].name].ret.void]
            if v[0] == "keep" and carried:
                v = ("unres", "carried from an unresolved call")
                # RA67: unless each such callee writes $v0 on every path; the
                # guest call then leaves the same value in the port
                written = all(2 in P.callee_writes(t) for s in carried for t in s.targets)
            if v[0] == "unres":
                if v0_dead(b):
                    v = ("dead",)
                elif written:
                    v = ("keep",)
                else:
                    self.errors.append(f"$v0 at the return is not reproducible ({v[1]}) and a caller "
                                       f"may read it")
            self.v0 = v

    def _stored_v0(self, o):
        """RA86: the origins of $v0 at the return without the one the body
        gives itself (ra_dbody_v0, c_port.py `v0 = "stored"`): the value its
        last statement stores. That is the case when one origin only is set
        in the body and is not replayable, and the next store after it, in
        the same straight run of code, writes $v0."""
        own = [(kind, k) for kind, k in o if kind == "def"]
        if len(own) != 1:
            self.errors.append("$v0 at the return: not one value the body stores")
            return o
        k = own[0][1] + 1
        while k < len(self.ins) and not da.is_cti(self.ins[k]) and self.ins[k].op not in da.STORES:
            k += 1
        if k >= len(self.ins) or self.ins[k].op != 0x2B or self.ins[k].rt != 2:
            self.errors.append("$v0 at the return: its value is not the one the body stores last")
        return [x for x in o if x != own[0]]

    def _frame_records(self, P, body):
        """RA56 / RA66: each psx_frame_record(site, size, align) of the body:
        (site, offset from the lowered $sp, size). Its site must form an
        offset from $sp (sp_offset), as the runtime reads it; else the body
        would stop at every call."""
        self.frame_records = []
        for m in re.finditer(r"\bpsx_frame_record\s*\(([^)]*)\)", body.nm):
            a = [x.strip().rstrip("uU") for x in m.group(1).split(",")]
            try:
                site, size = int(a[0], 0), int(a[1], 0)
            except (ValueError, IndexError):
                self.errors.append(f"a frame record with a site or size the tool cannot read ({m.group(0)})")
                continue
            off = sp_offset(P.word_at(site))
            if off is None:
                self.errors.append(f"a frame record at 0x{site:08X} without an addiu or move from $sp there")
                continue
            if off < 0 or off + size > self.frame:
                self.errors.append(f"a frame record at $sp{off:+#x}, {size} bytes, outside the frame")
                continue
            self.frame_records.append((site, off, size))

    def _locals(self, body):
        """RA87: the places c_port.py gave the locals (its `frame:` line) against
        the listing: they lie between the area for the calls' arguments and
        the first saved register, and every other access or address the
        original forms from $sp there is inside one of them or above them all
        (the compiler's own temporaries come last)."""
        text = body.path.read_text(encoding="utf-8", errors="replace")
        self.param_homes = {int(k) for k in re.findall(r"\bra_dbody_home\((\d+)u\)", text)}
        for k in self.param_homes:           # `&param`: the original keeps it in its home word
            if not any(i.op == 0x2B and i.rs == 29 and i.rt == 4 + k and (i.word & 0xFFFF) == self.frame + 4 * k
                       for i in self.ins):
                self.errors.append(f"no store of $a{k} to its home at $sp+{self.frame + 4 * k:#x}")
        m = re.search(r"/\* frame: ([^*]*) \*/", text)
        if not m:
            return
        wins = [(int(o, 16), int(z)) for _, o, z in (w.split() for w in m.group(1).split(", "))]
        lo, hi = min(o for o, _ in wins), max(o + z for o, z in wins)
        uses, saves, saved = [], [], set()
        for i in self.ins:
            if i.rs != 29 or not (i.op == 9 and i.rt != 29 or 0x20 <= i.op <= 0x2E or i.op in (0x32, 0x3A)):
                continue
            off = (i.word & 0xFFFF) - ((i.word & 0x8000) << 1)
            if i.op == 0x2B and (16 <= i.rt <= 23 or i.rt in (30, 31)) and i.rt not in saved:
                saved.add(i.rt)              # its first store is the prologue's
                saves.append(off)
            uses.append((off, i.addr))
        top = min(saves, default=self.frame)
        if hi > top:
            self.errors.append(f"its locals reach $sp+{hi:#x}, the saved registers start at $sp+{top:#x}")
        for off, at in uses:
            if lo <= off < min(hi, top) and not any(o <= off < o + z for o, z in wins):
                self.errors.append(f"0x{at:08X} uses $sp+{off:#x}, where c_port.py puts no local")
                return
        # an array may be reached from the address of another local
        known = {off for off, _ in uses} | {
            off + (i.word & 0x7FFF) for off, at in uses if off >= 0 and is_addiu(self.ins, at)
            for i in self.ins if i.rs != 29 and 0x20 <= i.op <= 0x2E and not i.word & 0x8000}
        for o, z in wins:
            if not any(o <= off < o + z for off in known):
                self.errors.append(f"nothing in the listing uses the local at $sp+{o:#x}")
                return
        nargs = max((arg_slots(body.callees[s.name].args)[1] for s in self.sites), default=0)
        if self.sites and lo < max(0x10, 4 * nargs):
            self.errors.append(f"its locals start at $sp+{lo:#x}, in the area for its calls' arguments")
        self.locals_end = (hi + 3) & ~3

    def _arrays(self, P, body):
        """RA64: a local array passed to a callee becomes a view of the
        original's own-frame bytes when every site of that callee sets the
        argument register by one `addiu rt, $sp, offset` (the same offset),
        the bytes lie in the frame above the callees' home area, and the
        body uses the array only by element or by name as an argument."""
        seen = {}
        for name, arr, j in body.host_local_args():
            why = None
            dec = body.local_array(arr)
            if j is None:
                why = "not passed by its name"
            elif dec is None:
                why = "not declared alone as `T name[N];` with a known element type"
            elif re.search(r"\bsizeof\s*\(?\s*" + re.escape(arr) + r"\b", body.nm) or \
                    re.search(r"&\s*" + re.escape(arr) + r"\b(?!\s*\[)", body.nm):
                why = "its size or address is taken"
            elif re.search(r"(?:\.|->)\s*" + re.escape(arr) + r"\b", strip_comments(body.path.read_text(
                    encoding="utf-8", errors="replace"))):
                why = "its name is also a member name (the view is a macro)"
            offs = set()
            if why is None:
                offs, why = self._sp_arg(name, j)
            if why is None:
                typ, es, n = dec
                (off, site), size = min(offs), es * n
                if off < 0x10 or off + size > self.frame or off % es:
                    why = f"$sp+{off:#x}, {size} bytes, is not in the frame above the home area"
                elif arr in seen and seen[arr][0] != off:
                    why = "passed at two frame offsets"
            if why is not None:
                self.errors.append(f"{name}: passes the body's local array `{arr}` (a host object: {why})")
                continue
            if arr not in seen:
                seen[arr] = (off, size, site)
                self.arrays.append((arr, typ, site, size, es))
        spans = sorted((o, o + s) for o, s, _ in seen.values())
        self._spans = spans        # RA76: a scalar view may not share these bytes
        for (a0, a1), (b0, b1) in zip(spans, spans[1:]):
            if b0 < a1:
                self.errors.append("two local arrays share frame bytes")

    def _sp_arg(self, name, j):
        """RA64: ({(offset, addiu address)}, None) when every site of callee
        `name` sets argument j by one `addiu rt, $sp, offset` with the same
        offset; (set(), why) otherwise."""
        offs = set()
        for s in self.sites:
            if s.name != name:
                continue
            o = list(da.at_call(self.fl, s.k, 4 + j)) if j < 4 else []
            i = self.ins[o[0][1]] if len(o) == 1 and o[0][0] == "def" else None
            if i is None or i.word >> 26 != 9 or (i.word >> 21) & 31 != 29 or \
                    (i.word >> 16) & 31 != 4 + j:
                return set(), f"${da.REG[4 + j] if j < 4 else 'sp'} at 0x{s.addr:08X} is not one addiu from $sp"
            off = (i.word & 0xFFFF) - (0x10000 if i.word & 0x8000 else 0)
            offs.add((off, i.addr))
        if not offs:
            return set(), "no jal of the callee"
        if len({o for o, _ in offs}) != 1:
            return set(), "its sites pass different frame offsets"
        return offs, None

    def _scalars(self, P, body):
        """RA76: a scalar local whose address the body passes to a callee
        (`&off`) becomes a view of the original's own-frame slot, as RA64
        does for arrays: the callee then gets the guest address the original
        passes, where before the call stopped (RA71 PSX_ADDR argument) and
        the body declined. A local that cannot be mapped keeps that stop,
        reported as a note."""
        taken = list(self._spans)
        seen = {}
        for name, var, j in body.host_local_addrs():
            dec = body.local_scalar(var)
            why = None
            if dec is None:
                why = "not declared alone as `T name;` with a known type"
            elif re.search(r"\bsizeof\s*\(?\s*" + re.escape(var) + r"\b", body.nm):
                why = "its size is taken"
            elif re.search(r"(?:\.|->)\s*" + re.escape(var) + r"\b", strip_comments(body.path.read_text(
                    encoding="utf-8", errors="replace"))):
                why = "its name is also a member name (the view is a macro)"
            if why is None:
                offs, why = self._sp_arg(name, j)
            if why is None:
                typ, es = dec
                off, site = min(offs)
                if off < 0x10 or off + es > self.frame or off % es:
                    why = f"$sp+{off:#x}, {es} bytes, is not in the frame above the home area"
                elif var in seen and seen[var][0] != off:
                    why = "passed at two frame offsets"
                elif var not in seen and any(off < b and a < off + es for a, b in taken):
                    why = "its slot shares bytes with another frame view"
            if why is not None:
                at = ", ".join(f"0x{s.addr:08X}" for s in self.sites if s.target == body.target_of(name))
                self.notes.append(f"{name}: passes &{var}, the address of the body's own C local (a host "
                                  f"object; no frame view: {why}): the call stops (PSX_ADDR argument at "
                                  f"{at or 'no jal'}) and the body declines whenever it gets there")
                continue
            if var not in seen:
                seen[var] = (off, site)
                taken.append((off, off + es))
                self.arrays.append((var, typ, site, es, es))
                self.scalars.add(var)

    def _view_dead_at_resume(self, arr, names):
        """RA64: the resume record (written just before each resume call,
        read after it) may share a frame view's bytes when the view is dead
        at every resume point: the definition has no loop or goto, and every
        use of the array comes before the first call to a switching callee."""
        b = self.body
        m = re.search(r"\b" + re.escape(b.self_name) + r"\s*\([^()]*\)\s*\{", b.nm)
        if m is None:
            return False
        fn = strip_comments(b.nm[m.end():])
        if re.search(r"\b(?:for|while|do|goto)\b", fn):
            return False
        first = min((c.start() for n in names for c in re.finditer(r"\b" + re.escape(n) + r"\s*\(", fn)),
                    default=None)
        uses = [u.start() for u in re.finditer(r"\b" + re.escape(arr) + r"\b", fn)]
        return first is not None and bool(uses) and max(uses) < first

    @property
    def ok(self):
        return not self.errors


def is_addiu(ins, at):
    """The instruction at an address of a listing forms an address (addiu)."""
    return ins[(at - ins[0].addr) // 4].op == 9


def own_code(P, ins):
    """RA86: a listing's instructions without what follows the function in
    it: splat keeps some library routines nothing names in the listing of the
    one before (main 0x80043D28 after 0x80043CA4). The cut is after the slot of
    a `jr $ra`, when nothing past it can be reached from the entry and nothing
    names an address there; else, or when only padding follows, ins itself."""
    fl = da.Flow(ins)
    if fl.unknown:
        return ins
    seen, work = set(), [0]
    while work:
        k = work.pop()
        if k not in seen:
            seen.add(k)
            work.extend(fl.succ[k])
    end = max(seen) + 1
    if end < 2 or not da.is_jr_ra(ins[end - 2]) or not any(i.word for i in ins[end:]) or \
            any(P.referenced(i.addr) for i in ins[end:]):
        return ins
    return ins[:end]


def fmt_reg(v):
    k = v[0]
    if k == "carg":
        return f"arg{v[1]}"
    if k == "const":
        return f"0x{v[1]:X}"
    if k == "lw":
        return f"[0x{v[1]:08X}]"
    if k == "keep":
        return "kept"
    if k == "dead":
        return "dead (no caller reads it)"
    return "?"


def report(paths):
    n_ok = 0
    for p in paths:
        b = Body(p)
        a = Analysis(b)
        n_ok += a.ok
        print(f"{p.parent.name}/{p.name}: {'OK' if a.ok else 'no'}"
              f"{'' if not a.sites else f' ({len(a.sites)} call sites, frame 0x{a.frame:X})'}")
        for e in a.errors:
            print(f"    - {e}")
        for x in a.notes:
            print(f"    note: {x}")
        if a.ok:
            for s in a.sites:
                regs = " ".join(f"{da.REG[r]}={fmt_reg(s.regs[r])}" for r in da.ARGS)
                skip = "".join(f" (not compared: {da.REG[r]})" for r in da.ARGS if r not in s.cmp)
                print(f"    0x{s.addr:08X} {s.name}: {regs}{skip}")
            for c in a.tags:
                sites = ", ".join(f"0x{s.addr:08X}" for s in sorted(c.cand, key=lambda s: s.addr))
                print(f"    C call {c.n} {c.name} -> {sites}{' (source order)' if c.by_order else ''}")
            if a.v0:
                print(f"    $v0 at return: {fmt_reg(a.v0)}")
            if a.plan:
                pts = ", ".join(f"0x{s.addr:08X}" for s in a.sites if s.resume)
                print(f"    resumable (RA43): resume points at {pts}; record of "
                      f"{RECORD_HEADER + 4 * a.plan.record_words} "
                      f"bytes at $sp+0x{a.rec_off:X}"
                      f"{f' (its words at $sp+0x{a.val_off:X})' if a.val_off < a.rec_off else ''}"
                      f"{' (also the argument home area)' if a.home else ''}")
    print(f"{n_ok} of {len(paths)} bodies can be wired")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["report", "write", "check", "accept", "transform"])
    ap.add_argument("files", nargs="*")
    args = ap.parse_args(argv)
    if args.cmd == "report":
        paths = [Path(f) for f in args.files] or sorted((DECOMP / "src_nonmatching").glob("*/*.c"))
        paths = [p if p.is_absolute() else DECOMP / "src_nonmatching" / p for p in paths]
        report(paths)
        return 0
    if args.cmd == "accept":
        return accept(args.files)
    if args.cmd == "transform":
        if len(args.files) == 1 and args.files[0].startswith("@"):
            # RA87: a list of "source|output" lines, so that the listings are read once
            jobs = Path(args.files[0][1:]).read_text(encoding="utf-8").split("\n")
            return max([transform(*j.split("|")) for j in jobs if j.strip()], default=0)
        if len(args.files) != 2:
            print("transform: SRC OUT (SRC under decomp/src_nonmatching/)")
            return 2
        return transform(args.files[0], args.files[1])
    return generate(args.cmd == "check")


# ---- generation ---------------------------------------------------------------
CONFIG = NATIVE / "decomp_calls.toml"
GEN_C = NATIVE / "decomp_calls.gen.c"
GEN_CMAKE = NATIVE / "decomp_calls.gen.cmake"
PORTS = NATIVE / "ports.def"
CALLEES = NATIVE / "callees.def"
BEGIN = "/* thunk_gen.py: begin (generated from decomp_calls.toml; do not edit) */"
END = "/* thunk_gen.py: end */"
HEADER = """/* {name} - generated by recomp/tools/local/thunk_gen.py from
 * decomp_calls.toml and the matching decomp's listings (RA38). Do not edit:
 * change the list or the tool and run `thunk_gen.py write`.
 */
"""


def load_config():
    if tomllib is None:
        raise SystemExit("thunk_gen.py needs Python 3.11+ (tomllib)")
    cfg = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    return cfg.get("body", [])


def load_matched():
    """RA79: matched decomp C wired through c_port.py (file under decomp/src/;
    RA85: or a plain C port body under decomp/src_nonmatching/)."""
    cfg = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    out = []
    for e in cfg.get("matched", []):
        e = dict(e)
        e["matched"] = True
        out.append(e)
    return out


MATCHED_DIR = RECOMP / "build" / "ra_matched"


def entry_path(e) -> Path:
    """The body file of an entry: the checkout's NON_MATCHING body, or for a
    matched entry (RA79) its translation by c_port.py (made here, in the
    build tree; CMake makes the same at configure time)."""
    if not e.get("matched"):
        return DECOMP / "src_nonmatching" / e["file"]
    import c_port
    src = c_port.source(e["file"])
    out = MATCHED_DIR / Path(e["file"]).name
    text, why = c_port.translate(src) if src.exists() else (None, "not in the checkout")
    if text is None:
        raise SystemExit(f"{e['file']}: c_port.py cannot translate it: {why}")
    if not out.exists() or out.read_text(encoding="utf-8") != text:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8", newline="\n")
    return out


def rel_source(e) -> str:
    if e.get("matched"):
        import c_port
        return "decomp/" + c_port.source(e["file"]).relative_to(DECOMP).as_posix()
    return f"decomp/src_nonmatching/{e['file']}"


def load_leaves():
    """RA41: the hand-wired leaf bodies (decomp_bodies.c, their ports.def
    lines kept by hand); listed only for their pins."""
    cfg = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    return cfg.get("leaf", [])


def source_hash(path: Path) -> str:
    """The pin of an accepted body: SHA-256 of its source bytes, 16 hex digits
    (CMake computes the same with file(SHA256))."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16].upper()


def changed_pins(entries):
    """Accepted bodies whose source no longer matches its pin."""
    out = []
    for e in entries:
        if e.get("accepted"):
            path = DECOMP / "src_nonmatching" / e["file"] if not e.get("matched") else entry_path(e)
            if not path.exists() or source_hash(path) != str(e["accepted"]).upper():
                out.append(e["name"])
    return out


def accept(names):
    """Pin the named bodies (their current source) as accepted in the toml."""
    if not names:
        print("accept: name the bodies (see decomp_calls.toml)")
        return 2
    text = CONFIG.read_text(encoding="utf-8")
    by_name = {e["name"]: e for e in load_config() + load_matched() + load_leaves()}
    for n in names:
        e = by_name.get(n)
        if e is None:
            print(f"accept: no body named {n}")
            return 2
        # RA79: a matched entry's pin is its translation's (source and tool)
        h = source_hash(entry_path(e) if e.get("matched") else DECOMP / "src_nonmatching" / e["file"])
        i = text.find(f'name = "{n}"\n')
        j = text.find("\n\n", i)
        j = len(text.rstrip("\n")) if j < 0 else j
        block = re.sub(r'\naccepted = "[^"]*"', "", text[i:j])
        text = text[:i] + block + f'\naccepted = "{h}"' + text[j:]
        print(f"{n}: accepted {h}")
    CONFIG.write_text(text, encoding="utf-8", newline="\n")
    return 0


def tag(b: Body):
    return f"{b.unit}_{b.addr:08X}"


def c_value(v):
    if v[0] == "const":
        return f"0x{v[1]:08X}u"
    return f"ra_lw(0x{v[1]:08X}u)"


def emit_body(a: Analysis, entry, resumes):
    """resumes: the global resume-site list (RA43); this body's are appended
    as (entry name, analysis, site, site index)."""
    b = a.body
    t = tag(b)
    body_fn = f"rad_{t}"
    rel = rel_source(entry) if "file" in entry else \
        f"decomp/src_nonmatching/{b.path.parent.name}/{b.path.name}"
    out = []
    w = out.append
    w(f"/* ---- {b.unit} 0x{b.addr:08X} {entry['name']}: {rel}")
    w(f" * frame 0x{a.frame:X}, {len(a.sites)} call site{'s' if len(a.sites) != 1 else ''}"
      f"{'; $v0 dead at the return (no caller reads it)' if a.v0 and a.v0[0] == 'dead' else ''} */")
    params = ", ".join(p.c() for p in b.proto.params) or "void"
    w(f"{b.proto.ret.c()} {body_fn}({params});")
    w("")
    if a.sites:
        idx = {s: n for n, s in enumerate(a.sites)}

        def mask(ss):
            m = 0
            for x in ss:
                m |= 1 << idx[x]
            return m
        w(f"static const RaDSite s_{t}_sites[] = {{")
        for s in a.sites:
            cmp = sum(1 << (r - 4) for r in s.cmp)
            rs = 0
            if s.resume:
                resumes.append((entry["name"], a, s, idx[s]))
                rs = len(resumes)
            w(f"    {{ 0x{s.ra:08X}u, 0x{s.target:08X}u, 0x{cmp:X}u, 0x{mask(a.graph[s]):X}ull, {rs}u }},"
              f"  /* {n_(idx[s])} jal 0x{s.addr:08X}{' (resume point)' if s.resume else ''} */")
        w("};")
        rec = (f", 1u, 0x{a.rec_off:X}u, 0x{a.val_off:X}u" if a.plan else ", 0u, 0u, 0u")
        w(f"static const RaDBody s_{t} = {{ s_{t}_sites, {len(a.sites)}u, 0x{mask(a.graph[None]):X}ull{rec} }};")
        w("")
        names = []
        for s in a.sites:
            if s.name not in names:
                names.append(s.name)
        tagged = {c.name for c in a.tags}
        for name in names:
            proto = b.callees[name]
            ps = proto.args
            ind = name.endswith(INDIRECT)
            plist = ", ".join((["unsigned int target"] if ind else []) +
                              [f"{p.c()} p{j}" for j, p in enumerate(ps)]) or "void"
            if name in tagged:
                # RA48: one thunk per C call, with the sites it can be
                w(f"static {proto.ret.c()} {body_fn}_{name}_at(uint64_t occ{', ' if ps else ''}"
                  f"{', '.join(f'{p.c()} p{j}' for j, p in enumerate(ps))})")
            else:
                w(f"{proto.ret.c()} {body_fn}_{name}({plist})")
            w("{")
            w("    struct CPUState *cpu = ra_dbody_cpu();")
            if name in tagged:
                w(f"    const int s = ra_dbody_site_in(0x{b.target_of(name):08X}u, occ);")
            else:
                w(f"    const int s = ra_dbody_site(0x{b.target_of(name):08X}u);")
            if ind:
                w("    ra_dbody_target(target);          /* RA86: the call through a pointer */")
            slots = arg_slots(ps)[0]
            for j, p in enumerate(ps):
                for i, v in enumerate(to_words(p, f"p{j}")):
                    n = slots[j] + i
                    if n < 4:
                        w(f"    cpu->gpr[{4 + n}] = {v};")
                    else:
                        w(f"    ra_dbody_stack_arg(cpu, 0x{0x10 + 4 * (n - 4):X}u, {v});")
            cases = []
            for s in a.sites:
                if s.name != name:
                    continue
                sets = [f"cpu->gpr[{r}] = {c_value(s.regs[r])};" for r in da.TRACKED
                        if s.regs[r][0] in ("const", "lw")]
                if sets:
                    cases.append((idx[s], s, sets))
            if cases:
                w("    switch (s) {")
                for n, s, sets in cases:
                    w(f"    case {n}:  /* jal 0x{s.addr:08X} */")
                    for x in sets:
                        w(f"        {x}")
                    w("        break;")
                w("    default:")
                w("        break;")
                w("    }")
            call = "ra_dbody_rcall(s)" if any(x.resume for x in a.sites if x.name == name) else                 "ra_dbody_call(s)"
            if proto.ret.void:
                w(f"    (void){call};")
            elif proto.ret.pointer:
                w(f"    return ra_dbody_host_ptr({call});")
            else:
                w(f"    return ({proto.ret.c()}){call};")
            w("}")
            w("")
            for c in (c for c in a.tags if c.name == name):
                sites = ", ".join(f"[{idx[s]}] 0x{s.addr:08X}" for s in sorted(c.cand, key=lambda s: s.addr))
                pass_ = ", ".join(f"p{j}" for j in range(len(ps)))
                w(f"{proto.ret.c()} {body_fn}_{name}__c{c.n}({plist})  /* C call {c.n}: {sites} */")
                w(f"{{ {'' if proto.ret.void else 'return '}{body_fn}_{name}_at(0x{mask(c.cand):X}ull"
                  f"{', ' if ps else ''}{pass_}); }}")
                w("")
    if a.plan:
        out.extend(emit_resumable_wrapper(a, t, body_fn))
        return out
    # wrapper
    ps = b.proto.params
    w(f"int ra_dbody_{t}(struct CPUState *cpu)")
    w("{")
    w("    RaDCtx ctx;")
    for j in range(len(ps)):
        src = f"cpu->gpr[{4 + j}]" if j < 4 else f"ra_lw(cpu->gpr[29] + 0x{0x10 + 4 * (j - 4):X}u)"
        w(f"    const uint32_t a{j} = {src};")
    w(f"    ra_dbody_enter(&ctx, cpu, {('&s_' + t) if a.sites else 'NULL'}, 0x{a.frame:X}u);")
    w("    jmp_buf *jb = ra_psx_journal_begin();")
    w("    if (setjmp(*jb)) {")
    w("        ra_dbody_leave(&ctx);")
    w("        return 0;                         /* rolled back before any call: decline */")
    w("    }")
    args = ", ".join(f"({p.c()})a{j}" for j, p in enumerate(ps))
    if b.proto.ret.void:
        w(f"    {body_fn}({args});")
    else:
        w(f"    const uint32_t v = (uint32_t)(int32_t){body_fn}({args});" if b.proto.ret.signed
          else f"    const uint32_t v = (uint32_t){body_fn}({args});")
    w("    ra_psx_journal_end();")
    w("    ra_dbody_leave(&ctx);")
    if not b.proto.ret.void:
        w("    cpu->gpr[2] = v;")
    elif a.v0[0] in ("const", "lw"):
        w(f"    cpu->gpr[2] = {c_value(a.v0)};")
    elif "ra_dbody_v0(" in b.nm:
        w("    if (ctx.v0_set) cpu->gpr[2] = ctx.v0;   /* RA86 */")
    w("    return 1;")
    w("}")
    w("")
    return out


def emit_resumable_wrapper(a: Analysis, t, body_fn):
    """RA43: one function for the entry (rsite < 0) and for a resume at site
    rsite (from the resume override, with the entry $ra from the record).
    A forced resume (RA_RESUME_FORCE) long-jumps back here from the call
    and returns to the dispatcher at the call site, $sp still lowered."""
    b = a.body
    ps = b.proto.params
    out = []
    w = out.append
    w(f"static int ra_dbody_{t}_go(struct CPUState *cpu, int rsite, uint32_t rra)")
    w("{")
    w("    RaDCtx ctx;")
    w("    jmp_buf force;")
    w(f"    if (rsite >= 0) cpu->gpr[29] += 0x{a.frame:X}u;      /* the entry $sp */")
    for j in range(len(ps)):
        src = f"cpu->gpr[{4 + j}]" if j < 4 else f"ra_lw(cpu->gpr[29] + 0x{0x10 + 4 * (j - 4):X}u)"
        w(f"    const uint32_t a{j} = rsite >= 0 ? 0u : {src};   /* a resume reloads them */")
    w(f"    ra_dbody_enter(&ctx, cpu, &s_{t}, 0x{a.frame:X}u);")
    w("    if (rsite >= 0) ra_dbody_resumed(&ctx, rsite, rra);")
    w("    if (setjmp(force)) {")
    w("        ra_dbody_forced(&ctx);               /* $ra = the call site, $sp lowered */")
    w("        return 1;")
    w("    }")
    w("    ctx.force = &force;")
    w("    jmp_buf *jb = ra_psx_journal_begin();")
    w("    if (rsite >= 0) ra_psx_journal_called();   /* past a call: a stop cannot roll back */")
    w("    if (setjmp(*jb)) {")
    w("        ra_dbody_leave(&ctx);")
    w("        return 0;                         /* rolled back before any call: decline */")
    w("    }")
    args = ", ".join(f"({p.c()})a{j}" for j, p in enumerate(ps))
    if b.proto.ret.void:
        w(f"    {body_fn}({args});")
    else:
        w(f"    const uint32_t v = (uint32_t)(int32_t){body_fn}({args});" if b.proto.ret.signed
          else f"    const uint32_t v = (uint32_t){body_fn}({args});")
    w("    ra_psx_journal_end();")
    w("    ra_dbody_leave(&ctx);")
    w("    if (rsite >= 0) cpu->gpr[31] = rra;")
    if not b.proto.ret.void:
        w("    cpu->gpr[2] = v;")
    elif a.v0[0] in ("const", "lw"):
        w(f"    cpu->gpr[2] = {c_value(a.v0)};")
    elif "ra_dbody_v0(" in b.nm:
        w("    if (ctx.v0_set) cpu->gpr[2] = ctx.v0;   /* RA86 */")
    w("    return 1;")
    w("}")
    w("")
    w(f"int ra_dbody_{t}(struct CPUState *cpu) {{ return ra_dbody_{t}_go(cpu, -1, 0u); }}")
    w(f"static int ra_dbody_{t}_resume(struct CPUState *cpu, int site, uint32_t ra) "
      f"{{ return ra_dbody_{t}_go(cpu, site, ra); }}")
    w("")
    return out


def emit_resume_table(resumes, n_plain=None):
    """RA43: the resume sites and one override trampoline each. RA80: those
    from n_plain on are matched bodies' (last, so the others keep their
    index), compiled only with RA_DECOMP_MATCHED."""
    n_plain = len(resumes) if n_plain is None else n_plain
    out = []
    w = out.append
    w("/* ---- RA43: resume overrides at the call sites that can switch threads */")
    for i in range(len(resumes)):
        if i == n_plain:
            w("#ifdef RA_DECOMP_MATCHED")
        w(f"static int ra_dres_{i}(struct CPUState *cpu) {{ return ra_dbody_resume(cpu, {i}u); }}")
    if len(resumes) > n_plain:
        w("#endif")
    w("")
    w("const RaDResume g_ra_dresume[] = {")
    for i, (name, a, s, k) in enumerate(resumes):
        if i == n_plain:
            w("#ifdef RA_DECOMP_MATCHED")
        b = a.body
        P = program(b.unit)
        g0, g1 = P.word_at(s.ra), P.word_at(s.ra + 4)
        w(f'    {{ "{name}@{s.ra:08X}", 0x{s.ra:08X}u, 0x{b.addr:08X}u, {{ 0x{g0:08X}u, 0x{g1:08X}u }}, '
          f'0x{a.rec_off:X}u, {k}, {len(a.plan.points)}u, '
          f'ra_dbody_{tag(b)}_resume, ra_dres_{i} }},')
    if len(resumes) > n_plain:
        w("#endif")
    if not n_plain:
        w("    { 0 }")
    w("};")
    if len(resumes) > n_plain:
        w("#ifdef RA_DECOMP_MATCHED")
        w(f"const unsigned g_ra_dresume_count = {len(resumes)}u;")
        w("#else")
        w(f"const unsigned g_ra_dresume_count = {n_plain}u;")
        w("#endif")
    else:
        w(f"const unsigned g_ra_dresume_count = {len(resumes)}u;")
    w("")
    return out


def n_(n):
    return f"[{n}]"


def transformed(a: Analysis):
    """A body compiled from a build-time copy: resume points (RA43), C
    call tags (RA48), frame views (RA64) or self calls (RA67)."""
    return bool(a.plan or a.tags or a.arrays or a.body.self_calls)


def source_path(e, a: Analysis):
    """The source CMake compiles: the checkout's, or for a resumable or
    tagged body the copy `thunk_gen.py transform` writes under RA_RESUME_DIR
    (RA43, RA48)."""
    if transformed(a):
        return f"${{RA_RESUME_DIR}}/{tag(a.body)}.c"
    if e.get("matched"):
        return f"${{RA_MATCHED_DIR}}/{Path(e['file']).name}"
    return f"${{RA_DECOMP_ROOT}}/decomp/src_nonmatching/{e['file']}"


def tag_calls(text, a: Analysis):
    """RA48: text with each tagged C call renamed func_X__c<n> and their
    prototypes before the definition; also the new name of each renamed
    call (by its old name, in source order)."""
    b = a.body
    calls = c_calls(text, b.self_name, {c.name for c in a.tags})
    if [(c.name, c.n) for c in calls] != [(c.name, c.n) for c in a.tags]:
        raise SystemExit(f"transform {b.path.name}: the C calls changed since the analysis")
    for c in reversed(calls):
        text = text[:c.start] + f"{c.name}__c{c.n}" + text[c.end:]
    m = re.search(r"(?:^|\n)[^\n;{}]*\b" + re.escape(b.self_name) + r"\s*\([^()]*\)\s*\{", text)
    protos = []
    for c in calls:
        p = b.callees[c.name]
        params = ", ".join(x.text for x in p.params) or "void"
        protos.append(f"{p.ret.text} {c.name}__c{c.n}({params});   /* RA48 C call tag */\n")
    i = m.start() + (1 if text[m.start()] == "\n" else 0)
    return text[:i] + "".join(protos) + text[i:], [(c.name, f"{c.name}__c{c.n}") for c in calls]


def transform(src: str, out: str) -> int:
    """RA43 / RA48: write the copy of a resumable or tagged body (src: its
    path under src_nonmatching/) to out. Build-time only; the output is
    decomp code."""
    # RA80: or a matched body's translation (c_port.py, RA_MATCHED_DIR)
    path = Path(src) if Path(src).is_absolute() else DECOMP / "src_nonmatching" / src
    tree = DECOMP / "src_nonmatching"
    if path.is_absolute() and tree in path.parents:
        src = path.relative_to(tree).as_posix()
    a = Analysis(Body(path))
    if not a.ok or not transformed(a):
        print(f"transform {src}: not a resumable, tagged or frame-view body:", *a.errors, sep="\n    ")
        return 1
    b = a.body
    text = b.source()
    renamed = []
    if a.arrays:
        text = array_views(text, a)
    if a.tags:
        text, renamed = tag_calls(text, a)
    body, what = text, []
    if b.self_calls:
        # RA67: the self calls' name (rename_self_calls), declared before
        # the definition like the body
        m = re.search(r"(?:^|\n)[^\n;{}]*\b" + re.escape(b.self_name) + r"\s*\([^()]*\)\s*\{", text)
        i = m.start() + (1 if text[m.start()] == "\n" else 0)
        params = ", ".join(x.text for x in b.proto.params) or "void"
        decl = f"{b.proto.ret.text} {b.self_name}{SELF}({params});   /* RA67 self call */\n"
        text = text[:i] + decl + text[i:]
        body = text
        what.append("RA67 self calls")
    if a.arrays:
        what.append("RA64 frame views")
    if a.tags:
        what.append("RA48 C call tags")
    if a.plan:
        what.insert(0, "RA43 resume points")
        names = {s.name for s in a.sites if s.resume}
        names |= {new for old, new in renamed if old in names}
        rets = call_returns(b, names)
        ret_types, ret_kind = {n: r[0] for n, r in rets.items()}, {n: r[1] for n, r in rets.items()}
        low, pl = resume_plan(text, b, names, a.again)
        if low is not None:
            what.insert(1, "RA81 calls in statements of their own")
            text = low
        # a call site can have more than one C call (RA53: the same calls on
        # two paths); the record names the C point, so each resumes its own
        if len(pl.points) != len(a.plan.points):
            raise SystemExit(f"transform {src}: the resume points changed since the analysis")
        body = rx.rewrite(text, pl, ret_types, ret_kind)
        i = pl.fn_start
        body = body[:i] + "\n" + rx.PROTOS + body[i:]
    origin = f"the c_port.py translation {path.name}" if Path(src).is_absolute() else f"decomp/src_nonmatching/{src}"
    hdr = (f"/* {tag(b)}: generated at build time by thunk_gen.py transform from\n"
           f" * {origin} ({', '.join(what)}). Not committed. */\n")
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(hdr + body, encoding="utf-8", newline="\n")
    return 0


def renames(a: Analysis):
    b = a.body
    t = tag(b)
    out = [f"{b.self_name}=rad_{t}"]
    for name in b.callees:
        out.append(f"{name}=rad_{t}_{name}")
    for c in a.tags:
        out.append(f"{c.name}__c{c.n}=rad_{t}_{c.name}__c{c.n}")
    return out


def existing_callees(text):
    """Callee symbols listed outside the generated region."""
    i, j = text.find(BEGIN), text.find(END)
    rest = text[:i] + text[j:] if i >= 0 and j >= 0 else text
    return set(re.findall(r"RA_CALLEE\((\w+),", strip_comments(rest)))


def splice(text, region, path):
    i, j = text.find(BEGIN), text.find(END)
    if i < 0 or j < 0:
        raise SystemExit(f"{path.name}: thunk_gen.py markers not found")
    return text[:i] + BEGIN + "\n" + region + text[j:]


# RA65: the runtime tables the generated lists fill. A full table refuses the
# rest without stopping the game (a resume site past RA_RESUME_MAX gets no
# override, so a thread switch there loses the body's frame), so the tool
# refuses lists that do not fit. RESERVE: the hand-written overrides
# (camera, catch-up, draw distance, widescreen HUD, restart, ...).
RESERVE = 32


def _define(text, name):
    m = re.search(r"#define\s+" + name + r"\s+(\d+)", text)
    return int(m.group(1)) if m else None


def shadowed(ports_text, results):
    """RA66: (body name, hand-written port name) for each wired body whose
    function a port outside the generated region also replaces. RA70: the
    registry registers decomp bodies before hand-written ports, so the body
    owns the function and the hand-written port runs only when it is off."""
    i, j = ports_text.find(BEGIN), ports_text.find(END)
    rest = ports_text[:i] + ports_text[j:] if i >= 0 and j >= 0 else ports_text
    hand = {int(m.group(1), 16) & 0x1FFFFFFF: m.group(2)
            for m in re.finditer(r'RA_PORT\(\w+,\s*0x([0-9A-Fa-f]+)u,\s*"\w+",\s*"(\w+)"', strip_comments(rest))}
    return [(e["name"], hand[a.body.addr & 0x1FFFFFFF]) for e, a in results
            if a.body.addr & 0x1FFFFFFF in hand]


def capacity(gen_c, ports_text, callees_text):
    """Raise SystemExit when the generated lists overflow RA_RESUME_MAX
    (native/decomp_bodies.c) or FO_MAX_OVERRIDES (the framework's
    func_override.h, as red-asphalt-framework.patch sets it)."""
    resumes = int(re.search(r"g_ra_dresume_count = (\d+)u", gen_c).group(1))
    rmax = _define((NATIVE / "decomp_bodies.c").read_text(encoding="utf-8"), "RA_RESUME_MAX")
    patch = RECOMP / "patches" / "red-asphalt-framework.patch"
    fmax = None
    if patch.exists():
        m = re.search(r"^\+#define\s+FO_MAX_OVERRIDES\s+(\d+)", patch.read_text(encoding="utf-8"), re.M)
        fmax = int(m.group(1)) if m else None
    hdr = RECOMP / "psxrecomp" / "runtime" / "include" / "func_override.h"
    if fmax is None and hdr.exists():
        fmax = _define(hdr.read_text(encoding="utf-8"), "FO_MAX_OVERRIDES")
    ports = len(re.findall(r"^RA_PORT\(", ports_text, re.M))
    callees = len(re.findall(r"^RA_CALLEE\(", callees_text, re.M))
    errs = []
    if rmax is None or resumes > rmax:
        errs.append(f"{resumes} resume sites, RA_RESUME_MAX is {rmax}")
    need = ports + callees + resumes + RESERVE
    if fmax is None or need > fmax:
        errs.append(f"{ports} ports + {callees} callee recorders + {resumes} resume sites + "
                    f"{RESERVE} reserved = {need} overrides, FO_MAX_OVERRIDES is {fmax}")
    if errs:
        raise SystemExit("thunk_gen: the runtime tables are too small: " + "; ".join(errs))


def generate(check):
    entries = load_config() + load_matched()
    results = []
    bad = 0
    for e in entries:
        path = entry_path(e)
        b = Body(path)
        a = Analysis(b)
        if not a.ok or a.errors:
            bad += 1
            print(f"{e['file']}: cannot be wired:")
            for x in a.errors:
                print(f"    - {x}")
        results.append((e, a))
    if bad:
        return 1
    leaves = load_leaves()
    for n in changed_pins(entries + leaves):
        print(f"{n}: source changed since it was accepted; the build leaves it opt-in "
              f"(check it again, then thunk_gen.py accept {n})")
    # C
    c = [HEADER.format(name=GEN_C.name),
         '#include "decomp_calls.h"', ""]
    resumes = []
    for e, a in results:
        if not e.get("matched"):
            c.extend(emit_body(a, e, resumes))
    n_plain = len(resumes)
    mt = [(e, a) for e, a in results if e.get("matched")]
    if mt:
        # RA79: compiled only when CMake translated every matched entry
        c += ["#ifdef RA_DECOMP_MATCHED", ""]
        for e, a in mt:
            c.extend(emit_body(a, e, resumes))
        c += ["#endif /* RA_DECOMP_MATCHED */", ""]
    c.extend(emit_resume_table(resumes, n_plain))
    gen_c = "\n".join(c).rstrip("\n") + "\n"
    # CMake
    m = [HEADER.format(name=GEN_CMAKE.name).replace("/*", "#").replace(" * ", "# ").replace(" */", "#"),
         "set(RA_DECOMP_CALL_SRCS"]
    for e, a in results:
        if not e.get("matched"):
            m.append(f'    "{source_path(e, a)}"')
    m[-1] += ")"
    # RA79: matched decomp C, translated by c_port.py at configure time into
    # RA_MATCHED_DIR (never committed), "file" and the translation's pin
    m.append("set(RA_DECOMP_MATCHED" + "".join(f'\n    "{e["file"]}"' for e, a in mt) + ")")
    m.append("set(RA_DECOMP_MATCHED_SRCS" + "".join(f'\n    "{source_path(e, a)}"' for e, a in mt) + ")")
    # RA43 / RA48: resumable and tagged bodies are compiled from a copy made
    # at build time by `thunk_gen.py transform` (decomp code: never
    # committed), "file|tag"
    rs = [(e, a) for e, a in results if transformed(a) and not e.get("matched")]
    if rs:
        m.append("set(RA_DECOMP_RESUME")
        for e, a in rs:
            m.append(f'    "{e["file"]}|{tag(a.body)}"')
        m[-1] += ")"
    else:
        m.append("set(RA_DECOMP_RESUME)")
    # RA40: accepted bodies and their source pins, "file|name|hash"; the
    # build leaves a body whose source changed opt-in (RA_DBODY_CHANGED)
    acc = [e for e in leaves if e.get("accepted")] + \
        [e for e, a in results if e.get("accepted") and not e.get("matched")]
    if acc:
        m.append("set(RA_DECOMP_ACCEPTED")
        for e in acc:
            m.append(f'    "{e["file"]}|{e["name"]}|{str(e["accepted"]).upper()}"')
        m[-1] += ")"
    else:
        m.append("set(RA_DECOMP_ACCEPTED)")
    # RA80: matched bodies with resume points, tags or self calls: their
    # translation transformed at build time, "translation|tag"
    m.append("set(RA_DECOMP_MATCHED_RESUME" + "".join(
        f'\n    "{Path(e["file"]).name}|{tag(a.body)}"' for e, a in mt if transformed(a)) + ")")
    macc = [e for e, a in mt if e.get("accepted")]
    m.append("set(RA_DECOMP_MATCHED_ACCEPTED" + "".join(
        f'\n    "{Path(e["file"]).name}|{e["name"]}|{str(e["accepted"]).upper()}"' for e in macc) + ")")
    for e, a in results:
        defs = ";".join(renames(a))
        m.append(f'set_source_files_properties("{source_path(e, a)}"')
        m.append(f'    PROPERTIES COMPILE_DEFINITIONS "NON_MATCHING;PSX_MEM_PORT;{defs}")')
    gen_cmake = "\n".join(m) + "\n"
    # ports.def
    pr = []
    order = [(e, a) for e, a in results if not e.get("matched")] + \
        ([(None, None)] if mt else []) + mt
    for e, a in order:
        if e is None:
            pr.append("#ifdef RA_DECOMP_MATCHED   /* RA79: matched decomp C (c_port.py) */")
            continue
        b = a.body
        flags = ["RA_PORT_CALLS" if a.sites else "RA_PORT_PURE"]
        if not e.get("accepted"):
            flags.append("RA_PORT_OPT_IN")
        if a.v0 and a.v0[0] == "dead":
            flags.append("RA_PORT_V0_DEAD")
        if a.home:
            flags.append("RA_PORT_HOME")
        g0, g1 = a.guards
        pr.append(f'RA_PORT(ra_dbody_{tag(b)}, 0x{b.addr:08X}u, "{b.unit}", "{e["name"]}",')
        pr.append(f'        "{rel_source(e)}", {int(e.get("credit", 0))}u, '
                  f'{" | ".join(flags)}, 0x{a.frame:X}u,')
        pr.append(f'        0x{g0:08X}u, 0x{g1:08X}u)')
    if mt:
        pr.append("#endif /* RA_DECOMP_MATCHED */")
    ports_text = PORTS.read_text(encoding="utf-8")
    new_ports = splice(ports_text, "\n".join(pr) + "\n", PORTS)
    # callees.def
    callees_text = CALLEES.read_text(encoding="utf-8")
    have = existing_callees(callees_text)
    cl, seen = [], set()
    for e, a in results:
        P = program(a.body.unit)
        for t in (t for s in a.sites for t in s.targets):
            unit = P.unit_of.get(t, "main")
            sym = f"{unit}_{t:08X}"
            if sym in have or sym in seen:
                continue
            seen.add(sym)
            g0, g1 = P.word_at(t), P.word_at(t + 4)
            cl.append(f"RA_CALLEE({sym}, 0x{t:08X}u, 0x{g0:08X}u, 0x{g1:08X}u)"
                      f"  /* called by {e['name']} */")
    new_callees = splice(callees_text, "\n".join(cl) + ("\n" if cl else ""), CALLEES)
    outputs = [(GEN_C, gen_c), (GEN_CMAKE, gen_cmake), (PORTS, new_ports), (CALLEES, new_callees)]
    capacity(gen_c, new_ports, new_callees)
    for e, a in results:
        for x in a.notes:
            print(f"thunk_gen: note: {e['name']}: {x}")
    for name, hand in shadowed(ports_text, results):
        print(f"thunk_gen: note: {name} replaces the function the hand-written port {hand} also does; "
              f"{name} owns it when on, and {hand} runs when {name} is off")
    stale = [p for p, t in outputs if not p.exists() or p.read_text(encoding="utf-8") != t]
    if check:
        for p in stale:
            print(f"{p.relative_to(RECOMP)} is not current (run thunk_gen.py write)")
        if not stale:
            print(f"thunk_gen outputs current ({len(results)} bodies)")
        return 1 if stale else 0
    for p, t in outputs:
        if p in stale:
            p.write_text(t, encoding="utf-8", newline="\n")
            print(f"wrote {p.relative_to(RECOMP)}")
    print(f"{len(results)} bodies wired")
    return 0


if __name__ == "__main__":
    sys.exit(main())
