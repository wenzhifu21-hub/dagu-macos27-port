"""Package only standalone, non-deployment observer development evidence."""
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zipfile

BASE = "39538e4936ff7c8fd3225056607462a32abbfe72"
FIRST = "04edbbc70fd5a8976ad1d6d124c4b1fa6e5deaec"
REPO = "wenzhifu21-hub/dagu-macos27-port"
REF = "refs/heads/diagnosis/observer-development-20261228"
SOURCE = (
    ".github/workflows/observer-development.yml",
    "porting/observer-dev/README.md",
    "porting/observer-dev/build.sh",
    "porting/observer-dev/map_observer_paged.c",
    "porting/observer-dev/mapobs_page_plan.h",
    "porting/observer-dev/package.py",
    "porting/observer-dev/test_page_plan.c",
    "porting/observer-dev/test_paged_capture.py",
    "porting/observer-dev/parse_paged_capture.py",
    "porting/observer-dev/parse_observation.py",
)

def fail(message):
    raise SystemExit(message)

def sha_file(path):
    return {"size": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

def checked_file(root, rel):
    p = root / rel
    if not p.is_file() or p.is_symlink() or p.resolve() != (root / rel).absolute():
        fail("not a regular contained file: " + rel)
    if p.stat().st_size == 0 or p.stat().st_size > 2 * 1024 * 1024:
        fail("unexpected file size: " + rel)
    return p

def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args],
                                   text=True).strip()

def check_source(root):
    if git(root, "rev-parse", "HEAD^") != FIRST or git(root, "rev-parse", "HEAD^^") != BASE:
        fail("unexpected exact two-commit ancestry")
    names = git(root, "diff", "--name-only", "--diff-filter=AMDRCT", BASE, "HEAD").splitlines()
    if sorted(names) != sorted(SOURCE):
        fail("new commit source list does not match allowlist")
    status = git(root, "diff", "--name-status", BASE, "HEAD").splitlines()
    if any(not line.startswith("A\t") for line in status):
        fail("existing tracked file was changed")
    if git(root, "status", "--porcelain"):
        fail("checkout is not clean")
    for rel in SOURCE:
        p = checked_file(root, rel)
        p.read_text(encoding="utf-8")
    return {rel: sha_file(checked_file(root, rel)) for rel in SOURCE}

def ordinary_efi(path):
    data = path.read_bytes()
    if len(data) < 256 or data[:2] != b"MZ":
        fail("not a PE image")
    pe = struct.unpack_from("<I", data, 60)[0]
    if pe + 24 + 70 > len(data) or data[pe:pe + 4] != b"PE\0\0":
        fail("bad PE header")
    machine, sections = struct.unpack_from("<HH", data, pe + 4)
    opt = pe + 24
    optsize = struct.unpack_from("<H", data, pe + 20)[0]
    if machine != 0xAA64 or not sections or optsize < 112 or opt + optsize > len(data):
        fail("not AArch64 PE32+")
    if struct.unpack_from("<H", data, opt)[0] != 0x20B:
        fail("not PE32+")
    if struct.unpack_from("<H", data, opt + 68)[0] != 10:
        fail("not an EFI application")

def package(root, build, export):
    source_files = check_source(root)
    if os.environ.get("GITHUB_REPOSITORY") != REPO or os.environ.get("GITHUB_REF") != REF:
        fail("unexpected repository/ref")
    if os.environ.get("GITHUB_EVENT_NAME") != "push" or os.environ.get("GITHUB_RUN_ATTEMPT") != "1":
        fail("unexpected trigger")
    commit = os.environ.get("GITHUB_SHA", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    if not re.fullmatch("[0-9a-f]{40}", commit) or commit != git(root, "rev-parse", "HEAD"):
        fail("unexpected commit")
    if not re.fullmatch("[1-9][0-9]*", run_id):
        fail("invalid run ID")
    if export.exists():
        fail("export destination already exists")
    ordinary_efi(checked_file(build, "MapObserver.efi"))
    report = checked_file(build, "test-results.txt")
    report.read_text(encoding="utf-8")
    export.mkdir()
    for rel in ("MapObserver.efi", "test-results.txt"):
        shutil.copyfile(checked_file(build, rel), export / rel)
    with zipfile.ZipFile(export / "source.zip", "w", compression=zipfile.ZIP_DEFLATED) as z:
        for rel in SOURCE:
            info = zipfile.ZipInfo(rel, date_time=(2026, 12, 28, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            z.writestr(info, checked_file(root, rel).read_bytes())
    with zipfile.ZipFile(export / "source.zip") as z:
        if sorted(z.namelist()) != sorted(SOURCE) or z.testzip():
            fail("source archive validation failed")
        for rel in SOURCE:
            if hashlib.sha256(z.read(rel)).hexdigest() != source_files[rel]["sha256"]:
                fail("archived source identity changed")
    version = "; ".join(subprocess.check_output([tool, "--version"], text=True).splitlines()[0]
                        for tool in ("clang-18", "lld-link-18"))
    manifest = {
        "schema": "observer-development-manifest-v1",
        "purpose": "ordinary-efi-synthetic-only",
        "identity": {"repository": REPO, "ref": REF, "commit": commit,
                     "run_id": run_id, "run_attempt": 1,
                     "artifact_name": "dagu-observer-development-" + run_id},
        "build": {"toolchain": "clang-18/lld-link-18", "version": version,
                  "build_script_sha256": source_files["porting/observer-dev/build.sh"]["sha256"]},
        "members": {rel: sha_file(checked_file(export, rel))
                    for rel in ("MapObserver.efi", "source.zip", "test-results.txt")},
        "source_files": source_files,
        "contains_fat": False, "device_image": False, "hardware_tested": False,
        "deployment_authorized": False,
    }
    (export / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                                         encoding="utf-8")
    if set(p.name for p in export.iterdir()) != {"MapObserver.efi", "source.zip",
                                               "test-results.txt", "manifest.json"}:
        fail("unexpected artifact members")
    print("Non-deployment observer archive independently enumerated.")

if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--check-source":
        check_source(Path(sys.argv[2]).resolve())
    elif len(sys.argv) == 5 and sys.argv[1] == "--package":
        package(*(Path(p).resolve() for p in sys.argv[2:]))
    else:
        fail("usage: package.py --check-source ROOT | --package ROOT BUILD EXPORT")
