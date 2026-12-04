#!/usr/bin/env python3
"""Hot-function census of a race (RA11): where the time goes, by guest
function, joined with the decomp's state (matched / port / asm).

Plays the original DEMO0 (a repeatable race with combat) or a custom demo
through OPTIONS > DEMO, as demo_run.py does, and samples the racing part:

  phase split   share of host time in main-EXE code (static), overlay shards
                (native), the dirty-RAM interpreter, the GPU and the rest
                (debug server phase_profile)
  host          exclusive host time per function of the executable: every
                sample of the always-on host sampler in the window
                (hr_profile_dump) named with the image's symbols (recompiled main-EXE code is func_XXXXXXXX); RACE
                functions run in overlay shard DLLs outside the executable
                and are counted from phase_hot (native set)
  guest cycles  emulated CPU time per function (gcp_ring samples: the RACE
                function when the sample ran in a shard, else the main-EXE or
                BIOS function); the port queue is ranked by these

  python recomp/tools/local/census.py                    # DEMO0, as in play
  python recomp/tools/local/census.py --demo drive.txt   # a custom demo
  python recomp/tools/local/census.py --top 40 --json build/census.json
  python recomp/tools/local/census.py --headless        # software renderer, turbo

The default runs the hardware renderer in a hidden window at real time (TCP
turbo does not lift a window's 60 frames/s). Idle time (the libetc VSync
wait) is listed but kept out of the port queue. The run.py --debug build is
used (this tool passes --debug).
"""
from __future__ import annotations

import argparse
import bisect
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECOMP = HERE.parents[1]
BUILD = Path(os.environ.get("RA_BUILD_DIR", RECOMP / "build"))
# Windows builds end in .exe; Linux and macOS executables have no suffix.
EXE = next((BUILD / n for n in ("Red_Asphalt_Recompiled.exe", "Red_Asphalt_Recompiled")
            if (BUILD / n).exists()), BUILD / "Red_Asphalt_Recompiled.exe")
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(RECOMP / "psxrecomp" / "tools"))
import rdbg  # noqa: E402
import demo_run  # noqa: E402
import host_profile  # noqa: E402  (framework: nm symbol helpers)

RACE_BASE = 0x8005DE90
RACE_STATE = 0x800543A4
OUTSIDE = "(outside the executable: overlay shards, driver, waits)"
# Known idle: not work a port would speed up.
IDLE = {
    0x8003194C: "libetc VSync wait loop (v_wait: spins on the VSync counter)",
}


def find_nm(explicit: str | None) -> str:
    if explicit:
        return explicit
    for name in ("nm", "llvm-nm"):
        p = shutil.which(name)
        if p:
            return p
    cache = BUILD / "CMakeCache.txt"
    if cache.exists():
        m = re.search(r"^CMAKE_NM:FILEPATH=(.+)$", cache.read_text(encoding="utf-8", errors="replace"), re.M)
        if m and Path(m.group(1)).exists():
            return m.group(1)
    raise SystemExit("no nm found; pass --nm")


class Index:
    """Guest function lookup: decomp state and names (symbols.toml wins)."""

    def __init__(self) -> None:
        d = json.loads((RECOMP / "decomp_index.json").read_text(encoding="utf-8"))
        self.syms = {s["pc"]: s["name"] for s in
                     tomllib.loads((RECOMP / "symbols.toml").read_text(encoding="utf-8"))["func"]}
        self.units = {}
        for u in ("main", "race"):
            rows = sorted(d["units"][u]["rows"], key=lambda r: int(r["address"], 16))
            self.units[u] = ([int(r["address"], 16) for r in rows], rows)

    def look(self, addr: int) -> dict:
        if 0x1FC00000 <= addr < 0x20000000 or addr >= 0xBFC00000:
            return dict(unit="bios", start=addr, state="-", name="BIOS")
        u = "race" if addr >= RACE_BASE else "main"
        starts, rows = self.units[u]
        i = bisect.bisect_right(starts, addr) - 1
        if i < 0:
            return dict(unit=u, start=addr, state="?", name=f"0x{addr:08X}")
        start = starts[i]
        name = self.syms.get(start, rows[i]["name"])
        return dict(unit=u, start=start, state=rows[i]["state"], name=name)


def kseg0(a: int) -> int:
    return a | 0x80000000 if a and a < 0x00200000 else a


def hot_diff(h0: dict, h1: dict) -> tuple[int, dict[int, int]]:
    a = {int(r["addr"], 16): r["samples"] for r in h0["top"]}
    out = {}
    for r in h1["top"]:
        x = int(r["addr"], 16)
        n = r["samples"] - a.get(x, 0)
        if n > 0:
            out[kseg0(x)] = n
    return h1["phase_samples_total"] - h0["phase_samples_total"], out


def cycles_from_csv(path: Path) -> dict[str, int]:
    """Guest-cycle weight per sampled address: a sample taken in an overlay
    shard counts for its RACE function (native), any other for the main-EXE
    or BIOS function (fn)."""
    out: dict[str, int] = {}
    with open(path, encoding="utf-8") as f:
        head = f.readline().strip().split(",")
        iw, ifn, inat = head.index("weight"), head.index("fn"), head.index("native")
        for line in f:
            v = line.rstrip("\n").split(",")
            nat = int(v[inat], 16) if v[inat] else 0
            a = kseg0(nat if nat else (int(v[ifn], 16) if v[ifn] else 0))
            k = f"0x{a:08X}"
            out[k] = out.get(k, 0) + int(v[iw])
    return out


def host_by_symbol(path: Path, nm: str) -> dict[str, int]:
    """Host sampler records (schema 2: rva u64, frame, in_pass, guest_pc,
    flags u32) counted per symbol of the executable."""
    table = host_profile.symbols(nm, str(EXE))
    keys = [t[0] for t in table]
    size = host_profile.image_size(str(EXE))
    per_rva: dict[int, int] = {}
    data = path.read_bytes()
    for (rva,) in struct.iter_unpack("<Q16x", data):
        per_rva[rva] = per_rva.get(rva, 0) + 1
    out: dict[str, int] = {}
    for rva, n in per_rva.items():
        i = bisect.bisect_right(keys, rva) - 1
        name = OUTSIDE if (size is not None and rva >= size) or i < 0 else table[i][1]
        out[name] = out.get(name, 0) + n
    return out


def collect(args) -> dict:
    scr, label = demo_run.prepare(args.demo)
    cmd = [sys.executable, str(HERE / "run.py"), "--debug"]
    if args.vanilla:
        cmd.append("--vanilla")
    if scr:
        cmd += ["--demo-file", f"0={scr}"]
    cmd += ["--", "--headless" if args.headless else "--hidden-window"]
    log = open(BUILD / "census_run.log", "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
    csv_path = BUILD / "census_cycles.csv"
    host_path = BUILD / "census_host.bin"
    try:
        c = rdbg.connect(4470, wait=90)
        frame = lambda: int(c.call("frame").get("frame", 0))
        state = lambda: struct.unpack("<i", bytes.fromhex(
            c.call("read_ram", addr=f"0x{RACE_STATE:08X}", len=4).get("hex", "")))[0]
        if args.headless:
            c.call("turbo", on=1)
        demo_run.start_demo(c)
        t = time.time()
        while state() != 1:
            if time.time() - t > 300:
                raise SystemExit("the race did not start")
            time.sleep(0.05)
        h0 = {s: c.call("phase_hot", top=64, set=s) for s in ("native", "static")}
        f0, t0 = frame(), time.time()
        while state() not in (5, 8) and frame() - f0 < args.max_frames:
            time.sleep(0.1)
        f1, t1 = frame(), time.time()
        h1 = {s: c.call("phase_hot", top=64, set=s) for s in ("native", "static")}
        res = dict(demo=label, vanilla=args.vanilla, headless=args.headless,
                   frames=f1 - f0, seconds=round(t1 - t0, 2),
                   phase=c.call("phase_profile", window=max(1, min(60, int(t1 - t0) - 1))),
                   host=c.call("hr_profile_dump", frame_lo=f0, frame_hi=f1, path=str(host_path)),
                   gcp=c.call("gcp_ring", frame_lo=f0, frame_hi=f1, path=str(csv_path)),
                   hot0=h0, hot1=h1)
        res["cycles"] = cycles_from_csv(csv_path)
        res["host_syms"] = host_by_symbol(host_path, find_nm(args.nm))
        return res
    finally:
        try:
            c.call("quit")
        except Exception:
            pass
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()


def report(res: dict, top: int) -> dict:
    idx = Index()
    ph = res["phase"]
    print(f"[census] {res['demo']}, {'Vanilla' if res['vanilla'] else 'Modernized'}, "
          f"{'software renderer, turbo' if res.get('headless') else 'hardware renderer, real time'}: "
          f"{res['frames']} racing frames in {res['seconds']} s "
          f"({res['frames'] / max(res['seconds'], 0.01):.0f} frames/s)")
    print("[census] host time by phase: " + ", ".join(
        f"{k} {100 * ph[k + '_share']:.1f}%" for k in ("static", "native", "interp", "gpu", "other")))

    # Host time: the executable's functions (exclusive), by symbol.
    per_sym = res["host_syms"]
    host_total = sum(per_sym.values()) or 1
    host: dict[int, float] = {}
    host_rows = []
    for name, n in sorted(per_sym.items(), key=lambda kv: -kv[1]):
        share = n / host_total
        m = re.fullmatch(r"(?:func_|psx_alias_body_)([0-9A-Fa-f]{8})", name)
        if m:
            a = int(m.group(1), 16)
            host[a] = host.get(a, 0.0) + share
        host_rows.append((share, name))
    # RACE functions: phase_hot native samples, scaled to the native phase share.
    nat_total, nat = hot_diff(res["hot0"]["native"], res["hot1"]["native"])
    for a, n in nat.items():
        host[a] = host.get(a, 0.0) + ph["native_share"] * n / max(nat_total, 1)

    # Guest cycles per containing function.
    cyc_total = sum(res["cycles"].values()) or 1
    cycles: dict[int, float] = {}
    for k, w in res["cycles"].items():
        a = int(k, 16)
        if a:
            fn = idx.look(a)["start"]
            cycles[fn] = cycles.get(fn, 0.0) + w / cyc_total
    unknown = res["cycles"].get("0x00000000", 0) / cyc_total
    units: dict[str, float] = {}
    for a, s in cycles.items():
        u = idx.look(a)["unit"]
        units[u] = units.get(u, 0.0) + s

    print("\n[census] host functions (whole process, exclusive):")
    for share, name in host_rows[:top]:
        print(f"  {100 * share:5.1f}%  {name}")

    rows = []
    for a in set(host) | set(cycles):
        info = idx.look(a)
        rows.append(dict(addr=f"0x{info['start']:08X}", unit=info["unit"], state=info["state"], name=info["name"],
                         cycles=round(cycles.get(a, 0.0), 5), host=round(host.get(a, 0.0), 5),
                         idle=IDLE.get(info["start"], "")))
    rows.sort(key=lambda r: (-r["cycles"], -r["host"]))
    print("\n[census] guest cycles by unit: " + ", ".join(
        f"{u} {100 * s:.1f}%" for u, s in sorted(units.items(), key=lambda kv: -kv[1]))
        + f", no function {100 * unknown:.1f}%")
    print("[census] guest functions by guest cycles:")
    print("   cyc%   host%  unit  state    address     name")
    for r in rows[:top]:
        tag = f"  [idle: {r['idle']}]" if r["idle"] else ""
        print(f"  {100 * r['cycles']:5.1f}  {100 * r['host']:5.2f}  {r['unit']:4}  {r['state']:7}  "
              f"{r['addr']}  {r['name']}{tag}")
    queue = [r for r in rows if not r["idle"] and r["unit"] in ("main", "race") and r["state"] != "port"]
    print("\n[census] port queue (game code, not idle, not already ported), by guest cycles:")
    for i, r in enumerate(queue[:top], 1):
        print(f"  {i:2}. {r['addr']} {r['unit']:4} {r['state']:7} {100 * r['cycles']:5.1f}%  {r['name']}")
    return dict(meta={k: res.get(k) for k in ("demo", "vanilla", "headless", "frames", "seconds")},
                phase={k: ph[k + "_share"] for k in ("static", "native", "interp", "gpu", "other")},
                cycles_by_unit=units, cycles_no_function=unknown,
                host_functions=[dict(share=round(s, 5), name=n) for s, n in host_rows[:200]],
                guest_functions=rows, queue=[r["addr"] for r in queue])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo", default="0", help="0 (the original DEMO0), a demo script (.txt) or a built .scr")
    ap.add_argument("--vanilla", action="store_true")
    ap.add_argument("--headless", action="store_true",
                    help="software renderer and turbo (default: the hardware renderer in a hidden window at "
                         "real time, as in play)")
    ap.add_argument("--max-frames", type=int, default=12000, help="stop sampling after this many racing frames")
    ap.add_argument("--top", type=int, default=30)
    ap.add_argument("--json", help="write the joined result here")
    ap.add_argument("--raw", help="write the raw samples here (re-report with --from-raw)")
    ap.add_argument("--from-raw", help="report from a saved --raw file instead of running")
    ap.add_argument("--nm")
    a = ap.parse_args()
    if a.from_raw:
        res = json.loads(Path(a.from_raw).read_text(encoding="utf-8"))
    else:
        if a.demo in ("1", "2"):
            raise SystemExit("only slot 0 plays on the first DEMO selection; pass 0 or a custom file")
        res = collect(a)
        if a.raw:
            Path(a.raw).write_text(json.dumps(res, indent=1), encoding="utf-8")
    out = report(res, a.top)
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
