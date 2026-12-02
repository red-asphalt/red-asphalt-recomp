#!/usr/bin/env python3
"""Cut a Red Asphalt Recompiled player release (RA06) with the framework packager.

Releases are built locally from the owner's own disc; recomp/generated/ is
never committed (AGENTS.md). The framework packager
(psxrecomp/tools/package_title_release.py, docs/RELEASING_A_TITLE.md) builds
a Release executable from recomp/packaging/release.toml, stages it with
OpenBIOS, the mod catalog and notices, refuses disc data and C sources, and
verifies the zip. Artifacts land in recomp/dist/; each run builds in a fresh
recomp/build-pkg/<time>/ (remove old ones when done).

Our framework trees are the pinned submodule commits plus the tracked patches
in recomp/patches/, which the packager's own provenance check would report as
uncommitted changes. This wrapper proves the release source instead:

  - the title repository has no tracked changes;
  - each submodule is checked out at the commit the repository pins;
  - each submodule's working tree is exactly its tracked patch, and the patch
    applies to the pin from scratch (export_framework_patch.py --check);

then hands the packager that provenance, recording each framework as
"<pinned commit>+<patch file>@<sha256 prefix>" in RELEASE_MANIFEST.json.
Anything else stops the release; --allow-dirty makes a test package that is
recorded as dirty and must not be shared.

  python recomp/tools/local/package_release.py                    # public, Windows
  python recomp/tools/local/package_release.py --channel playtest
  python recomp/tools/local/package_release.py --allow-dirty      # local test only
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

RECOMP = Path(__file__).resolve().parents[2]
REPO = RECOMP.parent
PACKAGER = RECOMP / "psxrecomp" / "tools" / "package_title_release.py"
PATCHES = {"psxrecomp": "red-asphalt-framework.patch", "recomp-ui": "red-asphalt-recomp-ui.patch"}
MINGW_CANDIDATES = (os.environ.get("RA_MINGW", ""), "D:/Tools/msys64/mingw64", "C:/msys64/mingw64")


def git(*args: str, cwd: Path = REPO) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout.rstrip("\n")   # keep leading status columns


def fail(message: str) -> int:
    print(f"[release] REFUSED: {message}", file=sys.stderr)
    return 1


def verify_source() -> tuple[list[str], dict[str, str]]:
    """Problems found (empty = clean) and the framework provenance strings."""
    problems: list[str] = []
    status = git("status", "--porcelain", "--untracked-files=no", "--ignore-submodules=dirty")
    if status:
        problems += [f"tracked change: {line[3:]}" for line in status.splitlines()]
    for line in git("submodule", "status").splitlines():
        if line[:1] != " ":
            problems.append(f"submodule not at its pinned commit: {line.strip()}")
    check = subprocess.run([sys.executable, str(RECOMP / "tools" / "local" / "export_framework_patch.py"),
                            "--check"], capture_output=True, text=True)
    if check.returncode != 0:
        problems.append("framework patches do not match the submodule trees: "
                        + (check.stderr or check.stdout).strip())
    provenance = {}
    for sub, patch_name in PATCHES.items():
        commit = git("rev-parse", "HEAD", cwd=RECOMP / sub)
        patch = RECOMP / "patches" / patch_name
        if patch.exists():
            digest = hashlib.sha256(patch.read_bytes()).hexdigest()[:16]
            provenance[sub] = f"{commit}+{patch_name}@{digest}"
        else:
            provenance[sub] = commit
    return problems, provenance


def mingw_bin(explicit: str | None) -> str:
    if explicit:
        return explicit
    for candidate in MINGW_CANDIDATES:
        if candidate and Path(candidate, "bin", "cmake.exe").exists():
            return str(Path(candidate, "bin"))
    raise SystemExit("[release] MinGW-w64 not found: pass --toolchain-bin or set RA_MINGW")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--channel", choices=("public", "playtest"), default="public")
    ap.add_argument("--toolchain-bin", help="MinGW-w64 bin (cmake, ninja, gcc, objdump)")
    ap.add_argument("--jobs", type=int)
    ap.add_argument("--allow-dirty", action="store_true",
                    help="package anyway; the manifest records it as dirty (not for sharing)")
    a = ap.parse_args()

    problems, provenance = verify_source()
    for problem in problems:
        print(f"[release] {problem}", file=sys.stderr)
    if problems and not a.allow_dirty:
        return fail("the release source is not the committed title plus its tracked patches")

    env = dict(os.environ)
    env.update({
        "PSX_RELEASE_SOURCE_COMMIT": git("rev-parse", "HEAD"),
        "PSX_RELEASE_SOURCE_DATE_EPOCH": git("log", "-1", "--format=%ct"),
        "PSX_RELEASE_SOURCE_DIRTY": "1" if problems else "0",
        "PSX_RELEASE_DIRTY_PATHS": json.dumps(problems),
        "PSX_RELEASE_FRAMEWORK_COMMIT": provenance["psxrecomp"],
        "PSX_RELEASE_UI_COMMIT": provenance["recomp-ui"],
    })
    env["PYTHONIOENCODING"] = "utf-8"   # its log lines carry non-ANSI marks
    cmd = [sys.executable, "-X", "utf8", str(PACKAGER), "package", "--channel", a.channel, "--root", str(RECOMP),
           "--platform", "windows", "--toolchain-bin", mingw_bin(a.toolchain_bin)]
    # The packager wants a fresh work directory per package (it keeps each
    # PGO recipe); keep the path short for gcc's profile path limit.
    work = RECOMP / "build-pkg" / time.strftime("%Y%m%d-%H%M%S")
    cmd += ["--work-dir", str(work)]
    if a.jobs:
        cmd += ["--jobs", str(a.jobs)]
    if a.allow_dirty:
        cmd.append("--allow-dirty")
    print(f"[release] source {env['PSX_RELEASE_SOURCE_COMMIT'][:12]}"
          f"{' (DIRTY)' if problems else ''}; framework {provenance['psxrecomp']}; "
          f"recomp-ui {provenance['recomp-ui']}", flush=True)
    return subprocess.call(cmd, cwd=RECOMP, env=env)


if __name__ == "__main__":
    sys.exit(main())
