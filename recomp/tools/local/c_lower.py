"""c_lower.py - put every guest call of a body in a statement of its own (RA81).

resume_xform.py (RA43) can place a resume point only at a call that is a
statement, the right side of a plain assignment, or enclosed by operations
that run after it. A call in a condition, beside an assignment or an
increment, or inside a `switch` has no such place. This module rewrites a
function's C so that every call to one of `names` is one: `f(a);` or
`t = f(a);`, with no effect left in its arguments. The meaning is C's own:

  * `&&`, `||`, `?:`, `,` and GCC statement expressions keep their order: what
    C runs only sometimes stays under an `if`;
  * `while (c) S` becomes `for (;;) { if (!(c)) break; S }`, a `do` or the
    last clause of a `for` takes the call at the end of its body (refused
    when the body has a `continue`, which would skip it);
  * a `switch` whose groups all end in a break or a return becomes an
    if / else chain (a group that falls through is refused);
  * declarations inside blocks move to the top (refused when a name repeats),
    their initializers stay in place as assignments.

Where C leaves the order open (two operands, two arguments) the calls and
effects run first, left to right. The differential check compares the result
with the original either way.

RA88, flow=True: a `switch`, `goto` and labels stay as they are (a case may
fall through), and a `continue` that would skip a call put at the end of a
loop's body becomes a `goto` to it.

It runs only on a body resume_xform.plan refuses as written, so the others
keep their text. The output is decomp code, written at build time and never
committed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import resume_xform as rx
from resume_xform import Refused

BINARY = [{"||"}, {"&&"}, {"|"}, {"^"}, {"&"}, {"==", "!="}, {"<", ">", "<=", ">="}, {"<<", ">>"},
          {"+", "-"}, {"*", "/", "%"}]
ASSIGN = rx.ASSIGN_OPS - {"++", "--"}


@dataclass
class E:
    """One expression: tokens [lo, hi) and its operands in source order."""
    kind: str
    lo: int
    hi: int
    kids: list = field(default_factory=list)
    op: str = ""


class Parser(rx.Parser):
    """resume_xform's statement parser with `switch`, and expressions."""

    def statement(self, i):
        return self.switch(i) if self.text(i) == "switch" else super().statement(i)

    # ---- expressions
    def expression(self, lo, hi) -> E:
        e, i = self.comma(lo)
        if i != hi:
            raise Refused(f"cannot read the expression at offset {self.t[min(i, len(self.t) - 1)].start}")
        return e

    def comma(self, i):
        e, i = self.assignment(i)
        while self.text(i) == ",":
            r, j = self.assignment(i + 1)
            e, i = E("comma", e.lo, j, [e, r]), j
        return e, i

    def assignment(self, i):
        a, i = self.conditional(i)
        if self.text(i) in ASSIGN:
            r, j = self.assignment(i + 1)
            return E("assign", a.lo, j, [a, r], self.text(i)), j
        return a, i

    def conditional(self, i):
        c, i = self.binary(i, 0)
        if self.text(i) != "?":
            return c, i
        a, i = self.comma(i + 1)
        i = self.expect(i, ":")
        b, i = self.conditional(i)
        return E("cond", c.lo, i, [c, a, b]), i

    def binary(self, i, level):
        if level == len(BINARY):
            return self.unary(i)
        a, i = self.binary(i, level + 1)
        while self.text(i) in BINARY[level]:
            op = self.text(i)
            b, i = self.binary(i + 1, level + 1)
            a = E({"&&": "and", "||": "or"}.get(op, "bin"), a.lo, i, [a, b], op)
        return a, i

    def cast_end(self, i):
        """The index after `(type)` at i, or None."""
        j = i + 1
        while self.text(j) in rx.TYPE_WORDS or self.text(j) == "void" or (j > i + 1 and self.text(j) == "*"):
            j += 1
        return j + 1 if j > i + 1 and self.text(j) == ")" else None

    def unary(self, i):
        s = self.text(i)
        if s in ("++", "--"):
            e, j = self.unary(i + 1)
            return E("pre", i, j, [e], s), j
        if s in ("-", "+", "!", "~", "*", "&"):
            e, j = self.unary(i + 1)
            return E("un", i, j, [e], s), j
        if s == "sizeof":
            raise Refused("sizeof in an expression to lower")
        if s == "(":
            j = self.cast_end(i)
            if j is not None:
                e, k = self.unary(j)
                return E("cast", i, k, [e], " ".join(t.text for t in self.t[i + 1:j - 1])), k
        return self.postfix(i)

    def postfix(self, i):
        lo, t = i, self.t[i] if i < len(self.t) else None
        if t is None:
            raise Refused("unexpected end of an expression")
        if t.text == "(" and self.text(i + 1) == "{":
            c = self.compound(i + 1)
            j = self.expect(c.last + 1, ")")
            e = E("stmts", i, j, [])
            e.body = c
        elif t.text == "(":
            x, j = self.comma(i + 1)
            j = self.expect(j, ")")
            e = E("paren", i, j, [x])
        elif t.kind == "id" and t.text not in rx.TYPE_WORDS | rx.KEYWORDS_STMT | rx.KEYWORDS_BAD:
            if self.text(i + 1) == "(":
                j, args = i + 2, []
                while self.text(j) != ")":
                    a, j = self.assignment(j)
                    args.append(a)
                    if self.text(j) == ",":
                        j += 1
                    elif self.text(j) != ")":
                        raise Refused(f"cannot read the arguments of {t.text}")
                e, j = E("call", i, j + 1, args, t.text), j + 1
            else:
                e, j = E("name", i, i + 1, [], t.text), i + 1
        elif t.kind in ("num", "str"):
            e, j = E("atom", i, i + 1), i + 1
        elif t.text in rx.TYPE_WORDS:           # a type passed to a macro (PSX_PTR)
            j = i
            while self.text(j) in rx.TYPE_WORDS or self.text(j) == "*":
                j += 1
            return E("atom", i, j), j
        else:
            raise Refused(f"cannot read the expression at offset {t.start}")
        while True:
            s = self.text(j)
            if s == "[":
                x, j = self.comma(j + 1)
                j = self.expect(j, "]")
                e = E("index", lo, j, [e, x])
            elif s in (".", "->"):
                j += 2
                e = E("member", lo, j, [e])
            elif s in ("++", "--"):
                j += 1
                e = E("post", lo, j, [e], s)
            else:
                return e, j


def bare(e: E) -> E:
    while e.kind == "paren":
        e = e.kids[0]
    return e


def _jumps(s, word, toks):
    """True when a `word` (break / continue) under s leaves or continues the
    statement around s (a nested loop takes both, a nested switch a break)."""
    if s.kind == "jump":
        return toks[s.first].text == word
    if s.kind in ("while", "for", "do") or (s.kind == "switch" and word == "break"):
        return False
    return any(_jumps(k, word, toks) for k in s.kids)


class Lower:
    def __init__(self, text, toks, names, rets, params, flow=False):
        self.text, self.toks, self.names, self.rets = text, toks, set(names), rets
        self.p = Parser(toks, flow)
        self.flow = flow
        self.cont = None                    # RA88: the label a `continue` goes to, or None
        self.vars = {v.name: v.ctype for v in params}
        self.decls = []                     # (type, name) in the order met
        self.out = []
        self.n = 0
        self.taken = {t.text for t in toks if t.kind == "id"}

    # ---- text and names
    def src(self, lo, hi):
        return self.text[self.toks[lo].start:self.toks[hi - 1].end] if hi > lo else ""

    def temp(self, ctype):
        while True:
            self.n += 1
            name = f"ra_lt_{self.n}"
            if name not in self.taken:
                break
        self.declare(ctype, name)
        return name

    def declare(self, ctype, name):
        if name in self.vars:
            raise Refused(f"two declarations of {name}")
        self.vars[name] = ctype
        self.decls.append((ctype, name))

    def emit(self, line):
        self.out.append(line)

    def block(self, fn):
        """The lines fn emits, apart."""
        keep, self.out = self.out, []
        try:
            fn()
            return self.out
        finally:
            self.out = keep

    # ---- what has to move
    def need(self, e: E, force=False):
        if e.kind == "call" and e.op in self.names:
            return True
        if force and (e.kind in ("assign", "pre", "post")):
            return True
        if e.kind == "stmts":
            return force or any(t.kind == "id" and t.text in self.names for t in self.toks[e.lo:e.hi])
        return any(self.need(k, force) for k in e.kids)

    def splice(self, e: E, force):
        """e's text with its operands lowered."""
        out, at = "", self.toks[e.lo].start
        for k in e.kids:
            out += self.text[at:self.toks[k.lo].start] + self.value(k, force)
            at = self.toks[k.hi - 1].end
        return out + self.text[at:self.toks[e.hi - 1].end]

    # ---- expressions
    def call(self, e: E):
        return f"{e.op}({', '.join(self.value(a, True) for a in e.kids)})"

    def value(self, e: E, force=False):
        """Emit what e has to run first; the text of its value after that."""
        if not self.need(e, force):
            return self.src(e.lo, e.hi)
        k = e.kind
        if k == "call" and e.op in self.names:
            ctype, kind = self.rets[e.op]
            if kind == "void":
                raise Refused(f"the void call {e.op} is used inside an expression")
            if kind == "pointer" or any(w not in rx.TYPE_WORDS for w in ctype.split()):
                raise Refused(f"the call {e.op} inside an expression returns {ctype}")
            c = self.call(e)
            t = self.temp(ctype)
            self.emit(f"{t} = {c};")
            return t
        if k == "bin" and e.op in ("==", "!=") and self.src(e.kids[1].lo, e.kids[1].hi) == "0":
            x = bare(e.kids[0])
            if x.kind == "call" and x.op in self.names and self.rets[x.op][1] == "pointer":
                # a host pointer stays inside the statement: only the test is kept
                c = self.call(x)
                t = self.temp("int")
                self.emit(f"{t} = ({c} {e.op} 0);")
                return t
        if k in ("and", "or") and self.need(e.kids[1], force):
            a = self.value(e.kids[0], force)
            t = self.temp("int")

            def right():
                b = self.value(e.kids[1], force)
                self.emit(f"{t} = (({b}) != 0);")
            self.emit(f"{t} = {int(k == 'or')};")
            self.emit(f"if ({a}) {{" if k == "and" else f"if (!({a})) {{")
            self.out += self.block(right)
            self.emit("}")
            return t
        if k == "cond" and (self.need(e.kids[1], force) or self.need(e.kids[2], force)):
            types = {bare(x).op if bare(x).kind == "cast" else None for x in e.kids[1:]}
            if len(types) != 1 or None in types or any(w in next(iter(types)) for w in ("*", "void")):
                raise Refused("a call in an arm of `?:` whose type the tool does not know")
            t = self.temp(next(iter(types)))
            self.choose(e, lambda x: self.emit(f"{t} = {self.value(x, force)};"), force)
            return t
        if k == "comma":
            self.effect(e.kids[0])
            return self.value(e.kids[1], force)
        if k == "assign":
            x = bare(e.kids[0])
            if x.kind != "name" or x.op not in self.vars:
                raise Refused("a call beside an assignment to memory inside an expression")
            self.emit(f"{x.op} {e.op} {self.value(e.kids[1], force)};")
            return x.op
        if k in ("pre", "post"):
            x = bare(e.kids[0])
            if x.kind != "name" or x.op not in self.vars:
                raise Refused("a call beside an increment of memory inside an expression")
            if k == "pre":
                self.emit(f"{e.op}{x.op};")
                return x.op
            t = self.temp(self.vars[x.op])
            self.emit(f"{t} = {x.op};")
            self.emit(f"{x.op}{e.op};")
            return t
        if k == "stmts":
            kids = e.body.kids
            if not kids or kids[-1].kind != "expr":
                raise Refused("a statement expression without a value")
            for s in kids[:-1]:
                self.stmt(s)
            _, lo, hi = kids[-1].exprs[0]
            return self.value(self.p.expression(lo, hi), force)
        return self.splice(e, force)

    def choose(self, e: E, arm, force=False):
        c = self.value(e.kids[0], force)
        self.emit(f"if ({c}) {{")
        self.out += self.block(lambda: arm(e.kids[1]))
        self.emit("} else {")
        self.out += self.block(lambda: arm(e.kids[2]))
        self.emit("}")

    def effect(self, e: E):
        """e as a statement: its value is not used."""
        x = bare(e)
        while x.kind == "cast":
            x = bare(x.kids[0])
        if not self.need(e):
            self.emit(self.src(e.lo, e.hi) + ";")
        elif x.kind == "call" and x.op in self.names:
            self.emit(self.call(x) + ";")
        elif x.kind == "comma":
            self.effect(x.kids[0])
            self.effect(x.kids[1])
        elif x.kind == "cond":
            self.choose(x, self.effect)
        elif x.kind in ("and", "or"):
            a = self.value(x.kids[0])
            self.emit(f"if ({a}) {{" if x.kind == "and" else f"if (!({a})) {{")
            self.out += self.block(lambda: self.effect(x.kids[1]))
            self.emit("}")
        elif x.kind == "stmts":
            for s in x.body.kids:
                self.stmt(s)
        elif x.kind == "assign" and not self.need(x.kids[0]):
            self.emit(f"{self.src(x.kids[0].lo, x.kids[0].hi)} {x.op} {self.value(x.kids[1])};")
        else:
            self.emit(self.value(e) + ";")

    # ---- statements
    def expr_of(self, rng):
        return self.p.expression(rng[1], rng[2]) if rng[2] > rng[1] else None

    def declaration(self, s):
        """Hoist it; the initializers run in place."""
        lo, hi = s.first, s.last
        j, words = lo, []
        while self.toks[j].text in rx.TYPE_WORDS:
            words.append(self.toks[j].text)
            j += 1
        ctype = " ".join(w for w in words if w not in ("const", "volatile"))
        while j < hi:
            if self.toks[j].kind != "id":
                raise Refused(f"declaration `{self.src(lo, hi)}`: only integer variables")
            name = self.toks[j].text
            j += 1
            if self.p.text(j) == "=":
                e, k = self.p.assignment(j + 1)
                self.declare(ctype, name)
                self.emit(f"{name} = {self.value(e)};")
                j = k
            else:
                self.declare(ctype, name)
            if j < hi:
                if self.toks[j].text != ",":
                    raise Refused(f"declaration `{self.src(lo, hi)}`: only integer variables")
                j += 1

    def body(self, s):
        self.out += self.block(lambda: [self.stmt(k) for k in (s.kids if s.kind == "compound" else [s])])

    def loop_body(self, s, last):
        """A loop's body; last: lowered code follows it, which a `continue`
        has to reach (RA88: by a goto)."""
        keep, self.cont = self.cont, None
        if last and _jumps(s, "continue", self.toks):
            self.n += 1
            self.cont = f"ra_lc_{self.n}"
        self.body(s)
        if self.cont:
            self.emit(f"{self.cont}: ;")
        self.cont = keep

    def leave_unless(self, e):
        c = self.value(e)
        self.emit(f"if (!({c})) break;")

    def stmt(self, s):
        k = s.kind
        if k == "compound":
            self.emit("{")
            self.body(s)
            self.emit("}")
        elif k == "decl":
            self.declaration(s)
        elif k == "empty":
            self.emit(";")
        elif k == "jump":
            word = self.toks[s.first].text
            self.emit(f"goto {self.cont};" if self.cont and word == "continue" else word + ";")
        elif k == "label":
            self.emit(f"{self.toks[s.first].text}: ;")
        elif k == "goto":
            self.emit(f"goto {self.toks[s.first + 1].text};")
        elif k == "expr":
            self.effect(self.expr_of(s.exprs[0]))
        elif k == "return":
            e = self.expr_of(s.exprs[0])
            self.emit("return;" if e is None else f"return {self.value(e)};")
        elif k == "if":
            c = self.value(self.expr_of(s.exprs[0]))
            self.emit(f"if ({c}) {{")
            self.body(s.kids[0])
            if len(s.kids) > 1:
                self.emit("} else {")
                self.body(s.kids[1])
            self.emit("}")
        elif k == "while":
            e = self.expr_of(s.exprs[0])
            if self.need(e):
                self.emit("for (;;) {")
                self.leave_unless(e)
            else:
                self.emit(f"while ({self.src(e.lo, e.hi)}) {{")
            self.loop_body(s.kids[0], False)
            self.emit("}")
        elif k == "do":
            e = self.expr_of(s.exprs[0])
            self.emit("do {")
            self.loop_body(s.kids[0], self.flow and self.need(e))
            if self.need(e) and not self.flow and _jumps(s.kids[0], "continue", self.toks):
                raise Refused("a call in the condition of a do loop with a continue")
            self.emit(f"}} while ({self.value(e)});")
        elif k == "for":
            self.loop(s)
        elif k == "switch":
            self.switch(s)
        else:
            raise Refused(f"unexpected statement {k}")

    def loop(self, s):
        init, cond, step = (self.expr_of(r) for r in s.exprs)
        texts = ["" if e is None else self.src(e.lo, e.hi) for e in (init, cond, step)]
        if init is not None and self.need(init):
            self.effect(init)
            texts[0] = ""
        test = cond is not None and self.need(cond)
        last = step is not None and self.need(step)
        if last and not self.flow and _jumps(s.kids[0], "continue", self.toks):
            raise Refused("a call in the last clause of a for loop with a continue")
        self.emit(f"for ({texts[0]}; {'' if test else texts[1]}; {'' if last else texts[2]}) {{")
        if test:
            self.leave_unless(cond)
        self.loop_body(s.kids[0], self.flow and last)
        if last:
            self.effect(step)
        self.emit("}")

    def switch(self, s):
        e = self.expr_of(s.exprs[0])
        if self.flow:
            self.emit(f"switch ({self.value(e)}) {{")
            for labels, ss in s.groups:
                for r in labels:
                    self.emit("default:" if r is None else f"case {self.src(*r)}:")
                for k in ss:
                    self.stmt(k)
                if not ss:
                    self.emit(";")
            self.emit("}")
            return
        x = bare(e)
        t = self.temp(x.op if x.kind == "cast" and "*" not in x.op else "int")
        self.emit(f"{t} = {self.value(e)};")
        arms, other = [], None
        for n, (labels, ss) in enumerate(s.groups):
            ss = list(ss)
            if len(ss) == 1 and ss[0].kind == "compound":
                ss = list(ss[0].kids)
            end = ss[-1] if ss else None
            brk = end is not None and end.kind == "jump" and self.toks[end.first].text == "break"
            if n + 1 < len(s.groups) and not brk and not (end is not None and end.kind in ("return", "jump")):
                raise Refused("a switch case that falls through")
            if brk:
                ss = ss[:-1]
            if any(_jumps(k, "break", self.toks) for k in ss):
                raise Refused("a break inside a switch case")
            if None in labels:
                other = ss
            else:
                arms.append((labels, ss))
        word = "if"
        for labels, ss in arms:
            test = " || ".join(f"{t} == ({self.src(lo, hi)})" for lo, hi in labels)
            self.emit(f"{word} ({test}) {{")
            for k in ss:
                self.stmt(k)
            word = "} else if"
        if other is not None and arms:
            self.emit("} else {")
        for k in other or []:
            self.stmt(k)
        if arms:
            self.emit("}")


def lower(text: str, fn_name: str, names, rets, flow: bool = False) -> str:
    """text with fn_name's body rewritten so that each call to one of names is
    a statement or the right side of an assignment. rets: callee name ->
    (C return type, 'void' | 'pointer' | 'signed' | 'unsigned'). flow (RA88):
    keep switch, goto and labels."""
    m = re.search(r"(?:^|\n)[^\n;{}]*\b" + re.escape(fn_name) + r"\s*\(([^()]*)\)\s*\{", text)
    if not m:
        raise Refused(f"definition of {fn_name} not found")
    ob, depth, i = m.end() - 1, 0, m.end() - 1
    while i < len(text):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            break
        i += 1
    toks = rx.tokenize(text[ob:i + 1], ob)
    lo = Lower(text, toks, names, rets, rx.param_vars(m.group(1)), flow)
    for s in lo.p.compound(0).kids:
        lo.stmt(s)
    lines, ind = [], 1
    for t, n in lo.decls:
        lines.append(f"    {t} {n};")
    for x in lo.out:
        ind -= x.startswith("}")
        lines.append("    " * ind + x)
        ind += x.endswith("{")
    return text[:ob] + "{\n" + "\n".join(lines) + "\n" + text[i:]
