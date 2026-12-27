#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the experimental USB reader with real VerifiedRoot and synthetic RAM media."""
import ctypes as c
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

HERE = Path(__file__).resolve().parent
UFS = HERE.parent
sys.path.insert(0, str(UFS / "tests"))
from test_mac_windows import Crypto, hash_data, verify, manifest, sha, VR, MIB


def fixture(library):
    test = c.CDLL(str(library)).testUsbRoot
    test.argtypes = [c.c_void_p] * 5
    test.restype = c.c_int
    crypto = Crypto(hash_data, verify)
    private = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    modulus = private.public_key().public_numbers().n.to_bytes(384, "big")
    anchor = b"VROOTKEY" + modulus + b"\x01\x00\x01"
    images = [bytes((j * 11 + j // 4096 + i) % 256 for j in range(n * 512))
              for i, n in enumerate((273, 24, 9))]
    ids = [uuid.uuid4().bytes for _ in images]
    policies = []
    for identity, image in zip(ids, images):
        table = b"".join(sha(image[k:k+4096]) for k in range(0, len(image), 4096))
        header = struct.pack("<8s4I2Q16s32s32s32sQ", b"VROOT01\0", 1, 160, 4096, 0,
                             len(image), len(table) // 32, identity, sha(image), sha(table), sha(anchor), 1)
        policies.append(header + private.sign(header, padding.PKCS1v15(), hashes.SHA256()) + table)
    backing = c.create_string_buffer(b"\xa5" * (7 * MIB))
    for i, blob in enumerate([manifest(images, policies), *images, *policies]):
        c.memmove(c.addressof(backing) + i * MIB, blob, len(blob))
    result = test(c.byref(crypto), backing, anchor, b"".join(map(sha, images)), b"".join(ids))
    if result:
        raise AssertionError(f"{512 if result > 0 else 4096} B sectors: usb_root_host.cpp:{abs(result)}")
    print("USB root adapter passed: 512/4096 B, signed OS/SystemOS/App, bounds, short I/O and removal")


def build(work):
    env = dict(os.environ)
    flags = ["-O1", "-Wall", "-Wextra", "-Werror", "-I", VR / "include"]
    if os.name == "nt":
        zig = shutil.which(os.environ.get("ZIG", "zig"))
        if not zig:
            raise SystemExit("Set ZIG to the full path to zig.exe")
        sys.path.insert(0, str(UFS.parents[2] / "porting/macos27"))
        from run_windows_drivers import windows_sdk
        headers, libraries = windows_sdk()
        env.update(TEMP=str(work), TMP=str(work), LIB=os.pathsep.join(map(str, libraries)),
                   ZIG_LOCAL_CACHE_DIR=str(work / "local"), ZIG_GLOBAL_CACHE_DIR=str(work / "global"))
        cc = cxx = [zig, "clang", "-target", "x86_64-pc-windows-msvc", "-nostdinc"]
        for path in (Path(zig).resolve().parent / "lib/include", *headers):
            flags.extend(["-isystem", path])
    else:
        cc = [os.environ.get("CC", "cc")]
        cxx = [os.environ.get("CXX", "c++")]
        flags.append("-fPIC")

    def execute(*args):
        subprocess.run(args, cwd=work, env=env, check=True)

    obj, host = work / "verified_root.o", work / "host.o"
    execute(*cc, "-std=c11", *flags, "-c", VR / "src/verified_root.c", "-o", obj)
    execute(*cxx, "-std=c++20", "-fno-exceptions", "-fno-rtti", *flags, "-DDAGU_UFS_READ_ONLY=1",
            "-DDAGU_MACOS_VERIFIED_ROOT=1", "-DUFSDISK_HOST_TEST=1", "-I", UFS / "include",
            "-I", UFS.parents[1] / "core/Common", "-c", HERE / "usb_root_host.cpp", "-o", host)
    if os.name == "nt":
        lib = work / "usb-root.dll"
        execute(zig, "lld-link", "/NOLOGO", "/DLL", "/NOENTRY", "/DEFAULTLIB:libcmt.lib",
                "/DEFAULTLIB:libvcruntime.lib", "/DEFAULTLIB:libucrt.lib", "/DEFAULTLIB:kernel32.lib",
                host, obj, "/OUT:" + str(lib))
    else:
        lib = work / "usb-root.so"
        execute(*cxx, "-dynamiclib" if sys.platform == "darwin" else "-shared", host, obj, "-o", lib)
    return lib


def test_usb_root():
    with tempfile.TemporaryDirectory(prefix="dagu-usb-root-") as tmp:
        lib = build(Path(tmp))
        # Let the child release the DLL before Windows removes the temporary directory.
        subprocess.run([sys.executable, "-B", "-c",
                        "from test_usb_root import fixture; import sys; fixture(sys.argv[1])", str(lib)],
                       cwd=HERE, check=True)


if __name__ == "__main__":
    test_usb_root()
