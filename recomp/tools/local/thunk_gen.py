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

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None

RECOMP = Path(__file__).resolve().parents[2]
NATIVE = RECOMP / "src" / "ra" / "native"
DECOMP = Path(os.environ.get("RA_DECOMP_ROOT", "D:/Projects/RED-ASPHALT-PSX-decomp")) / "decomp"
UNITS = {"race": ["race", "main"], "menus": ["menus", "main"], "main": ["main", "race"]}

# ---- C side -----------------------------------------------------------------
FUNC = r"func_([0-9A-F]{8})(_guest)?"
DECL = re.compile(r"(?:^|[;}\n])\s*(?:extern\s+)?([A-Za-z_][\w\s\*]*?)\b" + FUNC + r"\s*\(([^()]*)\)\s*;")
DEFN = re.compile(r"(?:^|\n)\s*([A-Za-z_][\w\s\*]*?)\b" + FUNC + r"\s*\(([^()]*)\)\s*\{")
CALL = re.compile(r"\b" + FUNC + r"\s*\(")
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


class CType:
    def __init__(self, text):
        self.text = " ".join(text.replace("*", " * ").split())
        self.pointer = "*" in self.text
        base = " ".join(w for w in self.text.split() if w not in ("const", "volatile", "*", "extern", "static"))
        self.base = base
        self.void = base == "void" and not self.pointer
        self.signed = base in SIGNED
        self.float = base == "float" and not self.pointer
        self.known = self.pointer or self.void or self.float or base in SIGNED or base in UNSIGNED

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
        if self.signed:
            return f"(uint32_t)(int32_t)({expr})"
        return f"(uint32_t)({expr})"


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
        nm = nonmatching(text)
        self.nm = nm
        full = strip_comments(text)
        self.self_name, self.proto = None, None
        for m in DEFN.finditer(nm):
            if int(m.group(2), 16) == self.addr:
                self.self_name = f"func_{m.group(2)}{m.group(3) or ''}"
                self.proto = Proto(m.group(1), self.self_name, parse_params(m.group(4)))
                break
        decls = {}
        for m in DECL.finditer(full):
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

    def target_of(self, name):
        return int(name[5:13], 16)

    def host_local_args(self):
        """Callee calls that pass a local array of the body (a host object:
        the original passes an address in its own guest frame, which a thunk
        cannot reproduce; psx_frame_record is the decomp's way)."""
        arrays = set(re.findall(r"^\s*(?:const\s+)?(?:unsigned\s+|signed\s+)?\w+\s+(\w+)\s*\[", self.nm, re.M))
        found = []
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
            for a in args:
                base = re.sub(r"^[&(].*?\b", "", a) if a.startswith("(") else a.lstrip("&")
                if re.fullmatch(r"\w+", base) and base in arrays:
                    found.append((name, base))
        return found


# ---- analysis -----------------------------------------------------------------
_programs = {}
_data = []


def data_words():
    """Every `.word` line of the listings naming a function (addresses in data)."""
    if not _data:
        lines = []
        for f in (DECOMP / "asm").rglob("*.s"):
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                if ".word" in line and "func_" in line:
                    lines.append(line)
        _data.append("\n".join(lines))
    return _data[0]



def program(unit):
    if unit not in _programs:
        _programs[unit] = da.Program(DECOMP / "asm", UNITS[unit])
    return _programs[unit]


class Site:
    def __init__(self, k, ins):
        self.k = k
        self.addr = ins[k].addr
        self.ra = ins[k].addr + 8
        self.target = da.branch_target(ins[k])
        self.regs = {}             # reg -> ('carg', j) | ('const', v) | ('lw', a) | ('keep',) | ('unres', why)
        self.live = frozenset()
        self.cmp = set()           # argument registers the checker compares
        self.name = None           # the C callee name


class Analysis:
    def __init__(self, body: Body):
        self.body = body
        self.errors = []
        self.sites = []
        self.frame = 0
        self.v0 = None             # void body: ('keep',) | ('const', v) | ('lw', a)
        self.guards = None
        P = program(body.unit)
        ins = P.funcs.get(body.addr)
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
                body.proto.ret.float or any(p.pointer or p.float or not p.known for p in body.proto.params):
            self.errors.append(f"unsupported signature of {body.self_name}")
            return
        self.ins = ins
        self.guards = (ins[0].word, ins[1].word)
        fl = P.flow(body.addr)
        self.fl = fl
        if fl.unknown:
            self.errors.append("jump through a register (table) in the body")
        if any(i.op == 0 and i.funct == 9 for i in ins):
            self.errors.append("indirect call (jalr) in the body")
        self.frame = da.frame_size(ins)
        ks = da.call_sites(ins)
        self.sites = [Site(k, ins) for k in ks]
        by_k = {s.k: s for s in self.sites}
        graph = da.site_graph(fl, ks)
        self.graph = {(None if a is None else by_k[a]): [by_k[b] for b in sorted(v)] for a, v in graph.items()}
        for st, nxt in self.graph.items():
            seen = {}
            for s in nxt:
                if s.target in seen:
                    where = "the entry" if st is None else f"0x{st.addr:08X}"
                    self.errors.append(f"after {where} the next call to 0x{s.target:08X} may be "
                                       f"0x{seen[s.target]:08X} or 0x{s.addr:08X}")
                seen[s.target] = s.addr
        # callee names and prototypes
        names_by_target = {}
        for name, proto in body.callees.items():
            names_by_target.setdefault(body.target_of(name), []).append(name)
            if proto is None:
                self.errors.append(f"{name}: no prototype found")
            elif proto.params is None or not proto.ret.known or proto.ret.float or \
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
            s.live = P.callee_live(s.target) & da.ALL_ARGS
            if P.word_at(s.target) is None or P.word_at(s.target + 4) is None:
                self.errors.append(f"callee 0x{s.target:08X} is in no listing (no residency guard)")
            elif P.thread_hazard(s.target):
                # RA39: a thread switch in a guest call drops the port's host
                # frame (the HLE scheduler keeps no host stack) and the thread
                # resumes in the original function's code (decomp_asm.py
                # SWITCHING_BIOS). Checks replay callees, so they cannot see it.
                self.errors.append(f"callee 0x{s.target:08X} can switch guest threads or run unknown "
                                   f"code: {P.thread_hazard(s.target)}")
        for name, arr in body.host_local_args():
            self.errors.append(f"{name}: passes the body's local array `{arr}` (a host object)")
        if self.errors:
            return
        self._registers(P)

    def _resolve(self, origins):
        vals = set()
        keep = False
        for kind, k in origins:
            if kind in ("entry", "call"):
                keep = True
                continue
            v = da.def_value(self.ins[k])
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
            nargs = len(proto.params)
            for r in da.TRACKED:
                o = da.at_call(self.fl, s.k, r)
                raw[(s, r)] = o
                if r in da.ARGS and r - 4 < nargs:
                    s.regs[r] = ("carg", r - 4)
                else:
                    s.regs[r] = self._resolve(o)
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
            v = self._resolve(o)
            # $v0 after a call is the callee's result when its prototype
            # returns one; after a void callee it is whatever came before
            if v[0] == "keep" and any(kind == "call" and not trusted[(by_k[k], 2)] and
                                      b.callees[by_k[k].name].ret.void for kind, k in o):
                v = ("unres", "carried from an unresolved call")
            if v[0] == "unres":
                if P.v0_dead_after_calls(b.addr, data_words()):
                    v = ("dead",)
                else:
                    self.errors.append(f"$v0 at the return is not reproducible ({v[1]}) and a caller "
                                       f"may read it")
            self.v0 = v

    @property
    def ok(self):
        return not self.errors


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
        if a.ok:
            for s in a.sites:
                regs = " ".join(f"{da.REG[r]}={fmt_reg(s.regs[r])}" for r in da.ARGS)
                skip = "".join(f" (not compared: {da.REG[r]})" for r in da.ARGS if r not in s.cmp)
                print(f"    0x{s.addr:08X} {s.name}: {regs}{skip}")
            if a.v0:
                print(f"    $v0 at return: {fmt_reg(a.v0)}")
    print(f"{n_ok} of {len(paths)} bodies can be wired")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["report", "write", "check", "accept"])
    ap.add_argument("files", nargs="*")
    args = ap.parse_args(argv)
    if args.cmd == "report":
        paths = [Path(f) for f in args.files] or sorted((DECOMP / "src_nonmatching").glob("*/*.c"))
        paths = [p if p.is_absolute() else DECOMP / "src_nonmatching" / p for p in paths]
        report(paths)
        return 0
    if args.cmd == "accept":
        return accept(args.files)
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
            path = DECOMP / "src_nonmatching" / e["file"]
            if not path.exists() or source_hash(path) != str(e["accepted"]).upper():
                out.append(e["name"])
    return out


def accept(names):
    """Pin the named bodies (their current source) as accepted in the toml."""
    if not names:
        print("accept: name the bodies (see decomp_calls.toml)")
        return 2
    text = CONFIG.read_text(encoding="utf-8")
    by_name = {e["name"]: e for e in load_config() + load_leaves()}
    for n in names:
        e = by_name.get(n)
        if e is None:
            print(f"accept: no body named {n}")
            return 2
        h = source_hash(DECOMP / "src_nonmatching" / e["file"])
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


def emit_body(a: Analysis, entry):
    b = a.body
    t = tag(b)
    body_fn = f"rad_{t}"
    rel = f"decomp/src_nonmatching/{b.path.parent.name}/{b.path.name}"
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
            w(f"    {{ 0x{s.ra:08X}u, 0x{s.target:08X}u, 0x{cmp:X}u, 0x{mask(a.graph[s]):X}ull }},"
              f"  /* {n_(idx[s])} jal 0x{s.addr:08X} */")
        w("};")
        w(f"static const RaDBody s_{t} = {{ s_{t}_sites, {len(a.sites)}u, 0x{mask(a.graph[None]):X}ull }};")
        w("")
        names = []
        for s in a.sites:
            if s.name not in names:
                names.append(s.name)
        for name in names:
            proto = b.callees[name]
            ps = proto.params
            plist = ", ".join(f"{p.c()} p{j}" for j, p in enumerate(ps)) or "void"
            w(f"{proto.ret.c()} {body_fn}_{name}({plist})")
            w("{")
            w("    struct CPUState *cpu = ra_dbody_cpu();")
            w(f"    const int s = ra_dbody_site(0x{b.target_of(name):08X}u);")
            for j, p in enumerate(ps[:4]):
                w(f"    cpu->gpr[{4 + j}] = {p.to_reg(f'p{j}')};")
            for j, p in enumerate(ps[4:], start=4):
                w(f"    ra_dbody_stack_arg(cpu, 0x{0x10 + 4 * (j - 4):X}u, {p.to_reg(f'p{j}')});")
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
            if proto.ret.void:
                w("    (void)ra_dbody_call(s);")
            elif proto.ret.pointer:
                w("    return ra_dbody_host_ptr(ra_dbody_call(s));")
            else:
                w(f"    return ({proto.ret.c()})ra_dbody_call(s);")
            w("}")
            w("")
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
    w("    return 1;")
    w("}")
    w("")
    return out


def n_(n):
    return f"[{n}]"


def renames(a: Analysis):
    b = a.body
    t = tag(b)
    out = [f"{b.self_name}=rad_{t}"]
    for name in b.callees:
        out.append(f"{name}=rad_{t}_{name}")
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


def generate(check):
    entries = load_config()
    results = []
    bad = 0
    for e in entries:
        path = DECOMP / "src_nonmatching" / e["file"]
        b = Body(path)
        a = Analysis(b)
        if not a.ok:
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
    for e, a in results:
        c.extend(emit_body(a, e))
    gen_c = "\n".join(c).rstrip("\n") + "\n"
    # CMake
    m = [HEADER.format(name=GEN_CMAKE.name).replace("/*", "#").replace(" * ", "# ").replace(" */", "#"),
         "set(RA_DECOMP_CALL_SRCS"]
    for e, a in results:
        m.append(f'    "${{RA_DECOMP_ROOT}}/decomp/src_nonmatching/{e["file"]}"')
    m[-1] += ")"
    # RA40: accepted bodies and their source pins, "file|name|hash"; the
    # build leaves a body whose source changed opt-in (RA_DBODY_CHANGED)
    acc = [e for e in leaves if e.get("accepted")] + [e for e, a in results if e.get("accepted")]
    if acc:
        m.append("set(RA_DECOMP_ACCEPTED")
        for e in acc:
            m.append(f'    "{e["file"]}|{e["name"]}|{str(e["accepted"]).upper()}"')
        m[-1] += ")"
    else:
        m.append("set(RA_DECOMP_ACCEPTED)")
    for e, a in results:
        defs = ";".join(renames(a))
        m.append(f'set_source_files_properties("${{RA_DECOMP_ROOT}}/decomp/src_nonmatching/{e["file"]}"')
        m.append(f'    PROPERTIES COMPILE_DEFINITIONS "NON_MATCHING;PSX_MEM_PORT;{defs}")')
    gen_cmake = "\n".join(m) + "\n"
    # ports.def
    pr = []
    for e, a in results:
        b = a.body
        flags = ["RA_PORT_CALLS" if a.sites else "RA_PORT_PURE"]
        if not e.get("accepted"):
            flags.append("RA_PORT_OPT_IN")
        if a.v0 and a.v0[0] == "dead":
            flags.append("RA_PORT_V0_DEAD")
        g0, g1 = a.guards
        pr.append(f'RA_PORT(ra_dbody_{tag(b)}, 0x{b.addr:08X}u, "{b.unit}", "{e["name"]}",')
        pr.append(f'        "decomp/src_nonmatching/{e["file"]}", {int(e.get("credit", 0))}u, '
                  f'{" | ".join(flags)}, 0x{a.frame:X}u,')
        pr.append(f'        0x{g0:08X}u, 0x{g1:08X}u)')
    ports_text = PORTS.read_text(encoding="utf-8")
    new_ports = splice(ports_text, "\n".join(pr) + "\n", PORTS)
    # callees.def
    callees_text = CALLEES.read_text(encoding="utf-8")
    have = existing_callees(callees_text)
    cl, seen = [], set()
    for e, a in results:
        P = program(a.body.unit)
        for s in a.sites:
            unit = P.unit_of.get(s.target, "main")
            sym = f"{unit}_{s.target:08X}"
            if sym in have or sym in seen:
                continue
            seen.add(sym)
            g0, g1 = P.word_at(s.target), P.word_at(s.target + 4)
            cl.append(f"RA_CALLEE({sym}, 0x{s.target:08X}u, 0x{g0:08X}u, 0x{g1:08X}u)"
                      f"  /* called by {e['name']} */")
    new_callees = splice(callees_text, "\n".join(cl) + ("\n" if cl else ""), CALLEES)
    outputs = [(GEN_C, gen_c), (GEN_CMAKE, gen_cmake), (PORTS, new_ports), (CALLEES, new_callees)]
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
