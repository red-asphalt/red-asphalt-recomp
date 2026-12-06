"""decomp_asm.py - read the matching decomp's assembly listings and analyse a
function's calls (RA38, used by thunk_gen.py).

The listings (decomp/asm/<unit>/**/*.s) give every instruction as
`/* offset address word */ mnemonic operands` between `glabel func_X` and
`endlabel func_X`. The word is printed in memory (little-endian) byte order.

  callee_live(target)   argument registers ($a0-$a3) a function reads before
                        writing them, through its own calls (conservative:
                        an indirect call or jump table counts as reading all)
  call sites            the body's `jal`s, their return addresses and the site
                        graph (which site can follow which, by target)
  origins(site, reg)    where a register's value at a call comes from: a
                        definition in the body, or carried unchanged from the
                        entry or from the previous call's return
"""
import re
from pathlib import Path

GLABEL = re.compile(r"^\s*glabel (func_([0-9A-F]{8}))\s*$")
INSN = re.compile(r"^\s*/\* [0-9A-F]+ ([0-9A-F]{8}) ([0-9A-F]{8}) \*/\s+(\S+)[ \t]*(.*)$", re.M)
ENDL = re.compile(r"^\s*endlabel (func_[0-9A-F]{8})")
SYM = re.compile(r"(%lo|%gp_rel)\((D_([0-9A-F]{8}))(?:\s*\+\s*(0x[0-9A-Fa-f]+|\d+))?\)")

ARGS = (4, 5, 6, 7)
ALL_ARGS = frozenset(ARGS)
TRACKED = (2, 4, 5, 6, 7)          # $v0 and the argument registers
ALL_TRACKED = frozenset(TRACKED)
REG = {2: "v0", 4: "a0", 5: "a1", 6: "a2", 7: "a3", 29: "sp", 31: "ra"}


class Insn:
    __slots__ = ("addr", "word", "mn", "ops")

    def __init__(self, addr, word, mn="", ops=""):
        self.addr, self.word, self.mn, self.ops = addr, word, mn, ops

    op = property(lambda s: s.word >> 26)
    rs = property(lambda s: (s.word >> 21) & 31)
    rt = property(lambda s: (s.word >> 16) & 31)
    rd = property(lambda s: (s.word >> 11) & 31)
    funct = property(lambda s: s.word & 63)

    def __repr__(self):
        return f"{self.addr:08X} {self.mn} {self.ops}"


def listing_word(h: str) -> int:
    return int(h[6:8] + h[4:6] + h[2:4] + h[0:2], 16)


def load_unit(asm_root: Path, unit: str):
    """{address: [Insn]} for every function of a unit's listings."""
    funcs = {}
    for f in sorted((asm_root / unit).rglob("*.s")):
        cur = None
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            m = GLABEL.match(line)
            if m:
                a = int(m.group(2), 16)
                cur = None if a in funcs else []
                if cur is not None:
                    funcs[a] = cur
                continue
            if ENDL.match(line):
                cur = None
                continue
            if cur is not None:
                m = INSN.match(line)
                if m:
                    cur.append(Insn(int(m.group(1), 16), listing_word(m.group(2)), m.group(3), m.group(4)))
    return {a: v for a, v in funcs.items() if v}


# ---- register use -----------------------------------------------------------
def uses_defs(i: Insn):
    """(GPRs read, GPRs written) by one MIPS I instruction."""
    op, rs, rt, rd, fn = i.op, i.rs, i.rt, i.rd, i.funct
    if i.word == 0:
        return set(), set()
    if op == 0:
        if fn in (0, 2, 3):
            return {rt}, {rd}
        if fn in (4, 6, 7):
            return {rt, rs}, {rd}
        if fn == 8:
            return {rs}, set()
        if fn == 9:
            return {rs}, {rd}
        if fn in (12, 13):
            return set(), set()
        if fn in (16, 18):
            return set(), {rd}
        if fn in (17, 19):
            return {rs}, set()
        if fn in (24, 25, 26, 27):
            return {rs, rt}, set()
        return {rs, rt}, {rd}
    if op == 1:
        return {rs}, ({31} if rt in (16, 17) else set())
    if op == 2:
        return set(), set()
    if op == 3:
        return set(), {31}
    if op in (4, 5):
        return {rs, rt}, set()
    if op in (6, 7):
        return {rs}, set()
    if 8 <= op <= 14:
        return {rs}, {rt}
    if op == 15:
        return set(), {rt}
    if op in (16, 17, 18, 19):
        if rs in (0, 2):
            return set(), {rt}
        if rs in (4, 6):
            return {rt}, set()
        return set(), set()
    if op in (0x22, 0x26):
        return {rs, rt}, {rt}
    if 0x20 <= op <= 0x26:
        return {rs}, {rt}
    if 0x28 <= op <= 0x2E:
        return {rs, rt}, set()
    if op in (0x32, 0x3A):
        return {rs}, set()
    return set(), set()


def is_cti(i: Insn) -> bool:
    """A branch or jump (the next instruction is its delay slot)."""
    return i.op in (1, 2, 3, 4, 5, 6, 7) or (i.op == 0 and i.funct in (8, 9))


def is_jal(i: Insn) -> bool:
    return i.op == 3


def is_jr_ra(i: Insn) -> bool:
    return i.op == 0 and i.funct == 8 and i.rs == 31


def branch_target(i: Insn):
    if i.op in (1, 4, 5, 6, 7):
        off = i.word & 0xFFFF
        off -= 0x10000 if off & 0x8000 else 0
        return (i.addr + 4 + off * 4) & 0xFFFFFFFF
    if i.op in (2, 3):
        return ((i.addr + 4) & 0xF0000000) | ((i.word & 0x03FFFFFF) << 2)
    return None


def is_uncond(i: Insn) -> bool:
    return i.op == 2 or (i.op == 4 and i.rs == 0 and i.rt == 0)


def frame_size(ins) -> int:
    """The prologue's `addiu $sp, $sp, -N` (0 for a function without one)."""
    for i in ins[:12]:
        if i.op == 9 and i.rs == 29 and i.rt == 29 and i.word & 0x8000:
            return 0x10000 - (i.word & 0xFFFF)
    return 0


class Flow:
    """Control flow of one function. Indices into its instruction list; a
    branch's successor is its delay slot, the slot's successors are the
    branch's destinations. `exits` are indices whose successor is the return.
    A `jal`'s slot continues after the call (index + 2); the call itself is
    noted in `call_after_slot`."""

    def __init__(self, ins):
        self.ins = ins
        n = len(ins)
        idx = {x.addr: k for k, x in enumerate(ins)}
        self.succ = [[] for _ in range(n)]
        self.outside = [None] * n       # a jump out of the function (tail call)
        self.exits = []
        self.unknown = []               # jr through a register: a jump table
        for k, i in enumerate(ins):
            if is_cti(i):
                if k + 1 < n:
                    self.succ[k].append(k + 1)
                continue
            if k > 0 and is_cti(ins[k - 1]):
                b = ins[k - 1]
                if b.op == 0 and b.funct == 8:
                    (self.exits if b.rs == 31 else self.unknown).append(k)
                    continue
                if is_jal(b) or (b.op == 0 and b.funct == 9):
                    if k + 1 < n:
                        self.succ[k].append(k + 1)
                    continue
                t = branch_target(b)
                if t in idx:
                    self.succ[k].append(idx[t])
                else:
                    self.outside[k] = t
                if not is_uncond(b) and k + 1 < n:
                    self.succ[k].append(k + 1)
                continue
            if k + 1 < n:
                self.succ[k].append(k + 1)
        self.preds = [[] for _ in range(n)]
        for k, ss in enumerate(self.succ):
            for s in ss:
                self.preds[s].append(k)

    def call_before(self, k):
        """The jal whose delay slot is k, if any."""
        if k > 0 and is_jal(self.ins[k - 1]):
            return k - 1
        return None


class Program:
    """Every function of the units given (the first holding an address wins:
    list the overlay that shares the address range first)."""

    def __init__(self, asm_root: Path, units):
        self.funcs, self.unit_of, self._live, self._flow = {}, {}, {}, {}
        self._root, self._units = asm_root, list(units)
        for u in units:
            for a, v in load_unit(asm_root, u).items():
                if a not in self.funcs:
                    self.funcs[a] = v
                    self.unit_of[a] = u

    def word_at(self, addr):
        """The instruction word at addr from any listing line of the units
        (also inside library blocks without a glabel per function)."""
        if not hasattr(self, "_words"):
            self._words = {}
            for u in self._units:
                for f in sorted((self._root / u).rglob("*.s")):
                    for m in INSN.finditer(f.read_text(encoding="utf-8", errors="replace")):
                        self._words.setdefault(int(m.group(1), 16), listing_word(m.group(2)))
        return self._words.get(addr)

    def flow(self, a) -> Flow:
        if a not in self._flow:
            self._flow[a] = Flow(self.funcs[a])
        return self._flow[a]

    def callee_live(self, target, _stack=()):
        """Tracked registers ($v0, $a0-$a3) the function reads before
        writing them, through its own calls."""
        if target in self._live:
            return self._live[target]
        if target not in self.funcs:
            return ALL_TRACKED
        if target in _stack:
            return frozenset()          # recursion: what the outer pass finds
        r = self.liveness(target, _stack + (target,))[0]
        self._live[target] = r
        return r

    def liveness(self, a, _stack=None):
        """Tracked registers live before each instruction of function a. A
        call reads what its callee reads and kills nothing (a callee may
        leave a register as it found it)."""
        stack = _stack if _stack is not None else (a,)
        fl = self.flow(a)
        ins = fl.ins
        n = len(ins)
        live = [frozenset()] * n
        exits, unknown = set(fl.exits), set(fl.unknown)
        changed = True
        while changed:
            changed = False
            for k in range(n - 1, -1, -1):
                if k in unknown:
                    out = ALL_TRACKED
                elif k in exits:
                    out = frozenset()
                else:
                    out = frozenset()
                    for s in fl.succ[k]:
                        out |= live[s]
                    if fl.outside[k] is not None:
                        out |= self.callee_live(fl.outside[k], stack)
                    c = fl.call_before(k)
                    if c is not None:
                        out |= self.callee_live(branch_target(ins[c]), stack)
                    if k > 0 and ins[k - 1].op == 0 and ins[k - 1].funct == 9:
                        out |= ALL_TRACKED  # jalr: any callee
                u, d = uses_defs(ins[k])
                v = frozenset((out - d) | (u & ALL_TRACKED))
                if v != live[k]:
                    live[k] = v
                    changed = True
        return live if n else [frozenset()]

    def _raw_body(self, addr, limit=4096):
        """Instructions of a function listed without a glabel (library
        code): from addr to the jr $ra (and its slot) that no earlier branch
        jumps past."""
        out, far = [], addr
        for k in range(limit):
            a = addr + 4 * k
            w = self.word_at(a)
            if w is None:
                return out
            i = Insn(a, w)
            out.append(i)
            if i.op in (1, 4, 5, 6, 7):
                far = max(far, branch_target(i))
            if is_jr_ra(i) and a >= far:
                w2 = self.word_at(a + 4)
                if w2 is not None:
                    out.append(Insn(a + 4, w2))
                return out
        return out

    def raises_exception(self, target, _stack=()):
        """True when the function (or anything it calls) can raise an
        exception on purpose: syscall, rfe or a COP0 register write (a
        critical section, a BIOS call). A `break` is not counted: compilers
        emit it as an error trap (a division check) that a normal run never
        executes. Unknown code (no listing, an indirect call) counts as True."""
        if not hasattr(self, "_exc"):
            self._exc = {}
        if target in self._exc:
            return self._exc[target]
        if target in _stack:
            return False
        ins = self.funcs.get(target) or self._raw_body(target)
        if not ins:
            return True
        r = False
        for i in ins:
            if (i.op == 0 and i.funct == 12) or (i.op == 16 and (i.rs == 4 or i.funct == 0x10)):
                r = True
            elif i.op == 0 and i.funct == 9:
                r = True                      # jalr: any callee
            elif is_jal(i) or (i.op == 2 and branch_target(i) not in {x.addr for x in ins}):
                r = self.raises_exception(branch_target(i), _stack + (target,))
            if r:
                break
        self._exc[target] = r
        return r

    def references(self, target):
        """(callers' jal indices as (function, index), other references):
        every jal to target, and the count of any other instruction naming
        it (a j, an address load)."""
        jals, other = [], 0
        name = f"func_{target:08X}"
        for a, ins in self.funcs.items():
            for k, i in enumerate(ins):
                if is_jal(i) and branch_target(i) == target:
                    jals.append((a, k))
                elif name in i.ops:
                    other += 1
        return jals, other

    def v0_dead_after_calls(self, target, data_text=""):
        """True when no caller can read the function's $v0: every jal to it
        is followed by code that writes $v0 before reading it, and nothing
        else names the function (no tail jump, address load or data word)."""
        jals, other = self.references(target)
        if other or f"func_{target:08X}" in data_text or not jals:
            return False
        for a, k in jals:
            live = self.liveness(a)
            after = live[k + 2] if k + 2 < len(live) else frozenset()
            if 2 in after:
                return False
        return True


# ---- a body's call sites ----------------------------------------------------
def call_sites(ins):
    return [k for k, i in enumerate(ins) if is_jal(i)]


def site_graph(fl: Flow, sites):
    """For the entry (key None) and each site: the sites that can be the next
    call. A site's next calls are searched from after its delay slot."""
    site_set = set(sites)

    def reach(start):
        found, seen, work = set(), set(), [start]
        while work:
            k = work.pop()
            if k in seen or k >= len(fl.ins):
                continue
            seen.add(k)
            if k in site_set:
                found.add(k)
                continue
            work.extend(fl.succ[k])
        return found

    g = {None: reach(0)}
    for s in sites:
        g[s] = reach(s + 2)
    return g


def def_value(i: Insn):
    """A value a thunk can replay for i's definition: ('const', v),
    ('lw', address) or None."""
    op = i.op
    if op == 13 and i.rs == 0:
        return ("const", i.word & 0xFFFF)
    if op == 9 and i.rs == 0:
        v = i.word & 0xFFFF
        return ("const", (v - 0x10000) & 0xFFFFFFFF if v & 0x8000 else v)
    if op == 15:
        return ("const", (i.word & 0xFFFF) << 16)
    if op == 0 and i.funct in (0x21, 0x25) and i.rs == 0 and i.rt == 0:
        return ("const", 0)
    m = SYM.search(i.ops)
    if m:
        off = int(m.group(4), 0) if m.group(4) else 0
        a = (int(m.group(3), 16) + off) & 0xFFFFFFFF
        if op == 0x23:
            return ("lw", a)
        if op == 9 and m.group(1) == "%lo":
            return ("const", a)
    return None


def origins(fl: Flow, at, r):
    """Where r's value comes from just before index `at` runs: a set of
    ('def', k), ('entry', None) and ('call', jal index). Searching backward
    from `at`, a definition ends a path; crossing a call's return ends it as
    ('call', jal) unless the call's delay slot defines r."""
    out, seen, work = set(), set(), [at]
    while work:
        k = work.pop()
        if k == 0:
            out.add(("entry", None))
        for p in fl.preds[k]:
            if p in seen:
                continue
            seen.add(p)
            c = fl.call_before(p)
            if c is not None and p + 1 == k:
                # p is a jal's delay slot and k follows the call: the slot
                # (even one defining r) ran before the callee, which may have
                # changed r, so r is what the call left
                out.add(("call", c))
                continue
            _, d = uses_defs(fl.ins[p])
            if r in d:
                out.add(("def", p))
                continue
            work.append(p)
    return out


def at_call(fl: Flow, site, r):
    """r's origins at the call made by the jal at index `site` (its delay
    slot runs first)."""
    _, d = uses_defs(fl.ins[site + 1])
    if r in d:
        return {("def", site + 1)}
    return origins(fl, site, r)


def at_return(fl: Flow, r):
    """r's origins where the function returns (after each jr $ra's slot)."""
    out = set()
    for e in fl.exits:
        _, d = uses_defs(fl.ins[e])
        if r in d:
            out.add(("def", e))
        else:
            out |= origins(fl, e, r)
    return out
