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
# RA46: printf (main 0x80028B60, the SDK's; main.h) is variadic, so its own
# listing reads $a1-$a3 for every caller. A call whose format is a constant
# string reads $a0 and one argument register per conversion instead.
PRINTF = frozenset({0x80028B60})
ASCIZ = re.compile(r'/\*\s*[0-9A-F]+ ([0-9A-F]{8}) \*/\s*\.asciz\s+"((?:[^"\\]|\\.)*)"')


# RA46: the BIOS functions the game's stubs call (`addiu $t2, $zero, 0xA0 /
# 0xB0 / 0xC0; jr $t2; addiu $t1, $zero, n`) and how many argument
# registers each reads, from the psx-spx BIOS function summary. A stub reads
# exactly those; one not listed here still counts as reading all four.
BIOS_ARGS = {
    (0xA0, 0x44): 0, (0xA0, 0x49): 1, (0xA0, 0x70): 0, (0xA0, 0x72): 0,
    (0xA0, 0x9D): 1, (0xA0, 0xAB): 1, (0xA0, 0xAC): 1,
    (0xB0, 0x07): 2, (0xB0, 0x08): 4, (0xB0, 0x09): 1, (0xB0, 0x0A): 1,
    (0xB0, 0x0B): 1, (0xB0, 0x0C): 1, (0xB0, 0x0D): 1, (0xB0, 0x0E): 3,
    (0xB0, 0x10): 1, (0xB0, 0x12): 4, (0xB0, 0x13): 0, (0xB0, 0x14): 0,
    (0xB0, 0x16): 0, (0xB0, 0x17): 0, (0xB0, 0x18): 0, (0xB0, 0x19): 1,
    (0xB0, 0x32): 2, (0xB0, 0x34): 3, (0xB0, 0x35): 3, (0xB0, 0x36): 1,
    (0xB0, 0x41): 1, (0xB0, 0x42): 2, (0xB0, 0x43): 1, (0xB0, 0x45): 1,
    (0xB0, 0x47): 1, (0xB0, 0x48): 1, (0xB0, 0x4A): 1, (0xB0, 0x4B): 0,
    (0xB0, 0x4C): 0, (0xB0, 0x4E): 3, (0xB0, 0x4F): 3, (0xB0, 0x50): 0,
    (0xB0, 0x5B): 1, (0xC0, 0x02): 2, (0xC0, 0x03): 2, (0xC0, 0x0A): 2,
}


# RA49: calls through a pointer whose targets a structure field fixes. The
# Stream `wait` method (+0x14; main.h struct Stream) is set only by main
# 0x80025AC8 (src/main/main_80025AC8.c), to one of these two; their
# addresses appear nowhere else in the listings (jalr_targets checks that).
FIELD_TARGETS = {0x80025BB8: ((0x80025C48, 0x80025D00), 0x80025AC8)}
# RA49: BIOS functions that take a value, not an address: a pointer passed to
# one is not written through. A0:49 is GPU_cw (ResetGraph 0x80033A08 sends
# the low bits of the libgpu table pointer as a GPU command).
VALUE_BIOS = frozenset({(0xA0, 0x49)})
# RA50: queues of (function, argument, argument, parameters) records that a
# library fills and calls through: base -> (record size, records, parameter
# offset, enqueue function, clear function). The libgpu command queue
# (64 records of 0x60 bytes) is filled only by its enqueue function 0x80035F84
# (the driver table's entry +8), which copies its third argument's count of
# parameter bytes to +0xC, and cleared by the byte fill 0x80036A70 in the
# reset 0x80036550. queue_values checks each of these against the listings;
# one assumption is not checked: a store that names a later field of the
# records (D_80099BD4, D_80099BD8) indexes whole records.
QUEUES = {0x80099BD0: (0x60, 0x40, 0xC, 0x80035F84, 0x80036A70)}
SAVED = frozenset({16, 17, 18, 19, 20, 21, 22, 23, 30})
CALLER_SAVED = frozenset({1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 24, 25})
STORES = (0x28, 0x29, 0x2A, 0x2B, 0x2E)


def format_args(s: str) -> int:
    """Arguments a printf format string consumes (a `*` width or precision
    counts as one)."""
    n, k = 0, 0
    while k < len(s):
        if s[k] != "%":
            k += 1
            continue
        k += 1
        if k < len(s) and s[k] == "%":
            k += 1
            continue
        while k < len(s) and s[k] in "-+ #0123456789.*hlL":
            n += s[k] == "*"
            k += 1
        n += 1
        k += 1
    return n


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
        self._writes = {}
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

    # ---- RA49: calls through a pointer ------------------------------------
    def insns(self):
        """Every listed instruction of the units (also library blocks
        without a glabel per function), by address."""
        if not hasattr(self, "_insns"):
            self._insns = {}
            for u in self._units:
                for f in sorted((self._root / u).rglob("*.s")):
                    for m in INSN.finditer(f.read_text(encoding="utf-8", errors="replace")):
                        if m.group(3).startswith("."):
                            continue
                        a = int(m.group(1), 16)
                        if a not in self._insns:
                            self._insns[a] = Insn(a, listing_word(m.group(2)), m.group(3), m.group(4))
        return self._insns

    def func_start(self, a):
        """The start of the function holding address a: its glabel, or in
        library code the instruction after the previous `jr $ra` and slot."""
        best = max((f for f in self.funcs if f <= a and self.funcs[f][-1].addr >= a), default=None)
        if best is not None:
            return best
        x = a
        while x - 8 in self.insns() and not is_jr_ra(self.insns()[x - 8]):
            x -= 4
        return x

    def reachable(self, a):
        """False only when the code at a is shown dead: from the start of its
        piece (after the previous `jr $ra` and slot, or its glabel) nothing
        names, calls, jumps or branches into it, no jump table lists a label
        in it, and the code before it cannot run into it."""
        ins = self.insns()
        s = a
        while s - 4 in ins and s not in self.funcs and not (s - 8 in ins and is_jr_ra(ins[s - 8])):
            s -= 4
        if not (s - 8 in ins and is_jr_ra(ins[s - 8])) or self.referenced(s):
            return True
        self._scan()
        for i in ins.values():
            if is_cti(i) and not (s <= i.addr <= a) and i.op not in (0,):
                if s <= (branch_target(i) or 0) <= a:
                    return True
        return any(s <= x <= a for x in self._labels)

    def _scan(self):
        """Calls and jumps by target; functions and data named other than by
        a jal or j (an address load, a data .word): those escape."""
        if not hasattr(self, "_jumped"):
            self._jumped, self._named, self._taken, self._held = set(), set(), {}, {}
            self._labels, self._dlabels = set(), set()
            for i in self.insns().values():
                if i.op in (2, 3):
                    self._jumped.add(branch_target(i))
                    continue
                for m in re.finditer(r"(?:func|D)_([0-9A-F]{8})", i.ops):
                    if i.op == 9 or not m.group(0).startswith("D_"):
                        self._named.add(int(m.group(1), 16))
                        self._taken.setdefault(int(m.group(1), 16), []).append(i)
            for u in self._units:
                for f in sorted((self._root / u).rglob("*.s")):
                    text = f.read_text(encoding="utf-8", errors="replace")
                    self._dlabels.update(int(x, 16) for x in re.findall(r"^\s*dlabel D_([0-9A-F]{8})", text, re.M))
                    self._labels.update(int(x, 16) for x in re.findall(r"\.word\s+\.L([0-9A-F]{8})", text))
                    for m in re.finditer(r"/\*\s*[0-9A-F]+ ([0-9A-F]{8}) [0-9A-F]{8} \*/\s*\.word\s+(?:func|D)_([0-9A-F]{8})",
                                         text):
                        self._named.add(int(m.group(2), 16))
                        self._held.setdefault(int(m.group(2), 16), set()).add(int(m.group(1), 16))

    def referenced(self, a):
        """True when anything in the listings can reach function a: a jal,
        a jump or an address load naming it, or a data word holding it."""
        self._scan()
        return a in self._jumped or a in self._named

    def escapes(self, a):
        """True when the address of function or variable a is taken: loaded
        as an address (not a load or store of it) or held in a data word."""
        self._scan()
        return a in self._named

    def only_printed(self, a, holder):
        """True when variable a's address is held only by the data word at
        holder and otherwise taken only in code, each time by an addiu whose
        register goes straight into a printf call (printf reads its
        arguments)."""
        self._scan()
        if self._held.get(a, set()) - {holder}:
            return False
        sites = self._taken.get(a, [])
        for s in sites:
            if s.op != 9 or s.rt not in ARGS:
                return False
            x = s.addr + 4
            while True:
                i = self.insns().get(x)
                if i is None:
                    return False
                if is_cti(i):
                    sl = self.insns().get(x + 4)
                    if not (is_jal(i) and branch_target(i) in PRINTF) or sl is None \
                            or s.rt in uses_defs(sl)[0] | uses_defs(sl)[1]:
                        return False
                    break
                u, d = uses_defs(i)
                if s.rt in u or s.rt in d:
                    return False
                x += 4
        return True

    def _stores_naming(self, g):
        """Stores whose address operand names D_<g> (any offset), in code
        something can reach."""
        out = []
        for i in self.insns().values():
            if i.op in STORES:
                m = SYM.search(i.ops)
                if m and int(m.group(3), 16) == g and self.reachable(i.addr):
                    out.append(i)
        return out

    def _code_const(self, i):
        """The code address an addiu loads (%lo of a func_ or of a D_ label
        that names listed code), else None."""
        m = re.search(r"%lo\((?:func|D)_([0-9A-F]{8})\)", i.ops)
        if i.op != 9 or not m:
            return None
        a = int(m.group(1), 16)
        return a if a in self.insns() else None

    def _value_at(self, a, k, r, depth):
        """The function addresses register r can hold at index k of the
        function at a (before k runs): an address load of a function, or an
        argument passed by every caller; None when not shown."""
        fl = self.flow(a)
        vals = set()
        todo, done = [(k, r)], set()
        found = []
        while todo:                     # through copies and saved registers
            kk, rr = todo.pop()
            if (kk, rr) in done:
                continue
            done.add((kk, rr))
            for kind, x in origins(fl, kk, rr):
                i = fl.ins[x] if kind != "entry" else None
                if kind == "def" and i.op == 0 and i.funct in (0x21, 0x25) and 0 in (i.rs, i.rt):
                    src = i.rs or i.rt
                    if src == 0:
                        found.append(("zero", None, rr))
                    else:
                        todo.append((x, src))
                elif kind == "call" and rr in SAVED:
                    todo.append((x, rr))    # a callee keeps a saved register
                else:
                    found.append((kind, x, rr))
        for kind, x, r in found:
            if kind == "zero":
                continue                # a null pointer: no call made
            if kind == "def":
                v = self._code_const(fl.ins[x])
                if v is None and fl.ins[x].op == 0x23 and not SYM.search(fl.ins[x].ops):
                    tv = self._table_entry(fl, x)   # an entry of a table (RA50)
                    if tv is None:
                        return None
                    vals |= {w for w in tv if w}
                    continue
                if v is None:
                    return None
                vals.add(v)
            elif kind == "entry" and r in ARGS and depth > 0:
                callers = [i for i in self.insns().values() if is_jal(i) and branch_target(i) == a]
                sites = []
                if self.escapes(a):
                    sites = self.jalr_callers(a)   # only through tables (RA50)
                    if sites is None:
                        return None
                if not callers and not sites:
                    return None
                for fl2, j2 in sites:
                    v = self._value_after(fl2.ins[0].addr, fl2, j2 + 1, r, depth - 1)
                    if v is None:
                        return None
                    vals |= v
                for c in callers:
                    f = self.func_start(c.addr)
                    try:
                        cfl = self.flow(f)
                    except KeyError:
                        return None
                    kc = next((j for j, x2 in enumerate(cfl.ins) if x2.addr == c.addr), None)
                    if kc is None or kc + 1 >= len(cfl.ins):
                        return None
                    v = self._value_after(f, cfl, kc + 1, r, depth - 1)
                    if v is None:
                        return None
                    vals |= v
            elif kind == "call" and r == 2 and depth > 0:
                tgt = branch_target(fl.ins[x])
                if tgt is None or not self.known(tgt):
                    return None
                tfl = self.flow(tgt)
                seen, work = {0}, [0]           # exits reached from the entry
                while work:
                    for s in tfl.succ[work.pop()]:
                        if s not in seen:
                            seen.add(s)
                            work.append(s)
                if tfl.unknown or any(tfl.outside[x] is not None for x in seen):
                    return None
                for e in (x for x in tfl.exits if x in seen):   # `jr $ra` slots
                    v = self._value_after(tgt, tfl, e, 2, depth - 1)
                    if v is None:
                        return None
                    vals |= v
            else:
                return None
        return vals

    def _value_after(self, a, fl, k, r, depth):
        """_value_at just after index k runs (k a delay slot)."""
        i = fl.ins[k]
        if r not in uses_defs(i)[1]:
            return self._value_at(a, k, r, depth)
        if i.op == 0 and i.funct in (0x21, 0x25) and 0 in (i.rs, i.rt):
            src = i.rs or i.rt
            return set() if src == 0 else self._value_at(a, k, src, depth)
        v = self._code_const(i)
        return {v} if v is not None else None

    def pointer_values(self, g):
        """The functions a pointer variable D_<g> can hold: its data word and
        every value stored to it by code something can reach; None when a
        stored value is not shown."""
        if not hasattr(self, "_pv"):
            self._pv = {}
        if g in self._pv:
            return self._pv[g]
        self._pv[g] = None
        if self.escapes(g):
            return None
        init = self.word_at(g)
        vals = {init} if init else set()
        for s in self._stores_naming(g):
            if s.op != 0x2B or SYM.search(s.ops).group(4):
                return None
            f = self.func_start(s.addr)
            try:
                fl = self.flow(f)
            except KeyError:
                return None
            k = next(j for j, x in enumerate(fl.ins) if x.addr == s.addr)
            v = self._value_at(f, k, s.rt, 1)
            if v is None:
                return None
            vals |= v
        self._pv[g] = vals
        return vals

    def jalr_targets(self, fl: Flow, j):
        """RA49: the functions the jalr at index j can call, or None. A
        field model (FIELD_TARGETS, its target addresses named only by its
        setter); a pointer variable (pointer_values); or an entry of a table
        a pointer variable points to (table_values)."""
        i = fl.ins[j]
        if i.addr in FIELD_TARGETS:
            ts, setter = FIELD_TARGETS[i.addr]
            for t in ts:
                for x in self.insns().values():
                    if f"func_{t:08X}" in x.ops and self.func_start(x.addr) != setter:
                        return None
            return frozenset(ts)
        o = origins(fl, j, i.rs)
        kind, k = next(iter(o)) if len(o) == 1 else (None, None)
        d = fl.ins[k] if kind == "def" else None
        m = SYM.search(d.ops) if d is not None and d.op == 0x23 else None
        if m and _plain_load(fl, k):
            g = int(m.group(3), 16) + (int(m.group(4), 0) if m.group(4) else 0)
            vs = self.pointer_values(g)
        elif m:
            # D_x indexed by a register: a queue's function field (RA50)
            g = int(m.group(3), 16)
            vs = self.queue_values(g) if g in QUEUES and not m.group(4) else None
        elif d is not None and d.op == 0x23:
            vs = self._table_entry(fl, k)
        else:
            # a value the function was given or made (RA50)
            vs = self._value_at(fl.ins[0].addr, j, i.rs, 2)
        if not vs or not all(self.known(t) for t in vs):
            return None
        return frozenset(vs)

    def _table_entry(self, fl, k):
        """The words the load at index k can read when it reads an entry of
        a table behind a pointer variable (table_values), else None."""
        d = fl.ins[k]
        off = d.word & 0xFFFF
        off -= 0x10000 if off & 0x8000 else 0
        ob = origins(fl, k, d.rs)
        if len(ob) != 1:
            return None
        kb, kk = next(iter(ob))
        b = fl.ins[kk] if kb == "def" else None
        mb = SYM.search(b.ops) if b is not None and b.op == 0x23 else None
        if not mb or mb.group(4) or not _plain_load(fl, kk):
            return None
        tv = self.table_values(int(mb.group(3), 16))
        return tv.get(off) if tv else None

    def jalr_callers(self, a):
        """RA50: the jalr sites (flow, index) that can call function a when
        its address is held only in entries of tables behind pointer
        variables (table_values) and every load of such an entry goes
        straight to a jalr; None otherwise."""
        self._scan()
        holders = self._held.get(a, set())
        if self._taken.get(a) or not holders:
            return None
        sites = []
        for h in holders:
            t = max((x for x in self._dlabels if x <= h), default=None)
            gs = self._held.get(t, set()) if t is not None else set()
            if len(gs) != 1:
                return None
            g = next(iter(gs))
            tv = self.table_values(g)
            if tv is None or (h - t) not in tv:
                return None
            for fl, k, off, rt in self._tl.get(g, []):
                if off != h - t:
                    continue
                for j in range(len(fl.ins)):
                    if j == k or rt not in uses_defs(fl.ins[j])[0] or ("def", k) not in origins(fl, j, rt):
                        continue
                    i = fl.ins[j]
                    if not (i.op == 0 and i.funct == 9 and i.rs == rt):
                        return None     # the entry used other than as a call
                    sites.append((fl, j))
        return sites

    def _ints_at(self, fl, k, r):
        """The constants r can hold just before index k (set by addiu / ori
        from $zero, or a copy of $zero), else None."""
        out = set()
        for kind, x in origins(fl, k, r):
            v = _int_const(fl.ins[x]) if kind == "def" else None
            if v is None:
                return None
            out.add(v)
        return out

    def _ints_after(self, fl, k, r):
        """_ints_at just after index k runs (k a delay slot)."""
        i = fl.ins[k]
        if r not in uses_defs(i)[1]:
            return self._ints_at(fl, k, r)
        v = _int_const(i)
        return {v} if v is not None else None

    def queue_values(self, g):
        """RA50: the functions the records of queue D_<g> (QUEUES) can hold:
        what its enqueue function is given as its first argument. Checked:
        every store naming the function field is in the enqueue function;
        no store names a field at a record's start; the queue's address is
        taken only by the enqueue function (the parameter area) and by one
        clear call that fills it with zero (no function: never called);
        nothing in the data holds an address in it; and every call of the
        enqueue function passes a constant parameter size that fits."""
        if not hasattr(self, "_qv"):
            self._qv = {}
        if g in self._qv:
            return self._qv[g]
        self._qv[g] = None
        size, count, poff, enq, clear = QUEUES[g]
        end = g + size * count
        self._scan()
        if any(g <= x < end for x in self._held):
            return None
        vals = set()
        for i in self.insns().values():
            m = SYM.search(i.ops) if i.op in STORES else None
            if not m or not self.reachable(i.addr):
                continue
            x = int(m.group(3), 16) + (int(m.group(4), 0) if m.group(4) else 0)
            if not g <= x < end:
                continue
            if x != g:
                if (x - g) % size == 0:
                    return None
                continue
            f = self.func_start(i.addr)
            if f != enq or i.op != 0x2B:
                return None
            fl = self.flow(f)
            k = next(j for j, y in enumerate(fl.ins) if y.addr == i.addr)
            v = self._value_at(f, k, i.rt, 2)
            if v is None:
                return None
            vals |= v
        for x, sites in self._taken.items():
            if not g <= x < end:
                continue
            for s in sites:
                f = self.func_start(s.addr)
                if f == enq:
                    continue
                if x != g or not self._clears(f, s, clear):
                    return None
        calls = []
        for i in self.insns().values():
            if is_jal(i) and branch_target(i) == enq:
                fl = self.flow(self.func_start(i.addr))
                calls.append((fl, next(j for j, y in enumerate(fl.ins) if y.addr == i.addr)))
        if self.escapes(enq):
            jc = self.jalr_callers(enq)
            if jc is None:
                return None
            calls += jc
        if not calls:
            return None
        for fl, j in calls:
            n = self._ints_after(fl, j + 1, 6)
            if n is None or any(not 0 <= v <= size - poff for v in n):
                return None
        self._qv[g] = vals
        return vals

    def _clears(self, f, s, clear):
        """True when the address load s in function f goes straight into a
        call of clear (a fill) whose second argument is zero."""
        fl = self.flow(f)
        k = next(j for j, y in enumerate(fl.ins) if y.addr == s.addr)
        for j in range(k + 1, len(fl.ins)):
            i = fl.ins[j]
            if is_cti(i):
                if not (is_jal(i) and branch_target(i) == clear):
                    return False
                return (s.rt == 4 and at_call(fl, j, 4) == {("def", k)}
                        and self._ints_after(fl, j + 1, 5) == {0})
            if s.rt in uses_defs(i)[0] | uses_defs(i)[1]:
                return False
        return False

    def table_values(self, g):
        """RA49: the table a pointer variable D_<g> points to, as offset ->
        set of words it can hold (None for an offset whose stored value is
        not shown); None when that cannot be shown. The variable is never
        stored to or its address taken; the table is named nowhere else but
        as printf arguments; and every load of the variable is followed
        through its function: the loaded pointer is used as the base of
        loads and of stores whose values are shown, or passed to a BIOS
        function that takes a value (VALUE_BIOS), nothing else."""
        if not hasattr(self, "_tv"):
            self._tv = {}
        if g in self._tv:
            return self._tv[g]
        self._tv[g] = None
        table = self.word_at(g)
        if (not table or self._stores_naming(g) or self.escapes(g)
                or self._stores_naming(table) or not self.only_printed(table, g)):
            return None
        stored, deferred, tloads = {}, [], []
        loads = {}
        for i in self.insns().values():
            m = SYM.search(i.ops) if i.op == 0x23 else None
            if m and int(m.group(3), 16) == g and self.reachable(i.addr):
                if m.group(4):
                    return None
                loads.setdefault(self.func_start(i.addr), set()).add(i.addr)
        for f, addrs in loads.items():
            try:
                fl = self.flow(f)
            except KeyError:
                return None
            r = self._follow_pointer(f, fl, addrs, stored, deferred, tloads)
            if r is None:
                return None
        out = {}
        self._scan()
        end = min((x for x in self._dlabels if x > table), default=table)
        for x in range(0, end - table, 4):
            w = self.word_at(table + x)
            if w is None:
                break
            out[x] = {w} if w else set()
        for x, v in stored.items():
            if x not in out:
                return None             # a store outside the table
            out[x] = None if v is None or out.get(x, set()) is None else out.get(x, set()) | v
        self._tv[g] = out
        if not hasattr(self, "_tl"):
            self._tl = {}
        self._tl[g] = tloads
        for dfl, j, args in deferred:
            i = dfl.ins[j]
            ts = self.jalr_targets(dfl, j) if not is_jal(i) else {branch_target(i)}
            if not ts or any(not self.known(x) or self.callee_live(x) & args for x in ts):
                self._tv[g] = None
                return None
        return out

    def _follow_pointer(self, f, fl, addrs, stored, deferred, tloads=None):
        """Forward through function f from the loads at addrs: registers
        holding the pointer exactly (`exact`) or a value made from it
        (`taint`). Stores through an exact base add their values to stored;
        anything else the pointer reaches returns None."""
        ins = fl.ins
        n = len(ins)
        idx = {x.addr: k for k, x in enumerate(ins)}
        if any(a not in idx for a in addrs):
            return None
        seeds = {idx[a] for a in addrs}
        state = [None] * n              # (exact, taint) before k
        state[0] = (frozenset(), frozenset())
        for s in seeds:
            if state[s] is None:
                state[s] = (frozenset(), frozenset())
        changed = True
        while changed:
            changed = False
            for k in range(n):
                if state[k] is None:
                    continue
                ex, ta = state[k]
                i = ins[k]
                u, d = uses_defs(i)
                if k in seeds:
                    ex2, ta2 = ex - d | {i.rt}, ta - d | {i.rt}
                elif i.op in STORES:
                    if i.rt in ta:
                        return None     # the pointer itself stored
                    if i.rs in ta:
                        if i.rs not in ex:
                            return None
                        off = i.word & 0xFFFF
                        off -= 0x10000 if off & 0x8000 else 0
                        v = self._value_at(f, k, i.rt, 1) if i.op == 0x2B else None
                        if v is None:
                            stored[off] = None
                        elif stored.get(off, set()) is not None:
                            stored[off] = stored.get(off, set()) | v
                    ex2, ta2 = ex, ta
                elif i.op in (0x20, 0x21, 0x23, 0x24, 0x25, 0x22, 0x26) and i.rs in ta and i.rs not in ex:
                    return None         # a load through a pointer made from it
                elif i.op == 0x23 and i.rs in ex and k not in seeds:
                    off = i.word & 0xFFFF
                    off -= 0x10000 if off & 0x8000 else 0
                    if tloads is not None and (fl, k, off, i.rt) not in tloads:
                        tloads.append((fl, k, off, i.rt))
                    ex2, ta2 = ex - d, ta - d
                elif u & ta and not (i.op in (0x20, 0x21, 0x23, 0x24, 0x25, 0x22, 0x26)):
                    mv = i.op == 0 and i.funct in (0x21, 0x25) and (i.rs == 0 or i.rt == 0)
                    ex2 = (ex - d) | (d if mv and (u & ex) else frozenset())
                    ta2 = ta | d
                else:
                    ex2, ta2 = ex - d, ta - d
                c = fl.call_before(k)
                jr = k > 0 and ins[k - 1].op == 0 and ins[k - 1].funct in (8, 9)
                if c is not None or (jr and ins[k - 1].funct == 9):
                    args = ta2 & ALL_ARGS
                    if args:
                        # the callee must not read the pointer: a BIOS
                        # function taking a value, or one that does not read
                        # that register (checked once the table is known)
                        tgt = branch_target(ins[c]) if c is not None else None
                        if tgt is None or self.bios_stub(tgt) not in VALUE_BIOS or args - {4}:
                            deferred.append((fl, k - 1, args))
                    ex2, ta2 = ex2 - CALLER_SAVED, ta2 - CALLER_SAVED
                if (k in fl.exits or fl.outside[k] is not None) and 2 in ta2:
                    return None         # returned to the caller
                if fl.outside[k] is not None and ta2 & ALL_ARGS:
                    return None         # passed on by a tail call
                if k in fl.unknown and ta2:
                    return None
                for s in fl.succ[k]:
                    old = state[s]
                    new = (ex2, ta2) if old is None else (old[0] & ex2, old[1] | ta2)
                    if new != old:
                        state[s] = new
                        changed = True
        return True

    def jalr_reads(self, fl: Flow, j, stack=()):
        """What the jalr at index j reads (ALL_TRACKED when its targets
        are not known), with the printf model for a constant format."""
        ts = self.jalr_targets(fl, j)
        if not ts:
            return ALL_TRACKED
        r = frozenset()
        for t in ts:
            x = self.callee_live(t, stack)
            if t in PRINTF:
                a = self.a0_const(fl, j)
                s = self.string_at(a) if a is not None else None
                if s is not None:
                    x = x & frozenset((4,) + ARGS[1:1 + format_args(s)])
            r |= x
        return r

    def jalr_writes(self, fl: Flow, j, stack=()):
        """What the jalr at index j writes on every path (callee_writes of
        each target; nothing when its targets are not known)."""
        ts = self.jalr_targets(fl, j)
        if not ts:
            return frozenset()
        return frozenset.intersection(*(self.callee_writes(t, stack) for t in ts))

    def string_at(self, addr):
        """The `.asciz` string listed at addr in the units' data, or None."""
        if not hasattr(self, "_strings"):
            self._strings = {}
            for u in self._units:
                for f in sorted((self._root / u).rglob("*.s")):
                    for m in ASCIZ.finditer(f.read_text(encoding="utf-8", errors="replace")):
                        self._strings.setdefault(int(m.group(1), 16), m.group(2))
        return self._strings.get(addr)

    @staticmethod
    def a0_const(fl: Flow, c):
        """The constant $a0 holds at the jal at index c: set by a lui /
        addiu (or ori) pair in its delay slot or the straight-line code
        before it; None when that is not shown."""
        ins = fl.ins
        seq = [c + 1] if c + 1 < len(ins) else []
        j = c
        while j > 0 and len(seq) < 12 and fl.preds[j] == [j - 1] and not is_cti(ins[j - 1]):
            j -= 1
            seq.append(j)
        lo = None
        for k in seq:
            i = ins[k]
            if 4 not in uses_defs(i)[1]:
                continue
            if lo is None and i.op in (9, 13) and i.rs == 4 and i.rt == 4:
                v = i.word & 0xFFFF
                lo = (v - 0x10000 if (i.op == 9 and v & 0x8000) else v)
                continue
            if lo is not None and i.op == 15 and i.rt == 4:
                return (((i.word & 0xFFFF) << 16) + lo) & 0xFFFFFFFF
            return None
        return None

    def call_reads(self, fl: Flow, c, stack=()):
        """Tracked registers the call at index c reads: its callee's live-in
        set, narrowed for printf with a constant format (RA46)."""
        t = branch_target(fl.ins[c])
        r = self.callee_live(t, stack)
        if t in PRINTF:
            a = self.a0_const(fl, c)
            s = self.string_at(a) if a is not None else None
            if s is not None:
                r = r & frozenset((4,) + ARGS[1:1 + format_args(s)])
        return r

    def flow(self, a) -> Flow:
        if a not in self._flow:
            self._flow[a] = Flow(self.funcs[a] if a in self.funcs else self._raw_listing(a))
        return self._flow[a]

    def _raw_listing(self, a):
        """Library code without a glabel (_raw_body), when it ends in a
        `jr $ra`; KeyError otherwise (nothing can be said about it)."""
        raw = self._raw_body(a)
        if len(raw) < 2 or not is_jr_ra(raw[-2]):
            raise KeyError(a)
        return raw

    def known(self, a):
        """A function the analyses can follow: listed, or library code
        whose end is found."""
        if a in self.funcs or a in self._flow:
            return True
        try:
            self.flow(a)
            return True
        except KeyError:
            return False

    def bios_stub(self, a):
        """(vector, function) when a is a BIOS call stub, else None."""
        w0, w1, w2 = self.word_at(a), self.word_at(a + 4), self.word_at(a + 8)
        if (w0 is not None and (w0 & 0xFFFF0000) == 0x240A0000 and (w0 & 0xFFFF) in (0xA0, 0xB0, 0xC0)
                and w1 == 0x01400008 and w2 is not None and (w2 & 0xFFFF0000) == 0x24090000):
            return (w0 & 0xFFFF, w2 & 0xFFFF)
        return None

    def callee_live(self, target, _stack=()):
        """Tracked registers ($v0, $a0-$a3) the function reads before
        writing them, through its own calls. A BIOS stub reads the argument
        registers of its function (BIOS_ARGS; RA46)."""
        if target in self._live:
            return self._live[target]
        stub = self.bios_stub(target)
        if stub in BIOS_ARGS:
            self._live[target] = frozenset(ARGS[:BIOS_ARGS[stub]])
            return self._live[target]
        if not self.known(target):
            return ALL_TRACKED
        if target in _stack:
            return frozenset()          # recursion: what the outer pass finds
        r = self.liveness(target, _stack + (target,))[0]
        self._live[target] = r
        return r

    def callee_writes(self, target, _stack=()):
        """Tracked registers the function writes on every path from its entry
        to its return, through its own calls (a forward must-analysis). Empty
        when that cannot be shown: recursion, a jump through a register other
        than $ra (a jump table, a BIOS vector), library code without a glabel
        whose end (_raw_body) is not a `jr $ra`."""
        if target in self._writes:
            return self._writes[target]
        if target in _stack:
            return frozenset()
        stack = _stack + (target,)
        if not self.known(target):
            self._writes[target] = frozenset()
            return frozenset()
        fl = self.flow(target)
        ins = fl.ins
        n = len(ins)
        if not n or fl.unknown:
            self._writes[target] = frozenset()
            return frozenset()
        top = None                          # not reached yet
        state = [top] * n                   # written after instruction k
        changed = True
        while changed:
            changed = False
            for k in range(n):
                if k == 0:
                    w = frozenset()
                else:
                    w = top
                    for p in fl.preds[k]:
                        if state[p] is not top:
                            w = state[p] if w is top else w & state[p]
                    if w is top:
                        continue
                u, d = uses_defs(ins[k])
                w = w | (frozenset(d) & ALL_TRACKED)
                c = fl.call_before(k)
                if c is not None:
                    w = w | self.callee_writes(branch_target(ins[c]), stack)
                elif k > 0 and ins[k - 1].op == 0 and ins[k - 1].funct == 9:
                    w = w | self.jalr_writes(fl, k - 1, stack)
                if state[k] != w:
                    state[k] = w
                    changed = True
        ends = []
        for k in range(n):
            if state[k] is top:
                continue
            if k in fl.exits:
                ends.append(state[k])
            elif fl.outside[k] is not None:
                ends.append(state[k] | self.callee_writes(fl.outside[k], stack))
            elif not fl.succ[k]:
                ends.append(state[k])       # runs off the listing: no claim past it
        r = frozenset.intersection(*ends) if ends else frozenset()
        self._writes[target] = r
        return r

    def liveness(self, a, _stack=None):
        """Tracked registers live before each instruction of function a. A
        call reads what its callee reads and kills what its callee writes on
        every path (callee_writes); a register the callee may leave as it
        found it stays live through the call."""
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
                        t = branch_target(ins[c])
                        out = (out - self.callee_writes(t)) | self.call_reads(fl, c, stack)
                    if k > 0 and ins[k - 1].op == 0 and ins[k - 1].funct == 9:
                        # jalr: its known targets (RA49), else any callee
                        out = (out - self.jalr_writes(fl, k - 1)) | self.jalr_reads(fl, k - 1, stack)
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

    # RA39: what a guest call from a port must not reach. The framework's HLE
    # thread scheduler keeps a thread's context only in its TCB: a thread
    # switch saves it and longjmps to the scheduler loop, dropping every host
    # frame, the port's included; when the thread resumes, the callee returns
    # into the ORIGINAL function's code at the call site, whose stack frame
    # the port never built. (RA38: main 0x8001FE40 hung DEMO2 this way: its
    # unlock helper 0x80025248 calls ChangeThread.) A critical section
    # (syscall 1 / 2) is handled in place and returns normally.
    SWITCHING_BIOS = {(0xB0, 0x10): "ChangeThread", (0xB0, 0x17): "ReturnFromException"}

    @staticmethod
    def _const_before(ins, k, reg, back=3):
        """The constant an `addiu reg, $zero, imm` (or ori) sets within
        `back` instructions before index k, or in k's delay slot (k + 1)."""
        for j in [k + 1] + list(range(k - 1, max(-1, k - 1 - back), -1)):
            if 0 <= j < len(ins):
                i = ins[j]
                if i.op in (9, 13) and i.rs == 0 and i.rt == reg:
                    return i.word & 0xFFFF
        return None

    def local_hazard(self, a):
        """Why the function itself (not its callees) can leave a guest call
        other than by returning, or None. Also its callees: (hazard, [addr])."""
        if not hasattr(self, "_hz"):
            self._hz = {}
        if a in self._hz:
            return self._hz[a]
        ins = self.funcs.get(a) or self._raw_body(a)
        own = {x.addr for x in ins}
        hz, callees = None, []
        if not ins:
            hz = "no code found"
        for k, i in enumerate(ins):
            if hz:
                break
            if i.op == 0 and i.funct == 12:                               # syscall
                n = self._const_before(ins, k, 4)
                if n not in (1, 2):
                    hz = f"syscall {n if n is not None else '(unknown)'} at 0x{i.addr:08X}"
            elif i.op == 16 and i.rs == 16 and i.funct == 0x10:           # rfe
                hz = f"rfe at 0x{i.addr:08X}"
            elif i.op == 0 and i.funct == 9:                              # jalr
                hz = f"indirect call at 0x{i.addr:08X}"
            elif i.op == 0 and i.funct == 8 and i.rs != 31:               # jr $reg
                vec = self._const_before(ins, k, i.rs)
                fn = self._const_before(ins, k, 9)
                if vec in (0xA0, 0xB0, 0xC0):
                    name = self.SWITCHING_BIOS.get((vec, fn))
                    if name or fn is None:
                        hz = f"BIOS {name or 'call (unknown function)'} at 0x{i.addr:08X}"
                elif not any(ins[j].op == 0x23 and ins[j].rt == i.rs for j in range(max(0, k - 4), k)):
                    hz = f"indirect jump at 0x{i.addr:08X}"                # not a jump table
            elif is_jal(i) or (i.op == 2 and branch_target(i) not in own):
                callees.append(branch_target(i))
        self._hz[a] = (hz, callees)
        return self._hz[a]

    def thread_hazard(self, target):
        """None when nothing target can reach (through direct calls) can
        switch guest threads or leave by unknown code; else a reason with the
        call path."""
        if not hasattr(self, "_th"):
            self._th = {}
        if target in self._th:
            return self._th[target]
        via, todo, r = {target: None}, [target], None
        while todo and r is None:
            a = todo.pop()
            hz, callees = self.local_hazard(a)
            if hz:
                path, p = [], a
                while p is not None:
                    path.append(p)
                    p = via[p]
                r = hz + " via " + " > ".join(f"0x{x:08X}" for x in reversed(path))
                break
            for c in callees:
                if c not in via:
                    via[c] = a
                    todo.append(c)
        self._th[target] = r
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


def _int_const(i: Insn):
    """The constant an instruction sets its destination to from $zero
    (addiu / ori with $zero, a copy of $zero), else None."""
    if i.op in (9, 13) and i.rs == 0:
        imm = i.word & 0xFFFF
        return imm - 0x10000 if i.op == 9 and imm & 0x8000 else imm
    if i.op == 0 and i.funct in (0x21, 0x25) and i.rs == 0 and i.rt == 0:
        return 0
    return None


def _plain_load(fl: Flow, k):
    """True when the load at index k reads its named variable itself: its
    base is a lui of the same symbol's %hi (not a lui plus an index), or
    $gp for a %gp_rel load."""
    i = fl.ins[k]
    m = SYM.search(i.ops)
    if m.group(1) == "%gp_rel":
        return i.rs == 28
    o = origins(fl, k, i.rs)
    if len(o) != 1:
        return False
    kind, b = next(iter(o))
    return kind == "def" and fl.ins[b].op == 0xF and f"%hi({m.group(2)}" in fl.ins[b].ops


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
