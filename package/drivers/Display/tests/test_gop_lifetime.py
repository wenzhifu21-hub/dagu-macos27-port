#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Exercise dagu's patched startHardware and transfer hooks with mock IOKit objects."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
DISPLAY = HERE.parent
DEVICE = DISPLAY.parents[2]
GOP = DEVICE.parent / 'UniXNU/drivers/GopFramebuffer'


def prepare(work, gop):
    # Apply only to the disposable LF copy, including on autocrlf checkouts.
    src = work / 'NativeLegacyDisplay.cpp'
    src.write_bytes((gop / src.name).read_bytes().replace(b'\r\n', b'\n'))
    patch = DEVICE / 'patches/dagu-display-macos27-optional.patch'
    subprocess.run(['git', 'apply', '--no-index', '-'], cwd=work, check=True,
                   input=patch.read_bytes().replace(b'\r\n', b'\n'))
    component = src.read_text(encoding='utf-8')
    glue = (DISPLAY / 'DaguDisplayGlue.cpp').read_text(encoding='utf-8')

    def section(text, first, after):
        start = text.index(first)
        return text[start:text.index(after, start)]

    hooks = [
        section(component, 'extern "C" void dagu_gop_transfer_observed(', '\n'),
        section(glue, 'static DaguDisplayMode gMode;', '/* Qualified original request'),
        section(glue, 'bool native_legacy_gop_mapping_observed(', '#pragma mark refresh notifications'),
        section(glue, 'static bool gPainted;', 'static unsigned gTransferCalls,'),
        section(glue, '#if defined(NATIVE_LEGACY_MACOS)\nVOID dagu_gop_transfer_observed(',
                'VOID native_legacy_copy_timing_observed('),
    ]
    start = section(component, '    IOMemoryMap *bootMapping=nullptr;', '    void *shadow=nullptr;')
    start += section(component, '    bool startHardware() override {', '\n    }') + '\n    }'
    (work / 'hooks.inc').write_text('\n'.join(hooks), encoding='utf-8')
    (work / 'start.inc').write_text(start + '\n', encoding='utf-8')


def verify(work, zig):
    fixture = HERE / 'gop_lifetime_fixture.cpp'
    exe = work / 'gop-lifetime.exe'
    flags = ['-std=c++20', '-O1', '-Wall', '-Wextra', '-Werror', '-fno-exceptions', '-fno-rtti',
             '-I', DISPLAY, '-I', DEVICE / 'package/core/Common', '-I', work]
    env = dict(os.environ, TEMP=str(work), TMP=str(work),
               ZIG_LOCAL_CACHE_DIR=str(work / 'local'), ZIG_GLOBAL_CACHE_DIR=str(work / 'global'))

    def run(*args):
        subprocess.run(args, env=env, cwd=work, check=True)

    if os.name == 'nt':
        sys.path.insert(0, str(DEVICE / 'porting/macos27'))
        from run_windows_drivers import windows_sdk
        headers, libs = windows_sdk()
        env['LIB'] = os.pathsep.join(map(str, libs))
        zig = Path(shutil.which(zig) or zig).resolve(strict=True)
        flags += ['-nostdinc', '-isystem', zig.parent / 'lib/include']
        run(zig, 'clang', *flags, '-target', 'arm64e-apple-macos', '-ffreestanding',
            '-c', fixture, '-o', 'arm.o')
        for header in headers:
            flags += ['-isystem', header]
        run(zig, 'clang', *flags, '-target', 'x86_64-pc-windows-msvc', '-fsanitize=undefined',
            '-fsanitize-trap=undefined', '-fno-sanitize=function', '-c', fixture, '-o', 'fixture.obj')
        run(zig, 'lld-link', '/NOLOGO', '/SUBSYSTEM:CONSOLE', '/DEFAULTLIB:libcmt.lib',
            '/DEFAULTLIB:libvcruntime.lib', '/DEFAULTLIB:libucrt.lib', '/DEFAULTLIB:kernel32.lib',
            'fixture.obj', '/OUT:' + str(exe))
    else:
        run(os.environ.get('CXX', 'c++'), *flags, '-fsanitize=address,undefined',
            '-fno-sanitize-recover=all', fixture, '-o', exe)
    status = subprocess.run([exe], cwd=work, env=env).returncode
    if status:
        raise SystemExit(f'GOP lifetime failure at fixture line or process exit code {status}')
    print('PASS: rejected GOP replacements, ownership, per-frame HUD and diagnostic paint')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gop', type=Path, default=GOP)
    parser.add_argument('--zig', default=os.environ.get('ZIG', 'zig'))
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        prepare(Path(directory), options.gop.resolve())
        verify(Path(directory), options.zig)
