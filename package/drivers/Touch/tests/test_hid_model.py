#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Run the unmodified macOS HID input TU against an in-memory host model."""
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / 'porting/macos27'))
import run_windows_drivers as win

SHIMS = (
    'IOKit/IOService.h', 'IOKit/IOLib.h', 'IOKit/IOMemoryDescriptor.h',
    'IOKit/IOBufferMemoryDescriptor.h', 'IOKit/IOWorkLoop.h', 'IOKit/hid/IOHIDDevice.h',
    'libkern/c++/OSArray.h', 'libkern/c++/OSIterator.h', 'libkern/c++/OSString.h',
    'IOKit/IODeviceTreeSupport.h', 'libkern/c++/OSData.h', 'pexpert/pexpert.h',
    'debug/DebugUtil.h', 'Display/DaguHidStage.h',
)
BOTH = ('alloc', 'init', 'attach', 'loop', 'HIDDefaultBehavior', 'Built-In', 'base', 'descriptor')
SCREEN = ('console', 'no-base', 'misaligned', 'rotated', 'stride', 'geometry', 'offset',
          'capacity-short', 'capacity-padded-short', 'DisplayIntegrated',
          'DigitizerCollectionDispatch', 'displayUUID', 'matching', 'term', 'publish', 'late')
SCENARIOS = ('null-then-valid', 'default', 'unsupported', 'sync', 'async', 'retry', 'keys', 'stale', 'invalid',
             'failed-press', 'failed-lift-rematch',
             'primary-stop', 'primary-drag', 'primary-lift-retry', 'primary-deferred',
             'primary-empty', 'primary-before-bind', 'primary-pointer', 'same-id',
             'gate-press', 'gate-drag', 'gate-up', 'gate-reset', 'cap-exact', 'cap-extra', 'cap-padded',
             'scroll', 'reentrant', 'stop', 'zero-seed', 'short-seed', 'type-seed', 'no-chosen')
PEN_SCENARIOS = ('pen-only', 'pen-both', 'pen-sync', 'pen-ownership', 'pen-invalid', 'pen-retry',
                 'pen-rebind', 'pen-gate-rebind', 'pen-gate-press', 'pen-gate-lift', 'pen-primary-stop',
                 'pen-screen-stop', 'pen-device-stop', 'pen-stream',
                 'pen-stop-with-retry', 'pen-stop-detached')
PEER_FAILURES = ('alloc', 'attach', 'loop', 'base', 'descriptor', 'matching', 'term', 'publish', 'late')
COVER = ('disabled', 'keyboard', 'mouse', 'pad', 'pad-feature', 'unbound', 'rebind',
         'gate-rebind', 'loss', 'bad-tail', 'disconnect', 'suspend', 'revoke', 'stop',
         'handoff', 'pointer-mode', 'terminate', 'same-id', 'nested', 'coexist', 'buffer')
COVER_FAILURES = (*BOTH, 'matching', 'term', 'publish', 'late')


def run_tests(out):
    env = dict(os.environ, TEMP=str(out), TMP=str(out),
               TMPDIR=str(out), ZIG_LOCAL_CACHE_DIR=str(out / 'local'),
               ZIG_GLOBAL_CACHE_DIR=str(out / 'global'))

    def run(*args, **kwargs):
        return subprocess.run(args, cwd=out, env=env, check=True, stdin=subprocess.DEVNULL,
                              timeout=60, **kwargs)

    for name in SHIMS:
        shim = out / name
        shim.parent.mkdir(parents=True, exist_ok=True)
        shim.write_text('#include "hid_model.h"\n', encoding='ascii')

    includes = [out, HERE, win.COMMON, win.PKG, win.COMMON / 'mmio', win.QCOM / 'geni',
                win.QCOM, win.TOUCH, win.PKG / 'drivers/Buttons']
    exe = out / 'test_hid_integration.exe'
    sources = [win.TOUCH / 'DaguHidInput.cpp', HERE / 'test_hid_integration.cpp',
               HERE / 'test_cover_integration.cpp']
    flags = ['-std=c++17', '-fno-exceptions', '-Wall', '-Wextra', '-Werror',
             '-DDAGU_MACOS27_HID=1', *('-I' + str(d) for d in includes)]
    if os.name == 'nt':
        zig = Path(shutil.which(os.environ.get('ZIG', 'zig')) or 'zig.exe').resolve(strict=True)
        headers, libraries = win.windows_sdk()
        env['LIB'] = os.pathsep.join(map(str, libraries))
        flags += ['-nostdinc', '-O2', '-fsanitize=undefined', '-fsanitize-trap=undefined',
                  '-fno-sanitize=function,vptr']
        for directory in (zig.parent / 'lib/include', *headers):
            flags += ['-isystem', directory]
        objects = []
        for src in sources:
            obj = out / (src.name + '.obj')
            run(zig, 'clang', '-target', 'x86_64-pc-windows-msvc', *flags, '-c', src, '-o', obj)
            objects.append(obj)
        run(zig, 'lld-link', '/NOLOGO', '/SUBSYSTEM:CONSOLE', '/DEFAULTLIB:libcmt.lib',
            '/DEFAULTLIB:libvcruntime.lib', '/DEFAULTLIB:libucrt.lib', '/DEFAULTLIB:kernel32.lib',
            *objects, '/OUT:' + str(exe))
    else:
        if sys.platform == 'darwin':
            flags += ['-Wl,-adhoc_codesign']
        run(os.environ.get('CXX', 'clang++'), *flags, '-O1', '-fsanitize=address,undefined',
            '-fno-sanitize-recover=all', *sources, '-o', exe)
    cases = ['main:null', *('main:' + s for s in BOTH),
             *(role + ':' + s for role in ('screen', 'pen') for s in (*BOTH, *SCREEN)),
             *(role + ':' + s for role in ('dual-screen', 'dual-pen') for s in PEER_FAILURES),
             *SCENARIOS, *PEN_SCENARIOS, *('cover-' + s for s in COVER),
             *('cover-' + role + ':' + s for role in ('keys', 'pad') for s in COVER_FAILURES),
             'cover-pad:DigitizerCollectionDispatch']
    total = 0
    for case in cases:
        result = run(exe, case, stdout=subprocess.PIPE, encoding='ascii')
        total += int(result.stdout)
    print(f'PASS {len(cases)} isolated HID cases, {total} assertions')
    print(f'  main failures {1+len(BOTH)}, screen and pen fallbacks {2*(len(BOTH)+len(SCREEN))}, '
          f'peer failures {2*len(PEER_FAILURES)}, behavior cases {len(SCENARIOS)+len(PEN_SCENARIOS)}, '
          f'cover {len(COVER) + 2*len(COVER_FAILURES) + 1}')
    print('  synthetic services, notifications and reports only. No real IOKit or hardware.')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='hid-host-') as scratch:
        run_tests(Path(scratch))
