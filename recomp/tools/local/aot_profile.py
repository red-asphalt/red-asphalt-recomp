#!/usr/bin/env python3
"""Write recomp/aot/overlays.json, the AOT profile for RACE.BIN / MENUS.BIN (RA02).

The framework's Generate step (psxrecomp_cli.py generate, run by build.py)
reads this profile and builds an audited static overlay shard from the disc
(generated/overlays_static*.c), so races and menus run native from their
first visit instead of on the interpreter. The profile holds facts only:

  disc_hashes   SHA-256 of the data-track image the facts were taken from
  checks        OverlayLoad (main 0x8001F8AC) code words, its two load-address
                words and the OVRL / .BIN / .SDA strings, from SLUS_002.82
  images        RACE.BIN and MENUS.BIN, whole files at 0x8005DE90
  entries       the matching decomp's function boundaries (decomp_index.json)
  dispatch_entries
                the decomp's jump-table case labels (jlabel) in each overlay:
                a jump the recompiler does not resolve re-enters there

  python recomp/tools/local/aot_profile.py               # rewrite the profile
  python recomp/tools/local/aot_profile.py --check       # fail if it would change

Needs the disc (game.toml [game].disc) and, for the case labels, the decomp
checkout (RA_DECOMP_ROOT, default D:/Projects/RED-ASPHALT-PSX-decomp).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECOMP = HERE.parents[1]
sys.path.insert(0, str(RECOMP / "psxrecomp" / "tools"))
import aot_overlay_pipeline as pipeline  # noqa: E402

PROFILE = RECOMP / "aot" / "overlays.json"
OVERLAY_BASE = 0x8005DE90
EXE_BASE, EXE_HEADER = 0x80010000, 0x800
LOADER = (0x8001F8AC, 0x8001F944)                     # OverlayLoad, [start, end)
LOADER_DATA = (0x80010314, 0x80010318,                # .BIN / .SDA load addresses
               0x80054734, 0x8005473C, 0x80054744)    # "OVRL", ".BIN", ".SDA"
IMAGES = (("race", "OVRL/RACE.BIN"), ("menus", "OVRL/MENUS.BIN"))


def image_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def case_labels(decomp: Path, unit: str) -> list[int]:
    labels: set[int] = set()
    root = decomp / "decomp" / "asm" / unit
    for path in root.rglob("*.s"):
        for m in re.finditer(r"jlabel \.L(8[0-9A-Fa-f]{7})", path.read_text(encoding="utf-8", errors="replace")):
            labels.add(int(m.group(1), 16))
    return sorted(labels)


def build(disc_cue: Path, decomp: Path) -> dict:
    disc = pipeline.Disc(disc_cue)
    index = json.loads((RECOMP / "decomp_index.json").read_text(encoding="utf-8"))
    exe = disc.read("SLUS_002.82")
    word = lambda a: struct.unpack_from("<I", exe, a - EXE_BASE + EXE_HEADER)[0]
    images = []
    for unit, name in IMAGES:
        size = len(disc.read(name))
        inside = lambda a: OVERLAY_BASE <= a < OVERLAY_BASE + size
        entries = sorted({int(r["address"], 16) for r in index["units"][unit]["rows"]})
        bad = [a for a in entries if not inside(a)]
        if bad:
            raise SystemExit(f"{unit}: decomp entries outside {name}: {[hex(a) for a in bad[:5]]}")
        labels = [a for a in case_labels(decomp, unit) if a not in set(entries)]
        bad = [a for a in labels if not inside(a)]
        if bad:
            raise SystemExit(f"{unit}: case labels outside {name}: {[hex(a) for a in bad[:5]]}")
        images.append({"method": "fixed_address_files", "files": [name],
                       "load_addr": f"0x{OVERLAY_BASE:08X}", "allow_missing": True,
                       "entries": [f"0x{a:08X}" for a in entries],
                       "dispatch_entries": [f"0x{a:08X}" for a in labels]})
    values = {f"0x{a:08X}": f"0x{word(a):08X}" for a in range(*LOADER, 4)}
    values.update({f"0x{a:08X}": f"0x{word(a):08X}" for a in LOADER_DATA})
    return {
        "schema": "psxrecomp AOT methods v1",
        "game_id": "SLUS-00282",
        "comment": [
            "Red Asphalt (USA): native RACE / MENUS from the first visit (RA02).",
            "Written by recomp/tools/local/aot_profile.py; edit that, not this file.",
            "OverlayLoad (main 0x8001F8AC) selects directory OVRL, loads <name>.BIN to the",
            "address in D_80010314 (0x8005DE90) and <name>.SDA (data) to D_80010318 (0x80054AA8).",
            "RACE.BIN and MENUS.BIN are whole, unrelocated images that share 0x8005DE90.",
        ],
        "disc_hashes": {"sha256": image_hash(Path(disc.binary))},
        "static_output": "generated/overlays_static.c",
        "checks": [{"method": "words", "file": "SLUS_002.82", "file_offset": f"0x{EXE_HEADER:X}",
                    "base": f"0x{EXE_BASE:08X}",
                    "comment": "OverlayLoad code, its two load-address words and the OVRL / .BIN / .SDA strings",
                    "values": values}],
        "images": images,
        "expected_records": len(IMAGES),
        "strict_bounds": True,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--disc", help="cue to read (default: game.toml [game].disc)")
    ap.add_argument("--decomp", default=os.environ.get("RA_DECOMP_ROOT", "D:/Projects/RED-ASPHALT-PSX-decomp"))
    ap.add_argument("--check", action="store_true", help="fail if the profile is not current")
    a = ap.parse_args()
    config = tomllib.loads((RECOMP / "game.toml").read_text(encoding="utf-8"))
    cue = Path(a.disc) if a.disc else RECOMP / config["game"]["disc"]
    decomp = Path(a.decomp)
    if not (decomp / "decomp" / "asm").is_dir():
        raise SystemExit(f"decomp checkout not found: {decomp} (set RA_DECOMP_ROOT)")
    text = json.dumps(build(cue, decomp), indent=1) + "\n"
    if a.check:
        current = PROFILE.read_text(encoding="utf-8") if PROFILE.exists() else ""
        if current != text:
            print(f"{PROFILE} is out of date: run tools/local/aot_profile.py")
            return 1
        print(f"{PROFILE} is current")
        return 0
    PROFILE.parent.mkdir(exist_ok=True)
    PROFILE.write_bytes(text.encode("utf-8"))
    profile = json.loads(text)
    print(f"wrote {PROFILE}: " + ", ".join(
        f"{img['files'][0]} {len(img['entries'])} entries, {len(img['dispatch_entries'])} case labels"
        for img in profile["images"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
