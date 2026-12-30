#!/usr/bin/env python3
"""c_port.py - the decomp's matched C as a modeled-memory body (RA79).

The matching decomp (a separate repository, read only; $RA_DECOMP_ROOT)
has C for about a thousand functions that compiles to the original bytes
(decomp/src/<unit>/<unit>_<addr>.c). That C uses raw pointers: compiled
for the host it would read host memory. The bridge (thunk_gen.py, RA38)
runs only modeled-memory bodies, whose every guest access goes through
psx_mem.h. This tool writes such a body from matched C:

  - every value of pointer type becomes a guest address (psx_u32), and
    pointer arithmetic is scaled by the GUEST size of the pointed type
    (MIPS o32 layout: int and long 4 bytes, pointers 4, natural alignment);
  - every read or write of an object in guest memory (through a pointer,
    a member, an array element, a global variable) becomes psx_r* / psx_w*
    at its address; a global's address is its D_XXXXXXXX name or the
    decomp's symbol files (config/symbols/<unit>.txt);
  - integer types keep their width and signedness (plain char is unsigned,
    as the original compiler's: CMake builds decomp sources with
    -funsigned-char); a division by a value that is not a nonzero constant
    goes through psx_div_* (a zero divisor stops, as the original's break);
    a shift by a value that is not a constant is masked to 5 bits (MIPS
    sllv / srlv / srav);
  - locals and parameters stay host variables (their address may not be
    taken).

The accessors' site argument (the original instruction address) is the
function's own address: the bridge's accessors use it only to name a stop
(guest_mem.c), and the in-game checks compare the outcome, not the access
order. A body made here is NOT a decomp artifact: it is never committed,
it is generated into the build tree, and it is checked in game like every
body (AGENTS.md, decomp body ports).

Calls (RA80) go to func_<address> (a named callee by the symbol files),
declared after psx_mem.h with every pointer a guest address: thunk_gen.py
makes the guest call. An expression's calls run first, innermost first and
left to right, each into a temporary: gcc 2.x expands them before the rest
of the expression (preexpand_calls), so a read after the call sees what
the callee wrote, as in the original. && || ?: and the comma keep their
order; such an operator whose operands call may have no guest access
around it in the same expression (the order would be the host compiler's).

Plain C port bodies (RA85). A NON_MATCHING body the decomp wrote in plain C
(decomp/src_nonmatching/, no psx_mem.h) is translated the same way, with
NON_MATCHING defined; its text is only defined C with the original's
effects, not the original's bytes, so the in-game checks weigh more. Such
bodies move words with __builtin_memcpy between a guest address and a local:
that is one psx_r* / psx_w* of each element's width (all reads before the
local changes, each write in address order), as the original's lw / lh / sw
/ sh. A local array of scalars that is used only that way or with constant
subscripts becomes one host variable for each element.

Options of an entry in native/decomp_calls.toml (RA86), for what the C alone
does not say; the listing checks them (thunk_gen.py):

  frame = { spec = 0x800861AC }   a local record or array whose address the
      function gives away: it lives in the original's stack frame, at the
      offset the `addiu rt, $sp, offset` at that address forms
      (psx_frame_record), so its members are guest memory like any other;
  v0 = "stored"                   a void function that leaves the word its
      last statement stores in $v0, where a caller may read it.

Refused: calls through a pointer and to variadic functions, floating
point, inline assembly, string literals, bitfields, struct or union values
(copies, by-value parameters), local structs and other local arrays, static
locals, the address of a local (but for memcpy), function pointers as
values, 64-bit integers, a global without a known address.

Needs pycparser (pip install pycparser) and a C preprocessor (gcc, as the
build's).

  python recomp/tools/local/c_port.py report [FILES]     what translates, and why not
  python recomp/tools/local/c_port.py write FILE OUT     translate one file (unit/unit_addr.c)
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:                      # pragma: no cover
    tomllib = None
try:
    from pycparser import c_ast, c_parser
except ImportError:                      # pragma: no cover
    c_ast = c_parser = None

DECOMP = Path(os.environ.get("RA_DECOMP_ROOT", "D:/Projects/RED-ASPHALT-PSX-decomp")) / "decomp"
UNITS = ("main", "menus", "race")
CONFIG = Path(__file__).resolve().parents[2] / "src" / "ra" / "native" / "decomp_calls.toml"
_options = {}


def options(path: Path) -> dict:
    """RA86: the `frame` and `v0` options of the [[matched]] entry of a source."""
    if CONFIG not in _options:
        cfg = tomllib.loads(CONFIG.read_text(encoding="utf-8")) if tomllib and CONFIG.exists() else {}
        _options[CONFIG] = {e["file"]: {k: e[k] for k in ("frame", "v0") if k in e} for e in cfg.get("matched", [])}
    return _options[CONFIG].get(f"{path.parent.name}/{path.name}", {})


class Refuse(Exception):
    """The source uses something phase 1 does not translate."""


def walk(node):
    yield node
    for _, c in node.children():
        yield from walk(c)


# ---- guest types (MIPS o32) ------------------------------------------------------
class T:
    __slots__ = ("kind", "size", "align", "signed", "to", "n", "fields", "name")

    def __init__(self, kind, size=0, align=1, signed=False, to=None, n=None, fields=None, name=None):
        self.kind, self.size, self.align, self.signed = kind, size, align, signed
        self.to, self.n, self.fields, self.name = to, n, fields, name

    def __repr__(self):
        if self.kind == "int":
            return f"{'s' if self.signed else 'u'}{self.size * 8}"
        if self.kind == "ptr":
            return f"ptr({self.to!r})"
        if self.kind == "arr":
            return f"arr({self.to!r},{self.n})"
        return f"{self.kind}:{self.name}"

    is_int = property(lambda s: s.kind == "int")
    is_ptr = property(lambda s: s.kind == "ptr")
    is_scalar = property(lambda s: s.kind in ("int", "ptr"))


VOID = T("void")
S8, U8 = T("int", 1, 1, True), T("int", 1, 1, False)
S16, U16 = T("int", 2, 2, True), T("int", 2, 2, False)
S32, U32 = T("int", 4, 4, True), T("int", 4, 4, False)
INT = S32
HOST = {(1, True): "signed char", (1, False): "unsigned char", (2, True): "short",
        (2, False): "unsigned short", (4, True): "int", (4, False): "unsigned int"}


def ptr(t):
    return T("ptr", 4, 4, False, to=t)


def host(t: T) -> str:
    """The host C type of a scalar guest type."""
    if t.is_ptr:
        return "psx_u32"
    if t.is_int:
        return HOST[(t.size, t.signed)]
    if t.kind == "void":
        return "void"
    raise Refuse(f"no host type for {t!r}")


def promote(t: T) -> T:
    return INT if t.is_int and t.size < 4 else t


def arith(a: T, b: T) -> T:
    a, b = promote(a), promote(b)
    return U32 if (not a.signed or not b.signed) else S32


def int_type(names):
    names = [n for n in names if n not in ("const", "volatile")]
    s = " ".join(sorted(names))
    signed = "unsigned" not in names
    if "char" in names:
        return T("int", 1, 1, "signed" in names)          # plain char is unsigned (see above)
    if "short" in names:
        return S16 if signed else U16
    if names.count("long") >= 2:
        raise Refuse("64-bit integer")
    if "float" in names or "double" in names:
        raise Refuse("floating point")
    if "void" in names:
        return VOID
    if set(names) <= {"int", "long", "signed", "unsigned"} and names:
        return S32 if signed else U32
    raise Refuse(f"type {s}")


# ---- the translation unit ----------------------------------------------------------
def symbols(unit):
    """Named globals' addresses from the decomp's symbol files (the unit's,
    then main's)."""
    out = {}
    for u in ([unit, "main"] if unit != "main" else ["main"]):
        p = DECOMP / "config" / "symbols" / f"{u}.txt"
        if not p.exists():
            continue
        for m in re.finditer(r"^\s*(\w+)\s*=\s*0x([0-9A-Fa-f]+)\s*;", p.read_text(encoding="utf-8"), re.M):
            out.setdefault(m.group(1), int(m.group(2), 16))
    return out


def compiler():
    """The C preprocessor: $RA_CPP, gcc or cc on PATH, else the build's C
    compiler (recomp/build/CMakeCache.txt)."""
    cc = os.environ.get("RA_CPP") or shutil.which("gcc") or shutil.which("cc")
    if cc:
        return cc
    cache = Path(__file__).resolve().parents[2] / "build" / "CMakeCache.txt"
    if cache.exists():
        m = re.search(r"^CMAKE_C_COMPILER:FILEPATH=(.+)$", cache.read_text(encoding="utf-8", errors="replace"), re.M)
        if m and Path(m.group(1).strip()).exists():
            return m.group(1).strip()
    return "gcc"


def source(file) -> Path:
    """The decomp source of unit/unit_addr.c: the matched C, else the
    NON_MATCHING body (RA85; it moves to src/ when the decomp matches it)."""
    p = DECOMP / "src" / file
    q = DECOMP / "src_nonmatching" / file
    return q if not p.exists() and q.exists() else p


def nonmatching(path: Path) -> bool:
    return path.parent.parent.name == "src_nonmatching"


def preprocess(path: Path) -> str:
    cc = compiler()
    cmd = [cc, "-E", "-P", "-nostdinc", f"-I{DECOMP / 'include'}",
           f"-I{DECOMP / 'third_party' / 'psyq-4.0' / 'include'}",
           "-D__attribute__(x)=", "-D__extension__="] + \
        (["-DNON_MATCHING"] if nonmatching(path) else []) + [str(path)]
    env = dict(os.environ)
    d = os.path.dirname(os.path.abspath(cc)) if os.path.dirname(cc) else ""
    if d:                                    # MinGW's cc1 needs its own DLLs on PATH
        env["PATH"] = d + os.pathsep + env.get("PATH", "")
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if r.returncode:
        raise Refuse("preprocessor: " + r.stderr.strip().splitlines()[0] if r.stderr.strip() else "preprocessor failed")
    return r.stdout


class Unit:
    def __init__(self, ast, unit):
        self.typedefs, self.tags, self.enums = {}, {}, {}
        self.globals, self.funcs = {}, {}
        self.syms = symbols(unit)
        self.defs, self.layouts = {}, {}
        for e in ast.ext:
            if isinstance(e, c_ast.Typedef):
                self.typedefs[e.name] = e.type
                self._scan_tags(e.type)
            elif isinstance(e, c_ast.Decl):
                self._scan_tags(e.type)
                if e.name is None:
                    continue
                if isinstance(e.type, c_ast.FuncDecl):
                    self.funcs[e.name] = e
                else:
                    self.globals[e.name] = e
            elif isinstance(e, c_ast.FuncDef):
                self.defs[e.decl.name] = e
                self.funcs[e.decl.name] = e.decl

    def _scan_tags(self, node):
        """Struct / union definitions and enumerators anywhere in a type."""
        if node is None:
            return
        if isinstance(node, (c_ast.Struct, c_ast.Union)) and node.decls is not None and node.name:
            self.tags[(type(node).__name__, node.name)] = node
        if isinstance(node, c_ast.Enum) and node.values is not None:
            v = -1
            for en in node.values.enumerators:
                v = self.const(en.value) if en.value is not None else v + 1
                self.enums[en.name] = v
        for _, c in node.children():
            self._scan_tags(c)

    # -- types
    def type_of(self, node) -> T:
        if isinstance(node, c_ast.TypeDecl):
            return self.type_of(node.type)
        if isinstance(node, c_ast.Typename):
            return self.type_of(node.type)
        if isinstance(node, c_ast.PtrDecl):
            return ptr(self.type_of(node.type))
        if isinstance(node, c_ast.ArrayDecl):
            el = self.type_of(node.type)
            if node.dim is None:
                return T("arr", 0, el.align, to=el, n=0)
            n = self.const(node.dim)
            return T("arr", el.size * n, el.align, to=el, n=n)
        if isinstance(node, c_ast.FuncDecl):
            return T("func", name="func")
        if isinstance(node, c_ast.IdentifierType):
            if len(node.names) == 1 and node.names[0] in self.typedefs:
                return self.type_of(self.typedefs[node.names[0]])
            return int_type(node.names)
        if isinstance(node, c_ast.Enum):
            return S32
        if isinstance(node, (c_ast.Struct, c_ast.Union)):
            return self.record(node)
        raise Refuse(f"type node {type(node).__name__}")

    def record(self, node) -> T:
        kind = type(node).__name__
        d = node if node.decls is not None else self.tags.get((kind, node.name))
        if d is None:
            return T("struct", 0, 1, name=node.name or "?")      # incomplete
        key = (kind, node.name) if node.name else id(d)
        if key in self.layouts:              # also a record that points to itself
            return self.layouts[key]
        rec = T("struct", 0, 1, fields={}, name=node.name or "?")
        self.layouts[key] = rec
        fields, off, size, align = rec.fields, 0, 0, 1
        for f in d.decls:
            if f.bitsize is not None:
                raise Refuse("bitfield")
            ft = self.type_of(f.type)
            if ft.kind == "func":
                raise Refuse("function in a record")
            a = max(ft.align, 1)
            align = max(align, a)
            if kind == "Struct":
                off = (off + a - 1) // a * a
                if f.name:
                    fields[f.name] = (ft, off)
                elif ft.fields:                  # anonymous member
                    for k, (t2, o2) in ft.fields.items():
                        fields[k] = (t2, off + o2)
                off += ft.size
                size = off
            else:
                if f.name:
                    fields[f.name] = (ft, 0)
                size = max(size, ft.size)
        size = (size + align - 1) // align * align
        rec.size, rec.align = size, align
        return rec

    def const(self, node) -> int:
        """An integer constant expression."""
        if isinstance(node, c_ast.Constant):
            if node.type in ("int", "unsigned int", "long int", "unsigned long int", "long", "unsigned long"):
                return literal(node.value)[0]
            if node.type == "char":
                return char_value(node.value)
            raise Refuse(f"constant {node.value}")
        if isinstance(node, c_ast.ID) and node.name in self.enums:
            return self.enums[node.name]
        if isinstance(node, c_ast.UnaryOp):
            if node.op == "sizeof":
                e = node.expr
                return (self.type_of(e) if isinstance(e, c_ast.Typename) else None).size
            v = self.const(node.expr)
            return {"-": -v, "+": v, "~": ~v, "!": int(not v)}[node.op]
        if isinstance(node, c_ast.BinaryOp):
            a, b = self.const(node.left), self.const(node.right)
            ops = {"+": a + b, "-": a - b, "*": a * b, "<<": a << b, ">>": a >> b, "&": a & b,
                   "|": a | b, "^": a ^ b}
            if node.op in ops:
                return ops[node.op]
            if node.op in ("/", "%") and b:
                return int(a / b) if node.op == "/" else a - int(a / b) * b
        if isinstance(node, c_ast.Cast):
            return self.const(node.expr)
        raise Refuse("not a constant expression")


def literal(text):
    """(value, guest type) of an integer literal."""
    s = text.lower()
    suf = re.search(r"[ul]+$", s)
    suf = suf.group(0) if suf else ""
    body = s[:len(s) - len(suf)]
    v = int(body, 16) if body.startswith("0x") else int(body, 8) if body.startswith("0") and len(body) > 1 else int(body)
    if "ll" in suf:
        raise Refuse("64-bit integer literal")
    if "u" in suf:
        t = U32
    elif v <= 0x7FFFFFFF:
        t = S32
    elif body.startswith("0") and v <= 0xFFFFFFFF:
        t = U32
    else:
        raise Refuse(f"literal {text} beyond int")
    if v > 0xFFFFFFFF:
        raise Refuse(f"literal {text} beyond 32 bits")
    return v, t


def char_value(text):
    s = text[1:-1]
    if s.startswith("\\"):
        esc = {"n": 10, "t": 9, "0": 0, "r": 13, "\\": 92, "'": 39, '"': 34}
        if s[1] == "x":
            return int(s[2:], 16)
        if s[1] in esc and len(s) == 2:
            return esc[s[1]]
        return int(s[1:], 8)
    return ord(s)


# ---- expressions -----------------------------------------------------------------------
READ = {1: "psx_r8", 2: "psx_r16", 4: "psx_r32"}
WRITE = {1: "psx_w8", 2: "psx_w16", 4: "psx_w32"}
MEMCPY = "__builtin_memcpy"
ACCESS = re.compile(r"\bpsx_[rw](?:8|16|32)\(")


class Fn:
    def __init__(self, unit: Unit, fdef, addr, opts=None):
        opts = opts or {}
        self.frame, self.v0 = dict(opts.get("frame", {})), opts.get("v0")
        self.framed = {}           # RA86: local -> (host name of its address, type)
        self.records = []          # RA86: the statements that place them
        self.u, self.fdef, self.site = unit, fdef, f"0x{addr:08X}u"
        self.scopes = [{}]
        self.tmp = 0
        self.ret = None
        self.addr_taken = set()
        self.pre = None            # RA80: the calls of the current region, hoisted
        self.parts = None          # RA80: its conditional parts that make calls
        self.callees = {}          # RA80: func_X -> its declaration (host types)
        # RA80: a function that calls is written in the decomp's model-body
        # style (resume_xform.py takes only that): its locals and the calls'
        # temporaries declared at the top without initializer, a statement's
        # calls as statements of their own before it
        self.flat = False
        self.decls = []            # (host type, name) declared at the top
        self.used = set()          # host names in use
        self.hnames = [{}]         # per scope: C name -> host name

    # -- RA80: calls and the order of evaluation
    def region(self, f):
        """A full expression, or one operand of && || ?: or a comma: its
        calls run first, innermost first and left to right, each into a
        temporary (gcc 2.x expands an expression's calls before the rest:
        preexpand_calls, which does not look inside those operators). A
        conditional operator whose operands call is sequenced by its own
        operator; the region around it may not access guest memory outside
        it, as the order of the two would be the host compiler's."""
        code, t, pre, parts = self.split(f)
        if not pre:
            return code, t, bool(parts)
        return "({ " + " ".join(pre) + f" {code}; }})", t, True

    def split(self, f):
        """f's code, type, its hoisted calls (statements) and its
        conditional parts that call."""
        saved = self.pre, self.parts
        self.pre, self.parts = [], []
        try:
            code, t = f()
            pre, parts = self.pre, self.parts
        finally:
            self.pre, self.parts = saved
        if parts and len(ACCESS.findall(code)) > sum(len(ACCESS.findall(x)) for x in parts):
            raise Refuse("a call in a conditional operator and a guest access around it")
        return code, t, pre, parts

    def stmt_expr(self, n):
        """A full expression at statement level: (code, type, the
        statements of its calls, to go before it)."""
        code, t, pre, _ = self.split(lambda: self.rv(n))
        return code, t, pre

    def sub(self, n):
        """An operand of a conditional operator or a comma: its own region."""
        code, t, calls = self.region(lambda: self.rv(n))
        return code, t, calls

    # -- RA85: __builtin_memcpy between a guest address and a local
    def local_words(self, n):
        """The host variables of a memcpy operand that is a local (&x, or an
        array's name) with their type, or None for anything else."""
        while isinstance(n, c_ast.Cast):
            n = n.expr
        if isinstance(n, c_ast.ID) and n.name in self.framed:
            return None                      # RA86: guest memory
        amp = isinstance(n, c_ast.UnaryOp) and n.op == "&"
        e = n.expr if amp else n
        if not isinstance(e, c_ast.ID):
            return None
        t = self.lookup(e.name)
        if t is None:
            return None
        h = self.hostname(e.name)
        if t.kind == "arr":
            return [f"{h}_{i}" for i in range(t.n)], t.to
        return ([h], t) if amp else None

    def memcpy(self, n):
        args = n.args.exprs if n.args is not None else []
        if len(args) != 3:
            raise Refuse("memcpy: not three arguments")
        size = self.size_const(args[2])
        dst, src = self.local_words(args[0]), self.local_words(args[1])
        if (dst is None) == (src is None):
            raise Refuse("memcpy not between a guest address and a local")
        names, t = dst or src
        if size % t.size or not 0 < size <= t.size * len(names):
            raise Refuse(f"memcpy of {size} bytes and a local of {t!r}")
        names = names[:size // t.size]
        code, pt = self.rv(args[1] if dst else args[0])
        if not pt.is_ptr:
            raise Refuse("memcpy with a non-pointer")
        if dst and self.pre is not None and not re.search(rf"\b(?:{'|'.join(names)})\b", code):
            # plain assignments (resume_xform.py then sees that the locals'
            # old values are dead); the address does not depend on them
            for i, h in enumerate(names):
                self.pre.append(f"{h} = {self.load(f'({code} + {i * t.size}u)' if i else code, t)};")
            return "((void)0)", VOID
        x = self.t("m")
        at = [x if i == 0 else f"({x} + {i * t.size}u)" for i in range(len(names))]
        if dst:                              # every read before the local changes
            vs = [self.t("v") for _ in names]
            ops = [f"{host(t)} {v} = {self.load(a, t)};" for v, a in zip(vs, at)] + \
                [f"{h} = {v};" for h, v in zip(names, vs)]
        else:
            ops = [f"{self.store(a, t, h)};" for h, a in zip(names, at)]
        return f"({{ psx_u32 {x} = {self.conv(code, pt, pt)}; {' '.join(ops)} }})", VOID

    def size_const(self, n):
        if isinstance(n, c_ast.UnaryOp) and n.op == "sizeof":
            e = n.expr
            return (self.u.type_of(e) if isinstance(e, c_ast.Typename) else self.type_only(e)).size
        return self.u.const(n)

    def call(self, n):
        if isinstance(n.name, c_ast.ID) and n.name.name == MEMCPY:
            return self.memcpy(n)
        if not isinstance(n.name, c_ast.ID) or self.lookup(n.name.name) is not None or \
                n.name.name in self.u.globals:
            raise Refuse("call through a pointer")
        name = n.name.name
        d = self.u.funcs.get(name)
        if d is None:
            raise Refuse(f"call to {name}: not declared")
        if re.fullmatch(r"func_[0-9A-F]{8}", name):
            cname = name
        elif name in self.u.syms:
            cname = f"func_{self.u.syms[name]:08X}"
        else:
            raise Refuse(f"call to {name}: no known address")
        fd = d.type
        rt = self.u.type_of(fd.type)
        if not (rt.is_scalar or rt.kind == "void"):
            raise Refuse("call returning a record")
        if fd.args is None:
            raise Refuse(f"call to {name}: no prototype")
        pts = []
        for pd in fd.args.params:
            if isinstance(pd, c_ast.EllipsisParam):
                raise Refuse("call to a variadic function")
            pt = self.u.type_of(pd.type)
            if pt.kind == "void" and isinstance(pd, c_ast.Typename):
                continue
            if pt.kind == "arr":
                pt = ptr(pt.to)
            if not pt.is_scalar:
                raise Refuse("call with a record argument")
            pts.append(pt)
        args = n.args.exprs if n.args is not None else []
        if len(args) != len(pts):
            raise Refuse(f"call to {name}: {len(args)} arguments for {len(pts)}")
        codes = []
        for a, pt in zip(args, pts):
            c, at = self.rv(a)
            codes.append(self.conv(c, at, pt))
        self.callees[cname] = f"extern {host(rt)} {cname}({', '.join(host(x) for x in pts) or 'void'});"
        text = f"{cname}({', '.join(codes)})"
        if self.pre is None:
            raise Refuse("call outside an expression")       # pragma: no cover
        if rt.kind == "void":
            self.pre.append(f"{text};")
            return "((void)0)", VOID
        tmp = self.t("r")
        self.used.add(tmp)
        self.decls.append((host(rt), tmp))
        self.pre.append(f"{tmp} = {text};")
        return tmp, rt

    def full(self, n):
        """A full expression (statement level)."""
        code, t, _ = self.region(lambda: self.rv(n))
        return code, t

    # -- scopes
    def lookup(self, name):
        for s in reversed(self.scopes):
            if name in s:
                return s[name]
        return None

    def hostname(self, name):
        for s in reversed(self.hnames):
            if name in s:
                return s[name]
        return name

    def push(self):
        self.scopes.append({})
        self.hnames.append({})

    def pop(self):
        self.scopes.pop()
        self.hnames.pop()

    def declare(self, name, t):
        """A local of the current scope; in a function that calls, a host
        name unique in the function (resume_xform.py keeps every local at
        the top: a nested one that shadows another is renamed)."""
        h = name
        if self.flat:
            k = 1
            while h in self.used:
                h = f"{name}_{k}"
                k += 1
            self.used.add(h)
            self.decls += [(host(e), v) for v, e in self.elements(h, t)]
        self.scopes[-1][name] = t
        self.hnames[-1][name] = h
        return h

    @staticmethod
    def elements(h, t):
        """The host variables of a local: itself, or one for each element
        of an array (RA85)."""
        return [(f"{h}_{i}", t.to) for i in range(t.n)] if t.kind == "arr" else [(h, t)]

    def local_type(self, d):
        t = self.u.type_of(d.type)
        if t.is_scalar:
            return t
        # RA85: a small array of scalars, one host variable for each element
        if t.kind == "arr" and t.to.is_scalar and 0 < t.n <= 16 and d.init is None:
            used = {x.name for x in walk(self.fdef) if isinstance(x, (c_ast.ID, c_ast.Decl))}
            if not used & {f"{d.name}_{i}" for i in range(t.n)}:
                return t
        raise Refuse("local array or record")

    def t(self, prefix="t"):
        self.tmp += 1
        return f"_rp_{prefix}{self.tmp}"

    def gaddr(self, name):
        if re.fullmatch(r"D_[0-9A-F]{8}", name):
            return int(name[2:], 16)
        if name in self.u.syms:
            return self.u.syms[name]
        raise Refuse(f"global {name} has no known address")

    # -- loads and stores
    def load(self, addr, t: T) -> str:
        if t.is_ptr:
            return f"psx_r32({self.site}, {addr})"
        if t.is_int:
            return f"(({host(t)})psx_{'r' + str(t.size * 8)}({self.site}, {addr}))"
        raise Refuse(f"load of {t!r}")

    def store(self, addr, t: T, val) -> str:
        if not t.is_scalar:
            raise Refuse(f"store of {t!r}")
        return f"{WRITE[t.size]}({self.site}, {addr}, (psx_u32)({val}))"

    # -- lvalues: ('var', name, T) | ('mem', addr, T)
    def lv(self, n):
        if isinstance(n, c_ast.ID):
            v = self.lookup(n.name)
            if v is not None and n.name in self.framed:
                return ("mem", *self.framed[n.name])
            if v is not None:
                return ("var", self.hostname(n.name), v)
            g = self.u.globals.get(n.name)
            if g is None:
                raise Refuse(f"unknown name {n.name}")
            return ("mem", f"0x{self.gaddr(n.name):08X}u", self.u.type_of(g.type))
        if isinstance(n, c_ast.UnaryOp) and n.op == "*":
            code, t = self.rv(n.expr)
            if not t.is_ptr:
                raise Refuse("dereference of a non-pointer")
            if t.to.kind in ("func", "void"):
                raise Refuse("dereference of a function or void pointer")
            return ("mem", code, t.to)
        if isinstance(n, c_ast.ArrayRef):
            if isinstance(n.name, c_ast.ID) and (at := self.lookup(n.name.name)) is not None and \
                    at.kind == "arr" and n.name.name not in self.framed:
                try:                         # RA85: an element of a local array
                    k = self.u.const(n.subscript)
                except Refuse:
                    raise Refuse("local array with a variable subscript") from None
                if not 0 <= k < at.n:
                    raise Refuse("local array subscript out of range")
                return ("var", f"{self.hostname(n.name.name)}_{k}", at.to)
            b, bt = self.rv(n.name)
            i, it = self.rv(n.subscript)
            if it.is_ptr and bt.is_int:
                b, bt, i, it = i, it, b, bt
            if not bt.is_ptr or not it.is_int:
                raise Refuse("subscript")
            return ("mem", f"({b} + (psx_u32)({i}) * {bt.to.size}u)", bt.to)
        if isinstance(n, c_ast.StructRef):
            if n.type == "->":
                b, bt = self.rv(n.name)
                if not bt.is_ptr or bt.to.fields is None:
                    raise Refuse("-> on a non-record pointer")
                rt = bt.to
            else:
                k, b, rt = self.lv(n.name)
                if k != "mem" or rt.fields is None:
                    raise Refuse(". on a local record")
            if n.field.name not in rt.fields:
                raise Refuse(f"no field {n.field.name}")
            ft, off = rt.fields[n.field.name]
            return ("mem", f"({b} + {off}u)" if off else b, ft)
        raise Refuse(f"lvalue {type(n).__name__}")

    def value_of(self, lvalue):
        k, a, t = lvalue
        if t.kind == "arr":                      # decays to its address
            if k != "mem":
                raise Refuse("local array")
            return a, ptr(t.to)
        if t.kind == "func":
            raise Refuse("function as a value")
        if k == "var":
            return a, t
        if not t.is_scalar:
            raise Refuse(f"record value {t!r}")
        return self.load(a, t), t

    def assign(self, lvalue, val, vt, t_expected=None):
        """Code of `lvalue = val` (the value of the expression is the stored value)."""
        k, a, t = lvalue
        if not t.is_scalar:
            raise Refuse("record assignment")
        v = self.conv(val, vt, t)
        if k == "var":
            return f"({a} = {v})", t
        x, y = self.t("a"), self.t("v")
        return f"({{ psx_u32 {x} = {a}; {host(t)} {y} = {v}; {self.store(x, t, y)}; {y}; }})", t

    def conv(self, code, frm: T, to: T):
        if to.is_ptr:
            if frm.is_ptr or frm.is_int:
                return f"(psx_u32)({code})"
        if to.is_int:
            if frm.is_int or frm.is_ptr:
                return f"({host(to)})({code})"
        if to.kind == "void":
            return f"(void)({code})"
        raise Refuse(f"conversion {frm!r} -> {to!r}")

    # -- rvalues: (code, T)
    def rv(self, n):
        if isinstance(n, c_ast.Constant):
            if n.type == "string":
                raise Refuse("string literal")
            if n.type == "char":
                return str(char_value(n.value)), INT
            if n.type in ("float", "double"):
                raise Refuse("floating point")
            v, t = literal(n.value)
            return (f"0x{v:X}u" if not t.signed else str(v)), t
        if isinstance(n, c_ast.ID):
            if self.lookup(n.name) is None and n.name in self.u.enums:
                return f"({self.u.enums[n.name]})", INT
            if self.lookup(n.name) is None and n.name in self.u.funcs and n.name not in self.u.globals:
                raise Refuse("function address")
            return self.value_of(self.lv(n))
        if isinstance(n, (c_ast.ArrayRef, c_ast.StructRef)):
            return self.value_of(self.lv(n))
        if isinstance(n, c_ast.UnaryOp):
            return self.unary(n)
        if isinstance(n, c_ast.BinaryOp):
            return self.binary(n)
        if isinstance(n, c_ast.Assignment):
            return self.assignment(n)
        if isinstance(n, c_ast.TernaryOp):
            c, ct, c1 = self.sub(n.cond)
            a, at, c2 = self.sub(n.iftrue)
            b, bt, c3 = self.sub(n.iffalse)
            calls = c1 or c2 or c3
            if at.is_ptr or bt.is_ptr:
                rt = at if at.is_ptr else bt
            elif at.kind == "void" and bt.kind == "void":
                rt = VOID
            else:
                rt = arith(at, bt)
            if rt.kind == "void":
                code = f"({c} ? {a} : {b})"
            else:
                code = f"({c} ? {self.conv(a, at, rt)} : {self.conv(b, bt, rt)})"
            if calls:
                self.parts.append(code)
            return code, rt
        if isinstance(n, c_ast.Cast):
            to = self.u.type_of(n.to_type)
            code, frm = self.rv(n.expr)
            if to.kind == "void":
                return f"((void)({code}))", VOID
            if not to.is_scalar:
                raise Refuse("cast to a record")
            return f"({self.conv(code, frm, to)})", to
        if isinstance(n, c_ast.ExprList):
            parts = [self.sub(e) for e in n.exprs]
            code = "(" + ", ".join(p[0] for p in parts) + ")"
            if any(p[2] for p in parts):
                self.parts.append(code)
            return code, parts[-1][1]
        if isinstance(n, c_ast.FuncCall):
            return self.call(n)
        raise Refuse(f"expression {type(n).__name__}")

    def unary(self, n):
        op = n.op
        if op == "sizeof":
            e = n.expr
            t = self.u.type_of(e) if isinstance(e, c_ast.Typename) else self.type_only(e)
            return f"{t.size}u", U32
        if op == "&":
            if isinstance(n.expr, c_ast.ID) and self.lookup(n.expr.name) is not None and \
                    n.expr.name not in self.framed:
                raise Refuse("address of a local")
            k, a, t = self.lv(n.expr)
            if k != "mem":
                raise Refuse("address of a local")
            return a, ptr(t)
        if op == "*":
            return self.value_of(self.lv(n))
        if op in ("++", "--", "p++", "p--"):
            lvalue = self.lv(n.expr)
            k, a, t = lvalue
            if not t.is_scalar:
                raise Refuse("increment of a record")
            step = f"{t.to.size}u" if t.is_ptr else "1"
            sign = "+" if "+" in op else "-"
            post = op.startswith("p")
            o, x = self.t("o"), self.t("a")
            h = host(t)
            if k == "var":
                if t.is_ptr:
                    if post:
                        return f"({{ psx_u32 {o} = {a}; {a} = {o} {sign} {step}; {o}; }})", t
                    return f"({a} = {a} {sign} {step})", t
                return (f"({a}{op[1:]})" if post else f"({op}{a})"), t
            new = f"({h})({o} {sign} {step})"
            res = o if post else self.t("n")
            if post:
                return (f"({{ psx_u32 {x} = {a}; {h} {o} = {self.load(x, t)}; "
                        f"{self.store(x, t, new)}; {o}; }})"), t
            return (f"({{ psx_u32 {x} = {a}; {h} {o} = {self.load(x, t)}; {h} {res} = {new}; "
                    f"{self.store(x, t, res)}; {res}; }})"), t
        code, t = self.rv(n.expr)
        if op == "!":
            return f"(!{code})", INT
        if not t.is_int:
            raise Refuse(f"unary {op} on {t!r}")
        pt = promote(t)
        return f"({op}({host(pt)})({code}))", pt

    def type_only(self, e):
        """The type of an expression without translating it (sizeof)."""
        save = self.tmp
        if isinstance(e, c_ast.ID) and self.lookup(e.name) is not None:
            return self.lookup(e.name)       # RA85: a local array does not decay here
        try:
            return self.rv(e)[1] if not isinstance(e, (c_ast.ID, c_ast.ArrayRef, c_ast.StructRef)) or \
                (isinstance(e, c_ast.ID) and self.lookup(e.name) is not None) else self.lv(e)[2]
        finally:
            self.tmp = save

    def binary(self, n):
        op = n.op
        if op in ("&&", "||"):
            a, _, ca = self.sub(n.left)
            b, _, cb = self.sub(n.right)
            code = f"({a} {op} {b})"
            if ca or cb:
                self.parts.append(code)
            return code, INT
        a, at = self.rv(n.left)
        b, bt = self.rv(n.right)
        if op in ("==", "!=", "<", ">", "<=", ">="):
            if at.is_ptr or bt.is_ptr:
                return f"((psx_u32)({a}) {op} (psx_u32)({b}))", INT
            ct = arith(at, bt)
            return f"(({host(ct)})({a}) {op} ({host(ct)})({b}))", INT
        if op in ("+", "-") and (at.is_ptr or bt.is_ptr):
            if at.is_ptr and bt.is_ptr and op == "-":
                return f"((int)((psx_u32)({a}) - (psx_u32)({b})) / {at.to.size})", S32
            if at.is_ptr and bt.is_int:
                return f"((psx_u32)({a}) {op} (psx_u32)({b}) * {at.to.size}u)", at
            if bt.is_ptr and at.is_int and op == "+":
                return f"((psx_u32)({b}) + (psx_u32)({a}) * {bt.to.size}u)", bt
            raise Refuse("pointer arithmetic")
        if not (at.is_int and bt.is_int):
            raise Refuse(f"binary {op} on {at!r}, {bt!r}")
        if op in ("<<", ">>"):
            lt = promote(at)
            cnt = b if isinstance(n.right, c_ast.Constant) else f"(({b}) & 31)"
            return f"(({host(lt)})({a}) {op} {cnt})", lt
        ct = arith(at, bt)
        h = host(ct)
        if op in ("/", "%") and not self.nonzero_const(n.right, ct):
            fn = {("/", True): "psx_div_s32", ("%", True): "psx_rem_s32",
                  ("/", False): "psx_divu_u32", ("%", False): "psx_remu_u32"}[(op, ct.signed)]
            return f"(({h}){fn}({self.site}, (psx_u32)({h})({a}), (psx_u32)({h})({b})))", ct
        return f"(({h})({a}) {op} ({h})({b}))", ct

    def nonzero_const(self, node, ct):
        try:
            v = self.u.const(node)
        except Refuse:
            return False
        return v != 0 and not (ct.signed and v == -1)

    def assignment(self, n):
        lvalue = self.lv(n.lvalue)
        k, a, t = lvalue
        if n.op == "=":
            v, vt = self.rv(n.rvalue)
            return self.assign(lvalue, v, vt)
        op = n.op[:-1]
        if not t.is_scalar:
            raise Refuse("compound assignment to a record")
        r, rt = self.rv(n.rvalue)
        h = host(t)
        if k == "var":
            cur, x, pre = a, None, ""
        else:
            x = self.t("a")
            cur = self.t("c")
            pre = f"psx_u32 {x} = {a}; {h} {cur} = {self.load(x, t)}; "
        if t.is_ptr:
            if op not in ("+", "-") or not rt.is_int:
                raise Refuse("pointer compound assignment")
            new = f"((psx_u32)({cur}) {op} (psx_u32)({r}) * {t.to.size}u)"
        elif op in ("<<", ">>"):
            lt = promote(t)
            cnt = r if isinstance(n.rvalue, c_ast.Constant) else f"(({r}) & 31)"
            new = f"(({host(lt)})({cur}) {op} {cnt})"
        else:
            if not rt.is_int:
                raise Refuse("compound assignment with a pointer")
            ct = arith(t, rt)
            hc = host(ct)
            if op in ("/", "%") and not self.nonzero_const(n.rvalue, ct):
                fn = {("/", True): "psx_div_s32", ("%", True): "psx_rem_s32",
                      ("/", False): "psx_divu_u32", ("%", False): "psx_remu_u32"}[(op, ct.signed)]
                new = f"(({hc}){fn}({self.site}, (psx_u32)({hc})({cur}), (psx_u32)({hc})({r})))"
            else:
                new = f"(({hc})({cur}) {op} ({hc})({r}))"
        y = self.t("v")
        if k == "var":
            return f"({a} = ({h})({new}))", t
        return f"({{ {pre}{h} {y} = ({h})({new}); {self.store(x, t, y)}; {y}; }})", t

    # -- statements
    def stmt(self, s, ind):
        p = "    " * ind
        if s is None or isinstance(s, c_ast.EmptyStatement):
            return [p + ";"]
        if isinstance(s, c_ast.Compound):
            self.push()
            out = [p + "{"]
            for it in s.block_items or []:
                out += self.stmt(it, ind + 1)
            if self.v0 and s is self.fdef.body:
                out += self.stored_v0(s.block_items[-1])
            out.append(p + "}")
            self.pop()
            return out
        if isinstance(s, c_ast.Decl):
            return self.local(s, p)
        if isinstance(s, c_ast.If):
            c, _, pre = self.stmt_expr(s.cond)
            out = [p + x for x in pre] + [p + f"if ({c})"] + self.block(s.iftrue, ind)
            if s.iffalse is not None:
                out += [p + "else"] + self.block(s.iffalse, ind)
            return out
        if isinstance(s, c_ast.While):
            c, _ = self.full(s.cond)
            return [p + f"while ({c})"] + self.block(s.stmt, ind)
        if isinstance(s, c_ast.DoWhile):
            body = self.block(s.stmt, ind)
            c, _ = self.full(s.cond)
            return [p + "do"] + body + [p + f"while ({c});"]
        if isinstance(s, c_ast.For):
            self.push()
            pre, before = [], []
            if isinstance(s.init, c_ast.DeclList) and self.flat:
                # RA80: the locals at the top; their initializers the first clause
                inits = []
                for d in s.init.decls:
                    t = self.u.type_of(d.type)
                    if not t.is_scalar or isinstance(d.init, c_ast.InitList):
                        raise Refuse("local array or record")
                    h = self.declare(d.name, t)
                    if d.init is not None:
                        v, vt, bp = self.stmt_expr(d.init)
                        if bp and (inits or len(s.init.decls) > 1):
                            raise Refuse("a call in one of several declarations of a for")
                        before += bp
                        inits.append(f"({h} = {self.conv(v, vt, t)})")
                init = ", ".join(inits)
            elif isinstance(s.init, c_ast.DeclList):
                for d in s.init.decls:
                    pre += self.local(d, p + "    ")
                init = ""
            elif s.init is not None:
                init, _, before = self.stmt_expr(s.init)
            else:
                init = ""
            c = self.full(s.cond)[0] if s.cond is not None else ""
            nx = self.full(s.next)[0] if s.next is not None else ""
            body = self.block(s.stmt, ind + (1 if pre else 0))
            self.pop()
            loop = [("    " * (ind + (1 if pre else 0))) + f"for ({init}; {c}; {nx})"] + body
            return [p + x for x in before] + (([p + "{"] + pre + loop + [p + "}"]) if pre else loop)
        if isinstance(s, c_ast.Switch):
            c, ct, pre = self.stmt_expr(s.cond)
            if not ct.is_int:
                raise Refuse("switch on a non-integer")
            return [p + x for x in pre] + [p + f"switch (({host(promote(ct))})({c}))"] + self.block(s.stmt, ind)
        if isinstance(s, c_ast.Case):
            out = [p + f"case {self.u.const(s.expr)}:"]
            for it in s.stmts or []:
                out += self.stmt(it, ind + 1)
            return out
        if isinstance(s, c_ast.Default):
            out = [p + "default:"]
            for it in s.stmts or []:
                out += self.stmt(it, ind + 1)
            return out
        if isinstance(s, c_ast.Break):
            return [p + "break;"]
        if isinstance(s, c_ast.Continue):
            return [p + "continue;"]
        if isinstance(s, c_ast.Goto):
            return [p + f"goto {s.name};"]
        if isinstance(s, c_ast.Label):
            return [f"{s.name}:"] + self.stmt(s.stmt, ind)
        if isinstance(s, c_ast.Return):
            if s.expr is None:
                return [p + "return;"]
            v, vt, pre = self.stmt_expr(s.expr)
            pre = [p + x for x in pre]
            if self.ret.kind == "void":
                return pre + ([p + f"{v};"] if v != "((void)0)" else []) + [p + "return;"]
            return pre + [p + f"return {self.conv(v, vt, self.ret)};"]
        if isinstance(s, c_ast.Pragma):
            return []
        # an expression statement
        v, _, pre = self.stmt_expr(s)
        out = [p + x for x in pre]
        if not pre or not (v == "((void)0)" or re.fullmatch(r"_rp_r\d+", v)):
            out.append(p + f"{v};")
        return out

    def block(self, s, ind):
        if isinstance(s, c_ast.Compound):
            return self.stmt(s, ind)
        return ["    " * ind + "{"] + self.stmt(s, ind + 1) + ["    " * ind + "}"]

    def local(self, d, p):
        if "static" in (d.storage or []) or "extern" in (d.storage or []):
            raise Refuse("static or extern local")
        if isinstance(d.type, c_ast.FuncDecl):
            raise Refuse("local function declaration")
        if d.name in self.frame:
            return self.framed_local(d)
        t = self.local_type(d)
        h = self.declare(d.name, t)
        if isinstance(d.init, c_ast.InitList):
            raise Refuse("initializer list")
        if self.flat:
            # RA80: declared at the top; the initializer an assignment here
            if d.init is None:
                return []
            v, vt, pre = self.stmt_expr(d.init)
            return [p + x for x in pre] + [p + f"{h} = {self.conv(v, vt, t)};"]
        if d.init is None:
            return [p + f"{host(e)} {v};" for v, e in self.elements(d.name, t)]
        v, vt = self.full(d.init)
        return [p + f"{host(t)} {d.name} = {self.conv(v, vt, t)};"]

    def framed_local(self, d):
        """RA86: a local the original keeps in its frame: a host variable
        with its guest address, set once at the top of the function."""
        t = self.u.type_of(d.type)
        if d.init is not None or not t.size or t.kind == "func":
            raise Refuse(f"frame local {d.name}: an initializer or no size")
        if len(self.scopes) != 2 or d.name in self.framed:
            raise Refuse(f"frame local {d.name}: not declared once at the top")
        self.scopes[-1][d.name] = t
        self.framed[d.name] = (d.name, t)
        self.used.add(d.name)
        self.decls.append(("psx_u32", d.name))
        self.records += [f"    {d.name} = psx_frame_record(0x{self.frame[d.name]:08X}u, {t.size}u, {t.align}u);",
                         f"    ra_dbody_frame({d.name}, {t.size}u);"]
        return []

    def stored_v0(self, s):
        """RA86: the statement after the function's last one that gives $v0
        the word it stored: the same place read again."""
        if isinstance(s, c_ast.UnaryOp) and s.op in ("++", "--", "p++", "p--"):
            target = s.expr
        elif isinstance(s, c_ast.Assignment):
            target = s.lvalue
        else:
            raise Refuse('v0 = "stored": the last statement is not a store')
        k, a, t = self.lv(target)
        if k != "mem" or t.size != 4 or not t.is_scalar or ACCESS.search(a):
            raise Refuse('v0 = "stored": not a word at a plain address')
        return [f"    ra_dbody_v0((psx_u32){self.load(a, t)});"]

    def run(self):
        fd = self.fdef.decl.type
        self.ret = self.u.type_of(fd.type)
        if not (self.ret.is_scalar or self.ret.kind == "void"):
            raise Refuse("record return")
        params = []
        for pdecl in (fd.args.params if fd.args else []):
            if isinstance(pdecl, c_ast.EllipsisParam):
                raise Refuse("variadic")
            if isinstance(pdecl, c_ast.Typename):          # (void)
                if self.u.type_of(pdecl.type).kind == "void":
                    continue
                raise Refuse("unnamed parameter")
            pt = self.u.type_of(pdecl.type)
            if pt.kind == "arr":
                pt = ptr(pt.to)
            if not pt.is_scalar:
                raise Refuse("record parameter")
            self.scopes[0][pdecl.name] = pt
            self.hnames[0][pdecl.name] = pdecl.name
            self.used.add(pdecl.name)
            params.append(f"{host(pt)} {pdecl.name}")
        self.flat = any(isinstance(x, c_ast.FuncCall) and not (isinstance(x.name, c_ast.ID) and x.name.name == MEMCPY)
                        for x in walk(self.fdef.body))
        if self.v0 is not None:
            if self.v0 != "stored" or self.ret.kind != "void" or not self.fdef.body.block_items:
                raise Refuse(f"v0 = {self.v0!r}: not a void function's stored word")
        body = self.stmt(self.fdef.body, 0)
        if set(self.frame) != set(self.framed):
            raise Refuse("frame: no local " + ", ".join(sorted(set(self.frame) - set(self.framed))))
        if self.records:
            body = body[:1] + self.records + body[1:]
        if self.decls:
            body = body[:1] + [f"    {t} {n};" for t, n in self.decls] + body[1:]
        rh = host(self.ret)
        name = self.fdef.decl.name
        return [f"{rh} {name}({', '.join(params) or 'void'})"] + body


def translate(path: Path):
    """(text, None) for a translated file, or (None, reason)."""
    if c_parser is None:
        return None, "pycparser is not installed (pip install pycparser)"
    unit, a = path.stem.split("_")[:2]
    addr = int(a, 16)
    name = f"func_{a.upper()}"
    try:
        src = preprocess(path)
        ast = c_parser.CParser().parse(src, str(path))
    except Refuse as e:
        return None, str(e)
    except Exception as e:                      # pycparser's ParseError
        return None, f"parse: {str(e).splitlines()[0][:120]}"
    u = Unit(ast, unit)
    others = [k for k in u.defs if k != name]
    if name not in u.defs:
        return None, f"{name} not defined"
    if others:
        return None, "other functions defined in the file: " + ", ".join(sorted(others))
    try:
        fn = Fn(u, u.defs[name], addr, options(path))
        lines = fn.run()
    except Refuse as e:
        return None, str(e)
    # RA80: the callees, pointers as guest addresses (thunk_gen.py reads
    # these declarations; its thunks take the words as they are)
    protos = [fn.callees[k] for k in sorted(fn.callees) if k != name]
    if fn.framed:
        protos.append("void ra_dbody_frame(unsigned int addr, unsigned int len);   /* RA86 */")
    if fn.v0:
        protos.append("void ra_dbody_v0(unsigned int v);   /* RA86 */")
    rel = path.relative_to(DECOMP.parent).as_posix() if DECOMP.parent in path.parents else path.name
    head = [f"/* {name}: generated by c_port.py (RA79) from {rel}; not a decomp artifact, not",
            " * committed: every guest access through psx_mem.h (site = the function's address). */",
            "#ifdef NON_MATCHING", '#include "psx_mem.h"', ""] + protos + ([""] if protos else [])
    return "\n".join(head + lines + ["#endif /* NON_MATCHING */", ""]), None


def main(argv):
    if len(argv) >= 1 and argv[0] == "write" and len(argv) == 3:
        src = Path(argv[1])
        if not src.is_absolute():
            src = source(src)
        text, why = translate(src)
        if text is None:
            print(f"c_port: {src.name}: {why}", file=sys.stderr)
            return 1
        out = Path(argv[2])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8", newline="\n")
        return 0
    if len(argv) >= 1 and argv[0] == "report":
        files = [Path(f) if Path(f).is_absolute() else source(f) for f in argv[1:]] or \
            sorted(p for u in UNITS for p in (DECOMP / "src" / u).glob(f"{u}_*.c"))
        n, why = 0, {}
        for f in files:
            text, r = translate(f)
            if text is not None:
                n += 1
                print(f"{f.parent.name}/{f.name}: OK")
            else:
                print(f"{f.parent.name}/{f.name}: no - {r}")
                key = re.sub(r"\b(func|D)_[0-9A-F]{8}\b|\b\w+ has no known address", "X", r)
                why[key] = why.get(key, 0) + 1
        print(f"{n} of {len(files)} files translate")
        for k, v in sorted(why.items(), key=lambda kv: -kv[1])[:20]:
            print(f"  {v:4d}  {k}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
