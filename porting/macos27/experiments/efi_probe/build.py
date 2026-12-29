#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the boot CPU snapshot application from pinned public headers and font."""
import argparse
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from pack import _check_efi, require, publish, new_output

PINS = {
    'MemoryWindow.h': 'ec76d4de41f54b351142d399372cf916c1585301ae9d36e980f7de22c78cc01a',
    'Font.c': '391c7dbc8c6eb3cd07230e3dd8d38e4ba8a5a9b603bcaecb4d8e62a4603d2ac6',
    'GraphicsOutput.h': 'b46e0884a40dfe5d3bed0726a4d3b42996eae0423dc3da39a04368450d5ddc19',
}
READS = {
    0xd5384240: 'CurrentEL', 0xd5380000: 'MIDR_EL1', 0xd5380700: 'ID_AA64MMFR0_EL1',
    0xd53be000: 'CNTFRQ_EL0', 0xd5380620: 'ID_AA64ISAR1_EL1', 0xd5380640: 'ID_AA64ISAR2_EL1',
}


def pinned(path):
    data = path.read_bytes().replace(b'\r\n', b'\n')
    require(hashlib.sha256(data).hexdigest() == PINS[path.name], 'unexpected ' + path.name)
    return data


def inspect_efi(data):
    """Extra build checks, not an authorization mechanism for third-party binaries."""
    _check_efi(data)
    pe, = struct.unpack_from('<I', data, 60)
    sections, = struct.unpack_from('<H', data, pe + 6)
    opt, = struct.unpack_from('<H', data, pe + 20)
    directories, = struct.unpack_from('<I', data, pe + 24 + 108)
    require(opt == 240 and directories == 16, 'unexpected PE directory size')
    for i in (1, 9, 12, 13):
        require(not any(data[pe + 136 + i*8:pe + 144 + i*8]), 'unexpected import or TLS data')
    reads = []
    for i in range(sections):
        section = pe + 24 + opt + i * 40
        size, _, raw, off, flags = struct.unpack_from('<4I12xI', data, section + 8)
        if not flags & 0x20000000:
            continue
        require(not flags & 0x80000000 and size <= raw and size % 4 == 0, 'bad executable section')
        for (op,) in struct.iter_unpack('<I', data[off:off+size]):
            if op & 0xffc00000 == 0xd5000000 and op != 0xd503201f:  # system instructions except NOP
                reg = op & ~31
                require(reg in READS, f'unexpected system instruction {op:08x}')
                reads.append(reg)
            require(op & 0xffe0001c != 0xd4000000, 'unexpected supervisor call')
    require(sorted(reads) == sorted(READS), f'unexpected register reads {reads}')
    return [READS[r] for r in reads]


def prepare(framework, mu, gop, tmp):
    loader = framework / 'drivers/DarwinBoot/DarwinBootPkg/Driver/MemoryWindow.h'
    font = framework / 'package/UniXNUPkg/Library/UniXNULib/Font.c'
    include = mu / 'MdePkg/Include'
    (tmp / 'MemoryWindow.h').write_bytes(pinned(loader))
    (tmp / 'Protocol').mkdir()
    (tmp / 'Protocol/GraphicsOutput.h').write_bytes(pinned(gop or include / 'Protocol/GraphicsOutput.h'))
    # Retain the original font and license. Only replace its private library include.
    src = pinned(font)
    require(src.count(b'#include "Internal.h"') == 1, 'font include')
    (tmp / 'probe_font.h').write_bytes(
        src.replace(b'#include "Internal.h"', b'#define UNIXNU_GLYPH_HEIGHT 19'))
    return ['-std=c11', '-fshort-wchar', '-Wall', '-Wextra', '-Werror', '-I', tmp, '-I', include]


def build(framework, mu, gop, zig, tmp):
    flags = prepare(framework, mu, gop, tmp)
    cc = [zig, 'clang'] if zig else ['clang']
    ld = [zig, 'lld-link'] if zig else ['lld-link']
    obj, efi = tmp / 'probe.obj', tmp / 'probe.efi'
    subprocess.run([*cc, '--target=aarch64-pc-windows-msvc', '-march=armv8-a', '-mgeneral-regs-only',
                    '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-Os', *flags,
                    '-I', mu / 'MdePkg/Include/AArch64', '-c', HERE / 'probe.c', '-o', obj],
                   check=True, cwd=tmp)
    subprocess.run([*ld, '/subsystem:efi_application', '/entry:efi_main', '/nodefaultlib',
                    '/machine:arm64', '/timestamp:0', '/out:' + str(efi), obj], check=True, cwd=tmp)
    data = efi.read_bytes()
    print('System register reads:', ', '.join(inspect_efi(data)))
    return data


def inputs(parser):
    parser.add_argument('--framework', type=Path, default=HERE.parents[4] / 'UniXNU')
    parser.add_argument('--mu', type=Path, required=True, help='public Mu_Basecore cfb93724 tree')
    parser.add_argument('--gop', type=Path, help='optional separate pinned GraphicsOutput.h')
    parser.add_argument('--zig', type=Path, default=os.environ.get('ZIG'), help='Zig 0.15.2')


def paths(args):
    return tuple(v.resolve(strict=True) if v else None for v in
                 (args.framework, args.mu, args.gop, args.zig))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs(parser)
    parser.add_argument('--output', type=Path, required=True, help='new ordinary .efi file')
    args = parser.parse_args()
    dest = new_output(args.output)
    with tempfile.TemporaryDirectory() as tmp:
        data = build(*paths(args), Path(tmp).resolve())
    digest = hashlib.sha256(data).hexdigest()
    publish(dest, data, digest)
    print(f'ARM64 EFI application, {len(data)} bytes, sha256 {digest}')


if __name__ == '__main__':
    main()
