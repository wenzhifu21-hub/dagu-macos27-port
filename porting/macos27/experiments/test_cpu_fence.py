#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Exercise an isolated dagu CPU-copy fence patch, never a build tree or tablet.

Use --zig /path/to/zig or set ZIG. This verifies the actual patched timer,
producer wait, queue kick and cleanup methods against a simulated family.
The real IOKit ABI, pixel copy and device remain outside the test.

The experiment is off by default. Only this fixture defines the opt-in macro
DAGU_MACOS27_CPU_FENCE=1. It assumes submission to the single A650 ring precedes
swap. The first known ring sequence is a conservative bound, not a per-surface
fence. Polling stops at the first callback at or after 250 ms. The display
keeps the existing GOP frame and waits for family queue cleanup on failure.
"""
import argparse
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
DEVICE = HERE.parents[2]
GOP = DEVICE.parent / 'UniXNU/drivers/GopFramebuffer'
FIXTURE = HERE / 'cpu_fence_fixture.cpp'


def prepare(work, env):
    path = work / 'NativeLegacyDisplay.cpp'
    path.write_bytes((GOP / path.name).read_bytes().replace(b'\r\n', b'\n'))
    for patch in (DEVICE / 'patches/dagu-display-macos27-optional.patch', HERE / 'dagu-cpu-fence.patch'):
        for options in (['--check'], []):
            subprocess.run(['git', 'apply', *options, patch], cwd=work, env=env, check=True)
    text = path.read_text(encoding='utf8')

    def part(first, end):
        start = text.index(first)
        return text[start:text.index(end, start)].replace(' override', '')

    # The real CPU copy touches its source before the mapping through the
    # half-float probe. Check the insertion point even though pixels are mocked.
    kick = part('    void kickOnce() {', '    // The GPU client reported')
    phases = ['if(!surface) {', 'finishTransfer(request,false,mach_absolute_time());',
              'if(!daguProducerReady(request))return;', 'native_legacy_surface_descriptor(surface)',
              'noteSurface(surface,memory);', 'descriptor->readBytes(', 'memory->map(',
              'flush_dcache64(', 'native_legacy_blit_scaled(']
    positions = [kick.index(marker) for marker in phases]
    if positions != sorted(positions) or 'if(fenceFor!=request && presentNotDue(request))' not in kick:
        raise RuntimeError('unsafe source access order or timed re-entry')
    if 'if(accepted && surface && !fenceTimer){accepted=false;' not in text:
        raise RuntimeError('setup failure must reject a nonblank surface')
    if 'd->resetDaguFence();' not in part('    void stop(IOService', '    void announcePoweredByFirmware'):
        raise RuntimeError('missing stop cleanup')
    (work / 'guard.inc').write_text(part('#ifndef DAGU_MACOS27_CPU_FENCE', '#include "NativeGOPWire.h"'),
                                    encoding='utf8')
    methods = [
        part('    void startDirect() {', '    // The diagnostic screenshot'),
        part('#if DAGU_MACOS27_CPU_FENCE\n    void resetDaguFence()', '    void flipStagedNow()'),
        part('    bool kicking=false,rekick=false;', '    // Multi-layer direct scanout execution'),
        part('    bool are_timings_enabled() const', '\n#endif'),
    ]
    (work / 'methods.inc').write_text('\n'.join(methods), encoding='utf8')


def verify(zig, work):
    env = dict(os.environ, TEMP=str(work), TMP=str(work), GIT_CEILING_DIRECTORIES=str(HERE),
               ZIG_LOCAL_CACHE_DIR=str(work / 'local'), ZIG_GLOBAL_CACHE_DIR=str(work / 'global'))
    prepare(work, env)
    flags = [zig, 'clang', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-fno-exceptions',
             '-fno-rtti', '-nostdinc', '-isystem', zig.parent / 'lib/include', '-I', GOP, '-I', work,
             '-DDAGU_MACOS27_CPU_FENCE=1', '-DDAGU_LEGACY_META=1', '-DNATIVE_LEGACY_MACOS=1',
             '-DNATIVE_LEGACY_CLEAR_SWAP_QUEUE=1']
    arm = [*flags, '-target', 'arm64e-apple-macos', '-ffreestanding']
    old = subprocess.run([*arm, '-DNATIVE_LEGACY_CANCEL_SWAPS=1', '-fsyntax-only', FIXTURE],
                         cwd=work, env=env, capture_output=True)
    if old.returncode == 0 or b'verified queue cleanup at slot 471' not in old.stderr:
        raise RuntimeError('obsolete slot guard failed: ' + old.stderr.decode(errors='replace'))

    def run(*args):
        subprocess.run(args, cwd=work, env=env, check=True)

    obj = work / 'arm.o'
    run(*arm, '-c', FIXTURE, '-o', obj)
    magic, cpu, subtype, kind = struct.unpack_from('<4I', obj.read_bytes())
    if (magic, cpu, subtype & 0xffffff, kind) != (0xfeedfacf, 0x100000c, 2, 1):
        raise RuntimeError('expected arm64e Mach-O object')
    print('PASS: optional patch + experiment, CPU read order, slot guard, arm64e fixture object')
    exe = work / 'test.exe'
    if os.name == 'nt':
        sys.path.insert(0, str(HERE.parent))
        from run_windows_drivers import windows_sdk
        includes, libraries = windows_sdk()
        env['LIB'] = os.pathsep.join(map(str, libraries))
        for include in includes:
            flags += ['-isystem', include]
        run(*flags, '-target', 'x86_64-pc-windows-msvc', '-c', FIXTURE, '-o', 'fixture.obj')
        run(zig, 'lld-link', '/NOLOGO', '/SUBSYSTEM:CONSOLE', '/DEFAULTLIB:libcmt.lib',
            '/DEFAULTLIB:libvcruntime.lib', '/DEFAULTLIB:libucrt.lib', '/DEFAULTLIB:kernel32.lib',
            'fixture.obj', '/OUT:' + str(exe))
    else:
        run(zig, 'c++', '-I', GOP, '-I', work, '-std=c++17', '-Wall', '-Wextra', '-Werror',
            *[arg for arg in flags if str(arg).startswith('-D')], FIXTURE, '-o', exe)
    run(exe)
    print('PASS: timer setup, fixed target, stale wake, cancellation, wrap, deadline and errors')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zig', default=os.environ.get('ZIG', 'zig'))
    tool = shutil.which(parser.parse_args().zig)
    if not tool:
        parser.error('set ZIG or pass --zig')
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        verify(Path(tool).resolve(), Path(tmp))
