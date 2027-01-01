"""resume_xform.py - make a decomp body resumable after a guest thread switch (RA43).

A guest call that can switch threads drops the port's host frames (the HLE
scheduler long-jumps to its loop); the thread later returns to the call
site through the dispatcher, where a resume override continues the body
(decomp_bodies.c). This module rewrites the body's C for that, at build
time, from the decomp checkout (the output is decomp code and is never
committed):

  * the parameters and locals live after each call that can switch (read
    on some path before being written; a backward pass over the statement
    tree) are spilled to the record in guest RAM right before the call
    (ra_dbody_rsave), and a resume label follows the call;
  * a block at the top of the body asks the runtime for a resume point
    (ra_dbody_resume_point); when there is one it reloads the variables
    from the record and jumps to that label, with the call's result taken
    from $v0;
  * a call used inside a larger statement is lifted into a temporary just
    before it, so the label can sit between the call and the rest.

It accepts only the plain C the decomp's model bodies use and refuses the
rest with a reason (`Refused`): declarations only at the top of the body,
integer scalar variables, no switch / goto / labels, a switching call only
in an expression statement, a return or the first clause of a `for` (never
in a condition or a declaration), one per statement, with no other call, assignment or
increment beside it in that statement except the calls that enclose it.
Lifting it out of such a statement keeps C's evaluation order: what
encloses the call runs after it either way, and nothing else in the
statement has an effect. RA60: `for (I; C; S) B` runs I once, before the
first C, so a call in I resumes as `{ I; } for (; C; S) B` would.

RA88: with flow=True `switch`, `goto` and labels stay as they are. C lets a
`goto` enter a switch or a loop, so a resume label can be anywhere; only the
liveness has to follow the jumps. thunk_gen.py asks for it when the body is
refused without, so the bodies taken before keep their text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

KEYWORDS_STMT = {"if", "else", "while", "for", "do", "return", "break", "continue"}
KEYWORDS_BAD = {"switch", "case", "default", "goto", "asm", "__asm__", "static", "register",
                "struct", "union", "enum", "typedef"}
TYPE_WORDS = {"int", "short", "char", "long", "signed", "unsigned", "const", "volatile",
              "psx_u32", "psx_s32", "u32", "u16", "u8", "s32", "s16", "s8", "u_long", "u_short",
              "u_char", "u_int", "uint", "uint32_t", "uint16_t", "uint8_t", "int32_t", "int16_t",
              "int8_t"}
ASSIGN_OPS = {"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>=", "++", "--"}
NOT_CALLS = {"if", "while", "for", "return", "sizeof", "switch"}

TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<id>[A-Za-z_]\w*)
  | (?P<num>0[xX][0-9A-Fa-f]+[uUlL]*|\d+[uUlL]*)
  | (?P<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
  | (?P<op><<=|>>=|->|\+\+|--|<<|>>|<=|>=|==|!=|&&|\|\||\+=|-=|\*=|/=|%=|&=|\|=|\^=|[{}()\[\];,?:=+\-*/%&|^!~<>.#])
""", re.X)


class Refused(Exception):
    pass


@dataclass
class Tok:
    kind: str
    text: str
    start: int
    end: int


def tokenize(text: str, base: int = 0) -> list[Tok]:
    out = []
    i = 0
    while i < len(text):
        m = TOKEN.match(text, i)
        if not m:
            raise Refused(f"cannot read the C at offset {base + i}: {text[i:i + 20]!r}")
        if m.lastgroup != "ws":
            out.append(Tok(m.lastgroup, m.group(0), base + m.start(), base + m.end()))
        i = m.end()
    return out


@dataclass
class Stmt:
    kind: str                     # compound, if, while, for, do, return, expr, decl, empty, jump
    first: int                    # token index of the first token
    last: int                     # token index of the last token (inclusive)
    exprs: list = field(default_factory=list)   # (kind, lo, hi) token ranges, hi exclusive
    kids: list = field(default_factory=list)


class Parser:
    def __init__(self, toks: list[Tok], flow: bool = False):
        self.t = toks
        self.flow = flow              # RA88: take switch, goto and labels

    def text(self, i):
        return self.t[i].text if i < len(self.t) else ""

    def expect(self, i, s):
        if self.text(i) != s:
            raise Refused(f"expected '{s}' near offset {self.t[min(i, len(self.t) - 1)].start}")
        return i + 1

    def until(self, i, stops):
        """Index of the first token in stops at bracket depth 0 from i."""
        depth = 0
        while i < len(self.t):
            s = self.t[i].text
            if depth == 0 and s in stops:
                return i
            if s in "([{":
                depth += 1
            elif s in ")]}":
                depth -= 1
                if depth < 0:
                    raise Refused("unbalanced brackets")
            i += 1
        raise Refused("unexpected end of the body")

    def compound(self, i) -> Stmt:
        first = i
        i = self.expect(i, "{")
        kids = []
        while self.text(i) != "}":
            s = self.item(i)
            kids.append(s)
            i = s.last + 1
        return Stmt("compound", first, i, kids=kids)

    def item(self, i) -> Stmt:
        """A statement of a list, where a label can stand (RA88: as a
        statement of its own before the one it names)."""
        if self.flow and self.t[i].kind == "id" and self.text(i + 1) == ":" and \
                self.text(i) not in KEYWORDS_BAD | KEYWORDS_STMT:
            return Stmt("label", i, i + 1)
        return self.statement(i)

    def switch(self, i) -> Stmt:
        """`switch (x) { case A: case B: ... }`; `groups`: ([label range, or
        None for default], [Stmt]) per run of labels."""
        j = self.expect(i + 1, "(")
        k = self.until(j, {")"})
        p = self.expect(k + 1, "{")
        groups = []
        while self.text(p) != "}":
            if self.text(p) in ("case", "default"):
                if not groups or groups[-1][1]:
                    groups.append(([], []))
                if self.text(p) == "default":
                    groups[-1][0].append(None)
                    p = self.expect(p + 1, ":")
                else:
                    q = self.until(p + 1, {":"})
                    groups[-1][0].append((p + 1, q))
                    p = q + 1
                continue
            if not groups:
                raise Refused("a statement before the first case of a switch")
            s = self.item(p)
            groups[-1][1].append(s)
            p = s.last + 1
        out = Stmt("switch", i, p, exprs=[("cond", j, k)], kids=[s for _, ss in groups for s in ss])
        out.groups = groups
        return out

    def statement(self, i) -> Stmt:
        s = self.text(i)
        if self.flow and s == "switch":
            return self.switch(i)
        if self.flow and s == "goto" and self.t[i + 1].kind == "id":
            return Stmt("goto", i, self.expect(i + 2, ";") - 1)
        if s in KEYWORDS_BAD:
            raise Refused(f"'{s}' in the body")
        if s == "#":
            raise Refused("a preprocessor line inside the body")
        if self.t[i].kind == "id" and self.text(i + 1) == ":":
            raise Refused("a label in the body")
        if s == "{":
            return self.compound(i)
        if s == ";":
            return Stmt("empty", i, i)
        if s in ("if", "while"):
            j = self.expect(i + 1, "(")
            k = self.until(j, {")"})
            body = self.statement(k + 1)
            kids = [body]
            last = body.last
            if s == "if" and self.text(last + 1) == "else":
                other = self.statement(last + 2)
                kids.append(other)
                last = other.last
            return Stmt(s, i, last, exprs=[("cond", j, k)], kids=kids)
        if s == "for":
            j = self.expect(i + 1, "(")
            a = self.until(j, {";"})
            b = self.until(a + 1, {";"})
            c = self.until(b + 1, {")"})
            body = self.statement(c + 1)
            return Stmt("for", i, body.last, exprs=[("init", j, a), ("cond", a + 1, b), ("cond", b + 1, c)],
                        kids=[body])
        if s == "do":
            body = self.statement(i + 1)
            j = self.expect(body.last + 1, "while")
            j = self.expect(j, "(")
            k = self.until(j, {")"})
            end = self.expect(k + 1, ";") - 1
            return Stmt("do", i, end, exprs=[("cond", j, k)], kids=[body])
        if s == "return":
            k = self.until(i + 1, {";"})
            return Stmt("return", i, k, exprs=[("expr", i + 1, k)])
        if s in ("break", "continue"):
            return Stmt("jump", i, self.expect(i + 1, ";") - 1)
        k = self.until(i, {";"})
        if s in TYPE_WORDS:
            return Stmt("decl", i, k, exprs=[("decl", i, k)])
        return Stmt("expr", i, k, exprs=[("expr", i, k)])


def calls_in(toks, lo, hi):
    """(name, name index, close-paren index) of every call in [lo, hi)."""
    out = []
    for i in range(lo, hi):
        t = toks[i]
        if t.kind == "id" and t.text not in NOT_CALLS and t.text not in TYPE_WORDS and \
                i + 1 < hi and toks[i + 1].text == "(":
            depth, j = 0, i + 1
            while j < hi:
                if toks[j].text == "(":
                    depth += 1
                elif toks[j].text == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            out.append((t.text, i, j))
    return out


def walk(s: Stmt):
    yield s
    for k in s.kids:
        yield from walk(k)


@dataclass
class Var:
    name: str
    ctype: str


@dataclass
class Point:
    n: int                        # resume point (1-based)
    callee: str
    stmt: Stmt
    call: tuple                   # (name, name index, close index)
    lo: int = 0                   # the expression holding the call: [lo, hi)
    hi: int = 0
    init: bool = False            # RA60: in the first clause of a `for`


def declarators(toks, lo, hi):
    """`type a, b, c` -> (type text, [names]); integer scalars only."""
    j = lo
    words = []
    while j < hi and toks[j].text in TYPE_WORDS:
        words.append(toks[j].text)
        j += 1
    if not words:
        raise Refused(f"declaration with a type the tool does not know at offset {toks[lo].start}")
    names = []
    while j < hi:
        if toks[j].kind != "id":
            raise Refused(f"declaration `{' '.join(x.text for x in toks[lo:hi])}`: only plain integer "
                          "variables (no pointers, arrays or initializers)")
        names.append(toks[j].text)
        j += 1
        if j < hi:
            if toks[j].text != ",":
                raise Refused(f"declaration `{' '.join(x.text for x in toks[lo:hi])}`: only plain integer "
                              "variables (no pointers, arrays or initializers)")
            j += 1
    ctype = " ".join(w for w in words if w not in ("const", "volatile"))
    return ctype, names


def param_vars(params: str):
    out = []
    for p in params.split(","):
        p = p.strip()
        if p in ("", "void"):
            continue
        m = re.fullmatch(r"(.*?)(\w+)", p)
        words = m.group(1).split() if m else []
        if not m or not words or any(w not in TYPE_WORDS for w in words) or "*" in p or "[" in p:
            raise Refused(f"parameter `{p}`: only integer scalars")
        out.append(Var(m.group(2), " ".join(w for w in words if w not in ("const", "volatile"))))
    return out


@dataclass
class Plan:
    """What the transform found: the variables and the resume points, with
    the variables each point spills (those live after its call)."""
    vars: list
    points: list
    fn_start: int                 # offset of the definition in the text
    open_brace: int               # offset of the body's '{'
    close_brace: int              # offset of the body's '}'
    after_decls: int              # offset where the resume block goes
    toks: list
    live: dict = field(default_factory=dict)    # point n -> [Var] spilled there
    again: dict = field(default_factory=dict)   # RA81: point n -> [(Var, expression)] formed again

    @property
    def record_words(self):
        """Variable words of the largest record (the record is per point)."""
        return max((len(v) for v in self.live.values()), default=0)


# ---- liveness -----------------------------------------------------------------
# A point spills only the variables live after its call: read on some path
# before being written. Statements are the structured subset the parser
# accepts, so a backward pass over the tree (RA88: repeated until what is
# live at each label no longer grows, when there are gotos) is exact up to expressions: an expression statement `x = ...` writes x after
# reading its right side; any other mention of a variable is a read
# (`x += 1`, `x++`, `f(x = y)` read x too, which only keeps it longer).
# A variable whose address is taken (`&x`) is live everywhere.

def _uses(toks, lo, hi, names):
    return {toks[j].text for j in range(lo, hi)
            if toks[j].kind == "id" and toks[j].text in names and
            not (j > lo and toks[j - 1].text in (".", "->"))}


def _lead(toks, lo, hi, names):
    """The variable `x` of an expression `x = ...` in [lo, hi), else None."""
    if hi - lo >= 3 and toks[lo].kind == "id" and toks[lo].text in names and toks[lo + 1].text == "=":
        return toks[lo].text
    return None


class _Liveness:
    def __init__(self, toks, names):
        self.toks, self.names = toks, set(names)
        self.out = {}                       # id(stmt) -> live after it
        self.init_out = {}                  # id(for stmt) -> live after its first clause
        self.labels = {}                    # RA88: label -> live there

    def body(self, s):
        while True:
            before = dict(self.labels)
            self.stmt(s, set(), set(), set())
            if self.labels == before:
                return

    def expr(self, lo, hi, out):
        x = _lead(self.toks, lo, hi, self.names)
        if x is not None:
            return (out - {x}) | _uses(self.toks, lo + 2, hi, self.names)
        return out | _uses(self.toks, lo, hi, self.names)

    def stmt(self, s, out, brk, cont):
        self.out[id(s)] = out
        k = s.kind
        if k == "compound":
            for kid in reversed(s.kids):
                out = self.stmt(kid, out, brk, cont)
            return out
        if k in ("empty", "decl"):
            return out
        if k == "label":
            name = self.toks[s.first].text
            self.labels[name] = self.labels.get(name, set()) | out
            return out
        if k == "goto":
            return set(self.labels.get(self.toks[s.first + 1].text, ()))
        if k == "switch":
            c = _uses(self.toks, s.exprs[0][1], s.exprs[0][2], self.names)
            starts = set() if any(None in labels for labels, _ in s.groups) else set(out)
            live = out                      # the last group falls out of the switch
            for _, ss in reversed(s.groups):
                for kid in reversed(ss):
                    live = self.stmt(kid, live, out, cont)
                starts |= live
            return c | starts
        if k == "expr":
            return self.expr(s.exprs[0][1], s.exprs[0][2], out)
        if k == "return":
            return _uses(self.toks, s.exprs[0][1], s.exprs[0][2], self.names)
        if k == "jump":
            return brk if self.toks[s.first].text == "break" else cont
        if k == "if":
            c = _uses(self.toks, s.exprs[0][1], s.exprs[0][2], self.names)
            t = self.stmt(s.kids[0], out, brk, cont)
            e = self.stmt(s.kids[1], out, brk, cont) if len(s.kids) > 1 else out
            return c | t | e
        if k == "while":
            c = _uses(self.toks, s.exprs[0][1], s.exprs[0][2], self.names)
            head = c | out                  # live before the condition
            while True:
                b = self.stmt(s.kids[0], head, out, head)
                new = c | out | b
                if new == head:
                    return head
                head = new
        if k == "do":
            c = _uses(self.toks, s.exprs[0][1], s.exprs[0][2], self.names)
            head = c | out
            while True:
                b = self.stmt(s.kids[0], head, out, head)
                new = c | out | b
                if new == head:
                    return b
                head = new
        if k == "for":
            (_, ilo, ihi), (_, clo, chi), (_, slo, shi) = s.exprs
            c = _uses(self.toks, clo, chi, self.names)
            leave = out if chi > clo else set()     # for (;;) leaves only by break
            head = c | leave
            while True:
                step = self.expr(slo, shi, head)
                b = self.stmt(s.kids[0], step, out, step)
                new = c | leave | b
                if new == head:
                    self.init_out[id(s)] = head
                    return self.expr(ilo, ihi, head)
                head = new
        raise Refused(f"liveness: unexpected statement {k}")


def _address_taken(toks, names):
    out = set()
    for j in range(1, len(toks)):
        if toks[j].text in names and toks[j - 1].text == "&" and \
                (j < 2 or toks[j - 2].kind == "op" and toks[j - 2].text not in (")", "]")):
            out.add(toks[j].text)
    return out


def point_live(toks, body, points, vars_):
    """point n -> the variables (in declaration order) live after its call."""
    names = [v.name for v in vars_]
    lv = _Liveness(toks, names)
    lv.body(body)
    addr = _address_taken(toks, set(names))
    out = {}
    for pt in points:
        s = pt.stmt
        _, a, b = pt.call
        lo, hi = pt.lo, pt.hi
        x = _lead(toks, lo, hi, set(names)) if s.kind == "expr" or pt.init else None
        start = lo + 2 if x is not None else lo
        rest = _uses(toks, start, a, lv.names) | _uses(toks, b + 1, hi, lv.names)
        after = lv.init_out[id(s)] if pt.init else lv.out.get(id(s), set())
        if s.kind == "return":
            live = rest
        else:
            live = rest | (after - ({x} if x else set()))
        live |= addr
        out[pt.n] = [v for v in vars_ if v.name in live]
    return out


def frame_addresses(toks, names):
    """RA81: variable -> `psx_frame_record(...)` for each variable whose only
    write is that call with constant arguments: an address in the body's own
    frame, the same whenever it is formed."""
    out = {}
    for x in names:
        at = [j for j in range(len(toks)) if toks[j].text == x and toks[j].kind == "id" and
              (toks[j + 1].text in ASSIGN_OPS or toks[j - 1].text in ("++", "--", "&"))]
        if len(at) != 1 or toks[at[0] + 1].text != "=" or toks[at[0] + 2].text != "psx_frame_record":
            continue
        j = at[0] + 3
        args = []
        while toks[j].text != ";":
            args.append(toks[j])
            j += 1
        if [t.kind for t in args] == ["op", "num", "op", "num", "op", "num", "op"] and \
                [t.text for t in args[::2]] == ["(", ",", ",", ")"]:
            out[x] = "psx_frame_record" + "".join(t.text + (" " if t.text == "," else "") for t in args)
    return out


def plan(text: str, fn_name: str, hazardous: set[str], again: bool = False, flow: bool = False) -> Plan:
    """Analyse fn_name in text (comments stripped) for the hazardous callee names.
    again (RA81): form the addresses of frame records again at a resume
    instead of spilling them, for a body whose record does not fit. flow
    (RA88): take switch, goto and labels."""
    m = re.search(r"(?:^|\n)[^\n;{}]*\b" + re.escape(fn_name) + r"\s*\(([^()]*)\)\s*\{", text)
    if not m:
        raise Refused(f"definition of {fn_name} not found")
    params = param_vars(m.group(1))
    ob = m.end() - 1
    depth, i = 0, ob
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                break
        i += 1
    cb = i
    toks = tokenize(text[ob:cb + 1], ob)
    p = Parser(toks, flow)
    body = p.compound(0)
    gone = {toks[s.first + 1].text for s in walk(body) if s.kind == "goto"} - \
        {toks[s.first].text for s in walk(body) if s.kind == "label"}
    if gone:
        raise Refused(f"no label {min(gone)}")
    locals_, seen_stmt = [], False
    after_decls = toks[0].end
    for s in body.kids:
        if s.kind == "decl":
            if seen_stmt:
                raise Refused("a declaration after a statement")
            ctype, names = declarators(toks, s.first, s.last)
            locals_ += [Var(n, ctype) for n in names]
            after_decls = toks[s.last].end
        else:
            seen_stmt = True
    for s in walk(body):
        if s.kind == "decl" and s not in body.kids:
            raise Refused("a declaration inside a nested block")
    names = [v.name for v in params + locals_]
    if len(set(names)) != len(names):
        raise Refused("a local shadows a parameter")
    points = []
    for s in walk(body):
        for kind, lo, hi in s.exprs:
            hz = [c for c in calls_in(toks, lo, hi) if c[0] in hazardous]
            if not hz:
                continue
            if kind not in ("expr", "init"):
                raise Refused(f"a call to {hz[0][0]} in a {('condition' if kind == 'cond' else 'declaration')}")
            if len(hz) > 1:
                raise Refused(f"two calls that can switch threads in one statement ({hz[0][0]}, {hz[1][0]})")
            call = hz[0]
            # Beside the call: no effect. Calls only around it; one plain
            # assignment to a variable at the start.
            for name, a, b in calls_in(toks, lo, hi):
                if (a, b) == (call[1], call[2]):
                    continue
                if a < call[1] and b > call[2]:
                    continue               # encloses the call: runs after it either way
                if call[1] < a and b < call[2]:
                    continue               # inside the call's arguments: before it either way
                raise Refused(f"the statement with {call[0]} also calls {name}")
            for j in range(lo, hi):
                if toks[j].text in ASSIGN_OPS:
                    inside = call[1] < j < call[2]
                    lead = (j == lo + 1 and toks[j].text == "=" and toks[lo].kind == "id" and
                            toks[lo].text in names and (s.kind == "expr" or kind == "init"))
                    if inside or not lead:
                        raise Refused(f"the statement with {call[0]} assigns or increments beside the call")
            points.append(Point(len(points) + 1, call[0], s, call, lo, hi, kind == "init"))
    if not points:
        raise Refused("no call that can switch threads in the C")
    vars_ = params + locals_
    live, frames = point_live(toks, body, points, vars_), {}
    if again:
        fa = frame_addresses(toks, names)
        frames = {n: [(v, fa[v.name]) for v in vs if v.name in fa] for n, vs in live.items()}
        live = {n: [v for v in vs if v.name not in fa] for n, vs in live.items()}
    return Plan(vars_, points, m.start(), ob, cb, after_decls, toks, live, frames)


def rewrite(text: str, pl: Plan, ret_types: dict[str, str], ret_kind: dict[str, str]) -> str:
    """The body with resume points. ret_types: callee name -> its C return
    type text; ret_kind: 'void' | 'pointer' | 'signed' | 'unsigned'."""
    toks = pl.toks
    edits = []                      # (start, end, replacement)
    temps = []
    for pt in pl.points:
        s = pt.stmt
        name, a, b = pt.call
        lo, hi = pt.lo, pt.hi
        stmt_start, stmt_end = toks[s.first].start, toks[s.last].end
        if pt.init:
            # RA60: `for (I; C; S) B` -> `{ I; } for (; C; S) B`: the edit
            # covers `for (` and I, and leaves I's `;` to the loop
            stmt_end = toks[hi].start
        call_txt = text[toks[a].start:toks[b].end]
        live = pl.live[pt.n]
        if live:
            spill = ", ".join(f"(unsigned int)({v.name})" for v in live)
            save = f"ra_dbody_rsave({pt.n}u, (const unsigned int[]){{ {spill} }}, {len(live)}u);"
        else:
            save = f"ra_dbody_rsave({pt.n}u, 0, 0u);"
        whole = (a == lo and b == hi - 1 and (s.kind == "expr" or pt.init))
        head = text[toks[lo].start:toks[a].start] if pt.init else text[stmt_start:toks[a].start]
        tail = (text[toks[b].end:toks[hi - 1].end] + ";") if pt.init else text[toks[b].end:stmt_end]
        loop = " for (" if pt.init else ""
        if whole:
            new = f"{{ {save} {call_txt}; ra_resume_{pt.n}: ; }}{loop}"
        else:
            if ret_kind[name] == "void":
                raise Refused(f"the void call {name} is used inside an expression")
            tmp = f"ra_rt_{pt.n}"
            temps.append((tmp, ret_types[name], name))
            rest = head + tmp + tail
            new = f"{{ {save} {tmp} = {call_txt}; ra_resume_{pt.n}: {rest} }}{loop}"
        edits.append((stmt_start, stmt_end, new))
    lines = []
    for tmp, ctype, _ in temps:
        lines.append(f"    {ctype} {tmp};")
    lines.append("    {")
    lines.append("        const unsigned int ra_rp_ = ra_dbody_resume_point();")
    lines.append("        if (ra_rp_) {")
    lines.append("            switch (ra_rp_) {")
    for pt in pl.points:
        lines.append(f"            case {pt.n}u:")
        for i, v in enumerate(pl.live[pt.n]):
            lines.append(f"                {v.name} = ({v.ctype})ra_dbody_rvar({i}u);")
        for v, x in pl.again.get(pt.n, []):
            lines.append(f"                {v.name} = {x};")
        tmp = next((t for t in temps if t[0] == f"ra_rt_{pt.n}"), None)
        if tmp:
            k = ret_kind[pt.call[0]]
            v0 = "ra_dbody_resume_v0()"
            val = f"({tmp[1]})ra_dbody_host_ptr({v0})" if k == "pointer" else f"({tmp[1]}){v0}"
            lines.append(f"                {tmp[0]} = {val};")
        lines.append(f"                goto ra_resume_{pt.n};")
    lines.append("            default:")
    lines.append("                break;")
    lines.append("            }")
    lines.append("        }")
    lines.append("    }")
    edits.append((pl.after_decls, pl.after_decls, "\n" + "\n".join(lines) + "\n"))
    out = text
    for st, en, rep in sorted(edits, key=lambda e: e[0], reverse=True):
        out = out[:st] + rep + out[en:]
    return out


# no parameter names: a frame view's macro (RA64, `#define n ...`) comes first
PROTOS = """/* RA43 resume runtime (native/decomp_bodies.c) */
void ra_dbody_rsave(unsigned int, const unsigned int *, unsigned int);
unsigned int ra_dbody_resume_point(void);
unsigned int ra_dbody_rvar(unsigned int);
unsigned int ra_dbody_resume_v0(void);
void *ra_dbody_host_ptr(unsigned int);
"""
