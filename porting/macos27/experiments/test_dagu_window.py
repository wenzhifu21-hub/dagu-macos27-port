#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Run the pinned DarwinBoot selector on synthetic dagu EFI descriptors.

On Windows pass --zig with Zig 0.15.2 or set ZIG. MSVC and the Windows SDK
provide headers and runtime libraries. All generated code lives in a temporary
directory. The 12 GiB layout, holes, link offsets and head sizes are examples.
No device, firmware image, kernel or actual EFI memory map is read.
"""
import argparse
from contextlib import nullcontext
import ctypes
import hashlib
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import tomllib
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
DEVICE = HERE.parents[2]
LOADER = DEVICE.parent / 'UniXNU/drivers/DarwinBoot'
UPSTREAM = LOADER / 'Test/test-memory-window.py'
DRIVER = LOADER / 'DarwinBootPkg/Driver'
# UniXNU ccd2dc1b, DarwinBoot 28bf7aead2e1aa5db8433c58db5d3c9bad8bc71d.
# Pin the sources before executing the sibling Python script. Allow CRLF checkouts.
PINS = {
    UPSTREAM: '1db6339c4fb2305fc970042b205746c89aed0b50e57e1acc185089a018f7f10f',
    DRIVER / 'MemoryWindow.h': 'ec76d4de41f54b351142d399372cf916c1585301ae9d36e980f7de22c78cc01a',
    DRIVER / 'DarwinBoot.c': 'c69b5d21d7e0d837b1a74bd9c22ac71d473d4edf66b2e2cdb28a7784dc5a8ceb',
}
MIB, GIB = 1 << 20, 1 << 30
FLOOR, END, WINDOW, CAPACITY = 0xc0000000, 0x280000000, 6 * GIB, 64
LAST_START = END - WINDOW
BLOCK = 32 * MIB


def check_inputs():
    for path, digest in PINS.items():
        if hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest() != digest:
            raise RuntimeError(f'Unexpected DarwinBoot source revision in {path}')
    board = tomllib.loads((DEVICE / 'board.toml').read_text(encoding='utf-8'))
    payload = board['os_overrides']['macos-27.3-26C5035r']['payload']
    adt = {**board['payload']['adt'], **payload['adt']}
    assert (adt['owned_memory_floor'], adt['owned_memory_size'], adt['owned_memory_excluded_ranges']) == (
        FLOOR, WINDOW, CAPACITY)
    assert {'window-auto=0', 'memory-outside=0'}.issubset(payload['kernel_args'])
    dts = (DEVICE / 'dts/dagu.dts').read_text(encoding='utf-8')
    node = re.search(r'\bmemory@c0000000\s*\{([^{}]+)\}', dts)
    assert node, 'dagu memory node missing'
    cells = re.search(r'\breg\s*=\s*<([^>]+)>', node[1])
    assert cells and tuple(int(c, 0) for c in cells[1].split()) == (0, FLOOR, 1, (END - FLOOR) & 0xffffffff)
    assert LAST_START == 0x100000000


def upstream_suite(work, zig):
    if os.name == 'nt':
        sys.path.insert(0, str(HERE.parent))
        from run_windows_drivers import windows_sdk
        includes, libraries = windows_sdk()
    run = subprocess.run
    source, library = work / 'test.c', work / 'window.dylib'
    expected = ['clang', '-Wall', '-Wextra', '-Werror', '-fsanitize=undefined',
                '-fno-sanitize-recover=all', '-shared', '-fPIC', '-I', str(DRIVER),
                str(source), '-o', str(library)]

    def compile_window(command, *, check):
        if command != expected or not check:
            raise RuntimeError(f'Unexpected DarwinBoot test command {command}')
        # Keep the upstream 2 MiB wrapper for its own tests. AllocateSpan in
        # DarwinBoot.c uses 32 MiB for both page sizes. Call the very same C
        # selector with that alignment through one additional exported wrapper.
        wrapper = work / 'dagu.c'
        wrapper.write_text('''#include "test.c"
UINT64 dagu_start(const void *map, size_t bytes, size_t stride, UINT64 offset,
                  UINT64 head, UINT64 window, UINT64 floor, UINT64 skip_usable,
                  UINT64 skip_address, UINT64 *usable) {
    return DarwinWindowStart(map, bytes, stride, 0x2000000ULL, offset, head,
                             window, floor, skip_usable, skip_address, usable);
}
''', encoding='ascii')
        # Use the C library byte copy for the fixture's Read/WriteUnaligned64.
        # Zig's builtin turns those copies into aligned UINT64 accesses and
        # trips UBSan on the intentionally one-byte-shifted exclusion table.
        if os.name != 'nt':
            return run([*command[:-3], '-fno-builtin-memcpy', wrapper, '-o', library], cwd=work, check=True)
        env = dict(os.environ, TMP=str(work), TEMP=str(work), LIB=os.pathsep.join(map(str, libraries)),
                   ZIG_LOCAL_CACHE_DIR=str(work / 'local'), ZIG_GLOBAL_CACHE_DIR=str(work / 'global'))
        flags = [zig, 'clang', '-target', 'x86_64-pc-windows-msvc', '-nostdinc',
                 '-fsanitize=undefined', '-fsanitize-trap=undefined', '-fno-builtin-memcpy',
                 '-std=c11', '-O1', '-Wall', '-Wextra', '-Werror', '-I', DRIVER]
        for path in [Path(zig).parent / 'lib/include', *includes]:
            flags += ['-isystem', path]
        obj = work / 'window.obj'
        run([*flags, '-c', wrapper, '-o', obj], cwd=work, env=env, check=True)
        return run([zig, 'lld-link', '/NOLOGO', '/DLL', '/NOENTRY', '/EXPORT:start',
                    '/EXPORT:exclusions', '/EXPORT:run_end', '/EXPORT:reserve', '/EXPORT:dagu_start',
                    '/DEFAULTLIB:libcmt.lib', '/DEFAULTLIB:libvcruntime.lib', '/DEFAULTLIB:libucrt.lib',
                    '/DEFAULTLIB:kernel32.lib', obj, '/OUT:' + str(library)], cwd=work, env=env, check=True)

    with patch.object(tempfile, 'TemporaryDirectory', return_value=nullcontext(str(work))), \
            patch.object(subprocess, 'run', compile_window):
        return runpy.run_path(str(UPSTREAM), run_name='__main__')


def dagu_tests(suite):
    lib, pack = suite['lib'], suite['pack']
    lib.dagu_start.argtypes, lib.dagu_start.restype = lib.start.argtypes, lib.start.restype
    free, reserved = suite['FREE'], suite['RESERVED']
    excluded, run_end = suite['exclusions'], suite['run_end']
    reserve = lib.reserve(WINDOW)
    assert reserve == 96 * MIB
    # Model one aligned kernel and two offsets, including the parser fixture's
    # link base. HeadSize includes the reserve and is always 16 KiB aligned.
    offsets = (0, 0x4000, 0xfffffff007004000 % BLOCK)
    heads = (128 * MIB, 256 * MIB, 128 * MIB + reserve, 256 * MIB + reserve)
    calls = 0

    def start(rows, offset, head, skip=None):
        nonlocal calls
        blob, usable = pack(rows), ctypes.c_uint64()
        skip_bytes, skip_at = (suite['MAX'], 0) if skip is None else (skip[1], skip[0])
        address = lib.dagu_start(blob, len(blob), suite['STRIDE'], offset, head, WINDOW,
                                 FLOOR, skip_bytes, skip_at, ctypes.byref(usable))
        calls += 1
        if address:
            assert address >= FLOOR and address % BLOCK == offset
            assert run_end(rows, True, address, address + head) == address + head
            holes = suite['reference_exclusions'](rows, address, WINDOW)
            assert usable.value == WINDOW - sum(length for _, length in holes)
        return address, usable.value

    def bank(holes, end=END):
        # Deliberately reverse the descriptors. A None entry models an
        # unreported physical gap, which must also stay out of the allocator.
        rows, cursor = [], FLOOR
        for kind, base, length in holes:
            assert cursor <= base < base + length <= end
            if cursor < base:
                rows.append((free, cursor, base - cursor))
            if kind is not None:
                rows.append((kind, base, length))
            cursor = base + length
        if cursor < end:
            rows.append((free, cursor, end - cursor))
        return rows[::-1]

    for offset in offsets:
        low = FLOOR + offset
        for head in heads:
            # A lower descriptor cannot win, even when it straddles the floor.
            assert start([(free, 0x80000000, END - 0x80000000)], offset, head) == (low, WINDOW)
            assert start([(free, 0x80000000, GIB)], offset, head) == (0, 0)
            assert start(bank([(reserved, FLOOR, 2 * MIB)]), offset, head) == (low + BLOCK, WINDOW)
            assert start([(free, FLOOR, head + offset)], offset, head) == (low, head)
            assert start([(free, FLOOR, head + offset - 4096)], offset, head) == (0, 0)
        # Only the small head fits before the first gap in this truncated map.
        short = [(free, FLOOR, 192 * MIB)]
        assert start(short, offset, heads[0]) == (low, 192 * MIB - offset)
        assert start(short, offset, heads[1]) == (0, 0)
        late = bank([(suite['LOADER_CODE'], low, 48 * MIB), (suite['RT_DATA'], low + 48 * MIB, 4096)])
        assert run_end(late, False, low, low + heads[0]) == low + 48 * MIB
        assert run_end(late, True, low, low + heads[0]) == low

    # Include firmware, boot services and a missing descriptor. Loader data
    # already owned at handoff remains usable outside the allocation head.
    middle = FLOOR + 2 * GIB
    rows = bank([(reserved, middle, MIB), (suite['BS_DATA'], middle + MIB, MIB),
                 (suite['LOADER_DATA'], middle + 2 * MIB, MIB),
                 (None, middle + 3 * MIB, MIB), (suite['RT_CODE'], middle + 4 * MIB, MIB)])
    assert start(rows, 0, heads[1]) == (FLOOR, WINDOW - 4 * MIB)
    assert excluded(rows, FLOOR, WINDOW, CAPACITY) == [(middle, 2 * MIB), (middle + 3 * MIB, 2 * MIB)]

    # A 65th hole consumes the smallest intervening free run (1 MiB) when
    # compacting to the 64 ADT pairs. Ranking counts bytes before compaction.
    for count in (64, 65):
        holes = [(middle, MIB)] + [(middle + (2 + 8 * n) * MIB, MIB) for n in range(count - 1)]
        rows = bank([(reserved, a, n) for a, n in holes])
        assert start(rows, 0, heads[1]) == (FLOOR, WINDOW - count * MIB)
        table = excluded(rows, FLOOR, WINDOW, CAPACITY)
        assert len(table) == CAPACITY
        assert table == (holes if count == 64 else [(middle, 3 * MIB)] + holes[2:])
    print(f'PASS dagu simulation: 6 GiB, 96 MiB reserve, 128/256 MiB heads, 64 slots, '
          f'65 holes exclude {sum(n for _, n in table) // MIB} MiB')

    # A floor does not set an upper bound. Simulate a 12 GiB address span
    # starting at 0x80000000 by exposing another 4 GiB above END. This is
    # deliberately hypothetical. The current DTS still ends at END.
    gap = [(None, LAST_START + BLOCK, BLOCK)]
    high_end = END + 4 * GIB
    for offset in offsets:
        for head in heads:
            # Without a gap both candidates tie and lower wins. If EFI
            # AllocatePages fails, AllocateSpan retries with that rank skipped.
            boundary = LAST_START + 2 * BLOCK
            tied = [(free, boundary, high_end - boundary), (free, FLOOR, boundary - FLOOR)]
            chosen = start(tied, offset, head)
            assert chosen == (FLOOR + offset, WINDOW)
            retry = start(tied, offset, head, skip=chosen)
            assert retry == (boundary + offset, WINDOW)
            assert start(tied, offset, head, skip=retry) == (0, 0)
            low = (FLOOR + offset, WINDOW - BLOCK)
            assert start(bank(gap), offset, head) == low
            high = start(bank(gap, high_end), offset, head)
            assert high == (LAST_START + 2 * BLOCK + offset, WINDOW)
            assert not excluded(bank(gap, high_end), high[0], WINDOW, CAPACITY)
            assert start(bank(gap, high_end), offset, head, skip=high) == low
        print(f'SIMULATED RISK offset={offset:#x}: declared bank selects {low[0]:#x}, '
              f'extended map selects [{high[0]:#x}, {high[0] + WINDOW:#x}), '
              f'{(high[0] - LAST_START) // 1024} KiB above the declared end')
    # The exact 4 GiB boundary fits. With a nonzero link offset and no
    # extra bank the excess is wholly excluded, unlike the extended map.
    upper = [(free, LAST_START, END - LAST_START)]
    for offset in offsets:
        assert start(upper, offset, heads[1]) == (LAST_START + offset, WINDOW - offset)
        assert excluded(upper, LAST_START + offset, WINDOW, CAPACITY) == ([(END, offset)] if offset else [])
    print(f'PASS {calls} dagu C selector calls. Synthetic maps only. No hardware or EFI map observed.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zig', default=os.environ.get('ZIG', 'zig'))
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not __debug__:
        parser.error('run Python without -O so all assertions execute')
    if args.worker is None:
        zig = shutil.which(args.zig) if os.name == 'nt' else None
        if os.name == 'nt' and not zig:
            parser.error('set ZIG or pass --zig with the path to zig.exe')
        # A loaded DLL cannot be removed until the worker exits on Windows.
        with tempfile.TemporaryDirectory(prefix='dagu-window-') as work:
            command = [sys.executable, '-B', Path(__file__).resolve(), '--worker', work]
            if zig:
                command += ['--zig', Path(zig).resolve()]
            raise SystemExit(subprocess.run(command).returncode)
    check_inputs()
    work = args.worker.resolve() / 'build'
    work.mkdir()
    dagu_tests(upstream_suite(work, args.zig))


if __name__ == '__main__':
    main()
