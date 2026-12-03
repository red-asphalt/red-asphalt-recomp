#!/usr/bin/env python3
"""Export local edits of the pinned submodules as tracked patches.

The psxrecomp and recomp-ui submodules stay pinned to upstream commits. Our
changes live in recomp/patches/ (red-asphalt-framework.patch for psxrecomp,
red-asphalt-recomp-ui.patch for recomp-ui), which build.py applies to clean
checkouts. After editing files under either submodule, run:

  python recomp/tools/local/export_framework_patch.py          # write the patch
  python recomp/tools/local/export_framework_patch.py --check  # verify it is current

--check also proves the patch applies to the pinned commit from scratch (in
a temporary worktree), so a stale or hand-edited patch is caught.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RECOMP = Path(__file__).resolve().parents[2]
# submodule directory -> tracked patch file (build.py uses the same table)
PATCHES = {
    "psxrecomp": RECOMP / "patches" / "red-asphalt-framework.patch",
    "recomp-ui": RECOMP / "patches" / "red-asphalt-recomp-ui.patch",
}


def git(*args: str, cwd: Path, env: dict[str, str] | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, encoding="utf-8", env=env).stdout


def submodule_diff(sub: Path) -> str:
    """Every local change in sub against its pin, new files included.

    `git diff HEAD` alone misses untracked files, so a file the patch adds
    was exported only if it happened to be staged, and --check failed on a
    fresh checkout where build.py had just applied the patch. Stage everything
    into a throwaway copy of the index instead; the real index is untouched.
    """
    index = Path(git("rev-parse", "--git-path", "index", cwd=sub).strip())
    if not index.is_absolute():
        index = sub / index
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        if index.exists():
            shutil.copyfile(index, env["GIT_INDEX_FILE"])
        else:
            git("read-tree", "HEAD", cwd=sub, env=env)
        git("add", "-A", cwd=sub, env=env)
        # --full-index: abbreviated blob ids grow with the object count, so a
        # shallow CI clone (7 digits) and a full clone (8) wrote different text.
        return git("diff", "--cached", "--binary", "--full-index", "HEAD", cwd=sub, env=env)


def check_one(sub: Path, patch: Path) -> int:
    diff = submodule_diff(sub)
    tracked = patch.read_text(encoding="utf-8") if patch.exists() else ""
    if tracked != diff:
        print(f"{patch.name} is stale: re-run export_framework_patch.py", file=sys.stderr)
        return 1
    head = git("rev-parse", "HEAD", cwd=sub).strip()
    with tempfile.TemporaryDirectory() as tmp:
        wt = Path(tmp) / "wt"
        git("worktree", "add", "--detach", str(wt), head, cwd=sub)
        try:
            if tracked:
                subprocess.run(["git", "apply", "--check", str(patch)], cwd=wt, check=True)
            print(f"{patch.name} OK: applies cleanly to pinned {sub.name} {head[:10]}")
        finally:
            git("worktree", "remove", "--force", str(wt), cwd=sub)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    rc = 0
    for name, patch in PATCHES.items():
        sub = RECOMP / name
        if args.check:
            rc |= check_one(sub, patch)
            continue
        diff = submodule_diff(sub)
        if not diff:
            if patch.exists():
                patch.unlink()
                print(f"removed {patch.name} (no local changes in {name})")
            continue
        patch.parent.mkdir(parents=True, exist_ok=True)
        with open(patch, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(diff)
        files = [ln[6:] for ln in diff.splitlines() if ln.startswith("+++ b/")]
        print(f"wrote {patch.relative_to(RECOMP.parent)} ({len(files)} files)")
        for f in files:
            print("  " + f)
    return rc


if __name__ == "__main__":
    sys.exit(main())
