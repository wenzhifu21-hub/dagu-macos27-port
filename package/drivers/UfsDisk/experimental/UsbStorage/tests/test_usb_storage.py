#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Validate the experimental USB selector with RAM-only BOT, GPT and signed roots."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
UFS = HERE.parents[2]
sys.path.insert(0, str(UFS / "experimental"))
from test_usb_root import VR, fixture


def build(work):
    env = dict(os.environ)
    flags = ["-Wall", "-Wextra", "-Werror", "-O1", "-I", VR / "include"]
    if os.name == "nt":
        zig = shutil.which(os.environ.get("ZIG", "zig"))
        if not zig:
            raise SystemExit("Set ZIG to the full path to zig.exe")
        sys.path.insert(0, str(UFS.parents[2] / "porting/macos27"))
        from run_windows_drivers import windows_sdk
        includes, libraries = windows_sdk()
        env.update(TEMP=str(work), TMP=str(work), LIB=os.pathsep.join(map(str, libraries)),
                   ZIG_LOCAL_CACHE_DIR=str(work / "local"), ZIG_GLOBAL_CACHE_DIR=str(work / "global"))
        cc = cxx = [zig, "clang", "-target", "x86_64-pc-windows-msvc", "-nostdinc"]
        for path in (Path(zig).resolve().parent / "lib/include", *includes):
            flags += ["-isystem", path]
    else:
        cc = [os.environ.get("CC", "cc")]
        cxx = [os.environ.get("CXX", "c++")]
        flags += ["-fPIC"]

    def run(*args):
        subprocess.run(args, cwd=work, env=env, check=True)

    obj, host = work / "verified_root.o", work / "usb_storage.o"
    run(*cc, "-std=c11", *flags, "-c", VR / "src/verified_root.c", "-o", obj)
    run(*cxx, "-std=c++20", "-fno-exceptions", "-fno-rtti", *flags, "-DDAGU_UFS_READ_ONLY=1",
        "-DDAGU_MACOS_VERIFIED_ROOT=1", "-DUFSDISK_HOST_TEST=1", "-I", UFS / "include",
        "-I", UFS.parents[1] / "core/Common", "-c", HERE / "usb_storage_host.cpp", "-o", host)
    if os.name == "nt":
        lib = work / "usb-storage.dll"
        run(zig, "lld-link", "/NOLOGO", "/DLL", "/NOENTRY", "/DEFAULTLIB:libcmt.lib",
            "/DEFAULTLIB:libvcruntime.lib", "/DEFAULTLIB:libucrt.lib", "/DEFAULTLIB:kernel32.lib",
            host, obj, "/OUT:" + str(lib))
    else:
        lib = work / "usb-storage.so"
        run(*cxx, "-dynamiclib" if sys.platform == "darwin" else "-shared", host, obj, "-o", lib)
    return lib


def test_usb_storage():
    with tempfile.TemporaryDirectory(prefix="dagu-usb-storage-") as name:
        lib = build(Path(name))
        subprocess.run([sys.executable, "-B", Path(__file__).resolve(), "--fixture", lib], check=True)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--fixture":
        try:
            fixture(Path(sys.argv[2]))
        except AssertionError as exc:
            raise AssertionError(str(exc).replace("usb_root_host.cpp", "usb_storage_host.cpp")) from None
        print("USB storage selector passed: 512/4096 B, 22 descriptor, 25 GPT/pin and "
              "12 I/O rejection cases per sector size, signed OS/SystemOS/App, removal")
    else:
        test_usb_storage()
