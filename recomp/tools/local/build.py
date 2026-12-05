#!/usr/bin/env python3
"""Build Red Asphalt Recompiled from the player's own disc.

Steps (each is skipped when already current unless forced):
  1. check the pinned submodules and apply recomp/patches/*.patch
  2. find the owned SLUS-00282 dump under game/ (or --disc) and verify it
  3. import function boundaries from the matching decomp (if present)
  4. generate the game C with PSXRecomp            -> recomp/generated/
  5. configure and build the native runtime        -> recomp/build/

Windows: MSYS2 MinGW-w64 is located automatically (RA_MINGW, D:/Tools/msys64,
C:/msys64) and put FIRST on PATH for every step (see
psxrecomp/docs/WINDOWS_TOOLCHAIN_TRAPS.md). Linux/macOS use the system
toolchain.

Usage:
  python recomp/tools/local/build.py [--jobs N] [--disc PATH] [--regen]
                                     [--test] [--overlays]
  python recomp/tools/local/build.py --patches-only   # step 1 only (CI, no disc)
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

RECOMP = Path(__file__).resolve().parents[2]
ROOT = RECOMP.parent
GAME_DIR = ROOT / "game"
BUILD_DIR = RECOMP / "build"
KNOWN_MD5 = {"b9963a90cfc33186f31b815661be8fc5"}   # whole CloneCD image (game.toml)
BOOT_EXE_SHA256 = "44316298fa3c043d34288574ac18250efa86d13a1450e5788421dc7898f0346b"


def log(msg: str) -> None:
    print(f"[build] {msg}", flush=True)


def die(msg: str, code: int = 1) -> None:
    print(f"[build] error: {msg}", file=sys.stderr, flush=True)
    sys.exit(code)


def toolchain_env() -> dict[str, str]:
    env = dict(os.environ)
    if os.name != "nt":
        return env
    cands = [os.environ.get("RA_MINGW", ""), "D:/Tools/msys64/mingw64", "C:/msys64/mingw64"]
    for c in cands:
        if c and Path(c, "bin", "gcc.exe").exists():
            env["PATH"] = str(Path(c, "bin")) + os.pathsep + env.get("PATH", "")
            log(f"toolchain: {Path(c, 'bin')} (first on PATH)")
            return env
    die("MSYS2 MinGW-w64 not found; install it (see documentation/04-build-and-run.md) "
        "or set RA_MINGW to the mingw64 folder")
    return env


def run(cmd: list[str], env: dict[str, str], cwd: Path = RECOMP, log_path: Path | None = None) -> None:
    log("$ " + " ".join(str(c) for c in cmd))
    # CreateProcess searches the PARENT's PATH, not env's: resolve the tool
    # against the toolchain PATH ourselves (cmake/ctest/git live there).
    exe = shutil.which(str(cmd[0]), path=env.get("PATH"))
    if exe:
        cmd = [exe, *cmd[1:]]
    if log_path:
        with open(log_path, "w", encoding="utf-8") as fh:
            rc = subprocess.call(cmd, cwd=cwd, env=env, stdout=fh, stderr=subprocess.STDOUT)
        if rc:
            tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-25:]
            print("\n".join(tail))
            die(f"command failed (exit {rc}); full log: {log_path}")
    else:
        rc = subprocess.call(cmd, cwd=cwd, env=env)
        if rc:
            die(f"command failed (exit {rc})")


def check_submodules() -> None:
    for sub in ("psxrecomp/runtime/runtime.cmake", "recomp-ui"):
        if not (RECOMP / sub).exists():
            die("submodules missing: run `git submodule update --init --recursive`")


PATCHES = {   # submodule directory -> tracked patch (export_framework_patch.py)
    "psxrecomp": "red-asphalt-framework.patch",
    "recomp-ui": "red-asphalt-recomp-ui.patch",
}


def apply_patches(env: dict[str, str]) -> None:
    """Apply recomp/patches/*.patch to their pinned submodules once."""
    for sub, name in PATCHES.items():
        patch = RECOMP / "patches" / name
        if not patch.exists():
            continue
        cwd = RECOMP / sub
        rev = subprocess.call(["git", "apply", "--reverse", "--check", str(patch)], cwd=cwd, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if rev == 0:
            log(f"patch already applied: {name}")
            continue
        if subprocess.call(["git", "apply", "--check", str(patch)], cwd=cwd, env=env) != 0:
            die(f"{name} does not apply to the pinned {sub}; "
                "re-export it with tools/local/export_framework_patch.py")
        run(["git", "apply", str(patch)], env, cwd=cwd)
        log(f"applied {name} to {sub}")


def md5_of(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def find_disc(explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit)
        if not p.exists():
            die(f"--disc {p} does not exist")
        return p.resolve()
    cues = sorted(Path(p) for p in glob.glob(str(GAME_DIR / "**" / "*.cue"), recursive=True))
    if not cues:
        die("no .cue found under game/: put your owned Red Asphalt (USA, SLUS-00282) dump there "
            "(see game/README.md)", 3)
    for cue in cues:
        text = cue.read_text(encoding="utf-8", errors="replace")
        first = next((ln.split('"')[1] for ln in text.splitlines() if ln.strip().upper().startswith("FILE") and '"' in ln), None)
        data = cue_file(cue, first) if first else None
        if data and data.stat().st_size == 743777664:
            return cue.resolve()
    return cues[0].resolve()


def moved_cache(cache: Path) -> str | None:
    """The directory a CMake cache was written in, when that is not where it
    is now (the checkout was moved or copied); else None."""
    if not cache.is_file():
        return None
    for line in cache.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("CMAKE_CACHEFILE_DIR:"):
            made = line.split("=", 1)[1].strip()
            same = os.path.normcase(os.path.normpath(made)) == os.path.normcase(os.path.normpath(str(cache.parent)))
            return None if same else made
    return None


def reset_moved_build(build_dir: Path) -> bool:
    """CMake refuses a cache made in another directory. After a move, drop the
    FetchContent sub-builds (generated; their sources stay) and report whether
    the top cache needs a fresh configure."""
    for sub in sorted(build_dir.glob("_deps/*-subbuild")):
        made = moved_cache(sub / "CMakeCache.txt")
        if made:
            log(f"{sub.relative_to(build_dir).as_posix()} was made in {made}; removing it (generated)")
            shutil.rmtree(sub)
    made = moved_cache(build_dir / "CMakeCache.txt")
    if made:
        log(f"build/ was configured in {made}; configuring it again for this checkout "
            "(everything is recompiled)")
    return made is not None


def cue_file(cue: Path, name: str) -> Path | None:
    """The file a cue's FILE line names. Cues written on Windows often differ
    from the file's case; on a case-sensitive file system take the one file of
    that name ignoring case (the framework's prepare_disc.py does the same)."""
    exact = cue.parent / name
    if exact.is_file():
        return exact
    same = [p for p in cue.parent.iterdir() if p.name.casefold() == Path(name).name.casefold() and p.is_file()]
    return same[0] if len(same) == 1 else None


def verify_disc(cue: Path, full: bool) -> None:
    disc_dir = RECOMP / "disc"
    staged = disc_dir / "SLUS_002.82"
    if staged.exists():
        got = hashlib.sha256(staged.read_bytes()).hexdigest()
        if got != BOOT_EXE_SHA256:
            die(f"disc/SLUS_002.82 has SHA-256 {got}; expected the USA SLUS-00282 executable", 3)
    if full:
        text = cue.read_text(encoding="utf-8", errors="replace")
        first = next(ln.split('"')[1] for ln in text.splitlines() if ln.strip().upper().startswith("FILE"))
        data = cue_file(cue, first)
        if data is None:
            die(f"{cue.name} names {first!r}, which is not beside it")
        digest = md5_of(data)
        if digest not in KNOWN_MD5:
            log(f"warning: image MD5 {digest} is not the reference dump; continuing "
                "(the boot EXE hash is the binding check)")


def stage_toolchain_dlls(env: dict[str, str]) -> None:
    """Copy the few non-system DLLs the static exe still imports (zlib) from
    the toolchain that built it, so launch order of PATH never matters."""
    if os.name != "nt":
        return
    exe = BUILD_DIR / "Red_Asphalt_Recompiled.exe"
    tool_bin = Path(env["PATH"].split(os.pathsep)[0])
    objdump = tool_bin / "objdump.exe"
    if not exe.exists() or not objdump.exists():
        return
    out = subprocess.run([str(objdump), "-p", str(exe)], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if "DLL Name:" not in line:
            continue
        dll = line.split("DLL Name:", 1)[1].strip()
        src = tool_bin / dll
        if src.exists() and not (BUILD_DIR / dll).exists():
            shutil.copy2(src, BUILD_DIR / dll)
            log(f"staged {dll} beside the exe")


# The options psxrecomp_cli.py rebuild configures with (no PGO); it re-runs
# that configure on the same build directory in stage_overlay_toolchain().
# Configuring with anything else first (a RelWithDebInfo default used to)
# made a fresh build compile the runtime twice.
REBUILD_CMAKE_ARGS = ("-DCMAKE_BUILD_TYPE=Release", "-DPSX_PGO=", "-DBPE_FORCE_SETUP_HOST=OFF",
                      "-DPSXRECOMP_FORCE_SETUP_HOST=OFF", "-DPSXRECOMP_ALLOW_NO_BIOS=OFF",
                      "-DPSXRECOMP_REQUIRE_GAME_C=ON", "-DPSX_DEBUG_TOOLS=OFF")

MINGW_RUNTIME_DLLS = ("libstdc++-6.dll", "libgcc_s_seh-1.dll", "libwinpthread-1.dll")


def stage_overlay_toolchain(env: dict[str, str]) -> None:
    """Stage overlay_toolchain/ beside the exe so overlays the runtime meets
    (RACE.BIN, MENUS.BIN) are compiled to native shards in the background
    instead of staying interpreted (psxrecomp/docs/COMPILING_OVERLAYS.md).

    The framework's `rebuild` does the staging. On Windows two things are
    added: the MinGW runtime DLLs beside the (dynamically linked) recompiler,
    so the staged copy can start; and compiler.txt naming this toolchain's
    gcc, so shards are optimised instead of built by the bundled tcc."""
    tool_bin = Path(env["PATH"].split(os.pathsep)[0]) if os.name == "nt" else None
    if tool_bin:
        for dll in MINGW_RUNTIME_DLLS:
            src, dst = tool_bin / dll, RECOMP / "build-recompiler" / dll
            if src.exists() and (RECOMP / "build-recompiler").is_dir() and not dst.exists():
                shutil.copy2(src, dst)
    logs = RECOMP / "build-logs"
    logs.mkdir(exist_ok=True)
    run([sys.executable, "psxrecomp/psxrecomp_cli.py", "rebuild", "--config", "game.toml",
         "--project-root", ".", "--build-dir", str(BUILD_DIR), "--no-pgo",
         "--no-toolchain-download", "--exe-basename", "Red_Asphalt_Recompiled"],
        env, log_path=logs / "rebuild.log")
    tk = BUILD_DIR / "overlay_toolchain"
    if tool_bin and tk.is_dir() and (tool_bin / "gcc.exe").exists():
        (tk / "compiler.txt").write_text((tool_bin / "gcc.exe").as_posix() + "\n", encoding="utf-8")
        log(f"overlay shards: gcc ({tool_bin / 'gcc.exe'})")


def compile_captured_overlays(env: dict[str, str], jobs: int) -> None:
    """Compile every overlay the runtime has captured so far into native gcc
    shards under build/cache (what the background compiler would do later)."""
    captures = BUILD_DIR / "overlay_captures.json"
    if not captures.exists():
        log("no overlay captures yet: play once, then run build.py --overlays")
        return
    gcc = shutil.which("gcc", path=env["PATH"]) or "gcc"
    logs = RECOMP / "build-logs"
    logs.mkdir(exist_ok=True)
    run([sys.executable, "psxrecomp/tools/compile_overlays.py", "--captures", str(captures),
         "--game-toml", "game.toml", "--recompiler", str(RECOMP / "build-recompiler" / "psxrecomp-game"),
         "--runtime-include", "psxrecomp/runtime/include", "--out-dir", str(BUILD_DIR / "cache"),
         "--gcc", gcc, "--cps"], env, log_path=logs / "overlays.log")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 4)
    ap.add_argument("--disc", help="path to the owned .cue (default: search game/)")
    ap.add_argument("--regen", action="store_true", help="regenerate the game C even if present")
    ap.add_argument("--no-build", action="store_true", help="stop after generating C")
    ap.add_argument("--test", action="store_true", help="also build and run the host tests")
    ap.add_argument("--verify-image", action="store_true", help="hash the whole disc image (slow)")
    ap.add_argument("--overlays", action="store_true",
                    help="also compile all captured overlays to native shards now")
    ap.add_argument("--patches-only", action="store_true",
                    help="check the submodules, apply recomp/patches/ and stop (needs only git)")
    args = ap.parse_args()

    if args.patches_only:
        check_submodules()
        apply_patches(dict(os.environ))
        return 0

    env = toolchain_env()
    # --jobs also bounds the framework's own builds (psxrecomp_cli.py rebuild
    # reads this); unbounded, they use every core, and the large generated
    # files then exhaust a small machine's memory.
    env.setdefault("CMAKE_BUILD_PARALLEL_LEVEL", str(args.jobs))
    check_submodules()
    apply_patches(env)
    py = sys.executable

    cue = find_disc(args.disc)
    log(f"disc: {cue}")

    decomp_tool = RECOMP / "tools" / "local" / "import_decomp.py"
    decomp_root = Path(os.environ.get("RA_DECOMP_ROOT", "D:/Projects/RED-ASPHALT-PSX-decomp"))
    if (decomp_root / "decomp").is_dir():
        run([py, str(decomp_tool), "--decomp", str(decomp_root)], env)
    else:
        log("decomp checkout not found; using the tracked seed list (set RA_DECOMP_ROOT to refresh)")

    marker = RECOMP / "generated" / "SLUS_002.82_dispatch.c"
    # RA02: generate also builds the audited static overlay shard that
    # aot/overlays.json declares (native RACE / MENUS from the first visit).
    static_shard = RECOMP / "generated" / "overlays_static.c"
    aot_profile = RECOMP / "aot" / "overlays.json"
    shard_stale = aot_profile.exists() and (
        not static_shard.exists() or aot_profile.stat().st_mtime > static_shard.stat().st_mtime)
    if shard_stale and marker.exists():
        log("static overlay shard missing or older than aot/overlays.json: running generate")
    if args.regen or not marker.exists() or shard_stale:
        logs = RECOMP / "build-logs"
        logs.mkdir(exist_ok=True)
        run([py, "psxrecomp/psxrecomp_cli.py", "generate", "--config", "game.toml",
             "--project-root", ".", "--disc", str(cue), "--no-toolchain-download"],
            env, log_path=logs / "generate.log")
    else:
        log("generated C present (use --regen after changing seeds or the framework)")
    verify_disc(cue, args.verify_image)
    if args.no_build:
        return 0

    fresh = reset_moved_build(BUILD_DIR)
    cache, ninja = BUILD_DIR / "CMakeCache.txt", BUILD_DIR / "build.ninja"
    # A configure that failed leaves a cache newer than build.ninja.
    unfinished = cache.exists() and (not ninja.exists() or ninja.stat().st_mtime < cache.stat().st_mtime)
    if fresh or unfinished or not cache.exists():
        # Windows: a self-contained exe (static libstdc++/libgcc/SDL): no DLL
        # can be shadowed by another toolchain earlier on PATH (Git's
        # mingw64/bin is the usual culprit: the exe then exits 127 with no
        # output). Linux and macOS link the system libraries; there the
        # option would also demand a static zlib, which macOS does not ship.
        static = ["-DPSX_STATIC_RUNTIME=ON"] if os.name == "nt" else []
        # The framework adopts ccache only from the second configure on (the
        # rebuild step's), which changes every compile command; name it now.
        ccache = shutil.which("ccache", path=env.get("PATH"))
        launcher = [f"-DCMAKE_{lang}_COMPILER_LAUNCHER={Path(ccache).as_posix()}"
                    for lang in ("C", "CXX")] if ccache else []
        run(["cmake", *(["--fresh"] if fresh else []), "-S", ".", "-B", str(BUILD_DIR), "-G", "Ninja",
             *REBUILD_CMAKE_ARGS, *static, *launcher], env)
    run(["cmake", "--build", str(BUILD_DIR), "-j", str(args.jobs)], env)
    stage_toolchain_dlls(env)
    stage_overlay_toolchain(env)
    if args.overlays:
        compile_captured_overlays(env, args.jobs)
    if args.test:
        # ra-native-test exists only when CMake found the decomp oracle sources.
        targets = ["ra-input-test", "ra-journal-test"]
        if (decomp_root / "decomp" / "src" / "main" / "main_8001448C.c").exists():
            targets[:0] = ["ra-native-test", "ra-native-race-test", "ra-native-calls-test"]
        run(["cmake", "--build", str(BUILD_DIR), "--target", *targets], env)
        run(["ctest", "--test-dir", str(BUILD_DIR), "-R", "^ra_", "--output-on-failure"], env)
    exe = next(iter(sorted(BUILD_DIR.glob("Red_Asphalt_Recompiled*"))), None)
    log(f"done: {exe if exe else 'build finished'}")
    log("play: python recomp/tools/local/run.py   (Vanilla: --vanilla)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
