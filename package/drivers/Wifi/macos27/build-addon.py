#!/usr/bin/env python3
"""Package the offline dagu macOS Wi-Fi client as a separate, disabled NGPUADD2.

This tool never modifies the boot runtime, device, trust inputs or network settings.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import runpy


CLIENT = runpy.run_path(str(Path(__file__).with_name("build-supplicant.py")))
CODEC = runpy.run_path(str(CLIENT["DEVICE"] / "scripts/dagu/compose-hooks.py"))
ROOT = CLIENT["OUTPUT"]
OUTPUT = ROOT.parent / "wifi-only.bin"
FILES = ((CLIENT["PROGRAM"], 0o755), (CLIENT["CONFIG"], 0o644), (CLIENT["PLIST"], 0o644))


def pack(root):
    """Use the same three files as the macOS Data tree. Never walk a firmware directory."""
    if root.is_symlink() or not root.is_dir():
        raise SystemExit(f"expected local Wi-Fi staging directory: {root}")
    # Capture only the allowlisted bytes. Verify the staging tree (including the
    # signature and sheng symbols) and refuse any changes while it was checked.
    entries = []
    for name, mode in FILES:
        path = root / name
        if not path.is_file() or path.resolve() != root.resolve() / name:
            raise SystemExit(f"missing or linked Wi-Fi input: {name}")
        entries.append(dict(name=name, mode=mode, body=path.read_bytes()))
    CLIENT["verify"](root)
    if any((root / item["name"]).read_bytes() != item["body"] for item in entries):
        raise SystemExit("Wi-Fi staging changed during verification")

    # macOS native_gpu_addon_install maps Library/* to /Library/* on Data.
    # Reuse only the binary codec. No iPadOS manifest or launchd cache is built.
    data = CODEC["write_addon"](entries)
    CODEC["validate_addon"](data, entries)
    if CODEC["parse_addon"](data) != [(e["name"], e["mode"], e["body"]) for e in entries]:
        raise SystemExit("Wi-Fi addon failed round-trip verification")
    return data


def process(root, output, build):
    if output.is_symlink():
        raise SystemExit(f"refusing linked Wi-Fi output: {output}")
    expected = pack(root)
    if build:
        try:
            with output.open("xb") as stream:
                stream.write(expected)
        except FileExistsError:
            raise SystemExit(f"preserving existing Wi-Fi addon: {output}. Use --verify-only.") from None
    if (not output.is_file() or output.stat().st_size != len(expected)
            or output.read_bytes() != expected):
        raise SystemExit("Wi-Fi addon differs from the verified staging tree")
    return hashlib.sha256(expected).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--build", action="store_true")
    action.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    digest = process(ROOT, OUTPUT, args.build)
    print(f"Verified {OUTPUT} sha256={digest}")
    print("Standalone macOS client only. Service disabled. No firmware or boot image changes.")
