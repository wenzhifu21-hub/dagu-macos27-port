#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Exercise the actual EFI code on synthetic firmware and audit the cross-build."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
import struct
import subprocess
import tempfile
import zlib

from build import HERE, build, inputs, inspect_efi, paths, prepare, require
from read_report import parse


def host(framework, mu, gop, zig, tmp):
    flags = prepare(framework, mu, gop, tmp)
    arch = {'arm64': 'AArch64', 'aarch64': 'AArch64', 'amd64': 'X64',
            'x86_64': 'X64'}[platform.machine().lower()]
    flags += ['-I', mu / 'MdePkg/Include' / arch, '-O2', '-fsanitize=undefined',
              '-fsanitize-trap=undefined', '-fno-sanitize=function']
    source = HERE / 'fixture.c'
    exe = tmp / ('fixture.exe' if os.name == 'nt' else 'fixture')
    if os.name == 'nt':
        require(zig and arch == 'X64', 'provide Zig on x64 Windows')
        from run_windows_drivers import windows_sdk
        headers, libraries = windows_sdk()
        obj = tmp / 'fixture.obj'
        env = dict(os.environ, LIB=os.pathsep.join(map(str, libraries)))
        cc = [zig, 'clang', '-target', 'x86_64-pc-windows-msvc', '-nostdinc']
        for inc in (zig.parent / 'lib/include', *headers):
            cc += ['-isystem', inc]
        subprocess.run([*cc, *flags, '-c', source, '-o', obj], cwd=tmp, check=True, env=env)
        subprocess.run([zig, 'lld-link', '/NOLOGO', '/SUBSYSTEM:CONSOLE', obj, '/OUT:' + str(exe),
                        'libcmt.lib', 'libvcruntime.lib', 'libucrt.lib', 'kernel32.lib'],
                       cwd=tmp, check=True, env=env)
    else:
        subprocess.run(['clang', *flags, source, '-o', exe], cwd=tmp, check=True)
    subprocess.run([exe, 'layout'], check=True, timeout=15)
    scenarios = ('normal', 'onlygop', 'text', 'none', 'small', 'landscape', 'narrow', 'short',
                 'print', 'clear', 'blit', 'create', 'set', 'wait', 'index', 'close', 'larger',
                 'version', 'warning')
    for case in scenarios:
        out = subprocess.check_output([exe, case], timeout=10, text=True)
        if case == 'normal':
            print(out, end='')
            lines = out.splitlines()
            require(len(lines) == 28 and lines[3] == 'ISAR2 PENDING', 'unexpected early report')
            require(lines[13] == 'PAUTH ADDR NO GENERIC NO', 'unexpected CPU result')
            require(lines[20] == 'V6 C1004000 6G HEAD FREE YES', 'unexpected head')
            require(lines[25] == 'BEST C1004000 FREE+LDR 6291456', 'unexpected best start')
            crc = zlib.crc32((''.join(x + '\n' for x in lines[8:-1])).encode('ascii'))
            require(lines[-1] == f'CRC32 {crc:08X} / MENU IN 45 S', 'bad report CRC')
            full = parse('\n'.join(lines[8:]))
            require(full['memory']['v6_usable_kib'] == 6291456, 'unexpected decoded window')
    print('PASS', len(scenarios), 'EFI console, GOP, timer, memory and error scenarios')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs(parser)
    args = paths(parser.parse_args())
    with tempfile.TemporaryDirectory() as tmp:
        host(*args, Path(tmp).resolve())
    images = []
    for _ in range(2):
        with tempfile.TemporaryDirectory() as tmp:
            images.append(build(*args, Path(tmp).resolve()))
    require(images[0] == images[1], 'EFI output not reproducible')
    image = images[0]
    sec = struct.unpack_from('<I', image, 60)[0] + 24 + 240
    addr, = struct.unpack_from('<I', image, sec+20)
    for op in (0xd51b4200, 0xd53b4200, 0xd4000001, 0xd4000002, 0xd4000003):
        bad = bytearray(image)
        struct.pack_into('<I', bad, addr, op)
        try:
            inspect_efi(bad)
        except ValueError:
            continue
        raise ValueError('accepted an unexpected privileged instruction')
    print('PASS 5 code audit negative controls and two identical ARM64 builds',
          hashlib.sha256(image).hexdigest())


if __name__ == '__main__':
    main()
