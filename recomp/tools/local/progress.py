#!/usr/bin/env python3
"""Reverse engineering progress: how far along, and at this pace, when done.

Three stages, each a count against its finish line:

  1 decomp   game functions (main, MENUS, RACE) that have C in the matching
             decomp: matching C (decomp/src/<unit>/) or a NON_MATCHING port
             body (decomp/src_nonmatching/**), of every function the decomp
             knows (its assembly labels and its C files)
  2 bridge   the decomp's port bodies running natively: wired by
             thunk_gen.py and accepted (pinned in decomp_calls.toml, on by
             default), of every port body the decomp has
  3 native   game functions that run natively by default (ports.def entries
             not opt-in, by address: decomp bodies and hand-written ports),
             of every function the decomp knows

The pace is a straight-line fit of each count over the last --window days
(default 14) of history: stage 1 from the decomp repository's log (when
each C file was added or removed; read only), stages 2 and 3 from this
repository's log of decomp_calls.toml and ports.def. The finish date is the
remaining count at that pace. Stage 2's finish line moves as the decomp adds
bodies; its growth is shown beside it. Stage 3 needs port bodies for the
matched C too (stage 2 covers only the decomp's NON_MATCHING bodies).

  python recomp/tools/local/progress.py            # print
  python recomp/tools/local/progress.py --write    # also write PROGRESS.md
  python recomp/tools/local/progress.py --json out.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import import_decomp as idc  # noqa: E402

RECOMP = HERE.parents[1]
REPO = RECOMP.parent
DECOMP = Path(os.environ.get("RA_DECOMP_ROOT", "D:/Projects/RED-ASPHALT-PSX-decomp"))
TOML = "recomp/src/ra/native/decomp_calls.toml"
PORTS = "recomp/src/ra/native/ports.def"
PROGRESS_MD = REPO / "PROGRESS.md"
UNITS = idc.UNITS

# decomp/src/<unit>/<unit>_<ADDR>.c (matched) and decomp/src_nonmatching/<dir>/<unit>_<ADDR>.c
C_FILE = re.compile(r"^decomp/(src|src_nonmatching)/[a-z]+/(main|menus|race)_([0-9A-Fa-f]{8})\.c$")
PORT_ENTRY = re.compile(r'RA_PORT\(\s*\w+\s*,\s*0x([0-9A-Fa-f]{8})u\s*,\s*"(\w+)"\s*,\s*"\w+"\s*,'
                        r'\s*"[^"]*"\s*,\s*\d+u\s*,\s*([^,]+),')


# ---- counts now ------------------------------------------------------------
def decomp_now(decomp: Path):
    """(functions known, functions with C, port bodies) by unit, from the
    checkout: sets of addresses."""
    known, with_c, bodies = {}, {}, {}
    for unit in UNITS:
        labels = set(idc.read_asm_labels(decomp, unit))
        matched = set(idc.scan_sources(decomp, unit, "src"))
        ports = set()
        root = decomp / "decomp" / "src_nonmatching"
        if root.is_dir():
            for p in root.rglob(f"{unit}_*.c"):
                m = idc.SRC_NAME.match(p.name)
                if m and m.group(1) == unit:
                    ports.add(int(m.group(2), 16))
        known[unit] = labels | matched | ports
        with_c[unit] = matched | ports
        bodies[unit] = ports
    return known, with_c, bodies


def body_key(file: str):
    """(unit, address) of a decomp_calls.toml file entry ("models/main_8001476C.c")."""
    m = idc.SRC_NAME.match(Path(file).name)
    return (m.group(1), int(m.group(2), 16)) if m else None


def accepted_count(toml_text: str) -> tuple[int, int]:
    """(accepted, wired) bodies of decomp_calls.toml, by function."""
    t = tomllib.loads(toml_text)
    # RA85: a port body in plain C is a matched entry (c_port.py) marked `plain`
    ents = list(t.get("body", [])) + list(t.get("leaf", [])) + [e for e in t.get("matched", []) if e.get("plain")]
    acc = {body_key(e["file"]) for e in ents if e.get("accepted")}
    return len(acc - {None}), len({body_key(e["file"]) for e in ents} - {None})


def native_count(ports_text: str) -> int:
    """Functions (unit, address) with a port on by default."""
    on = set()
    for m in PORT_ENTRY.finditer(ports_text):
        if "RA_PORT_OPT_IN" not in m.group(3):
            on.add((m.group(2), int(m.group(1), 16)))
    return len(on)


# ---- history ---------------------------------------------------------------
def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=True).stdout


def decomp_history(decomp: Path):
    """[(date, functions with C, port bodies)] after each day's commits, from
    the C files added and removed (no rename detection: a move is a removal
    and an addition)."""
    out = git(decomp, "log", "--reverse", "--no-renames", "--name-status", "--format=@%cs", "--",
              "decomp/src", "decomp/src_nonmatching")
    files: dict[str, tuple[str, str, int]] = {}
    series: list[tuple[dt.date, int, int]] = []
    day = None

    def snap():
        if day is None:
            return
        with_c = {(u, a) for _, u, a in files.values()}
        bodies = {(u, a) for k, u, a in files.values() if k == "src_nonmatching"}
        if series and series[-1][0] == day:
            series[-1] = (day, len(with_c), len(bodies))
        else:
            series.append((day, len(with_c), len(bodies)))

    for line in out.splitlines():
        if line.startswith("@"):
            d = dt.date.fromisoformat(line[1:])
            if d != day:
                snap()
                day = d
            continue
        parts = line.split("\t")
        if len(parts) != 2:
            continue
        st, path = parts
        m = C_FILE.match(path)
        if not m:
            continue
        if st.startswith("D"):
            files.pop(path, None)
        else:
            files[path] = (m.group(1), m.group(2), int(m.group(3), 16))
    snap()
    return series


def repo_history(path: str, count):
    """[(date, count(file text at that commit))], the last commit of each day."""
    out = git(REPO, "log", "--reverse", "--format=%H %cs", "--", path)
    series: list[tuple[dt.date, int]] = []
    for line in out.splitlines():
        h, d = line.split()
        try:
            text = git(REPO, "show", f"{h}:{path}")
        except subprocess.CalledProcessError:
            continue
        try:
            v = count(text)
        except Exception:  # an old format the parser does not read
            continue
        day = dt.date.fromisoformat(d)
        if series and series[-1][0] == day:
            series[-1] = (day, v)
        else:
            series.append((day, v))
    return series


def pace(series, today: dt.date, window: int):
    """Units per day: least-squares slope of the counts over the last
    `window` days (each day carries its last value forward), or None."""
    if not series:
        return None
    start = today - dt.timedelta(days=window)
    pts, last, i = [], None, 0
    for k in range(window + 1):
        d = start + dt.timedelta(days=k)
        while i < len(series) and series[i][0] <= d:
            last = series[i][1]
            i += 1
        if last is not None:
            pts.append((k, last))
    if len(pts) < 2:
        return None
    n = len(pts)
    mx = sum(x for x, _ in pts) / n
    my = sum(y for _, y in pts) / n
    den = sum((x - mx) ** 2 for x, _ in pts)
    return sum((x - mx) * (y - my) for x, y in pts) / den if den else None


def finish(remaining: int, rate, today: dt.date):
    if remaining <= 0:
        return "done"
    if not rate or rate <= 0:
        return "no progress in the window"
    days = remaining / rate
    if days > 3650:
        return f"over 10 years at this pace ({days:,.0f} days)"
    return f"{(today + dt.timedelta(days=round(days))).isoformat()} ({days:,.0f} days)"


def bar(done: int, total: int, width: int = 30) -> str:
    frac = done / total if total else 0.0
    n = min(width, round(frac * width))
    return "[" + "#" * n + "-" * (width - n) + f"] {100 * frac:5.1f}%"


# ---- report ----------------------------------------------------------------
def gather(window: int, today: dt.date):
    known, with_c, bodies = decomp_now(DECOMP)
    total = sum(len(v) for v in known.values())
    c_now = sum(len(v) for v in with_c.values())
    b_now = sum(len(v) for v in bodies.values())
    acc, wired = accepted_count((REPO / TOML).read_text(encoding="utf-8"))
    nat = native_count((REPO / PORTS).read_text(encoding="utf-8"))
    dh = decomp_history(DECOMP)
    ah = repo_history(TOML, lambda t: accepted_count(t)[0])
    nh = repo_history(PORTS, native_count)
    r1 = pace([(d, c) for d, c, _ in dh], today, window)
    rb = pace([(d, b) for d, _, b in dh], today, window)
    r2 = pace(ah, today, window)
    r3 = pace(nh, today, window)
    gap = None if r2 is None or rb is None else r2 - rb
    stages = [
        {"stage": "1 decomp", "what": "game functions with C in the decomp", "done": c_now, "total": total,
         "pace": r1, "finish": finish(total - c_now, r1, today)},
        {"stage": "2 bridge", "what": "decomp port bodies accepted (native, on by default)", "done": acc,
         "total": b_now, "pace": r2, "finish": finish(b_now - acc, r2, today), "wired": wired,
         "total_pace": rb, "finish_moving": finish(b_now - acc, gap, today)},
        {"stage": "3 native", "what": "game functions native by default", "done": nat, "total": total,
         "pace": r3, "finish": finish(total - nat, r3, today)},
    ]
    units = [{"unit": u, "known": len(known[u]), "with_c": len(with_c[u]), "bodies": len(bodies[u])}
             for u in UNITS]
    weekly = []
    for k in range(6, -1, -1):
        d = today - dt.timedelta(days=7 * k)

        def at(series, j=1):
            v = None
            for row in series:
                if row[0] <= d:
                    v = row[j]
            return v
        weekly.append({"date": d.isoformat(), "with_c": at(dh, 1), "bodies": at(dh, 2),
                       "accepted": at(ah), "native": at(nh)})
    return {"date": today.isoformat(), "window_days": window, "stages": stages, "units": units,
            "weekly": weekly}


def fmt_pace(r):
    return "n/a" if r is None else f"{r:+.1f}/day"


def text_report(g) -> str:
    lines = [f"Red Asphalt reverse engineering progress, {g['date']} (pace: last {g['window_days']} days)", ""]
    for s in g["stages"]:
        lines.append(f"{s['stage']:<9} {bar(s['done'], s['total'])}  {s['done']:>5,} / {s['total']:<5,} "
                     f"{s['what']}")
        extra = ""
        if "total_pace" in s:
            extra = (f"\n{'':<9} {s['wired']} wired; the decomp adds bodies at {fmt_pace(s['total_pace'])}, "
                     f"so keeping up with it: done {s['finish_moving']}")
        lines.append(f"{'':<9} pace {fmt_pace(s['pace'])}, done {s['finish']}{extra}")
    return "\n".join(lines) + "\n"


def md_report(g) -> str:
    out = ["# Reverse engineering progress", "",
           f"Generated by `python recomp/tools/local/progress.py --write` on {g['date']}. "
           f"Pace: a straight-line fit over the last {g['window_days']} days; the finish date is the "
           "remaining count at that pace.", "",
           "| Stage | Progress | Done | Pace | Finish at this pace |",
           "| --- | --- | --- | --- | --- |"]
    for s in g["stages"]:
        out.append(f"| {s['stage']}: {s['what']} | `{bar(s['done'], s['total'], 20)}` | "
                   f"{s['done']:,} / {s['total']:,} | {fmt_pace(s['pace'])} | {s['finish']} |")
    s2 = g["stages"][1]
    out += ["", "- Stage 1 counts matching C and NON_MATCHING port bodies in the decomp "
            "(a separate repository, read only).",
            f"- Stage 2's finish line moves: the decomp adds port bodies at {fmt_pace(s2['total_pace'])}. "
            f"Keeping up with it (the pace less the decomp's), done {s2['finish_moving']}. "
            f"{s2['wired']} are wired; the rest are refused by `thunk_gen.py` or not yet listed.",
            "- Stage 3 also needs native versions of the matched C, which stage 2 does not provide: "
            "past stage 2's total its pace will drop unless that is added.",
            "", "## By unit", "", "| Unit | Functions | With C | Port bodies |", "| --- | --- | --- | --- |"]
    for u in g["units"]:
        out.append(f"| {u['unit']} | {u['known']:,} | {u['with_c']:,} | {u['bodies']:,} |")
    out += ["", "## Weekly", "", "| Date | With C | Port bodies | Accepted | Native |",
            "| --- | --- | --- | --- | --- |"]
    for w in g["weekly"]:
        cells = ["" if w[k] is None else f"{w[k]:,}" for k in ("with_c", "bodies", "accepted", "native")]
        out.append(f"| {w['date']} | " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--window", type=int, default=14, help="days of history for the pace (default 14)")
    ap.add_argument("--write", action="store_true", help=f"also write {PROGRESS_MD.name}")
    ap.add_argument("--json", type=Path, help="write the numbers as JSON")
    ap.add_argument("--date", help="today, YYYY-MM-DD (default: the system date)")
    args = ap.parse_args(argv)
    if not (DECOMP / "decomp").is_dir():
        print(f"progress: decomp checkout not found at {DECOMP} (set RA_DECOMP_ROOT)", file=sys.stderr)
        return 1
    today = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
    g = gather(args.window, today)
    print(text_report(g), end="")
    if args.write:
        PROGRESS_MD.write_text(md_report(g), encoding="utf-8", newline="\n")
        print(f"wrote {PROGRESS_MD.relative_to(REPO)}")
    if args.json:
        args.json.write_text(json.dumps(g, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
