"""Opt-in, version-pinned diagnostic overlay for DarwinBoot's loader-only handoff.

No kernel modifications, no device commands, no signing/verification changes.
Default action is read-only; --emit creates a new file; --stage-build is for a
disposable framework checkout, and restores the original source even on error.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
from pathlib import Path
import subprocess
import sys

REL = Path("drivers/DarwinBoot/DarwinBootPkg/Driver/Entry.S")
BASE_LF_SHA256 = "396cfff83f8a7aeb7596f48bd446f4a1bb6349df392e2ef4fa1d96765f54024a"
BASE_COMMIT = "ccd2dc1b4e25d518e007812f39ce375164c8cebe"
ANCHORS = (
    ("  msr daifset, #15\n", "  msr daifset, #15\n  mov x8, xzr\n"),
    ("  add x11, x11, x10, lsl #2\n",
     "  add x11, x11, x10, lsl #2\n"
     "  // Save a second 24x24 slot, 36 pixels left of the original green slot.\n"
     "  // x10 is already width-120; height>=48 and framebuffer are already checked.\n"
     "  cmp x10, #36\n"
     "  b.lo 6f\n"
     "  sub x8, x11, #144\n"
     "6:\n"),
    ("  b.lo 1b\n  dsb sy\n  ic iallu\n",
     "  b.lo 1b\n  dsb sy\n"
     "  // Amber: the remaining owned/head D-cache maintenance returned.\n"
     "  // Keep the original green square; touch only the known mapped framebuffer.\n"
     "  // This marker is before ic iallu, SCTLR changes, TLBI and br x1.\n"
     "  cbz x8, 10f\n"
     "  mov x11, x8\n"
     "  mov w12, #0xA500\n"
     "  movk w12, #0xFFFF, lsl #16\n"
     "  mov x10, #24\n"
     "7:\n"
     "  mov x13, #96\n"
     "8:\n"
     "  subs x13, x13, #4\n"
     "  str w12, [x11, x13]\n"
     "  b.ne 8b\n"
     "  dsb sy\n"
     "  bic x14, x11, x7\n"
     "  add x15, x11, #96\n"
     "9:\n"
     "  dc civac, x14\n"
     "  add x14, x14, x6\n"
     "  cmp x14, x15\n"
     "  b.lo 9b\n"
     "  add x11, x11, x9\n"
     "  subs x10, x10, #1\n"
     "  b.ne 7b\n"
     "  dsb sy\n"
     "10:\n"
     "  ic iallu\n"),
)

def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def canonical(data: bytes) -> bytes:
    if b"\r" in data and data.count(b"\r\n") != data.count(b"\n"):
        raise ValueError("mixed line endings")
    return data.replace(b"\r\n", b"\n")

def overlay(data: bytes) -> bytes:
    clean = canonical(data)
    if sha(clean) != BASE_LF_SHA256:
        raise ValueError(f"unexpected Entry.S baseline: {sha(clean)}")
    for old, new in ANCHORS:
        oldb, newb = old.encode(), new.encode()
        if clean.count(oldb) != 1:
            raise ValueError(f"ambiguous anchor: {old.splitlines()[0]}")
        clean = clean.replace(oldb, newb, 1)
    return clean.replace(b"\n", b"\r\n") if b"\r\n" in data else clean

def framework_file(root: Path) -> Path:
    root = root.resolve(strict=True)
    p = root / REL
    if p.resolve(strict=True) != p or not p.is_file() or p.stat().st_nlink != 1:
        raise ValueError("expected a regular unlinked Entry.S in framework checkout")
    return p

@contextmanager
def staged(root: Path, transform=overlay):
    """Only call on a disposable checkout. Refuse dirty/unexpected source."""
    root = root.resolve(strict=True)
    path = framework_file(root)
    actual = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    if actual != BASE_COMMIT:
        raise ValueError(f"unexpected framework commit: {actual}")
    # No source modifications may be present in the exact file.
    stat = subprocess.check_output(["git", "-C", str(root), "status", "--porcelain", "--", str(REL)], text=True)
    if stat.strip():
        raise ValueError("Entry.S already has changes; leave them untouched")
    original = path.read_bytes()
    modified = transform(original)
    backup = path.with_name("Entry.S.handoff-original")
    with backup.open("xb") as stream:
        stream.write(original)
    try:
        path.write_bytes(modified)
        if path.read_bytes() != modified:
            raise RuntimeError("overlay write verification failed")
        print(f"PASS staged loader overlay: {sha(canonical(modified))}", flush=True)
        yield
    finally:
        # In a disposable build environment only. Refuse to overwrite unrelated edits.
        now = path.read_bytes()
        if now not in (original, modified):
            raise RuntimeError(f"Entry.S changed during build; original retained at {backup}")
        path.write_bytes(original)
        if path.read_bytes() != original:
            raise RuntimeError(f"restore verification failed; original at {backup}")
        backup.unlink()
        print("PASS restored exact Entry.S source", flush=True)

def main(transform=overlay) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--framework", required=True, type=Path)
    parser.add_argument("--emit", type=Path, help="write a new diagnostic Entry.S copy (never overwrite)")
    parser.add_argument("--stage-build", action="store_true")
    parser.add_argument("--confirm-disposable", action="store_true")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    original = framework_file(args.framework).read_bytes()
    modified = transform(original)
    print(f"baseline LF SHA256 {sha(canonical(original))}")
    print(f"diagnostic LF SHA256 {sha(canonical(modified))}")
    if args.emit:
        if args.stage_build or args.command:
            parser.error("--emit cannot be combined with stage build")
        with args.emit.open("xb") as stream:
            stream.write(modified)
        return
    if args.stage_build:
        cmd = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not args.confirm_disposable or not cmd:
            parser.error("--stage-build requires --confirm-disposable and a build command")
        with staged(args.framework, transform):
            subprocess.run(cmd, check=True, cwd=args.framework.resolve())
    elif args.command or args.confirm_disposable:
        parser.error("unexpected command without --stage-build")
    else:
        print("PASS read-only baseline/overlay check; no files changed")

if __name__ == "__main__":
    main()
