# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check the exact RAM patch and exercise the public C sources without devices."""
import argparse
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from experiments.ram_manager import DRIVER, LIBRARY, INF, PINS, stage_plan


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check_plan(board, tmp):
    plan = stage_plan(board)
    require(set(plan) == {board / name for name in PINS}, 'incomplete source plan')
    fixed = tmp / 'fixed'
    windows = tmp / 'crlf'
    for path, (original, changed) in plan.items():
        require(path.read_bytes() == original, 'staging wrote the board source')
        for tree, data in ((fixed, changed), (windows, original.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))):
            target = tree / path.relative_to(board)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    converted = stage_plan(windows)
    for name in PINS:
        expected = plan[board / name][1].replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        require(converted[windows / name][1] == expected, 'CRLF mismatch')
    require(b'CONSTRUCTOR' not in (fixed / INF).read_bytes(), 'stale protocol constructor')
    for name in PINS:
        target = windows / name
        original = target.read_bytes()
        target.write_bytes(original + b'\r\n')
        try:
            stage_plan(windows)
        except ValueError as exc:
            require(name in str(exc), 'wrong source rejected')
        else:
            raise RuntimeError('unrecognized source accepted')
        target.write_bytes(original)
    print('PASS reversible plan, LF/CRLF and all three input drift checks', flush=True)
    return fixed


def compile_checks(board, mu, zig, tmp):
    fixed = check_plan(board, tmp)
    clang = [str(zig), 'clang'] if zig else ['clang']
    arch = {'x86_64': 'X64', 'amd64': 'X64', 'arm64': 'AArch64', 'aarch64': 'AArch64'}[platform.machine().lower()]
    flags = ['-std=c11', '-fshort-wchar', '-Wall', '-Wextra', '-include', 'Uefi.h',
             '-I', str(mu / 'MdePkg/Include'), '-I', str(mu / 'MdeModulePkg/Include'),
             '-I', str(board / 'Silicon/Silicium/SiliciumPkg/Include'),
             '-I', str(board / 'Silicon/Qualcomm/QcomPkg/Include')]
    cross = [*clang, '--target=aarch64-pc-windows-msvc', '-ffreestanding', '-fno-builtin',
             '-fno-stack-protector', *flags, '-I', str(mu / 'MdePkg/Include/AArch64')]
    control = subprocess.run([*cross, '-Werror=uninitialized', '-fsyntax-only', board / DRIVER],
                             cwd=tmp, capture_output=True)
    require(control.returncode != 0 and b'MemoryRange' in control.stderr and b'uninitialized' in control.stderr,
            'expected baseline MemoryRange diagnostic, got ' + control.stderr.decode(errors='replace'))
    print('CONTROL pinned DXE driver rejected for uninitialized MemoryRange', flush=True)
    for i, name in enumerate((DRIVER, LIBRARY)):
        obj = tmp / f'arm64-{i}.obj'
        subprocess.run([*cross, '-Werror', '-c', fixed / name, '-o', obj], check=True, cwd=tmp)
        machine, count, optional = struct.unpack_from('<HH12xH', obj.read_bytes())
        require(machine == 0xaa64 and count > 0 and optional == 0, 'unexpected COFF object')
        print(f'PASS ARM64 COFF with -Werror: {name}', flush=True)
    for tree, label in ((board, 'baseline'), (fixed, 'patched'), (fixed, 'patched_debug')):
        exe = tmp / (label + ('.exe' if os.name == 'nt' else ''))
        mode = ['-DBASELINE'] if tree == board else ['-Werror']
        debug = '-UMDEPKG_NDEBUG' if label == 'patched_debug' else '-DMDEPKG_NDEBUG'
        options = [*flags, '-I', str(mu / 'MdePkg/Include' / arch), '-O2', debug, *mode]
        sources = [HERE / 'ram_fixture.c', tree / DRIVER, tree / LIBRARY]
        if os.name == 'nt':
            # Use the same local MSVC runtime as the project's other host tests.
            # Avoid building a second CRT in Zig's global cache.
            require(zig and arch == 'X64', 'Windows testing requires --zig and an x64 Windows SDK')
            from run_windows_drivers import windows_sdk
            headers, libraries = windows_sdk()
            env = dict(os.environ, LIB=os.pathsep.join(map(str, libraries)))
            cc = [*clang, '-target', 'x86_64-pc-windows-msvc', '-nostdinc']
            for include in (zig.parent / 'lib/include', *headers):
                cc += ['-isystem', include]
            objects = []
            for index, source in enumerate(sources):
                obj = tmp / f'{label}-{index}.obj'
                subprocess.run([*cc, *options, '-c', source, '-o', obj], check=True, cwd=tmp, env=env)
                objects.append(obj)
            subprocess.run([zig, 'lld-link', '/NOLOGO', '/SUBSYSTEM:CONSOLE', *objects, '/OUT:' + str(exe),
                            'libcmt.lib', 'libvcruntime.lib', 'libucrt.lib', 'kernel32.lib'],
                           cwd=tmp, env=env, check=True)
        else:
            host = [str(zig), 'cc'] if zig else ['clang']
            subprocess.run([*host, *options, *sources, '-o', exe], check=True, cwd=tmp)
        subprocess.run([exe], check=True, cwd=tmp, timeout=30)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--board', type=Path, required=True, help='pinned uefi-dagu tree')
    parser.add_argument('--mu', type=Path, required=True, help='Mu_Basecore cfb93724 root with public headers')
    parser.add_argument('--zig', type=Path, default=os.environ.get('DAGU_TEST_ZIG'), help='Zig 0.15.2 instead of clang')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        compile_checks(args.board.resolve(strict=True), args.mu.resolve(strict=True),
                       args.zig.resolve(strict=True) if args.zig else None, Path(tmp).resolve())


if __name__ == '__main__':
    main()
