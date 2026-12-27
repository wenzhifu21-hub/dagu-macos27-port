#!/usr/bin/env python3
"""Build the native sheng backend for 26C5035r in an offline Data-volume staging tree.

This never installs or launches a service. An ad-hoc signature is only a
local build check. Device trust, launchd integration and association are untested.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import plistlib
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile


WIFI = Path(__file__).resolve().parents[1]
DEVICE = WIFI.parents[2]
PINS = runpy.run_path(str(DEVICE / "scripts/dagu/prepare-ath11k-workspace.py"))
WORK = PINS["DEFAULT"]
OUTPUT = WORK.parent / "macos27/ROOT"
TARGET = "arm64e-apple-macos27.0"
LABEL = "org.unixnu.dagu.wifi.supplicant"
BASE = "Library/Application Support/UniXNU/Wifi"
PROGRAM = BASE + "/unixnu-wpa_supplicant"
CONFIG = BASE + "/wpa_supplicant.conf"
PLIST = f"Library/LaunchDaemons/{LABEL}.plist"
SETTINGS = b"ap_scan=1\n"
CONTROL = {
    "NAME": '"org.unixnu.wifi.control"', "VERSION": "1", "GET_SESSION": "1",
    "MAGIC": "0x3143574eu", "HEADER_SIZE": "40u", "MAX_MESSAGE": "65536u",
}


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def daemon():
    # The kernel registers a privileged control socket and the pinned backend
    # accepts only en0. No shell, network names, passwords or diagnostic capture.
    return {"Label": LABEL, "UserName": "root", "Disabled": True, "RunAtLoad": False,
            "ProgramArguments": ["/" + PROGRAM, "-i", "en0", "-D", "sheng",
                                 "-c", "/" + CONFIG, "-s"]}


def check_contract(header, backend):
    for text in (header, (WIFI / "DaguWifiAbiMirror.h").read_text(encoding="utf-8")):
        for name, value in CONTROL.items():
            actual = re.findall(rf"^#define\s+NW_CONTROL_{name}\s+(\S+)", text, re.M)
            require(actual == [value], f"control channel mismatch: NW_CONTROL_{name}")
    net = (WIFI / "DaguWifiNet.h").read_text(encoding="utf-8")
    require(re.search(r"^#define\s+DAGU_WIFI_IF_UNIT\s+0u\b", net, re.M)
            and 'os_strcmp(ifname, "en0")' in backend and '.name = "sheng"' in backend,
            "the sheng backend requires the dagu Wi-Fi interface en0")


def check_macho(data):
    require(len(data) >= 32, "missing Mach-O header")
    magic, cpu, subtype, kind, count, size = struct.unpack_from("<6I", data)
    require((magic, cpu, subtype & 255, kind) == (0xfeedfacf, 0x100000c, 2, 2),
            "expected a thin arm64e Mach-O executable")
    pos, end = 32, 32 + size
    require(end <= len(data), "truncated Mach-O load commands")
    versions = []
    for _ in range(count):
        require(pos + 8 <= end, "truncated Mach-O load command")
        command, length = struct.unpack_from("<II", data, pos)
        require(length >= 8 and pos + length <= end, "invalid Mach-O load command length")
        if command == 0x32:
            require(length >= 24, "truncated LC_BUILD_VERSION")
            versions.append(struct.unpack_from("<II", data, pos + 8))
        pos += length
    require(pos == end and versions == [(1, 27 << 16)], "expected macOS 27.0 deployment")


def verify(root):
    files = set()
    for member in root.rglob("*"):
        require(not member.is_symlink(), "staged service must contain no symlinks")
        if member.is_file():
            files.add(member.relative_to(root).as_posix())
    require(files == {PROGRAM, CONFIG, PLIST}, "unexpected staged files")
    require((root / CONFIG).read_bytes() == SETTINGS, "unexpected network configuration")
    require(plistlib.loads((root / PLIST).read_bytes()) == daemon(), "unexpected launchd configuration")
    binary = root / PROGRAM
    check_macho(binary.read_bytes())
    subprocess.run(["codesign", "--verify", "--strict", binary], check=True)
    subprocess.run(["plutil", "-lint", root / PLIST], check=True)
    symbols = subprocess.check_output(["xcrun", "nm", "-gU", binary], text=True).split()
    for symbol in ("_wpa_driver_sheng_ops", "_nw_control_client_open", "_nw_control_client_exchange"):
        require(symbol in symbols, f"missing sheng backend symbol: {symbol}")


def stage_source(tmp):
    # Read tracked files from the locked git object. The kernel builder applies
    # its own in-place overlay in WORK which must never leak into this build.
    revision = PINS["REVISION"]
    require(PINS["git"](WORK, "rev-parse", "HEAD", offline=True) == revision,
            "wrong Ath12kWifi revision")
    paths = ("include", "userspace", "tools/prepare-supplicant.py", "tools/source-lock.json",
             "tools/fetch-sources.py", "src/nw_control_wire.c")
    names = PINS["git"](WORK, "ls-tree", "-r", "--name-only", revision, "--", *paths, offline=True)
    for name in names.splitlines():
        target = tmp / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(subprocess.check_output(["git", "-C", WORK, "show", f"{revision}:{name}"]))
    (tmp / "deps").symlink_to(WORK / "deps", target_is_directory=True)
    PINS["checked_bytes"](tmp / "tools/source-lock.json", PINS["LOCK"])
    PINS["checked_bytes"](tmp / "tools/fetch-sources.py", PINS["FETCHER"])
    check_contract((tmp / "include/nw_control.h").read_text(),
                   (tmp / "userspace/driver_sheng.c").read_text())
    for name in ("nw_abi.h", "nw_control.h", "nw_control_endpoint.h"):
        published = WORK.parent / "include" / name
        if published.exists():
            require(published.read_bytes() == (tmp / "include" / name).read_bytes(),
                    f"kernel and userland ABI differ: {name}")
    subprocess.run([sys.executable, "-I", "tools/prepare-supplicant.py"], cwd=tmp, check=True)
    report = json.loads((tmp / "out/wpa-src/native-adapter.json").read_text())
    require(report.get("authentication_algorithms_modified") is False,
            "unexpected supplicant preparation report")


def build():
    require(not OUTPUT.exists(), f"preserving existing output: {OUTPUT}. Use --verify-only.")
    require(WORK.is_dir(), "first run scripts/dagu/prepare-ath11k-workspace.py --fetch")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as temp:
        tmp = Path(temp)
        stage_source(tmp)
        sdk = subprocess.check_output(["xcrun", "--sdk", "macosx", "--show-sdk-path"], text=True).strip()
        cc = subprocess.check_output(["xcrun", "--sdk", "macosx", "-f", "clang"], text=True).strip()
        src = tmp / "out/wpa-src/wpa_supplicant"
        target = f"-target {TARGET} -isysroot {sdk}"
        flags = f"-O2 -g0 -Wall -Werror=implicit-function-declaration {target}"
        flags += f" -I{tmp}/include -I{tmp}/userspace -I{src}"
        subprocess.run(["make", "-j3", "wpa_supplicant", f"CC={cc}", f"BUILDDIR={tmp}/objects",
                        f"EXTRA_CFLAGS={flags}", f"LDFLAGS={target}"], cwd=src, check=True)
        root = tmp / "ROOT"
        exe = root / PROGRAM
        exe.parent.mkdir(parents=True)
        (root / PLIST).parent.mkdir(parents=True)
        shutil.copyfile(src / "wpa_supplicant", exe)
        exe.chmod(0o755)
        (root / CONFIG).write_bytes(SETTINGS)
        (root / PLIST).write_bytes(plistlib.dumps(daemon()))
        subprocess.run(["codesign", "--force", "--sign", "-", "--pagesize", "4096",
                        "--identifier", LABEL, exe], check=True)
        verify(root)
        root.rename(OUTPUT)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--build", action="store_true")
    mode.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.build:
        build()
    else:
        verify(OUTPUT)
    print(f"Verified offline staging only: {OUTPUT}. Service disabled. No device integration.")
