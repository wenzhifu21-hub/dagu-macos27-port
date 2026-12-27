#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Run DarwinBoot's production Mach-O parser and host tests without a device.

Windows x64 uses Zig, MSVC headers and the Windows SDK. Other hosts use
upstream Clang. --candidate accepts a raw kernel.macho, including Stage A.
"""
import argparse
from contextlib import nullcontext
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
from unittest.mock import patch


UPSTREAM = Path(__file__).resolve().parents[3] / 'UniXNU/drivers/DarwinBoot/Test/test-kernel-parser.py'


def fileset_tests(check):
    """Exercise the valid MH_FILESET path and invalid com.apple.kernel mappings."""
    base = 0xfffffff007004000
    page = 4096
    entry = base + page + 1024
    blob = bytearray(2 * page)
    for header in (0, page):
        root = header == 0
        size = len(blob) - header
        struct.pack_into('<8I', blob, header, 0xfeedfacf, 0x100000c, 0xc0000002,
                         12 if root else 2, 3 if root else 2, 416 if root else 360,
                         0 if root else 0x80000000, 0)
        struct.pack_into('<II16sQQQQiiII', blob, header + 32, 0x19, 72, b'__TEXT',
                         base + header, size, header, size, 5, 5, 0, 0)
        struct.pack_into('<4I', blob, header + 104, 5, 288, 6, 68)
        struct.pack_into('<Q', blob, header + 104 + 272, entry)
    struct.pack_into('<IIQQII24s', blob, 392, 0x80000035, 56, base + page, page, 32, 0,
                     b'com.apple.kernel')
    assert check(blob) == 0, 'valid kernel fileset rejected'
    for offset, value, reason in (
        (392 + 8, base, 'wrong indexed header address'),
        (page + 32 + 40, 0, 'child segment uses relative file offset'),
        (page + 104 + 272, entry + 4, 'child and parent entry mismatch'),
    ):
        bad = bytearray(blob)
        struct.pack_into('<Q', bad, offset, value)
        assert check(bad) == 1, reason
    print('PASS: DarwinBoot fileset, indexed header, child mapping and entry validation')


def windows_worker(zig, work):
    from run_windows_drivers import windows_sdk
    includes, libraries = windows_sdk()
    env = dict(os.environ, TEMP=str(work), TMP=str(work), LIB=os.pathsep.join(map(str, libraries)),
               ZIG_LOCAL_CACHE_DIR=str(work / 'local'), ZIG_GLOBAL_CACHE_DIR=str(work / 'global'))
    run = subprocess.run

    def compile_parser(command, *, check):
        source, library = work / 'parser.c', work / 'parser.dylib'
        if command != ['clang', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC',
                       str(source), '-o', str(library)] or not check:
            raise RuntimeError(f'Unexpected DarwinBoot test command: {command}')
        flags = [zig, 'clang', '-target', 'x86_64-pc-windows-msvc', '-nostdinc',
                 '-std=c11', '-O1', '-Wall', '-Wextra', '-Werror']
        for path in [Path(zig).parent / 'lib/include', *includes]:
            flags += ['-isystem', path]
        obj = work / 'parser.obj'
        run([*flags, '-c', source, '-o', obj], cwd=work, env=env, check=True)
        return run([zig, 'lld-link', '/NOLOGO', '/DLL', '/NOENTRY', '/EXPORT:check',
                    '/DEFAULTLIB:libcmt.lib', '/DEFAULTLIB:libvcruntime.lib',
                    '/DEFAULTLIB:libucrt.lib', '/DEFAULTLIB:kernel32.lib',
                    obj, '/OUT:' + str(library)], cwd=work, env=env, check=True)

    # Run the original test unchanged. Only the build command and lifetime of
    # the loaded DLL differ on Windows. The parent cleans up after process exit.
    with patch.object(tempfile, 'TemporaryDirectory', return_value=nullcontext(str(work))), \
            patch.object(subprocess, 'run', compile_parser):
        return runpy.run_path(str(UPSTREAM), run_name='__main__')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path)
    parser.add_argument('--zig', default=os.environ.get('ZIG', 'zig'))
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not __debug__:
        parser.error('run Python without -O to enable the upstream assertions')
    if not UPSTREAM.is_file():
        parser.error(f'missing sibling UniXNU DarwinBoot test: {UPSTREAM}')
    if args.candidate and (not args.candidate.is_file() or
                           not 0 < args.candidate.stat().st_size <= 256 * 1024**2):
        parser.error('--candidate must be a nonempty file within the DarwinBoot 256 MiB limit')
    if os.name == 'nt' and not args.worker:
        zig = shutil.which(args.zig)
        if not zig:
            parser.error('set ZIG or pass --zig with the path to zig.exe')
        with tempfile.TemporaryDirectory(prefix='dagu-parser-') as tmp:
            cmd = [sys.executable, Path(__file__).resolve(), '--worker', tmp, '--zig', Path(zig).resolve()]
            if args.candidate:
                cmd += ['--candidate', args.candidate.resolve()]
            raise SystemExit(subprocess.run(cmd).returncode)
    sys.argv[1:] = [str(args.candidate)] if args.candidate else []
    suite = (windows_worker(args.zig, args.worker) if os.name == 'nt' else
             runpy.run_path(str(UPSTREAM), run_name='__main__'))
    fileset_tests(suite['check'])


if __name__ == '__main__':
    main()
