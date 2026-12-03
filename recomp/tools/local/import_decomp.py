#!/usr/bin/env python3
"""Import function knowledge from the Red Asphalt matching decompilation.

The matching decompilation (a separate repository, by default
D:/Projects/RED-ASPHALT-PSX-decomp, or $RA_DECOMP_ROOT) is the source of truth
for function boundaries and reconstructed C. This tool reads it and writes:

  seeds/decomp_funcs.txt     main-EXE function entries (feeds the recompiler)
  seeds/ghidra_funcs.txt     merged seed list the recompiler reads
                             (probe JAL seeds + decomp entries + extra seeds)
  decomp_index.json          every known function of main / MENUS / RACE,
                             keyed by unit AND address, with its source state:
                               matched     matching C in decomp/src/<unit>/
                               port        NON_MATCHING port body in
                                           decomp/src_nonmatching/<unit>/
                               asm         assembly only so far
                             plus the first "Behaviour" sentence when present.

It never copies decompiled C into this repository; native replacements live in
src/ra/ and cite the decomp file they were ported from (see
documentation/03-hybrid-decomp-bridge.md).

Usage:
  python recomp/tools/local/import_decomp.py [--decomp PATH] [--check]
  python recomp/tools/local/import_decomp.py --check-stored   # no decomp needed (CI)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

RECOMP = Path(__file__).resolve().parents[2]
DEFAULT_DECOMP = os.environ.get("RA_DECOMP_ROOT", "D:/Projects/RED-ASPHALT-PSX-decomp")

UNITS = ("main", "menus", "race")
# Main EXE text (PS-X EXE header: load 0x80010000, size 0x44800).
MAIN_LO, MAIN_HI = 0x80010000, 0x80054800

GLABEL = re.compile(r"^\s*glabel\s+([A-Za-z_][A-Za-z0-9_]*)\s*$")
FUNC_NAME = re.compile(r"func_([0-9A-Fa-f]{8})$")
SRC_NAME = re.compile(r"^(main|menus|race)_([0-9A-Fa-f]{8})\.c$")
ADDR_LINE = re.compile(r"^\s*(0x[0-9A-Fa-f]{8})\s*(?:#.*)?$")


def read_asm_labels(decomp: Path, unit: str) -> dict[int, str]:
    """Function labels from the split assembly (decomp/asm/<unit>/**.s).

    A glabel carries an address in its name (func_XXXXXXXX) or is a named SDK
    routine; named ones get their address from the nearest following
    instruction comment (splat writes "/* off vaddr word */")."""
    out: dict[int, str] = {}
    root = decomp / "decomp" / "asm" / unit
    if not root.is_dir():
        return out
    vaddr_comment = re.compile(r"/\*\s*[0-9A-Fa-f]+\s+([0-9A-Fa-f]{8})\s+[0-9A-Fa-f]{8}\s*\*/")
    for path in sorted(root.rglob("*.s")):
        if "data" in path.parts:
            continue
        pending: str | None = None
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = GLABEL.match(line)
            if m:
                name = m.group(1)
                fm = FUNC_NAME.match(name)
                if fm:
                    out[int(fm.group(1), 16)] = name
                    pending = None
                else:
                    pending = name
                continue
            if pending:
                vm = vaddr_comment.search(line)
                if vm:
                    out.setdefault(int(vm.group(1), 16), pending)
                    pending = None
    return out


def behaviour_note(path: Path) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    head = text.split("*/", 1)[0]
    m = re.search(r"Behaviou?r[^:]*:\s*(.+?)(?:\n\s*\*\s*\n|$)", head, re.S)
    if not m:
        return ""
    sentence = re.sub(r"\s*\n\s*\*\s*", " ", m.group(1)).strip()
    sentence = sentence.split(". ")[0].strip()
    return sentence[:240]


def scan_sources(decomp: Path, unit: str, sub: str) -> dict[int, Path]:
    out: dict[int, Path] = {}
    root = decomp / "decomp" / sub / unit
    if not root.is_dir():
        return out
    for path in root.glob("*.c"):
        m = SRC_NAME.match(path.name)
        if m and m.group(1) == unit:
            out[int(m.group(2), 16)] = path
    return out


def read_seed_file(path: Path) -> set[int]:
    seeds: set[int] = set()
    if not path.exists():
        return seeds
    for line in path.read_text(encoding="utf-8").splitlines():
        m = ADDR_LINE.match(line)
        if m:
            seeds.add(int(m.group(1), 16))
    return seeds


def build(decomp: Path) -> tuple[dict, list[int]]:
    index: dict = {"schema_version": 1, "decomp_root_hint": "RA_DECOMP_ROOT", "units": {}}
    main_entries: list[int] = []
    for unit in UNITS:
        labels = read_asm_labels(decomp, unit)
        matched = scan_sources(decomp, unit, "src")
        port = scan_sources(decomp, unit, "src_nonmatching")
        addrs = sorted(set(labels) | set(matched) | set(port))
        rows = []
        for a in addrs:
            if a in matched:
                state, src = "matched", matched[a]
            elif a in port:
                state, src = "port", port[a]
            else:
                state, src = "asm", None
            row = {"address": f"0x{a:08X}", "name": labels.get(a, f"func_{a:08X}"), "state": state}
            if src is not None:
                row["source"] = src.relative_to(decomp).as_posix()
                note = behaviour_note(src)
                if note:
                    row["behaviour"] = note
            if a in port and a in matched:
                row["also_port"] = port[a].relative_to(decomp).as_posix()
            rows.append(row)
        counts = {s: sum(1 for r in rows if r["state"] == s) for s in ("matched", "port", "asm")}
        index["units"][unit] = {"functions": len(rows), "counts": counts, "rows": rows}
        if unit == "main":
            main_entries = [a for a in addrs if MAIN_LO <= a < MAIN_HI]
    return index, main_entries


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--decomp", default=DEFAULT_DECOMP, help="matching-decomp repository root")
    ap.add_argument("--check", action="store_true", help="exit 1 if outputs would change")
    ap.add_argument("--check-stored", action="store_true",
                    help="without the decomp: exit 1 if the tracked outputs disagree with each other")
    args = ap.parse_args()

    if args.check_stored:
        return check_stored()

    decomp = Path(args.decomp)
    if not (decomp / "decomp").is_dir():
        print(f"error: {decomp} does not look like the Red Asphalt decomp (no decomp/ dir)", file=sys.stderr)
        return 2

    index, main_entries = build(decomp)
    seeds_dir = RECOMP / "seeds"
    decomp_seeds, merged_text, merged_count = seed_texts(main_entries)
    index_text = json.dumps(index, indent=1) + "\n"

    outputs = {
        seeds_dir / "decomp_funcs.txt": decomp_seeds,
        seeds_dir / "ghidra_funcs.txt": merged_text,
        RECOMP / "decomp_index.json": index_text,
    }
    changed = [p for p, t in outputs.items() if not p.exists() or p.read_text(encoding="utf-8") != t]
    if args.check:
        for p in changed:
            print(f"stale: {p.relative_to(RECOMP)}")
        return 1 if changed else 0
    for p, t in outputs.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(t)
    for unit, u in index["units"].items():
        c = u["counts"]
        print(f"{unit:6s} {u['functions']:5d} functions: matched C {c['matched']}, port C {c['port']}, asm {c['asm']}")
    print(f"seeds: {len(main_entries)} decomp main entries, {merged_count} merged")
    return 0


def seed_texts(main_entries: list[int]) -> tuple[str, str, int]:
    """decomp_funcs.txt and the merged ghidra_funcs.txt for these entries."""
    seeds_dir = RECOMP / "seeds"
    decomp_seeds = "\n".join(
        ["# Main-EXE function entries from the matching decomp (split asm + C sources).",
         "# Written by tools/local/import_decomp.py; do not edit by hand."]
        + [f"0x{a:08X}" for a in main_entries]) + "\n"

    merged = set(main_entries)
    merged |= read_seed_file(seeds_dir / "probe_jal_seeds.txt")
    merged |= read_seed_file(seeds_dir / "extra_seeds.txt")
    merged = {a for a in merged if MAIN_LO <= a < MAIN_HI}
    merged_text = "\n".join(
        ["# Recompiler seed list (merged; written by tools/local/import_decomp.py).",
         "# Sources: probe_jal_seeds.txt (disc probe JAL scan), decomp_funcs.txt",
         "# (matching-decomp boundaries), extra_seeds.txt (runtime discoveries).",
         "# Edit extra_seeds.txt, never this file."]
        + [f"0x{a:08X}" for a in sorted(merged)]) + "\n"
    return decomp_seeds, merged_text, len(merged)


def check_stored() -> int:
    """Without the decomp: do the tracked outputs agree with each other?

    decomp_funcs.txt must list exactly decomp_index.json's main-EXE entries,
    and ghidra_funcs.txt must be the merge of decomp_funcs.txt, the probe
    seeds and extra_seeds.txt. Catches a hand edit, or an extra_seeds.txt
    change that was not followed by a re-import."""
    index = json.loads((RECOMP / "decomp_index.json").read_text(encoding="utf-8"))
    main_entries = sorted(a for a in (int(r["address"], 16) for r in index["units"]["main"]["rows"])
                          if MAIN_LO <= a < MAIN_HI)
    decomp_seeds, merged_text, merged_count = seed_texts(main_entries)
    seeds_dir = RECOMP / "seeds"
    expected = {seeds_dir / "decomp_funcs.txt": decomp_seeds, seeds_dir / "ghidra_funcs.txt": merged_text}
    stale = [p for p, t in expected.items() if not p.exists() or p.read_text(encoding="utf-8") != t]
    for p in stale:
        print(f"stale: {p.relative_to(RECOMP).as_posix()} (re-run import_decomp.py with the decomp)")
    if not stale:
        print(f"seed files consistent: {len(main_entries)} decomp main entries, {merged_count} merged")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
