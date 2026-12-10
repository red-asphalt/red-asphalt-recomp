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
