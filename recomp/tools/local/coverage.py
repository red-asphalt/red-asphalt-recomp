#!/usr/bin/env python3
"""Coverage report (RA15): every guest function by unit and address, with its
decomp state, its native-port state and whether a run reached it.

Inputs:
  decomp_index.json     decomp state per function (matched | port | asm)
  src/ra/native/ports.def   native ports (default on, or opt-in)
  ra_coverage.json      runtime reach: dispatcher entry counts per address,
                        written at exit by a run with RA_COVERAGE=1
                        (src/ra/coverage.c)

  python recomp/tools/local/coverage.py --collect smoke demo0   # play, then report
  python recomp/tools/local/coverage.py build/coverage/*.json   # report saved runs
  python recomp/tools/local/coverage.py --collect smoke --md documentation/11-coverage.md

Scenarios for --collect (headless, through the existing drivers): smoke
(smoke_race.py: title, car shop, characters, a TRIAL race on L.A. Track 1),
demo0 / demo1 / demo2 (demo_run.py: the original attract demos through
OPTIONS > DEMO), menus (menu_tour.py: the card screen, the TOTAL CHAOS
screen and its race, the career menus, a TRIAL and a RACE with results)
and ending (menu_tour.py --route ending: the record written for the last
track of Cloud City on Sissy Boy, then the ending and the reboot), arena
(--route arena: a race in ARENA, opponents knocked out; RA46), cards
(--route cards: the memory card block grid; RA47), pause (--route
pause: the race pause menu's VOLUME page; RA48) and ending2 (--route
ending2: ARENA won on the third difficulty, the ending's item screen;
RA50). Each
run's counts go to <build>/coverage/<name>.json; the
report merges every input file.

Reach is what the runs exercised, not what the game can do: a function
that no run entered is "not reached", not "dead". The count at a
function's entry address is its call count; "entries" adds the other
addresses the dispatcher entered inside it.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import os
import re
import subprocess
import sys
import tomllib
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECOMP = HERE.parents[1]
BUILD = Path(os.environ.get("RA_BUILD_DIR", RECOMP / "build"))
UNITS = ("main", "menus", "race")
STATES = ("matched", "port", "asm")
STATE_TEXT = {"matched": "matched C", "port": "port body (NON_MATCHING)", "asm": "asm only"}

PORT_RE = re.compile(
    r'RA_PORT\(\s*(\w+)\s*,\s*(0x[0-9A-Fa-f]+)u?\s*,\s*"(\w+)"\s*,\s*"([^"]*)"\s*,\s*"([^"]*)"\s*,'
    r'\s*(\d+)u?\s*,\s*([^,]+),')


def load_index(path: Path) -> dict[str, list[dict]]:
    d = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for u in UNITS:
        rows = sorted(d["units"][u]["rows"], key=lambda r: int(r["address"], 16))
        out[u] = [dict(r, addr=int(r["address"], 16)) for r in rows]
    return out


def load_ports(path: Path) -> list[dict]:
    text = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)
    ports = []
    for m in PORT_RE.finditer(text):
        sym, addr, unit, name, src, credit, flags = m.groups()
        ports.append(dict(symbol=sym, addr=int(addr, 16), unit=unit, name=name, source=src,
                          default_on="RA_PORT_OPT_IN" not in flags, pure="RA_PORT_PURE" in flags))
    return ports


def load_names(path: Path) -> dict:
    """symbols.toml names keyed by (unit, address). RACE and MENUS share
    addresses, so overlay names carry a Race_ / Menus_ prefix; the rest are
    main's."""
    if not path.exists():
        return {}
    out = {}
    for s in tomllib.loads(path.read_text(encoding="utf-8")).get("func", []):
        unit = "race" if s["name"].startswith("Race_") else "menus" if s["name"].startswith("Menus_") else "main"
        out[(unit, s["pc"])] = s["name"]
    return out


def merge_runs(paths: list[Path]) -> tuple[dict[str, dict[int, int]], dict]:
    counts: dict[str, dict[int, int]] = {u: {} for u in UNITS}
    meta = {"runs": [], "entries_total": 0, "entries_other_overlay": 0, "entries_outside": 0}
    for p in paths:
        d = json.loads(p.read_text(encoding="utf-8"))
        meta["runs"].append({"file": p.name, "profile": d.get("profile", "?"),
                             "entries_total": d.get("entries_total", 0)})
        for k in ("entries_total", "entries_other_overlay", "entries_outside"):
            meta[k] += int(d.get(k, 0))
        for u in UNITS:
            for a, n in d.get("units", {}).get(u, {}).items():
                a = int(a, 16)
                counts[u][a] = counts[u].get(a, 0) + int(n)
    return counts, meta


def join(index: dict[str, list[dict]], ports: list[dict], counts: dict[str, dict[int, int]],
         names: dict) -> tuple[list[dict], dict[str, int]]:
    """One row per indexed function; plus per-unit entries that fell outside
    every indexed function (before the first start)."""
    port_at = {(p["unit"], p["addr"]): p for p in ports}
    rows, unindexed = [], {u: 0 for u in UNITS}
    for u in UNITS:
        funcs = index[u]
        # RA78: a decomp body the index has no glabel for (a function listed
        # inside another's, such as main 0x8003AD90 in func_8003A960) is a
        # row of its own when its source file names its address
        have = {f["addr"] for f in funcs}
        extra = [dict(addr=p["addr"], name=p["name"], state="port", source=p["source"])
                 for p in ports if p["unit"] == u and p["addr"] not in have
                 and p["source"].endswith(f"_{p['addr']:08X}.c")]
        if extra:
            funcs = sorted(funcs + extra, key=lambda f: f["addr"])
        starts = [f["addr"] for f in funcs]
        per_fn = [0] * len(funcs)
        for a, n in counts[u].items():
            i = bisect.bisect_right(starts, a) - 1
            if i < 0:
                unindexed[u] += n
            else:
                per_fn[i] += n
        for i, f in enumerate(funcs):
            p = port_at.get((u, f["addr"]))
            # A port's own name, then symbols.toml (keyed by unit; a bare
            # address means main), then the decomp's.
            named = names.get((u, f["addr"])) or (names.get(f["addr"]) if u == "main" else None)
            name = p["name"] if p else (named or f["name"])
            rows.append(dict(unit=u, addr=f["addr"], name=name, state=f["state"],
                             source=f.get("source", ""), calls=counts[u].get(f["addr"], 0),
                             entries=per_fn[i],
                             port=("" if not p else ("on" if p["default_on"] else "opt-in"))))
    for p in ports:
        if not any(r["unit"] == p["unit"] and r["addr"] == p["addr"] for r in rows):
            raise SystemExit(f"ports.def lists {p['unit']} 0x{p['addr']:08X}, which decomp_index.json lacks")
    return rows, unindexed


def pct(n: int, d: int) -> str:
    return f"{100.0 * n / d:.1f}%" if d else "-"


def render_md(rows: list[dict], unindexed: dict[str, int], meta: dict, top: int) -> str:
    reached = lambda r: r["entries"] > 0  # noqa: E731
    out = ["# Coverage report (RA15)", "",
           f"Generated by `recomp/tools/local/coverage.py` on {date.today().isoformat()} "
           f"from {len(meta['runs'])} run(s): "
           + ", ".join(f"`{r['file']}` ({r['profile']})" for r in meta["runs"]) + ".", "",
           "Reach is what these runs exercised, not what the game can do: a function no run",
           "entered is \"not reached\", not dead code. Calls count entries at the function's",
           "first address.", "",
           "## Summary", "",
           "| Unit | Functions | Matched C | Port body | Asm only | Reached | Native ports |",
           "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    tot = [0] * 6
    for u in UNITS:
        rs = [r for r in rows if r["unit"] == u]
        c = [len(rs)] + [sum(r["state"] == s for r in rs) for s in STATES] + \
            [sum(reached(r) for r in rs), sum(bool(r["port"]) for r in rs)]
        tot = [a + b for a, b in zip(tot, c)]
        out.append(f"| {u} | {c[0]} | {c[1]} | {c[2]} | {c[3]} | {c[4]} ({pct(c[4], c[0])}) | {c[5]} |")
    out.append(f"| **all** | {tot[0]} | {tot[1]} | {tot[2]} | {tot[3]} | {tot[4]} ({pct(tot[4], tot[0])}) | {tot[5]} |")
    out += ["", "## Decomp state of the reached code", "",
            "| Unit | State | Functions | Reached | Not reached | Calls in the runs |",
            "| --- | --- | ---: | ---: | ---: | ---: |"]
    for u in UNITS:
        for s in STATES:
            rs = [r for r in rows if r["unit"] == u and r["state"] == s]
            n = sum(reached(r) for r in rs)
            out.append(f"| {u} | {STATE_TEXT[s]} | {len(rs)} | {n} | {len(rs) - n} | "
                       f"{sum(r['calls'] for r in rs):,} |")
    out += ["", "## Native ports", "",
            "| Unit | Address | Name | Default | Decomp state | Calls in the runs |",
            "| --- | --- | --- | --- | --- | ---: |"]
    for r in rows:
        if r["port"]:
            out.append(f"| {r['unit']} | `0x{r['addr']:08X}` | {r['name']} | {r['port']} | "
                       f"{STATE_TEXT[r['state']]} | {r['calls']:,} |")
    out += ["", f"## Port candidates: most-called reached functions with decomp C and no port (top {top} per unit)", ""]
    for u in UNITS:
        cand = sorted((r for r in rows if r["unit"] == u and not r["port"] and r["calls"] > 0
                       and r["state"] in ("matched", "port")), key=lambda r: (-r["calls"], r["addr"]))
        out += [f"### {u}", "", "| Address | Name | State | Calls | Decomp source |", "| --- | --- | --- | ---: | --- |"]
        out += [f"| `0x{r['addr']:08X}` | {r['name']} | {r['state']} | {r['calls']:,} | `{r['source']}` |"
                for r in cand[:top]] or ["| - | none | | | |"]
        out.append("")
    out += ["## Dispatcher entries outside the indexed functions", "",
            f"- Overlay window with neither RACE nor MENUS resident: {meta['entries_other_overlay']:,}",
            f"- Kernel, BIOS and other RAM: {meta['entries_outside']:,}"]
    out += [f"- {u}: before the first indexed function: {n:,}" for u, n in unindexed.items() if n]
    out += [f"- All entries counted: {meta['entries_total']:,}", ""]
    return "\n".join(out)


def write_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["unit", "address", "name", "state", "port", "reached", "calls", "entries", "source"])
        for r in rows:
            w.writerow([r["unit"], f"0x{r['addr']:08X}", r["name"], r["state"], r["port"],
                        int(r["entries"] > 0), r["calls"], r["entries"], r["source"]])


def collect(name: str, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    report = (out_dir / f"{name}.json").resolve()
    if report.exists():
        report.unlink()
    env = dict(os.environ, RA_COVERAGE="1", RA_COVERAGE_REPORT=str(report))
    if name == "smoke":
        cmd = [sys.executable, str(HERE / "smoke_race.py"), "--race-secs", "60",
               "--shots", str(out_dir / "smoke-shots")]
    elif name == "demo0":
        cmd = [sys.executable, str(HERE / "demo_run.py"), "0", "--turbo"]
    elif name in ("menus", "ending", "ending2", "arena", "cards", "pause"):
        cmd = [sys.executable, str(HERE / "menu_tour.py"), "--route", name,
               "--out", str(out_dir / f"{name}-shots")]
    elif name in ("demo1", "demo2"):
        # Only slot 0 is reachable from OPTIONS > DEMO: export the original
        # demo from the disc and play it as a slot-0 file.
        js, scr = out_dir / f"{name}.demo.json", out_dir / f"{name}.scr"
        for step in (["export", name[-1], str(js)], ["build", str(js), "-o", str(scr)]):
            if subprocess.call([sys.executable, str(HERE / "demo_scr.py"), *step]):
                raise SystemExit(f"[coverage] demo_scr.py {' '.join(step)} failed")
        cmd = [sys.executable, str(HERE / "demo_run.py"), str(scr), "--turbo"]
    else:
        raise SystemExit(f"unknown scenario {name!r} (smoke, demo0, demo1, demo2, menus, ending, ending2, arena, cards, pause)")
    print(f"[coverage] {name}: {' '.join(cmd)}", flush=True)
    rc = subprocess.call(cmd, env=env)
    if rc or not report.exists():
        raise SystemExit(f"[coverage] {name} failed (exit {rc}; report {'present' if report.exists() else 'missing'})")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("reports", nargs="*", type=Path, help="ra_coverage.json files to merge")
    ap.add_argument("--collect", nargs="+", metavar="SCENARIO", help="smoke | demo0 | demo1 | demo2 | menus | ending | ending2 | arena | cards | pause")
    ap.add_argument("--md", type=Path, default=BUILD / "coverage" / "coverage.md")
    ap.add_argument("--csv", type=Path, default=BUILD / "coverage" / "coverage.csv")
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args()

    reports = list(args.reports)
    for name in args.collect or []:
        reports.append(collect(name, BUILD / "coverage"))
    if not reports:
        ap.error("give ra_coverage.json files or --collect scenarios")
    index = load_index(RECOMP / "decomp_index.json")
    ports = load_ports(RECOMP / "src" / "ra" / "native" / "ports.def")
    counts, meta = merge_runs(reports)
    rows, unindexed = join(index, ports, counts, load_names(RECOMP / "symbols.toml"))
    args.md.parent.mkdir(parents=True, exist_ok=True)
    args.md.write_text(render_md(rows, unindexed, meta, args.top), encoding="utf-8", newline="\n")
    write_csv(rows, args.csv)
    for u in UNITS:
        rs = [r for r in rows if r["unit"] == u]
        n = sum(r["entries"] > 0 for r in rs)
        print(f"[coverage] {u}: {n} / {len(rs)} functions reached ({pct(n, len(rs))}), "
              f"{sum(bool(r['port']) for r in rs)} native ports")
    print(f"[coverage] wrote {args.md} and {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
