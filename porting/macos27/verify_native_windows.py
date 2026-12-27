#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Verify all three 26C5035r root disks through the C/C++ host reader.

Needs x64 Windows, Python 3.11+, cffi, cryptography, Zig and the Windows SDK.
Set ZIG to zig.exe. Only the pinned kernel and root are opened as inputs.
The GPT is synthetic. No disk is mounted, and no hardware is queried.
"""
import argparse
from contextlib import ExitStack
import ctypes as c
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import uuid

from cffi import FFI

from recover_signed_root import credentials, HEADER, RECORD, root
from run_windows_drivers import windows_sdk
from serve_usb_root import hold, ROOT_BYTES
from windows_boot import require, MIB, PAGE

UFS = Path(__file__).resolve().parents[2] / 'package/drivers/UfsDisk'
BLOCKS = 4_263_936
CHUNK = 4 * MIB


def build_reader(work, fixture):
    """Build only the read-only variant of test_mac_windows.windows_tests."""
    zig = shutil.which(os.environ.get('ZIG', 'zig'))
    require(zig, 'set ZIG to the path of zig.exe')
    includes, libraries = windows_sdk()
    env = dict(os.environ, TEMP=str(work), TMP=str(work), LIB=os.pathsep.join(map(str, libraries)),
               ZIG_LOCAL_CACHE_DIR=str(work / 'local'), ZIG_GLOBAL_CACHE_DIR=str(work / 'global'))
    vr = fixture['VR']
    flags = [zig, 'clang', '-target', 'x86_64-pc-windows-msvc', '-nostdinc',
             '-Wall', '-Wextra', '-Werror', '-O1', '-I', vr / 'include']
    for path in (Path(zig).resolve().parent / 'lib/include', *includes):
        flags += ['-isystem', path]
    sources = (vr / 'src/verified_root.c', *fixture['CPP'])
    cpp = ['-std=c++20', '-fno-rtti', '-fno-exceptions', '-DDAGU_MACOS_VERIFIED_ROOT=1',
           '-DUFSDISK_HOST_TEST=1', '-DDAGU_UFS_READ_ONLY=1', '-I', UFS.parents[1] / 'core/Common',
           '-I', UFS / 'include', '-I', UFS / 'engine']
    objects = []
    for src in sources:
        obj = work / (src.stem + '.obj')
        options = cpp if src.suffix == '.cpp' else ['-std=c11']
        subprocess.run([*flags, *options, '-c', src, '-o', obj], check=True, cwd=work, env=env)
        objects.append(obj)
    dll = work / 'reader.dll'
    subprocess.run([zig, 'lld-link', '/NOLOGO', '/DLL', '/NOENTRY', '/DEFAULTLIB:libcmt.lib',
                    '/DEFAULTLIB:libvcruntime.lib', '/DEFAULTLIB:libucrt.lib', '/DEFAULTLIB:kernel32.lib',
                    *objects, '/OUT:' + str(dll)], check=True, cwd=work, env=env)
    return dll


def checked_extents(image, signed):
    """Bound every pointer and reconstruct the canonical directory before calling C."""
    head = image[:PAGE]
    cursor, previous = MIB, PAGE
    rows = []
    for i in range(6):
        name = root.NAMES[i % 3]
        record = signed[name]
        fields = HEADER.unpack_from(record)
        size = fields[5] if i < 3 else RECORD + fields[6] * 32
        _, offset, length, _, _, digest, _ = root.ENTRY.unpack_from(head, 24 + 128*i)
        require(offset == cursor and 0 < size == length <= len(image) - offset,
                f'misplaced or truncated extent {i}')
        require(image[previous:offset] == bytes(offset - previous), 'nonzero extent padding')
        if i < 3:
            require(size % PAGE == 0 and digest == fields[8], 'wrong volume pin for ' + name)
        else:
            require(size <= 160*MIB and image[offset:offset + RECORD] == record,
                    'wrong signed header for ' + name)
            name += '.vroot'
        rows.append(dict(name=name, offset=offset, size=size, sha256=digest.hex()))
        previous = offset + size
        cursor = offset + root.align(size)
    require(cursor == len(image) and image[previous:] == bytes(cursor - previous), 'invalid SHNGROOT tail')
    require(root.header(dict(image_bytes=cursor, extents=rows)) == head, 'invalid SHNGROOT directory')
    require(sum(part['size'] // PAGE for part in rows[:3]) == BLOCKS, 'unexpected block count')
    return rows


def scan(native, fixture, image, base, key, signed, rows):
    native.initFixture.argtypes = [c.c_void_p] * 7
    native.initFixture.restype = c.c_int
    native.testRead.argtypes = [c.c_uint32, c.c_void_p, c.c_uint64, c.c_uint64, c.c_uint64,
                                c.c_void_p, c.POINTER(c.c_uint64)]
    native.testRead.restype = c.c_int32
    checks = 0

    @fixture['HASH']
    def sha256(src, length, dst):
        nonlocal checks
        if not src or not dst or not 0 < length <= 160*MIB:
            return 0
        try:
            # Large policy tables are already mapped. Do not materialize a copy.
            data = (c.c_ubyte * length).from_address(src)
            c.memmove(dst, hashlib.sha256(data).digest(), 32)
            if length == PAGE:
                checks += 1
            return 1
        except Exception:
            return 0

    crypto = fixture['Crypto'](sha256, fixture['verify'])
    headers = [HEADER.unpack_from(signed[name]) for name in root.NAMES]
    pins = b''.join(row[8] for row in headers)
    ids = b''.join(row[7] for row in headers)
    policies = (c.c_void_p * 3)(*(base + part['offset'] for part in rows[3:]))
    result = native.initFixture(c.byref(crypto), fixture['outer'](), image[:PAGE], key, pins, ids, policies)
    require(result == 1, f'GPT, SHNGROOT or native policy check failed ({result})')
    # Count the digest callbacks made by vr_verify_block, independent of I/O sizes.
    checks = 0
    buf = c.create_string_buffer(CHUNK)
    results = []
    for i, part in enumerate(rows[:3]):
        length = part['size']
        start = base + part['offset']
        digest = hashlib.sha256()
        before = checks
        for offset in range(0, length, CHUNK):
            n = min(CHUNK, length - offset)
            done = c.c_uint64(0)
            rc = native.testRead(i, start, length, offset // 512, n // 512, buf, c.byref(done))
            require(rc == 0 and done.value == n, f'{part["name"]}: failed read at {offset}, status {rc}')
            digest.update(memoryview(buf)[:n])
        require(checks - before == length // PAGE and digest.hexdigest() == part['sha256'],
                'verified block count or volume digest mismatch for ' + part['name'])
        results.append(dict(**part, verified_blocks=checks - before))
        print(f'PASS {part["name"]} ({checks - before} blocks)', file=sys.stderr, flush=True)
    require(checks == BLOCKS, 'incomplete native verification')
    return results


def verify(kernel, kernel_sha256, root_dir, root_sha256):
    require(os.name == 'nt' and c.sizeof(c.c_void_p) == 8, 'requires 64-bit Windows')
    for digest in (kernel_sha256, root_sha256):
        require(re.fullmatch('[0-9A-Fa-f]{64}', digest), 'supply both trusted SHA-256 digests')
    import _ctypes
    ffi = FFI()
    with ExitStack() as stack:
        kernel, _, _ = hold(stack, kernel, 256*MIB)
        key, _, signed = credentials(kernel, kernel_sha256.lower(), root.image['plan']())
        _, source, size = hold(stack, root_dir / 'unixnu-root.img', ROOT_BYTES)
        require(size == ROOT_BYTES, 'wrong root file size')
        image = stack.enter_context(mmap.mmap(source.fileno(), size, access=mmap.ACCESS_READ))
        require(hashlib.sha256(image).hexdigest() == root_sha256.lower(), 'root SHA-256 mismatch')
        rows = checked_extents(image, signed)
        fixture = runpy.run_path(str(UFS / 'tests/test_mac_windows.py'))
        work = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='dagu-native-'))).resolve()
        # Keep the mapping alive until after the DLL with borrowed policy pointers is closed.
        view = stack.enter_context(ffi.from_buffer('const unsigned char[]', image))
        base = int(ffi.cast('uintptr_t', view))
        require(0 < base <= (1 << 64) - size, 'invalid root view')
        native = c.CDLL(str(build_reader(work, fixture)))
        stack.callback(_ctypes.FreeLibrary, native._handle)
        results = scan(native, fixture, image, base, key, signed, rows)
    return dict(kernel_sha256=kernel_sha256.lower(), root_sha256=root_sha256.lower(), image_bytes=size,
                owner_anchor_sha256=hashlib.sha256(key).hexdigest(), volumes=results,
                verified_blocks=BLOCKS, block_bytes=PAGE, authenticated_policies=3,
                reader='VerifiedRoot C + UfsMacWindows C++', host='Windows x64', synthetic_gpt=True,
                read_only=True, device_access=False, hardware_tested=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', type=Path, required=True)
    parser.add_argument('--kernel-sha256', required=True)
    parser.add_argument('--root-dir', type=Path, required=True)
    parser.add_argument('--root-sha256', required=True)
    try:
        print(json.dumps(verify(**vars(parser.parse_args())), indent=2))
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f'Native root verification failed: {error}')
