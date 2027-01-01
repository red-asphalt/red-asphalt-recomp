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
import bisect
import hashlib
import json
import math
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


# RA63: library functions with a reviewed stub contract in the decomp
# (decomp/config/stub-contracts.json, its tools/stub_contract.py) read the
# argument words the contract names (`stub.args`). A function's own listing
# can say more: rsin (main 0x80038EE4) reads $a1 or $a2 only on its fifth
# arms, which the contract shows unreachable (the angle reduced to 0..4095
# meets one of the four quadrant tests). A contract counts only when the
# listing's bytes at its address hash to its `original_sha256`.
STUB_CONTRACTS = Path("config") / "stub-contracts.json"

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
# RA52: functions that walk a table of (key, handler) pairs ending in a zero
# key and call the handlers: jalr -> (the function, the argument register
# that gives the table, pair size, handler offset). The menus button
# dispatcher 0x80072E4C walks the table in $a2 (0x80072EA8 and 0x80072F20 stop
# at a zero key) and the one in $a3 (0x80072FC4); both pointers only advance by
# a pair. Its callers give the tables (_key_targets).
KEY_TABLES = {0x80072F0C: (0x80072E4C, 6, 8, 4), 0x80072FB0: (0x80072E4C, 7, 8, 4)}
# RA86: a call through one column of a table of records: jalr -> (the
# column's first word, record size, records). The grid effects update (race
# 0x800841C4) calls the handler at +0x34 of weapon record D_80087870[type]
# (20 records of 0x58 bytes, up to the next object D_80087F50). _column_targets
# checks the load and the words; that the type is below 20 is the table's size,
# not shown from the code.
TABLE_TARGETS = {0x800842A0: (0x800878A4, 0x58, 20)}
SAVED = frozenset({16, 17, 18, 19, 20, 21, 22, 23, 30})
CALLER_SAVED = frozenset({1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 24, 25})
STORES = (0x28, 0x29, 0x2A, 0x2B, 0x2E)
# RA54: the loads and stores that can move a whole address (lwl / lw / lwr,
# swl / sw / swr); a byte or halfword cannot hold one (an address formed from
# halves would take a shift or an or, which ends a path in calls_of)
WORD_LOADS = (0x22, 0x23, 0x26)
WORD_STORES = (0x2A, 0x2B, 0x2E)
# RA54: data objects the listing's dlabels split, by the label code forms
# pointers from: label -> (start, end). A pointer formed from the label is
# into that object even when the label lies outside it (a base for indexes
# that start past zero); an address inside a declared object belongs to it
# (one inside two of them to both). The race spawn descriptors: types 0-9
# index ten 0x14-byte records from D_8008659C (0x800613B8; the listing's
# D_800865E4 splits them), types 10-36 index 12-byte records from
# D_800865E4, type 10's at 0x8008665C (its first 8 bytes are the last 8 of
# type 9's). Each record holds an init function at +4 and an update
# function at +8 (the tests check the shape).
OBJECTS = {0x8008659C: (0x8008659C, 0x80086664), 0x800865E4: (0x8008665C, 0x800867A0)}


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


SHORT = re.compile(r"^\s*/\*\s*[0-9A-F]+ ([0-9A-F]{8}) \*/\s*\.short\s+(0x[0-9A-Fa-f]+|\d+)\s*$", re.M)


def short_words(text):
    """RA54: the words a listing writes as two `.short` lines (low half at a
    word-aligned address, high half after it): [(address, word)]."""
    half = {int(m.group(1), 16): int(m.group(2), 0) & 0xFFFF for m in SHORT.finditer(text)}
    return [(a, v | half[a + 2] << 16) for a, v in sorted(half.items())
            if a % 4 == 0 and a + 2 in half]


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


def word_pair_first(fl, k) -> bool:
    """RA77: ins[k] and ins[k + 1] are an unaligned word load (`lwl rt,
    off + 3(rs)` and `lwr rt, off(rs)`, either order, rt not rs) and k
    always goes on to k + 1: the two together write all of rt, so the
    first one's merge does not read the value rt had before it (the second
    one's merge reads the first one's bytes)."""
    ins = fl.ins
    if k + 1 >= len(ins) or list(fl.succ[k]) != [k + 1]:
        return False
    a, b = ins[k], ins[k + 1]
    if {a.op, b.op} != {0x22, 0x26} or a.rs != b.rs or a.rt != b.rt or a.rt == a.rs:
        return False
    if k > 0 and is_cti(ins[k - 1]):
        return False
    def imm(i):
        return (i.word & 0xFFFF) - (0x10000 if i.word & 0x8000 else 0)
    lwl, lwr = (a, b) if a.op == 0x22 else (b, a)
    return imm(lwl) == imm(lwr) + 3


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
    noted in `call_after_slot`. tables (RA88): the index of a `jr` through a
    jump table -> the addresses it can go to (Program.jump_tables); without it
    the slot of that `jr` is in `unknown`."""

    def __init__(self, ins, tables=None):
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
                    if tables and k - 1 in tables:
                        self.succ[k] += sorted({idx[t] for t in tables[k - 1]})
                        continue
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

    def __init__(self, asm_root: Path, units, contracts=None):
        self.funcs, self.unit_of, self._live, self._flow = {}, {}, {}, {}
        self._writes = {}
        self._root, self._units = asm_root, list(units)
        self._contracts_path = (asm_root.parent / STUB_CONTRACTS) if contracts is None else contracts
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
                    text = f.read_text(encoding="utf-8", errors="replace")
                    for m in INSN.finditer(text):
                        self._words.setdefault(int(m.group(1), 16), listing_word(m.group(2)))
                    for h, w in short_words(text):    # RA54
                        self._words.setdefault(h, w)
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

    def piece(self, a):
        """RA78: the instructions of function a when it has no glabel of its
        own but sits inside another's (splat keeps a block of handwritten
        library code as one function: main func_8003A960 holds three libgte
        rotations, 0x8003A960, 0x8003ABF0 and 0x8003AD90). From a to the
        `jr $ra` and slot that no earlier branch jumps past. Only when a
        starts a piece (the code before it, past nop padding, ends in a
        `jr $ra` and its slot), something names a (a jal, a jump, an address)
        and no branch of the piece leaves it; None otherwise. A function
        with its own glabel is its listing."""
        if a in self.funcs:
            return self.funcs[a]
        ins = self.insns()
        if a not in ins:
            return None
        x = a - 4
        while x in ins and ins[x].word == 0 and not is_jr_ra(ins[x]):
            x -= 4
        if x not in ins or not ((is_jr_ra(ins[x]) and x <= a - 8) or
                                (x - 4 in ins and is_jr_ra(ins[x - 4]))):
            return None                 # not after a return (or a is its slot)
        if not self.referenced(a):
            return None
        out, far, k = [], a, a
        while k in ins:
            i = ins[k]
            out.append(i)
            if i.op in (1, 4, 5, 6, 7):
                far = max(far, branch_target(i))
            if is_jr_ra(i) and k >= far:
                if k + 4 not in ins:
                    return None
                out.append(ins[k + 4])
                end = k + 4
                for j in out:
                    t = branch_target(j) if j.op in (1, 2, 4, 5, 6, 7) else None
                    if t is not None and not (a <= t <= end):
                        return None
                return out
            k += 4
        return None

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
                    for h, w in short_words(text):    # RA54: a function's address as two halves
                        if w in self.funcs:
                            self._named.add(w)
                            self._held.setdefault(w, set()).add(h)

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
        if i.addr in TABLE_TARGETS:
            return self._column_targets(fl, j, *TABLE_TARGETS[i.addr])
        if i.addr in KEY_TABLES:
            return self._key_targets(*KEY_TABLES[i.addr])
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

    def _column_targets(self, fl, j, first, size, n):
        """RA86: the functions a TABLE_TARGETS jalr can call, or None: its
        register comes from one load that names the column, no listed store
        names an address of the table, and every word is listed code."""
        o = origins(fl, j, fl.ins[j].rs)
        if len(o) != 1:
            return None
        kind, k = next(iter(o))
        m = SYM.search(fl.ins[k].ops) if kind == "def" and fl.ins[k].op == 0x23 else None
        if not m or int(m.group(3), 16) + (int(m.group(4), 0) if m.group(4) else 0) != first:
            return None
        for i in self.insns().values():
            m = SYM.search(i.ops) if i.op in STORES else None
            if m and first <= int(m.group(3), 16) < first + size * n:
                return None
        ts = {self.word_at(first + size * r) for r in range(n)}
        if None in ts or not all(self.known(t) for t in ts):
            return None
        return frozenset(ts)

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

    def _key_targets(self, f, r, size, hoff):
        """RA52: the handlers a KEY_TABLES walk can call, or None. Function f
        is called only by jal; at each call, register r is null, the address
        of a table, or an entry read from a table of table addresses (a
        container). Each table is read from its start, a pair at a time, up
        to its zero key; every handler must be listed code. Tables and
        containers are taken to be read only: no store names an address
        inside them, and their addresses are held or taken only where these
        calls get them (assumed not written through there)."""
        key = (f, r, size, hoff)
        if not hasattr(self, "_kt"):
            self._kt = {}
        if key not in self._kt:
            self._kt[key] = self._key_targets_(f, r, size, hoff)
        return self._kt[key]

    def _key_targets_(self, f, r, size, hoff):
        jals, other = self.references(f)
        if other or self.escapes(f) or not jals:
            return None
        tables, boxes, sites = set(), set(), set()

        def addr_of(fl, k, reg, seen=None):
            """D_x when reg at index k is only ever the address of D_x
            (through copies, and calls for a saved register)."""
            seen = set() if seen is None else seen
            if (k, reg) in seen:
                return ()
            seen.add((k, reg))
            found = set()
            for kind, x in origins(fl, k, reg):
                if kind == "call" and reg in SAVED:
                    v = addr_of(fl, x, reg, seen)
                elif kind != "def":
                    return None
                else:
                    i = fl.ins[x]
                    m = SYM.search(i.ops)
                    if i.op == 0 and i.funct in (0x21, 0x25) and 0 in (i.rs, i.rt) and (i.rs or i.rt):
                        v = addr_of(fl, x, i.rs or i.rt, seen)
                    elif i.op != 9 or not m or m.group(1) != "%lo" or m.group(4):
                        return None
                    else:
                        sites.add(i.addr)
                        v = int(m.group(3), 16)
                if v is None:
                    return None
                found |= set(v) if isinstance(v, tuple) else {v}
            if len(found) > 1:
                return None
            return next(iter(found)) if found else ()

        for a, kc in jals:
            fl = self.flow(a)
            for kind, x in at_call(fl, kc, r):
                if kind != "def":
                    return None
                i = fl.ins[x]
                if i.op == 0 and i.funct in (0x21, 0x25) and i.rs == 0 and i.rt == 0:
                    continue                    # null: no table
                m = SYM.search(i.ops)
                if i.op == 9:                   # the %lo half of a table address
                    if not m or m.group(1) != "%lo" or m.group(4):
                        return None
                    sites.add(i.addr)
                    tables.add(int(m.group(3), 16))
                elif i.op == 0x23 and m and m.group(1) == "%lo" and not m.group(4):
                    boxes.add(int(m.group(3), 16))  # D_T indexed: any entry
                elif i.op == 0x23 and not m and i.word & 0xFFFF == 0:
                    o = origins(fl, x, i.rs)    # base = D_T address plus an index
                    d = fl.ins[next(iter(o))[1]] if len(o) == 1 and next(iter(o))[0] == "def" else None
                    if d is None or d.op != 0 or d.funct != 0x21:
                        return None
                    k = next(iter(o))[1]
                    ts = [t for t in (addr_of(fl, k, d.rs), addr_of(fl, k, d.rt)) if isinstance(t, int)]
                    if len(ts) != 1:
                        return None
                    boxes.add(ts[0])
                else:
                    return None
        for b in boxes:
            lo, hi = self.region(b)
            if lo != b:
                return None
            for x in range(lo, hi, 4):
                w = self.word_at(x)
                if w is None:
                    return None
                if w:
                    tables.add(w)
        out = set()
        for t in tables:
            lo, hi = self.region(t)
            x = t
            while True:
                if x + size > hi:
                    return None                 # no zero key inside the table
                k, h = self.word_at(x), self.word_at(x + hoff)
                if k is None or h is None:
                    return None
                if k == 0:
                    break
                if h:
                    if not self.known(h):
                        return None
                    out.add(h)
                x += size
        self._scan()
        boxed = set()
        for b in boxes:
            boxed.update(range(*self.region(b)))
        for g in tables | boxes:
            lo, hi = self.region(g)
            for i in self.insns().values():
                m = SYM.search(i.ops) if i.op in STORES else None
                if m and lo <= int(m.group(3), 16) < hi and self.reachable(i.addr):
                    return None
            if any(s.addr not in sites for s in self._taken.get(g, [])):
                return None
            if self._held.get(g, set()) - boxed:
                return None
        return frozenset(out)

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
                n = self.format_count(fl, j)
                if n is not None:
                    x = x & frozenset((4,) + ARGS[1:1 + n])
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
            n = self.format_count(fl, c)
            if n is not None:
                r = r & frozenset((4,) + ARGS[1:1 + n])
        return r

    def format_count(self, fl: Flow, c):
        """RA57: the most arguments the constant printf format in $a0 at the
        call at index c consumes, or None. The format is a0_const's, or,
        when $a0 is set on several paths that join before the call (libgpu's
        RECT check prints "%s:bad RECT" or "%s:" through its print
        pointer), a constant on every path: each path ends in an addiu
        %lo of a listed string whose base is the lui %hi of the same label."""
        a = self.a0_const(fl, c)
        if a is not None:
            s = self.string_at(a)
            return format_args(s) if s is not None else None
        if c + 1 < len(fl.ins) and 4 in uses_defs(fl.ins[c + 1])[1]:
            return None                 # the delay slot sets $a0: a0_const's case
        n = None
        for kind, k in origins(fl, c, 4):
            if kind != "def":
                return None
            i = fl.ins[k]
            m = SYM.search(i.ops)
            if i.op != 9 or i.rs != 4 or not m or m.group(1) != "%lo" or m.group(4):
                return None
            ob = origins(fl, k, 4)
            if len(ob) != 1:
                return None
            kb, b = next(iter(ob))
            if kb != "def" or fl.ins[b].op != 0xF or f"%hi({m.group(2)})" not in fl.ins[b].ops:
                return None
            s = self.string_at(int(m.group(3), 16))
            if s is None:
                return None
            n = max(n or 0, format_args(s))
        return n

    def flow(self, a) -> Flow:
        if a not in self._flow:
            self._flow[a] = Flow(self.funcs[a] if a in self.funcs else
                                 (self.piece(a) or self._raw_listing(a)))
        return self._flow[a]

    def jump_tables(self, ins):
        """RA88: index -> target addresses for each `jr` of a switch in ins: the
        compiler's `sltiu r, x, N` .. `lw r, %lo(jtbl_A)($at)`, `jr r`. N words
        are read at A, each of which has to be an address in ins; a `jr` that
        does not look like this is left out."""
        own, out = {i.addr for i in ins}, {}
        for k, i in enumerate(ins):
            if not (i.op == 0 and i.funct == 8 and i.rs != 31):
                continue
            j = k - 1
            while j >= max(0, k - 4) and not ins[j].word:
                j -= 1
            m = re.search(r"%lo\(jtbl_([0-9A-Fa-f]{8})\)", ins[j].ops) if j >= 0 else None
            if not m or ins[j].op != 35 or ins[j].rt != i.rs:
                continue
            n = next((ins[x].word & 0xFFFF for x in range(j - 1, max(-1, j - 10), -1) if ins[x].op == 11), 0)
            ws = [self.word_at(int(m.group(1), 16) + 4 * x) for x in range(n)]
            if ws and all(w in own for w in ws):
                out[k] = ws
        return out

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

    def contract_args(self, a):
        """The argument words a reviewed stub contract gives the function at
        a (RA63), or None: no contract, one for an image not among the units,
        or one whose original bytes are not the listing's."""
        if not hasattr(self, "_contract_args"):
            self._contract_args = {}
            p = self._contracts_path
            doc = json.loads(p.read_text(encoding="utf-8")) if p and p.exists() else {}
            for c in doc.get("contracts", []):
                try:
                    at, size = int(c["address"], 16), int(c["size"])
                    n, image, want = int(c["stub"]["args"]), c["image"], c["original_sha256"]
                except (KeyError, TypeError, ValueError):
                    continue
                if image not in self._units or size <= 0 or size % 4 or not 0 <= n <= 4:
                    continue
                words = [self.word_at(at + 4 * k) for k in range(size // 4)]
                if None in words:
                    continue
                h = hashlib.sha256(b"".join(w.to_bytes(4, "little") for w in words)).hexdigest()
                if h == str(want).lower():
                    self._contract_args[at] = n
        return self._contract_args.get(a)

    def callee_live(self, target, _stack=()):
        """Tracked registers ($v0, $a0-$a3) the function reads before
        writing them, through its own calls. A BIOS stub reads the argument
        registers of its function (BIOS_ARGS; RA46); a function with a
        reviewed stub contract the argument words of its contract (RA63)."""
        if target in self._live:
            return self._live[target]
        stub = self.bios_stub(target)
        if stub in BIOS_ARGS:
            self._live[target] = frozenset(ARGS[:BIOS_ARGS[stub]])
            return self._live[target]
        n = self.contract_args(target)
        if n is not None:
            self._live[target] = frozenset(ARGS[:n])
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

    def liveness(self, a, _stack=None, ret=frozenset()):
        """Tracked registers live before each instruction of function a. A
        call reads what its callee reads and kills what its callee writes on
        every path (callee_writes); a register the callee may leave as it
        found it stays live through the call. `ret`: the registers live at
        the return (RA54: {$v0} asks whether a value reaches it; a jump out
        of the function, which may leave them, keeps them live too)."""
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
                    out = ret
                else:
                    out = frozenset()
                    for s in fl.succ[k]:
                        out |= live[s]
                    if fl.outside[k] is not None:
                        out |= self.callee_live(fl.outside[k], stack) | ret
                    c = fl.call_before(k)
                    if c is not None:
                        t = branch_target(ins[c])
                        out = (out - self.callee_writes(t)) | self.call_reads(fl, c, stack)
                    if k > 0 and ins[k - 1].op == 0 and ins[k - 1].funct == 9:
                        # jalr: its known targets (RA49), else any callee
                        out = (out - self.jalr_writes(fl, k - 1)) | self.jalr_reads(fl, k - 1, stack)
                u, d = uses_defs(ins[k])
                if word_pair_first(fl, k):
                    u = u - {ins[k].rt}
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

    # ---- RA52: where a function's address goes ---------------------------
    def _names(self):
        """Every code reference to a label by the address it names (symbol
        plus offset): {address: [instruction]}; and the sorted region starts
        (dlabels and every named address)."""
        if not hasattr(self, "_nm"):
            self._scan()
            self._nm = {}
            for i in self.insns().values():
                if i.op in (2, 3):
                    continue
                for m in re.finditer(r"(?:func|D)_([0-9A-F]{8})(?:\s*\+\s*(0x[0-9A-Fa-f]+|\d+))?", i.ops):
                    a = (int(m.group(1), 16) + (int(m.group(2), 0) if m.group(2) else 0)) & 0xFFFFFFFF
                    self._nm.setdefault(a, []).append(i)
            starts = set(self._dlabels) | set(self._nm) | set(self._held)
            self._starts = sorted(starts)
        return self._nm

    def _blocks(self):
        """The listed data objects: sorted (start, end) of each dlabel ...
        enddlabel block (end past its last data line)."""
        if not hasattr(self, "_blk"):
            size = {".word": 4, ".short": 2, ".byte": 1}
            out = []
            line = re.compile(r"^\s*/\*\s*[0-9A-F]+ ([0-9A-F]{8})(?: [0-9A-F]+)? \*/\s*(\.[a-z]+)\s*(.*)$")
            for u in self._units:
                for f in sorted((self._root / u).rglob("*.s")):
                    start = last = None
                    for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
                        m = re.match(r"^\s*dlabel D_([0-9A-F]{8})", ln)
                        if m:
                            start, last = int(m.group(1), 16), None
                            continue
                        if ln.lstrip().startswith("enddlabel"):
                            if start is not None and last is not None:
                                out.append((start, last))
                            start = None
                            continue
                        m = line.match(ln)
                        if m and start is not None:
                            a = int(m.group(1), 16)
                            n = size.get(m.group(2), len(m.group(3)) if m.group(2) == ".asciz" else 4)
                            last = max(last or 0, a + n)
            self._blk = sorted(out)
        return self._blk

    def region(self, a):
        """The data object holding address a (RA52): its dlabel block, else
        from the nearest named address at or below a up to the next one. An
        access through a pointer formed from a label is taken to stay inside
        that object. A declared object (OBJECTS) holding a comes first."""
        for lo, hi in OBJECTS.values():
            if lo <= a < hi:
                return (lo, hi)
        self._names()
        blk = self._blocks()
        k = bisect.bisect_right(blk, (a, 0xFFFFFFFF)) - 1
        if k >= 0 and blk[k][0] <= a < blk[k][1]:
            return blk[k]
        s = self._starts
        j = bisect.bisect_right(s, a) - 1
        lo = s[j] if j >= 0 else a
        hi = s[j + 1] if j + 1 < len(s) else lo + 4
        for b0, b1 in blk[max(k, 0):k + 2]:
            if lo < b0 < hi:
                hi = b0
            if lo < b1 <= a:
                lo = b1
        return (lo, hi)

    def objects_at(self, a):
        """Every object holding address a: the declared ones (OBJECTS) that
        do, else region(a)."""
        out = [o for o in OBJECTS.values() if o[0] <= a < o[1]]
        return out or [self.region(a)]

    def _sym_at(self, i):
        """(object, offset) a load, store or address load names (%lo /
        %gp_rel of a label plus its offset), else None."""
        m = SYM.search(self.insns().get(i.addr, i).ops)
        if not m:
            m2 = re.search(r"%lo\(func_([0-9A-F]{8})\)", self.insns().get(i.addr, i).ops)
            if not m2:
                return None
            a = int(m2.group(1), 16)
        else:
            a = (int(m.group(3), 16) + (int(m.group(4), 0) if m.group(4) else 0)) & 0xFFFFFFFF
            if int(m.group(3), 16) in OBJECTS:          # RA54: the label's own object
                reg = OBJECTS[int(m.group(3), 16)]
                return reg, a - reg[0]
        reg = self.region(a)
        return reg, a - reg[0]

    def _base_ptrs(self, fl, j, r, imm, depth=6):
        """(object, offset or None) pairs a store's base register r can point
        to at index j, plus imm: a label's address (an addiu %lo) or the
        data word of a pointer variable nothing writes, through additions (a
        constant keeps the offset, a register makes it unknown). Empty when
        none is found."""
        out, seen, todo = set(), set(), [(j, r, imm, depth)]
        while todo:
            k, rr, acc, d = todo.pop()
            if (k, rr, acc) in seen or d < 0:
                continue
            seen.add((k, rr, acc))
            for kind, x in origins(fl, k, rr):
                if kind != "def":
                    continue
                i = self.insns().get(fl.ins[x].addr, fl.ins[x])   # with operands
                sym = self._sym_at(i)
                if i.op == 9 and sym and "%lo(" in i.ops:
                    (lo, hi), off = sym
                    out.add(((lo, hi), None if acc is None else off + acc))
                elif i.op == 0x23 and sym and SYM.search(i.ops) and not SYM.search(i.ops).group(4) \
                        and _plain_load(fl, x):
                    g = sym[0][0] + sym[1]      # a pointer variable never written:
                    w = self.word_at(g)         # the object its data word names
                    if w and not self._stores_naming(g) and not self.escapes(g):
                        reg = self.region(w)
                        out.add((reg, None if acc is None else w - reg[0] + acc))
                elif i.op == 9:
                    v = i.word & 0xFFFF
                    v -= 0x10000 if v & 0x8000 else 0
                    todo.append((x, i.rs, None if acc is None else acc + v, d - 1))
                elif i.op == 0 and i.funct in (0x21, 0x23, 0x25):
                    if 0 in (i.rs, i.rt):
                        todo.append((x, i.rs or i.rt, acc, d - 1))
                    else:
                        todo.append((x, i.rs, None, d - 1))
                        todo.append((x, i.rt, None, d - 1))
        return out

    def calls_of(self, target):
        """RA52: the jalr sites (function start, flow, index) that can call
        function `target` through its address, or None when that is not
        shown (calls_why says why). The address is followed forward from
        each place that forms it (an addiu %lo, a data word): through
        register copies and additions, arguments a callee reads (a jalr's
        targets from jalr_targets), registers a call leaves as they were,
        stack slots, results returned to callers (callers through a pointer
        by the same search), and stores into data objects. A value is the
        address itself or a pointer into a data object at a known or unknown
        offset; an object that may hold one of them makes every load naming
        it, every address of it and every data word holding that address a
        source too. Comparisons end a path, and so do bit operations,
        shifts and set-on-less (a call target is formed only by loads and
        additions). Not shown: a jump through it or a tail jump to it, a
        store through it or one whose object is not found, an argument a
        BIOS function reads (other than VALUE_BIOS) or one given to a jalr
        whose targets are not known, a coprocessor move, a return to a
        caller through a pointer that is not shown. Assumed: an access
        through a pointer formed from a label stays inside that object
        (region); $v1 never holds a result that is an address; a BIOS call
        returns its result in $v0."""
        if not hasattr(self, "_co"):
            self._co = {}
        if target in self._co:
            return self._co[target]
        self._co[target] = None
        self.calls_why = None
        try:
            r = self._calls_of(target)
        except KeyError as e:
            r, self.calls_why = None, str(e.args[0]) if e.args else "no listing"
        self._co[target] = r
        return r

    def _no(self, why):
        self.calls_why = why
        return None

    def _calls_of(self, target):
        """calls_of's walk. A value is a set of atoms: FN (may be the
        target's address) or ("p", object, offset or None), a pointer into a
        data object; held[object][offset or None] is what the object's
        words may hold."""
        FN = ("fn",)
        names = self._names()
        if any(i.op == 2 and branch_target(i) == target for i in self.insns().values()):
            return self._no("a tail jump to it")
        taint = {}                              # (f, reg) -> {token: atoms}
        flows, came = {}, {}
        self.calls_path = came
        self._paths = getattr(self, "_paths", {})
        self._paths[target] = came
        held, watched, slots, sites = {}, {}, {}, set()
        dirty = []
        cur = [None]

        def touch(f):
            if f not in flows:
                flows[f] = self.flow(f)
            dirty.append(f)

        def add(f, r, tok, atoms):
            if r == 0 or not atoms:
                return
            s = taint.setdefault((f, r), {})
            old = s.get(tok, frozenset())
            new = old | atoms
            if new != old:
                s[tok] = new
                came.setdefault((f, r, tok), cur[0])
                touch(f)

        def ptr(reg, off):
            lo, hi = reg
            if isinstance(off, int) and not _object_low(reg) <= off < hi - lo:
                off = None                      # past the object: an index
            return ("p", reg, off)

        def lookup(reg, off):
            h = held.get(reg, {})
            if isinstance(off, int) and not 0 <= off < reg[1] - reg[0]:
                off = None
            if off is None:
                return frozenset().union(*h.values()) if h else frozenset()
            return frozenset().union(*(v for o, v in h.items() if _off_meets(o, off)))

        def hold(reg, off, atoms):
            if not atoms:
                return
            h = held.setdefault(reg, {})
            if isinstance(off, int) and not 0 <= off < reg[1] - reg[0]:
                off = None
            old = h.get(off, frozenset())
            if old | atoms == old:
                return
            h[off] = old | atoms
            watch(reg)
            for f in watched[reg]:
                touch(f)

        def watch(reg):
            """Something may sit in this object: the code naming it and the
            data words holding its addresses are followed."""
            if reg in watched:
                return
            watched[reg] = set()
            lo, hi = reg
            for a in [a for a in names if lo <= a < hi or OBJECTS.get(a) == reg]:
                for i in names[a]:
                    if not self.reachable(i.addr):
                        continue
                    if not (i.op == 9 or i.op == 15 or 0x20 <= i.op <= 0x26 or i.op in STORES):
                        raise KeyError(f"0x{i.addr:08X} names 0x{a:08X} other than by an address or access")
                    if i.op != 15:
                        f = self.func_start(i.addr)
                        watched[reg].add(f)
                        touch(f)
            for a in [a for a in self._held if lo <= a < hi]:
                for h in self._held[a]:
                    for hr in self.objects_at(h):
                        hold(hr, h - hr[0], frozenset({ptr(reg, a - lo)}))

        for i in names.get(target, []):         # the target's own address
            if i.op == 15 or not self.reachable(i.addr):
                continue
            if i.op != 9:
                return self._no(f"0x{i.addr:08X} forms its address other than by an addiu")
            touch(self.func_start(i.addr))
        for h in self._held.get(target, ()):
            for hr in self.objects_at(h):
                hold(hr, h - hr[0], frozenset({FN}))

        def value(f, o, r):
            toks = taint.get((f, r))
            if not toks:
                return frozenset()
            return frozenset().union(*(toks[x] for x in o if x in toks)) if o & toks.keys() else frozenset()

        def at(f, fl, k, r):
            return value(f, call_origins(fl, k, r), r)

        def at_call_(f, fl, c, r):
            _, d = uses_defs(fl.ins[c + 1])
            return value(f, {("def", c + 1)} if r in d else call_origins(fl, c, r), r)

        def imm(i):
            v = i.word & 0xFFFF
            return v - 0x10000 if v & 0x8000 else v

        done = {}
        while dirty:
            f = dirty.pop()
            fl = flows[f]
            state = (frozenset((r, frozenset(v.items())) for (g, r), v in taint.items() if g == f),
                     frozenset((reg, frozenset(h.items())) for reg, h in held.items()),
                     frozenset(slots.items()))
            if done.get(f) == state:
                continue
            done[f] = state
            ins = fl.ins
            for k, i in enumerate(ins):
                cur[0] = (f, i.addr)
                op = i.op
                sym = self._sym_at(i) if (op == 9 or 0x20 <= op <= 0x26) else None
                if sym and op == 9 and "%lo(" in self.insns().get(i.addr, i).ops:
                    (reg, off) = sym
                    if reg[0] + off == target:
                        add(f, i.rt, ("def", k), frozenset({FN}))
                    elif reg in watched:
                        add(f, i.rt, ("def", k), frozenset({ptr(reg, off)}))
                if sym and op in WORD_LOADS and sym[0] in held and SYM.search(self.insns().get(i.addr, i).ops):
                    reg, off = sym
                    add(f, i.rt, ("def", k), lookup(reg, off if _plain_load(fl, k) else None))
                if op in WORD_LOADS and i.rs == 29 and (f, imm(i)) in slots:
                    add(f, i.rt, ("def", k), slots[(f, imm(i))])
                reads = uses_defs(i)[0] - {0}
                val = {r: at(f, fl, k, r) for r in reads}
                val = {r: v for r, v in val.items() if v}
                if not val:
                    continue
                if op == 0 and i.funct == 9:            # jalr
                    if FN in val.get(i.rs, ()):
                        sites.add((f, k))
                    continue
                if op == 0 and i.funct == 8:            # jr
                    if FN in val.get(i.rs, ()):
                        return self._no(f"0x{i.addr:08X}: a jump through it")
                    continue
                if op in (1, 4, 5, 6, 7):               # a comparison
                    continue
                if op in STORES:
                    v = val.get(i.rt, frozenset()) if (i.rt != i.rs or op == 0x2B) and op in WORD_STORES \
                        else frozenset()        # RA54: a byte or halfword holds no address
                    if not v:
                        continue
                    if i.rs == 29:
                        old = slots.get((f, imm(i)), frozenset())
                        if old | v != old:
                            slots[(f, imm(i))] = old | v
                            touch(f)
                        continue
                    s2 = self._sym_at(i)
                    if s2 and SYM.search(self.insns().get(i.addr, i).ops):
                        bases = {(s2[0], s2[1] if _plain_load(fl, k) or i.rs == 28 else None)}
                    else:
                        bv = val.get(i.rs, frozenset())
                        if FN in bv:
                            return self._no(f"0x{i.addr:08X}: a store through it")
                        bases = {(a[1], _off_add(a[2], imm(i))) for a in bv}
                        if not bases:
                            bases = self._base_ptrs(fl, k, i.rs, imm(i))
                    if not bases:
                        return self._no(f"0x{i.addr:08X}: stored where no object is found")
                    for reg, off in bases:
                        hold(reg, off, v)
                    continue
                if 0x20 <= op <= 0x26:                  # a load through a pointer
                    if op not in WORD_LOADS:
                        continue                        # RA54: a byte or halfword is no address
                    for a in val.get(i.rs, ()):
                        if a != FN:
                            add(f, i.rt, ("def", k), lookup(a[1], _off_add(a[2], imm(i))))
                    continue
                d = uses_defs(i)[1]
                if op == 9 or (op == 13 and imm(i) == 0):      # addiu / a copy by ori
                    c = imm(i) if op == 9 else 0
                    out = frozenset(a if a == FN else ptr(a[1], _off_add(a[2], c))
                                    for a in val.get(i.rs, ()))
                    for r in d:
                        add(f, r, ("def", k), out)
                    continue
                if op == 0 and i.funct in (0x21, 0x23, 0x25) and (i.funct != 0x25 or 0 in (i.rs, i.rt)):
                    if 0 in (i.rs, i.rt):
                        out = val.get(i.rs or i.rt, frozenset())
                    else:                               # pointer plus an index: the offset
                        out = set()                     # stays in its class modulo the index's
                        for r, x in ((i.rs, i.rt), (i.rt, i.rs)):   # factor (RA54), paired
                            toks = taint.get((f, r), {})            # path by path
                            for tok in call_origins(fl, k, r) & toks.keys():
                                sc = self._scale_on(fl, k, x, tok) if i.funct != 0x23 or r == i.rs else 1
                                out |= {a if a == FN else ptr(a[1], _off_index(a[2], sc)) for a in toks[tok]}
                        out = frozenset(out)
                    for r in d:
                        add(f, r, ("def", k), out)
                    continue
                if 16 <= op <= 19:
                    return self._no(f"0x{i.addr:08X}: a coprocessor move")
                # a bit operation, shift, set-on-less, multiply / divide: not an address
            for c, i in enumerate(ins):                 # calls
                cur[0] = (f, i.addr)
                jr = i.op == 0 and i.funct == 9
                if not (is_jal(i) or jr) or c + 1 >= len(ins):
                    continue
                args = {r: at_call_(f, fl, c, r) for r in ARGS}
                args = {r: v for r, v in args.items() if v}
                if jr:
                    ts = self.jalr_targets(fl, c)
                    if ts is None and args:
                        return self._no(f"0x{i.addr:08X}: passed to a call whose targets are not known")
                    kills = self.jalr_writes(fl, c)
                else:
                    ts = (branch_target(i),)
                    kills = self.callee_writes(ts[0])
                    if self.bios_stub(ts[0]) is not None:
                        kills = kills | {2}     # the BIOS function's result
                for r, v in args.items():
                    for x in ts:
                        if x in PRINTF or r not in self.callee_live(x):
                            continue            # printed, or not read: left as it was
                        stub = self.bios_stub(x)
                        if stub is not None:
                            if stub not in VALUE_BIOS:
                                return self._no(f"0x{i.addr:08X}: passed to BIOS function {stub[0]:02X}:{stub[1]:02X}")
                            continue
                        if not self.known(x):
                            return self._no(f"0x{i.addr:08X}: passed to unlisted code")
                        flows.setdefault(x, self.flow(x))
                        add(x, r, ("entry", None), v)
                for r in SAVED | (ALL_TRACKED - kills):
                    add(f, r, ("call", c), at_call_(f, fl, c, r))  # left as it was
            for r in (2,):                              # a result for the callers ($v1 only
                                                        # holds a 64-bit result's high half)
                if not taint.get((f, r)):
                    continue
                for x in fl.exits:
                    _, d = uses_defs(ins[x])
                    v = value(f, {("def", x)} if r in d else call_origins(fl, x, r), r)
                    if not v:
                        continue
                    for s0 in _pieces(fl, x):           # the function that returns here
                        pa = ins[s0].addr
                        cur[0] = (f, pa)
                        for a, k in self.references(pa)[0]:
                            add(a, 2, ("call", k), v)
                        if self.escapes(pa):
                            more = self.calls_of(pa)
                            if more is None:
                                return self._no(f"0x{pa:08X} returns it and is called through a pointer "
                                                f"not shown ({self.calls_why})")
                            for a, fl2, j in more:
                                flows.setdefault(a, fl2)
                                add(a, 2, ("call", j), v)
        return [(f, flows[f], k) for f, k in sorted(sites)]

    def _scale_on(self, fl, k, x, tok):
        """RA54: a factor of index register x where index k adds it to a
        pointer that came from origin tok (x's origins on the paths through
        tok's definition, so each branch pairs its own base and index): 0
        when x is zero, 1 when nothing is known."""
        if x == 0:
            return 0
        o = self._origins_from(fl, tok[1], k, x) if tok[0] == "def" else call_origins(fl, k, x)
        return self._lin_set(fl, o, x, 8)[1]

    @staticmethod
    def _origins_from(fl, d, k, r):
        """call_origins of r at index k over the paths from index d: the
        search goes back only through instructions reached from d, and
        past d takes r's origins before d."""
        reach, work = set(), [d]
        while work:
            for n in fl.succ[work.pop()]:
                if n not in reach:
                    reach.add(n)
                    work.append(n)
        out, seen, work = set(), set(), [k]
        while work:
            q = work.pop()
            for p in fl.preds[q]:
                if p in seen or (p != d and p not in reach):
                    continue
                seen.add(p)
                if p > 0 and p + 1 == q and (is_jal(fl.ins[p - 1]) or
                                             (fl.ins[p - 1].op == 0 and fl.ins[p - 1].funct == 9)):
                    out.add(("call", p - 1))
                    continue
                if r in uses_defs(fl.ins[p])[1]:
                    out.add(("def", p))
                    continue
                if p == d:
                    out |= call_origins(fl, d, r)
                    continue
                work.append(p)
        return out

    def _lin_set(self, fl, o, r, depth):
        """(var, c) for register r with origins o: its value is c times the
        value var (one origin's value, the same wherever it is read), or a
        multiple of c when var is None (c 0: zero)."""
        if len(o) != 1:
            return (None, math.gcd(*[self._lin(fl, x, r, depth)[1] for x in o])) if o else (None, 1)
        return self._lin(fl, next(iter(o)), r, depth)

    def _lin(self, fl, o, r, depth):
        if depth <= 0:
            return (None, 1)
        kind, p = o
        if kind == "def":
            i = fl.ins[p]
            c0 = _int_const(i)
            if c0 is not None:
                return (None, abs(c0))
            if i.op == 0 and i.funct == 0:                      # sll
                v, c = self._lin_set(fl, call_origins(fl, p, i.rt), i.rt, depth - 1)
                return (v, c << ((i.word >> 6) & 31))
            if i.op == 0 and i.funct in (0x21, 0x23):           # addu / subu
                if 0 in (i.rs, i.rt):
                    x = i.rs or i.rt
                    return self._lin_set(fl, call_origins(fl, p, x), x, depth - 1)
                v1, c1 = self._lin_set(fl, call_origins(fl, p, i.rs), i.rs, depth - 1)
                v2, c2 = self._lin_set(fl, call_origins(fl, p, i.rt), i.rt, depth - 1)
                if v1 is not None and v1 == v2:
                    return (v1, abs(c1 + c2 if i.funct == 0x21 else c1 - c2))
                return (None, math.gcd(c1, c2))
        if kind == "entry" or not self._on_cycle(fl, p):
            return ((o, r), 1)              # one value per call of the function
        return (None, 1)

    @staticmethod
    def _on_cycle(fl, p):
        """True when index p can run again before the function returns."""
        seen, work = set(), list(fl.succ[p])
        while work:
            n = work.pop()
            if n == p:
                return True
            if n not in seen:
                seen.add(n)
                work.extend(fl.succ[n])
        return False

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

    def v0_dead_after_calls(self, target, data_text="", outer=None, _seen=()):
        """True when no caller can read the function's $v0: every jal to it
        is followed by code that writes $v0 before reading it, and so is
        every jalr that can call it when its address is taken (calls_of,
        RA52); False when that is not shown; None when nothing in this
        program names the function."""
        jals, other = self.references(target)
        self._scan()
        name = f"func_{target:08X}"
        held = bool(self._held.get(target))
        if not jals and not other and not held:
            return False if name in data_text else None
        sites = []
        if other or held or name in data_text:
            if name in data_text and not held:
                return False            # held in data this program does not list
            sites = self.calls_of(target)
            if sites is None:
                return False
        if not jals and not sites:
            return False
        for a, k in [(a, k) for a, k in jals] + [(a, j) for a, _, j in sites]:
            live = self.liveness(a)
            after = live[k + 2] if k + 2 < len(live) else frozenset()
            if 2 in after:
                return False
            ret = self.liveness(a, ret=frozenset({2}))
            if k + 2 >= len(ret) or 2 in ret[k + 2]:
                # RA54: the value may reach the caller's own return, so the
                # caller's callers must not read it either: `outer` gives
                # that verdict for a (thunk_gen asks every program that can
                # call it), else this program is asked; None (nothing names
                # a) is no reader
                if a in _seen + (target,):
                    return False
                v = outer(a) if outer else self.v0_dead_after_calls(a, data_text, None, _seen + (target,))
                if v is False:
                    return False
        return True


# ---- RA54: offsets into an object ------------------------------------------
# An offset is an int, None (unknown) or (m, r): any offset congruent to r
# modulo m (a pointer plus an index that is a multiple of m).
def _object_low(reg):
    """The lowest offset a pointer into object reg may start at: negative
    when a declared label lies before its object (OBJECTS)."""
    return min([0] + [lab - reg[0] for lab, o in OBJECTS.items() if o == reg])


def _off_add(off, c):
    """off plus a constant c."""
    if off is None:
        return None
    if isinstance(off, int):
        return off + c
    return (off[0], (off[1] + c) % off[0])


def _off_index(off, sc):
    """off plus an index that is a multiple of sc (0: the index is zero; 1:
    nothing known)."""
    if sc == 0 or off is None:
        return off
    m, r = (sc, off % sc) if isinstance(off, int) else (math.gcd(off[0], sc), off[1] % math.gcd(off[0], sc))
    return (m, r) if m > 1 else None


def _off_meets(a, b):
    """True when offsets a and b (b not None) may be the same word."""
    if a is None:
        return True
    if isinstance(a, int) and isinstance(b, int):
        return a == b
    if isinstance(a, int):
        return a % b[0] == b[1]
    if isinstance(b, int):
        return b % a[0] == a[1]
    g = math.gcd(a[0], b[0])
    return a[1] % g == b[1] % g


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


def site_returns(fl: Flow, sites):
    """RA88: the sites (None: the entry) the function can leave after without
    another call."""
    stop, out = set(sites), set()
    for a in [None, *sites]:
        seen, work = set(), [0 if a is None else a + 2]
        while work:
            k = work.pop()
            if k in seen or k >= len(fl.ins) or k in stop:
                continue
            seen.add(k)
            if k in fl.exits or fl.outside[k] is not None:
                out.add(a)
                break
            work.extend(fl.succ[k])
    return out


def def_value(i: Insn, fl: Flow = None, k=None, ends=None, taken=None):
    """A value a thunk can replay for i's definition: ('const', v),
    ('lw', address) or None. A load is ('lw', address) only when it reads its
    named variable itself (_plain_load at index k of fl): a lui %hi plus an
    index (`lw $v0, %lo(D_X)($at)` after `addu $at, $at, $v0`) reads an
    element the thunk cannot name (RA79, found by the checker: main
    0x8001B55C left $v0 = D_800546F4[0]). With ends (the indices where the
    value is used: a call's delay slot, the return's), also only when no
    store between the load and a use may write the variable: the thunk
    reads it at the use (RA80, found by the checker: main 0x80018828 loads
    D_80054818 into $v0, then may clear it). taken(a): True when the
    program may hold a's address (a store through a pointer may then write
    it); None: any such store may."""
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
            if fl is None or not _plain_load(fl, k):
                return None
            if ends is not None and not _unwritten(fl, k, a, ends, taken):
                return None
            return ("lw", a)
        if op == 9 and m.group(1) == "%lo":
            return ("const", a)
    return None


STORES = {0x28: 1, 0x29: 2, 0x2A: 4, 0x2B: 4, 0x2E: 4, 0x3A: 4}   # sb sh swl sw swr swc2


def _unwritten(fl: Flow, k, a, ends, taken=None):
    """RA80: True when no store on a call-free path from index k to one of
    ends (inclusive: a delay slot runs before its call or return) may
    write the word at a. A store through $sp writes the frame; a store to
    a named symbol writes its own bytes; a store through another pointer
    may write a only if the program can hold a's address (taken)."""
    ends = set(ends)
    if k in ends:
        return True
    fwd, work = set(), list(fl.succ[k])
    while work:
        x = work.pop()
        if x in fwd:
            continue
        fwd.add(x)
        if x in ends or (x > 0 and is_jal(fl.ins[x - 1])):
            continue            # at a use, or past a call's slot: the path ends
        work.extend(fl.succ[x])
    back, work = set(), [e for e in ends if e in fwd]
    while work:
        x = work.pop()
        if x in back:
            continue
        back.add(x)
        for p in fl.preds[x]:
            if p in fwd and p not in ends and not (p > 0 and is_jal(fl.ins[p - 1])):
                work.append(p)
    for x in fwd & back:
        i = fl.ins[x]
        size = STORES.get(i.op)
        if size is None or i.rs == 29:
            continue
        m = SYM.search(i.ops)
        if m and (m.group(1) == "%gp_rel" or _plain_store(fl, x, m)):
            s = (int(m.group(3), 16) + (int(m.group(4), 0) if m.group(4) else 0)) & 0xFFFFFFFF
            if s + size <= a or a + 4 <= s:
                continue
        elif not m and taken is not None and not taken(a):
            continue
        return False
    return True


def _plain_store(fl: Flow, x, m):
    """A %lo store whose base is the lui %hi of the same symbol."""
    o = origins(fl, x, fl.ins[x].rs)
    if len(o) != 1:
        return False
    kind, b = next(iter(o))
    return kind == "def" and fl.ins[b].op == 0xF and f"%hi({m.group(2)}" in fl.ins[b].ops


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


def call_origins(fl: Flow, at, r):
    """origins, with a jalr's return ending a path as ('call', jalr index)
    as a jal's does (RA52)."""
    out, seen, work = set(), set(), [at]
    while work:
        k = work.pop()
        if k == 0:
            out.add(("entry", None))
        for p in fl.preds[k]:
            if p in seen:
                continue
            seen.add(p)
            if p > 0 and p + 1 == k and (is_jal(fl.ins[p - 1]) or
                                         (fl.ins[p - 1].op == 0 and fl.ins[p - 1].funct == 9)):
                out.add(("call", p - 1))
                continue
            _, d = uses_defs(fl.ins[p])
            if r in d:
                out.add(("def", p))
                continue
            work.append(p)
    return out


def _pieces(fl: Flow, x):
    """The entries (index 0, or an index nothing branches or falls into:
    a library function listed inside another's glabel) from which index x
    is reached (RA52)."""
    out = []
    for s in [0] + [k for k in range(1, len(fl.ins)) if not fl.preds[k]]:
        seen, work = {s}, [s]
        while work:
            for n in fl.succ[work.pop()]:
                if n not in seen:
                    seen.add(n)
                    work.append(n)
        if x in seen:
            out.append(s)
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
