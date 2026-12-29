#!/usr/bin/env python3
"""Device-free macOS and iPadOS tests for the real battery publisher."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

TESTS = Path(__file__).resolve().parent
BATTERY = TESTS.parent
ROOT = BATTERY.parents[3]


def test(out):
    temp = str(out)
    env = dict(os.environ, TEMP=temp, TMP=temp, TMPDIR=temp)
    common = ['-std=c++20', '-O1', '-Wall', '-Wextra', '-Werror', '-fno-exceptions',
              '-fno-rtti', '-I', ROOT / 'package/core/Common', '-I', BATTERY]
    source = TESTS / 'power_source_test.cpp'

    def run(*args):
        subprocess.run(args, cwd=out, env=env, check=True)

    if os.name == 'nt':
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(ROOT / 'porting/macos27'))
        from run_windows_drivers import windows_sdk

        zig = shutil.which(os.environ.get('ZIG', 'zig'))
        if not zig:
            raise SystemExit('Set ZIG to the full path to zig.exe.')
        zig = Path(zig).resolve()
        headers, libs = windows_sdk()
        env.update(LIB=os.pathsep.join(map(str, libs)), ZIG_LOCAL_CACHE_DIR=str(out / 'local'),
                   ZIG_GLOBAL_CACHE_DIR=str(out / 'global'))
        common += ['-target', 'x86_64-pc-windows-msvc', '-nostdinc', '-fsanitize=undefined',
                   '-fsanitize-trap=undefined', '-fno-sanitize=function']
        for path in [zig.parent / 'lib/include', *headers]:
            common += ['-isystem', path]
    else:
        common += ['-fsanitize=address,undefined', '-fno-omit-frame-pointer']

    for profile in ('macos', 'ipados'):
        flags = ['-DDAGU_MACOS27_BATTERY_DISPLAY=1'] if profile == 'macos' else []
        binary = out / (profile + ('.exe' if os.name == 'nt' else ''))
        if os.name == 'nt':
            run(zig, 'clang', *common, *flags, '-c', source, '-o', 'publisher.obj')
            run(zig, 'lld-link', '/NOLOGO', '/SUBSYSTEM:CONSOLE', '/DEFAULTLIB:libcmt.lib',
                '/DEFAULTLIB:libvcruntime.lib', '/DEFAULTLIB:libucrt.lib', '/DEFAULTLIB:kernel32.lib',
                'publisher.obj', '/OUT:' + str(binary))
        else:
            run(os.environ.get('CXX', 'clang++'), *common, *flags, source, '-o', binary)
        run(binary)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='dagu-power-source-') as temporary:
        test(Path(temporary))
