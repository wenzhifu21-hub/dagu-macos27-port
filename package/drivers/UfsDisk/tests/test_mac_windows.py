"""RAM-only macOS root fixture. Needs Python cryptography, a C/C++ host
toolchain and the sibling UniXNU VerifiedRoot checkout. No keys are saved.
On Windows set ZIG to zig.exe and install the MSVC x64 tools and Windows SDK.
"""
import argparse
import ctypes as c
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa, utils

UFS = Path(__file__).resolve().parents[1]
VR = UFS.parents[3] / "UniXNU/kits/VerifiedRoot"
CPP = (UFS / "tests/mac_windows_host.cpp", UFS / "engine/UfsPartitionTable.cpp",
       UFS / "compat/UfsRamBlockStoreBridge.cpp")
P = c.c_void_p
U64 = c.c_uint64
HASH = c.CFUNCTYPE(c.c_int, P, c.c_size_t, P)
VERIFY = c.CFUNCTYPE(c.c_int, P, P, P)
MIB = 1 << 20


class Crypto(c.Structure):
    _fields_ = [("sha256", HASH), ("rsa3072_sha256", VERIFY)]


def sha(data):
    return hashlib.sha256(data).digest()


@HASH
def hash_data(src, size, dst):
    c.memmove(dst, sha(c.string_at(src, size)), 32)
    return 1


@VERIFY
def verify(key, digest, signature):
    try:
        anchor = c.string_at(key, 395)
        public = rsa.RSAPublicNumbers(65537, int.from_bytes(anchor[8:392], "big")).public_key()
        public.verify(c.string_at(signature, 384), c.string_at(digest, 32),
                      padding.PKCS1v15(), utils.Prehashed(hashes.SHA256()))
        return 1
    except (InvalidSignature, ValueError):
        return 0


def outer(name="unixnu", gib=48):
    last = 255 + (gib << 18)
    table = bytearray(16384)
    struct.pack_into("<16s16sQQQ72s", table, 0, uuid.uuid4().bytes_le, uuid.uuid4().bytes_le,
                     256, last, 0, name.encode("utf-16-le"))
    header = bytearray(4096)
    struct.pack_into("<8s4I4Q16sQ3I", header, 0, b"EFI PART", 65536, 92, 0, 0, 1, last + 5,
                     6, last, uuid.uuid4().bytes_le, 2, 128, 128, zlib.crc32(table))
    struct.pack_into("<I", header, 16, zlib.crc32(header[:92]))
    return bytes(header + table)


def manifest(images, policies):
    names = ["OS", "SystemOS", "App", "OS.vroot", "SystemOS.vroot", "App.vroot"]
    header = bytearray(4096)
    struct.pack_into("<8sIIQ", header, 0, b"SHNGROOT", 2, 6, 7 * MIB)
    for i, blob in enumerate(images + policies):
        sector, flags = (512, 1) if i < 3 else (4096, 3)
        struct.pack_into("<32sQQII32s", header, 24 + 128 * i, names[i].encode(),
                         (i + 1) * MIB, len(blob), sector, flags, sha(blob))
    header[4064:] = sha(header[:4064])
    return bytes(header)


def flip(blob, index):
    data = bytearray(blob)
    data[index] ^= 1
    return bytes(data)


def run(library, mode):
    if not __debug__:
        raise RuntimeError("run the fixture without -O")
    native = c.CDLL(str(library.resolve()))
    native.initFixture.argtypes = [P] * 7
    native.testRead.argtypes = [c.c_uint32, P, U64, U64, U64, P, P]
    native.testStore.argtypes = [c.c_uint32]
    crypto = Crypto(hash_data, verify)
    secret = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    anchor = b"VROOTKEY" + secret.public_key().public_numbers().n.to_bytes(384, "big") + b"\x01\x00\x01"
    images = [bytes((j * 3 + j // 4096 + i) & 255 for j in range(n * 512))
              for i, n in enumerate((273, 24, 9))]
    ids = [uuid.uuid4().bytes for _ in images]
    pins = b"".join(map(sha, images))
    policies = []
    for identity, image in zip(ids, images):
        table = b"".join(sha(image[j:j+4096]) for j in range(0, len(image), 4096))
        header = struct.pack("<8s4I2Q16s32s32s32sQ", b"VROOT01\0", 1, 160, 4096, 0, len(image),
                             len(table) // 32, identity, sha(image), sha(table), sha(anchor), 1)
        policies.append(header + secret.sign(header, padding.PKCS1v15(), hashes.SHA256()) + table)
    directory = manifest(images, policies)
    # Also drive the board image builder with these sizes. Its exact header
    # and Data offsets must agree with the independently constructed fixture.
    builder = runpy.run_path(str(UFS.parents[2] / "scripts/dagu/macos27_root.py"))
    inputs = {name: {"bytes": len(blob)} for name, blob in zip(("OS", "SystemOS", "App"), images)}
    report = {"inputs": inputs, "inputs_verified": True, "data_gib": 16}
    layout = builder["checked_layout"](report, library.parent)
    for part, blob in zip(layout["extents"], images + policies):
        part["sha256"] = sha(blob).hex()
    assert builder["header"](layout) == directory
    assert layout["data_blocks"] == 4194433 and layout["data_offset"] == (47 << 30) - 4194433 * 4096

    def start(gpt=outer(), index=directory, key=anchor, expected=pins, identities=b"".join(ids), blobs=policies):
        pointers = (c.c_char_p * 3)(*blobs)
        return native.initFixture(c.byref(crypto), gpt, index, key, expected, identities, pointers)

    assert start(gpt=outer("userdata")) == 0
    assert start(gpt=outer(gib=17)) == 0
    assert start(gpt=outer(gib=49)) == 0
    assert start(gpt=flip(outer(), 16)) == 0
    assert start(index=flip(directory, 4095)) == 0
    for offset in (0, 8, 12, 16, 24, 56, 64, 72, 76, 112, 24 + 128 * 3 + 40, 4063):
        damaged = flip(directory, offset)
        assert start(index=damaged[:4064] + sha(damaged[:4064])) == 0
    assert start(expected=flip(pins, 34)) == -2
    assert start(identities=flip(b"".join(ids), 41)) == -2
    assert start(key=flip(anchor, 30)) == -2
    for index in range(3):
        for offset in (160, 544):
            changed = list(policies)
            changed[index] = flip(changed[index], offset)
            assert start(index=manifest(images, changed), blobs=changed) == -2
    assert start() == 1
    for i, image in enumerate(images):
        sectors = len(image) // 512
        for sector, count in ((0, sectors), (1, sectors-1), (sectors-1, 1), (0, 1)):
            buf, done = c.create_string_buffer(len(image)), U64(999)
            assert native.testRead(i, image, len(image), sector, count, buf, c.byref(done)) == 0
            assert done.value == count * 512
            assert buf.raw[:done.value] == image[sector*512:(sector+count)*512]
        for sector, count in ((sectors, 1), (0, 0), (1, 2**64-1)):
            assert native.testRead(i, image, len(image), sector, count, buf, c.byref(done)) != 0
            assert done.value == 0
        for offset in (0, len(image)-1):
            buf = c.create_string_buffer(512)
            assert native.testRead(i, flip(image, offset), len(image), offset // 512, 1, buf, c.byref(done)) != 0
            assert done.value == 0 and buf.raw == bytes(512)
    assert native.testStore(0) == 0
    result = native.testStore(mode)
    assert result == 0, result
    print(f"{library.name} passed signed three-window reads, negative cases and Data mode {mode}")


def windows_tests(work):
    zig = shutil.which(os.environ.get("ZIG", "zig"))
    if not zig:
        raise SystemExit("Set ZIG to the full path to zig.exe")
    sys.path.insert(0, str(UFS.parents[2] / "porting/macos27"))
    from run_windows_drivers import windows_sdk
    includes, libraries = windows_sdk()
    env = dict(os.environ, TEMP=str(work), TMP=str(work), LIB=os.pathsep.join(map(str, libraries)),
               ZIG_LOCAL_CACHE_DIR=str(work / "local"), ZIG_GLOBAL_CACHE_DIR=str(work / "global"))

    def execute(*args):
        subprocess.run(args, cwd=work, env=env, check=True)

    flags = [zig, "clang", "-target", "x86_64-pc-windows-msvc", "-nostdinc",
             "-Wall", "-Wextra", "-Werror", "-O1", "-I", VR / "include"]
    for path in [Path(zig).resolve().parent / "lib/include", *includes]:
        flags += ["-isystem", path]
    obj = work / "verified_root.obj"
    execute(*flags, "-std=c11", "-c", VR / "src/verified_root.c", "-o", obj)
    flags += ["-std=c++20", "-fno-rtti", "-fno-exceptions", "-DDAGU_MACOS_VERIFIED_ROOT=1",
              "-DUFSDISK_HOST_TEST=1", "-I", UFS.parents[1] / "core/Common",
              "-I", UFS / "include", "-I", UFS / "engine"]
    for readonly in (0, 1):
        objects = [obj]
        for src in CPP:
            unit = work / f"{src.stem}-{readonly}.obj"
            execute(*flags, f"-DDAGU_UFS_READ_ONLY={readonly}", "-c", src, "-o", unit)
            objects.append(unit)
        lib = work / f"fixture-ro{readonly}.dll"
        execute(zig, "lld-link", "/NOLOGO", "/DLL", "/NOENTRY", "/DEFAULTLIB:libcmt.lib",
                "/DEFAULTLIB:libvcruntime.lib", "/DEFAULTLIB:libucrt.lib", "/DEFAULTLIB:kernel32.lib",
                *objects, "/OUT:" + str(lib))
        # Each overlay has a one-time open. A fresh process also closes the DLL before cleanup.
        for mode in ((2,) if readonly else (1, 2)):
            execute(sys.executable, Path(__file__).resolve(), "--library", lib, "--mode", str(mode))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, help="prebuilt host test library")
    parser.add_argument("--mode", type=int, choices=(1, 2), default=2)
    args = parser.parse_args()
    if args.library:
        run(args.library, args.mode)
        return
    with tempfile.TemporaryDirectory(prefix="dagu-root-test-") as tmp:
        work = Path(tmp)
        if os.name == "nt":
            windows_tests(work)
            return
        flags = ["-Wall", "-Wextra", "-Werror", "-fPIC", "-I", VR / "include"]
        obj = work / "verified_root.o"
        subprocess.run(["cc", "-std=c11", *flags, "-c", VR / "src/verified_root.c", "-o", obj], check=True)
        for readonly, mode in ((0, 1), (0, 2), (1, 2)):
            lib = work / f"fixture-ro{readonly}-mode{mode}.so"
            subprocess.run(["c++", "-std=c++20", *flags, "-DDAGU_MACOS_VERIFIED_ROOT=1",
                            "-DUFSDISK_HOST_TEST=1", f"-DDAGU_UFS_READ_ONLY={readonly}",
                            "-dynamiclib" if sys.platform == "darwin" else "-shared",
                            "-I", UFS.parents[1] / "core/Common", "-I", UFS / "include", "-I", UFS / "engine",
                            *CPP, obj, "-o", lib], check=True)
            run(lib, mode)


if __name__ == "__main__":
    main()
