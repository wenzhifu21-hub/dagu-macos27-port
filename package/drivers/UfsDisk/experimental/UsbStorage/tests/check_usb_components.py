#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check the optional Apple USB-storage stack in a saved 26C5035r fileset."""
import argparse
import hashlib
from pathlib import Path
import sys
import tempfile
import tomllib
from zipfile import ZipFile, is_zipfile

DEVICE = Path(__file__).resolve().parents[6]
sys.path.insert(0, str(DEVICE / "scripts/dagu"))
from macos27_fileset import Fileset, require

PROFILE = DEVICE.parent / "UniXNU/profiles/os/macos-27.3-26C5035r/profile.toml"
# LC_UUID and representative classes observed in the handoff kernel collection.
STACK = {
    "com.apple.iokit.IOUSBHostFamily": ("006f5088f6b03868b32a87cecc603d6c", "18IOUSBHostInterface"),
    "com.apple.driver.usb.AppleUSBXHCI": ("aee2f9cc8388377f8f4199f7dfb327ec", "12AppleUSBXHCI"),
    "com.apple.iokit.IOUSBMassStorageDriver": ("9d05639f53b033ac863ab373ace176e5", "22IOUSBMassStorageDriver"),
    "com.apple.iokit.IOSCSIArchitectureModelFamily": ("23adb8d9fba93257908b24b5e2c85146", "22IOSCSIProtocolServices"),
    "com.apple.iokit.IOSCSIBlockCommandsDevice": ("7e3ba37ad05e32a4b9b701fc6f144605", "28IOSCSIPeripheralDeviceType00"),
    "com.apple.iokit.IOStorageFamily": ("54e3c7bfe8523e9c806d5a5953dc52a6", "20IOBlockStorageDriver"),
}


def inspect(fileset):
    roots = tomllib.loads(PROFILE.read_text(encoding="utf-8"))["kernel"]["prelink"]["roots"]
    for entry, (uuid, cls) in STACK.items():
        require(entry in roots and f"!{entry}" not in roots, f"{entry} not selected in OS profile")
        require(fileset.uuid(entry) == uuid, f"{entry} changed LC_UUID, review new build")
        syms = fileset.symbols(entry)
        require("__ZTV" + cls in syms, f"{entry} has no expected vtable")
        methods = ["5startEP9IOService"]
        if entry.endswith(".IOUSBMassStorageDriver"):
            methods += ["21BulkOnlySendCBWPacketEP15BulkOnlyRequestj",
                        "20BulkOnlyTransferDataEP15BulkOnlyRequestj",
                        "24BulkOnlyReceiveCSWPacketEP15BulkOnlyRequestj"]
        for method in methods:
            name = "__ZN" + cls + method
            require(name in syms and fileset.executable(syms[name]), f"{entry} missing code for {name}")
        print(f"{entry} {uuid} class and {len(methods)} methods present")
    print("kernel SHA-256", hashlib.sha256(fileset.blob).hexdigest())
    print("Apple stack artifacts present. No board controller, driver binding or boot tested.")


def check(path):
    if not is_zipfile(path):
        return inspect(Fileset(path))
    with ZipFile(path) as archive, tempfile.TemporaryDirectory(prefix="dagu-usb-audit-") as tmp:
        files = [f for f in archive.infolist() if f.filename == "kernel.macho"]
        require(len(files) == 1 and 0 < files[0].file_size <= 512 * 1024 * 1024,
                "expected one top-level kernel.macho of at most 512 MiB")
        raw = Path(tmp) / "kernel.macho"
        raw.write_bytes(archive.read(files[0]))
        inspect(Fileset(raw))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path, help="kernel.macho or a ZIP containing it")
    check(parser.parse_args().candidate)
