"""c_flow.py - which call of a C function is which `jal` of its listing (RA88).

thunk_gen.py has to know, for each C call, the call sites it can be. Where two
sites of one callee can come next, RA48 looks at the accesses around the C call
and at the source order. This module compares the two control flows instead:

  * call_graph() gives, for the entry and each C call, the C calls (or the
    return) that can come next, from the statement tree: if, loops, switch,
    goto, && || ?: and constant conditions;
  * match() relates it to the site graph of the listing (decomp_asm.site_graph).
    A C call c can be a site s only if whatever can follow c in C has a site of
    its callee that can follow s, and whatever can follow s in the listing has
    a C call that can follow c; and only if the pair can be reached from the
    entry by such steps.

The compiler keeps every path of the C that its conditions allow, and adds
none, so the true relation is always inside the one computed: a call that is
left with one site is that site. A merged tail (two C calls, one `jal`) and a
doubled loop test (one C call, two `jal`s) fit too. Where the compiler did drop
a path, the relation comes out empty and the body is refused.
"""
from __future__ import annotations

import c_lower
import resume_xform as rx

ENTRY, EXIT = "entry", "exit"


class Graph:
    """Nodes: ENTRY, EXIT, call nodes (the start offset of the callee's name)
    and joins (negative numbers, gone from the result)."""

    def __init__(self, toks, names):
        self.toks, self.names = toks, names
        self.p = c_lower.Parser(toks, True)
        self.succ = {}
        self.callee = {}
        self.labels = {}
        self.n = 0

    def join(self, *to):
        self.n -= 1
        self.succ[self.n] = set(to)
        return self.n

    # ---- expressions: each returns the node that runs first, `to` runs after
    def const(self, e):
        """The value of a constant expression, or None."""
        e = c_lower.bare(e)
        if e.kind == "cast":
            return self.const(e.kids[0])
        if e.kind == "atom" and e.hi == e.lo + 1 and self.toks[e.lo].kind == "num":
            return int(self.toks[e.lo].text.rstrip("uUlL"), 0)
        if e.kind == "un" and e.op == "!":
            v = self.const(e.kids[0])
            return None if v is None else int(not v)
        return None

    def test(self, e, yes, no):
        """e as a condition."""
        e = c_lower.bare(e)
        v = self.const(e)
        if v is not None:
            return yes if v else no
        if e.kind == "and":
            return self.test(e.kids[0], self.test(e.kids[1], yes, no), no)
        if e.kind == "or":
            return self.test(e.kids[0], yes, self.test(e.kids[1], yes, no))
        if e.kind == "un" and e.op == "!":
            return self.test(e.kids[0], no, yes)
        if e.kind == "cast" and c_lower.bare(e.kids[0]).kind in ("and", "or"):
            return self.test(e.kids[0], yes, no)
        if e.kind == "cond":
            return self.test(e.kids[0], self.test(e.kids[1], yes, no), self.test(e.kids[2], yes, no))
        return self.expr(e, self.join(yes, no))

    def expr(self, e, to):
        if e is None:
            return to
        if e.kind == "call" and e.op in self.names:
            at = self.toks[e.lo].start
            self.callee[at] = e.op
            self.succ[at] = {to}
            to = at
        elif e.kind in ("and", "or"):
            b = self.expr(e.kids[1], to)
            return self.test(e.kids[0], *((b, to) if e.kind == "and" else (to, b)))
        elif e.kind == "cond":
            return self.test(e.kids[0], self.expr(e.kids[1], to), self.expr(e.kids[2], to))
        elif e.kind == "stmts":
            return self.seq(e.body.kids, to, None, None)
        for k in reversed(e.kids):
            to = self.expr(k, to)
        return to

    def of(self, r):
        return self.p.expression(r[1], r[2]) if r[2] > r[1] else None

    # ---- statements
    def label(self, name):
        if name not in self.labels:
            self.labels[name] = self.join()
        return self.labels[name]

    def seq(self, kids, to, brk, cont):
        for k in reversed(kids):
            to = self.stmt(k, to, brk, cont)
        return to

    def decl(self, s, to):
        """`int a = f(), b;`: the initializers in order."""
        j, es = s.first, []
        while self.toks[j].text in rx.TYPE_WORDS:
            j += 1
        while j < s.last:
            j += 1
            if self.p.text(j) == "=":
                e, j = self.p.assignment(j + 1)
                es.append(e)
            if j < s.last:
                if self.p.text(j) != ",":
                    raise rx.Refused("a declaration the call graph cannot read")
                j += 1
        for e in reversed(es):
            to = self.expr(e, to)
        return to

    def stmt(self, s, to, brk, cont):
        k = s.kind
        if k == "compound":
            return self.seq(s.kids, to, brk, cont)
        if k == "empty":
            return to
        if k == "decl":
            return self.decl(s, to)
        if k == "label":
            at = self.label(self.toks[s.first].text)
            self.succ[at] = {to}
            return at
        if k == "goto":
            return self.label(self.toks[s.first + 1].text)
        if k == "jump":
            return brk if self.toks[s.first].text == "break" else cont
        if k == "return":
            return self.expr(self.of(s.exprs[0]), EXIT)
        if k == "expr":
            return self.expr(self.of(s.exprs[0]), to)
        if k == "if":
            yes = self.stmt(s.kids[0], to, brk, cont)
            no = self.stmt(s.kids[1], to, brk, cont) if len(s.kids) > 1 else to
            return self.test(self.of(s.exprs[0]), yes, no)
        if k == "switch":
            starts, other, live = [], to, to
            for labels, ss in reversed(s.groups):
                live = self.seq(ss, live, to, cont)
                starts.append(live)
                if None in labels:
                    other = live
            return self.expr(self.of(s.exprs[0]), self.join(other, *starts))
        head = self.join()
        if k == "while":
            self.succ[head] = {self.test(self.of(s.exprs[0]), self.stmt(s.kids[0], head, to, head), to)}
            return head
        if k == "do":
            first = self.join()
            self.succ[head] = {self.test(self.of(s.exprs[0]), first, to)}
            self.succ[first] = {self.stmt(s.kids[0], head, to, head)}
            return first
        if k == "for":
            init, cond, step = (self.of(r) for r in s.exprs)
            again = self.expr(step, head)
            body = self.stmt(s.kids[0], again, to, again)
            self.succ[head] = {body if cond is None else self.test(cond, body, to)}
            return self.expr(init, head)
        raise rx.Refused(f"call graph: unexpected statement {k}")

    def calls(self, start):
        """ENTRY and each reachable call -> the calls or EXIT that come next."""
        def after(nodes):
            out, seen, work = set(), set(), list(nodes)
            while work:
                n = work.pop()
                if n in seen:
                    continue
                seen.add(n)
                if n == EXIT or n in self.callee:
                    out.add(n)
                else:
                    work.extend(self.succ[n])
            return out
        g, work = {ENTRY: after([start])}, [ENTRY]
        while work:
            for n in g[work.pop()]:
                if n != EXIT and n not in g:
                    g[n] = after(self.succ[n])
                    work.append(n)
        return g


def call_graph(toks, body, names):
    """({ENTRY or call: {call or EXIT}}, {call: callee name}) of a function's
    statement tree. A call is the offset of its name in the text."""
    g = Graph(toks, set(names))
    return g.calls(g.stmt(body, EXIT, None, None)), g.callee


def match(cg, sg, can):
    """The pairs (C call, site) that fit both graphs. sg: the same shape as cg
    over the sites; can(c, s): c may be s as far as is known. Empty when the
    entries do not fit."""
    pairs = {(ENTRY, ENTRY)} | {(c, s) for c in cg if c != ENTRY for s in sg if s != ENTRY and can(c, s)}

    def fits(c, s):
        return (c == EXIT) == (s == EXIT) and (c == EXIT or (c, s) in pairs)

    while True:
        bad = {(c, s) for c, s in pairs
               if not all(any(fits(x, y) for y in sg[s]) for x in cg[c]) or
               not all(any(fits(x, y) for x in cg[c]) for y in sg[s])}
        if not bad:
            break
        pairs -= bad
    out, work = set(), [(ENTRY, ENTRY)] if (ENTRY, ENTRY) in pairs else []
    while work:
        c, s = work.pop()
        if (c, s) in out:
            continue
        out.add((c, s))
        work += [(x, y) for x in cg[c] for y in sg[s] if x != EXIT and y != EXIT and (x, y) in pairs]
    return out


def left_over(pairs, cg, sg):
    """(site, C call, [sites]) wherever, after a site, a C call that can come
    next could be more than one site."""
    of = {}
    for c, s in pairs:
        of.setdefault(c, set()).add(s)
    out = []
    for c, s in sorted(pairs, key=str):
        for x in cg[c]:
            if x != EXIT:
                ss = sorted(y for y in sg[s] if y in of.get(x, ()))
                if len(ss) != 1:
                    out.append((s, x, ss))
    return out
