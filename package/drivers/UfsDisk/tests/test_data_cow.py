#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the staged RamBlock data path with in-memory stand-ins for IOKit and the store."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
DEVICE = HERE.parents[3]
sys.path.insert(0, str(DEVICE / "scripts"))
from dagu.ramblock_cow import FILES, stage_ramblock


def prepare_host(src, work):
    originals = {name: (src / name).read_bytes() for name in FILES}
    staged = stage_ramblock(src / "NativeRamBlock.cpp", work)
    cpp = staged.read_text(encoding="utf-8")
    assert b"BSD-2-Clause-Patent" in (staged.parent / "LICENSE").read_bytes()
    assert "seedIdentity(big,context" in cpp
    assert "if(!packed){map->release();return false;}" in cpp
    assert "daguCow.clear(ops);" in cpp
    assert "volatile uint64_t dagu_data_cow_limit_bytes" in cpp
    assert originals == {name: (src / name).read_bytes() for name in FILES}
    modified = work / "modified"
    modified.mkdir()
    (modified / "NativeRamBlock.cpp").write_bytes(originals["NativeRamBlock.cpp"] + b"\n")
    try:
        stage_ramblock(modified / "NativeRamBlock.cpp", work / "bad")
    except SystemExit as exc:
        assert "Unreviewed" in str(exc)
    else:
        raise AssertionError("accepted a changed RamBlock revision")

    # Use the staged class including its real seed import, attachStore, seedInfo,
    # asynchronous I/O, direct I/O, stop and free. Exclude registry lookup,
    # crypto, and service registration, which need the XNU headers and kernel.
    cpp = cpp[cpp.index('#include "SparseDisk.h"'):cpp.index("static int selectVolumeSeed(")]
    start = cpp.index("bool NativeRamBlock::start(IOService *provider)")
    body = cpp.index("  uint64_t logical=bytes;", start)
    end = cpp.index("  SHA256_CTX context;", body)
    publish = cpp.index("  online = true;", end)
    cpp = (cpp[:start] + """bool NativeRamBlock::start(IOService *provider)
{
  gate = &hostGate;
  memory = provider->data;
  bool packedInput = true;
  uint64_t bytes = provider->bytes;
""" + cpp[body:end] + "  memory = nullptr;\n" + cpp[publish:])
    cpp = cpp.replace(" __attribute__((weak_import))", "").replace(" override", "")
    (staged.parent / "cow_staged.inc").write_text(cpp, encoding="utf-8")
    return staged.parent


def compile_and_run(include, work):
    test = HERE / "data_cow_host.cpp"
    flags = ["-std=c++17", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra", "-Werror",
             "-Wno-address", "-I", include, "-O1"]
    if os.name != "nt":
        exe = work / "cow"
        subprocess.run([os.environ.get("CXX", "c++"), *flags, "-fsanitize=address,undefined",
                        "-fno-omit-frame-pointer", test, "-o", exe], check=True)
        if sys.platform == "darwin":
            subprocess.run(["codesign", "--force", "--sign", "-", exe], check=True)
        subprocess.run([exe], check=True)
        return
    zig = shutil.which(os.environ.get("ZIG", "zig"))
    if not zig:
        raise SystemExit("Set ZIG to the full path to zig.exe")
    sys.path.insert(0, str(DEVICE / "porting/macos27"))
    from run_windows_drivers import windows_sdk
    includes, libraries = windows_sdk()
    env = dict(os.environ, TEMP=str(work), TMP=str(work), LIB=os.pathsep.join(map(str, libraries)),
               ZIG_LOCAL_CACHE_DIR=str(work / "local"), ZIG_GLOBAL_CACHE_DIR=str(work / "global"))
    for inc in [Path(zig).resolve().parent / "lib/include", *includes]:
        flags.extend(["-isystem", inc])
    obj, exe = work / "cow.obj", work / "cow.exe"
    subprocess.run([zig, "clang", "-target", "x86_64-pc-windows-msvc", "-nostdinc",
                    *flags, "-c", test, "-o", obj], cwd=work, env=env, check=True)
    subprocess.run([zig, "lld-link", "/NOLOGO", "/SUBSYSTEM:CONSOLE", "/DEFAULTLIB:libcmt.lib",
                    "/DEFAULTLIB:libvcruntime.lib", "/DEFAULTLIB:libucrt.lib", "/DEFAULTLIB:kernel32.lib",
                    obj, "/OUT:" + str(exe)], cwd=work, env=env, check=True)
    subprocess.run([exe], cwd=work, env=env, check=True)


def main():
    if not __debug__:
        raise RuntimeError("Do not use -O with this test")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ramblock", type=Path, default=DEVICE.parent / "UniXNU/drivers/RamBlock")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="dagu-data-cow-") as tmp:
        work = Path(tmp)
        include = prepare_host(args.ramblock, work)
        compile_and_run(include, work)


if __name__ == "__main__":
    main()
