#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Replay the dagu USB-RAM kernel handoff in a local QEMU virt CPU.

Use a previously authenticated full boot file or the bound files and
receipt produced by windows_boot.check_fat. No kernel code, authentication
policy, CPU features, exception handlers or disk contents are patched.
"""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
DEVICE = HERE.parents[3]
FRAMEWORK = DEVICE.parent / 'UniXNU'
sys.path[:0] = [str(HERE.parents[1]), str(DEVICE / 'scripts/dagu')]
import windows_boot as wb
from macos27_fileset import Fileset, require
from receive_sealed_boot import check_digest, new_output, single_file
import qemu_trace as trace

MIB = 1 << 20
KERNEL = 'com.apple.kernel'
PHYS = 0xc1004000
WINDOW = 6 << 30
RESERVE = max(WINDOW // 64, 32*MIB)
DRAM_BASE = 0xc0000000
DRAM_END = DRAM_BASE + (7 << 30)
VIRT_BASE = 0x40000000   # QEMU virt RAM, unrelated to the kernel virtual address.
PROBE = 0x40200000
INPUTS = (
    ('PackedRAMDisk', 'scratch-data.img', 224*MIB),
    ('TrustCache', 'kernel.macho.trustcache', 16*MIB),
    ('GpuAddon', 'kernel.macho.gpuaddon', 64*MIB),
)
# UniXNU/UniXNU ccd2dc1b4e25d518e007812f39ce375164c8cebe, BSD-2-Clause-Patent.
PROBE_PINS = {
    'entry.S': '52df20763edfda536344e4b31869fcde666ffbd6552865d2d8b2089cbc42de78',
    'link.ld': '76b9b4ec804ec01c78751fbfc6c008a27cbd648769757a8635a9c4a34a866f68',
}


def align(address):
    return (address + 0x3fff) & ~0x3fff


def pinned(path, limit, sha):
    data = wb.read_file(single_file(path, limit), limit)
    check_digest(data, sha, path.name)
    return data


def verified_files(boot, fat_dir, sha256, scratch):
    """Stage only the five fixed payload names in a private, new directory."""
    if not re.fullmatch('[0-9a-fA-F]{64}', sha256):
        raise ValueError('supply the independently verified SHA-256 of boot.img or receipt.json')
    if boot is not None:
        raw = wb.decode(wb.ramdisk(pinned(boot, 192*MIB, sha256)), dagu=True)
        report = wb.check_fat(raw, scratch=scratch)
        fat_dir = scratch
    else:
        report = json.loads(pinned(fat_dir / 'receipt.json', 65536, sha256))
    required = {'payload_bytes', 'payload_sha256', 'kernel_args'}
    required.update(key + '_sha256' for key in wb.PAYLOADS.values())
    require(isinstance(report, dict) and required <= report.keys() and
            report['payload_bytes'] == 224*MIB and isinstance(report['kernel_args'], str) and
            all(isinstance(report[k], str) and re.fullmatch('[0-9a-f]{64}', report[k])
                for k in required if k.endswith('_sha256')), 'invalid readback receipt')
    if fat_dir != scratch:
        limits = {'kernel.macho': 256*MIB, 'kernel.macho.adt': 16*MIB}
        limits.update({name: limit for _, name, limit in INPUTS})
        for name, limit in limits.items():
            data = pinned(fat_dir / name, limit, report[wb.PAYLOADS[name] + '_sha256'])
            with (scratch / name).open('xb') as out:
                require(out.write(data) == len(data), 'short payload copy')
    return report


def layout(kernel):
    """Load commands, not symbol guesses, select the entry and segment boundaries."""
    def thread(offset, kinds):
        entries = []
        for cmd, pos, size in kernel._commands(offset, kinds):
            if cmd == 5:
                require(size == 16+68*4 and struct.unpack_from('<II', kernel.blob, pos+8) == (6, 68),
                        'expected ARM_THREAD_STATE64')
                entries.append(struct.unpack_from('<Q', kernel.blob, pos+16+32*8)[0])
        require(len(entries) == 1 and kernel.executable(entries[0]), 'invalid LC_UNIXTHREAD')
        return entries[0]

    pc = thread(0, (12,))
    require(pc == thread(kernel.entries[KERNEL][1], (2,)), 'inner/outer entry mismatch')
    require(kernel.base <= (1 << 64)-WINDOW and kernel.base % (32*MIB) == PHYS % (32*MIB),
            'wrong DarwinBoot base or alignment')
    records = []
    for cmd, pos, size in kernel._commands(0, (12,)):
        if cmd != 0x19:
            continue
        require(size >= 72 and struct.unpack_from('<I', kernel.blob, pos+64)[0] <= (size-72)//80,
                'invalid section count')
        va, length, off, count = struct.unpack_from('<4Q', kernel.blob, pos+24)
        if not length and not count:
            continue
        start = va - kernel.base
        require(0 <= start and 0 < length <= 254*MIB-start and count <= length and
                off + count <= len(kernel.blob), 'invalid kernel segment')
        records.append((start, length, off, count))
    records.sort()
    require(0 < len(records) <= 64 and records[0][0] == 0, 'invalid kernel layout')
    end = 0
    for start, length, _, _ in records:
        require(start >= end, 'overlapping kernel segments')
        end = start + length
    return records, PHYS + pc - kernel.base, align(PHYS+end)


def place(tree, tag, addr, count):
    """Fill just the one empty 16-byte DarwinBoot loader slot in the ADT copy."""
    prefix = struct.pack('<32sI', tag.encode('ascii'), 16)
    require(tree.count(prefix) == 1 and prefix+bytes(16) in tree, 'missing, ambiguous or used ADT slot')
    struct.pack_into('<QQ', tree, tree.index(prefix)+len(prefix), addr, count)


def boot_args(va, top, tree_addr, tree_size, command_line):
    line = command_line.encode('ascii')
    require(0 < len(line) <= 1000 and b'\0' not in line and command_line == ' '.join(command_line.split()),
            'invalid command line')
    require(PHYS < tree_addr < tree_addr+tree_size <= top and top+RESERVE <= PHYS+WINDOW,
            'invalid tree or insufficient head reserve')
    buf = bytearray(0x480)
    struct.pack_into('<HHI10Q', buf, 0, 2, 2, 0, va, PHYS, WINDOW, top,
                     0x9c000000, 1, 6400, 1600, 2560, 32)
    struct.pack_into('<QI', buf, 0x60, va + tree_addr - PHYS, tree_size)
    buf[0x6c:0x6c+len(line)] = line
    # This virt machine has a contiguous window. No real final EFI map is assumed.
    struct.pack_into('<Q', buf, 0x478, WINDOW)
    return bytes(buf)


def stage(scratch, report):
    import check_handoff
    import macos27_root
    import macos27_runtime
    from unixnu.util import Error

    line = report['kernel_args']
    require('dagu-usb-root=1' in line.split(), 'expected the USB-RAM profile')
    with contextlib.redirect_stdout(sys.stderr):
        try:
            owners = wb.check_runtime(scratch, line, check_handoff, macos27_runtime)
        except Error as error:
            raise ValueError(str(error)) from error
    kernel = Fileset(scratch / 'kernel.macho')
    check_digest(kernel.blob, report['payload_kernel_sha256'], 'kernel.macho')
    try:
        wb.check_seed(scratch / 'scratch-data.img', kernel, FRAMEWORK, check_handoff.runtime, macos27_root)
    except Error as error:
        raise ValueError(str(error)) from error
    segments, entry, args = layout(kernel)
    symbols = kernel.symbols(KERNEL)
    require(symbols['__start'] - kernel.base + PHYS == entry and
            kernel.executable(symbols['_start_first_cpu']) and symbols['__start'] != symbols['_start_first_cpu'],
            'entry symbol disagreement')
    pcs = {entry: '__start', symbols['_start_first_cpu'] - kernel.base + PHYS: '_start_first_cpu'}
    for name in trace.MILESTONES:
        require(kernel.executable(symbols[name]) and symbols[name] not in pcs,
                f'missing or ambiguous trace point {name}')
        pcs[symbols[name]] = name

    tree = bytearray(wb.read_file(scratch / 'kernel.macho.adt', 16*MIB))
    tree_addr = args + 0x4000
    top = align(tree_addr+len(tree))
    assets = []
    for tag, name, limit in INPUTS:
        data = wb.read_file(scratch / name, limit)
        place(tree, tag, top, len(data))
        assets.append((top, data))
        top = align(top+len(data))
    header = boot_args(kernel.base, top, tree_addr, len(tree), line)
    guest = bytearray(top-PHYS)
    for start, _, off, count in segments:
        guest[start:start+count] = kernel.blob[off:off+count]
    for address, data in [(args, header), (tree_addr, tree), *assets]:
        guest[address-PHYS:address-PHYS+len(data)] = data
    with (scratch / 'guest.bin').open('xb') as fp:
        require(fp.write(guest) == len(guest), 'short guest write')
    metadata = dict(guest_sha256=hashlib.sha256(guest).hexdigest(), kernel_pa=hex(PHYS),
                    entry_pa=hex(entry), args_pa=hex(args), args_va=hex(args-PHYS+kernel.base),
                    adt_pa=hex(tree_addr), top_of_kernel_data=hex(top), reserve_bytes=RESERVE,
                    head_bytes=hex(top-PHYS+RESERVE), head_end=hex(top+RESERVE),
                    command_line_bytes=len(line), simulated_exclusions=0, final_efi_map_known=False,
                    signed_runtime_owners=owners, data_seed_matches=True)
    return entry, args, pcs, trace.Symbols(kernel, symbols), metadata


def memory(ram_mib):
    require(ram_mib in trace.RAM_MIB, 'unexpected QEMU RAM size')
    end = VIRT_BASE + ram_mib*MIB
    require(VIRT_BASE <= PROBE < PHYS and DRAM_BASE <= PHYS and PHYS+WINDOW <= min(end, DRAM_END),
            'XNU window outside guest RAM or declared DRAM')
    return dict(qemu_ram_mib=ram_mib, qemu_range=[hex(VIRT_BASE), hex(end)],
                adt_range=[hex(DRAM_BASE), hex(DRAM_END)], adt_tail_outside_qemu=max(0, DRAM_END-end),
                xnu_range=[hex(PHYS), hex(PHYS+WINDOW)], offset_in_32_mib=hex(PHYS % (32*MIB)))


def local_tool(path, name, version, env, cwd):
    tool, _ = wb.file_info(path, 1 << 30)
    require(tool.name.lower() in {name, name+'.exe'}, f'expected a local {name} executable')
    argv = [tool, 'version' if name == 'zig' else '--version']
    output = subprocess.check_output(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                     timeout=10, creationflags=trace.CREATE_FLAGS)
    require(re.match(version, output), f'unexpected {name} version')
    return tool


def build_probe(scratch, env, zig, args, entry):
    for name, pin in PROBE_PINS.items():
        data = wb.read_file(FRAMEWORK / 'scripts/qemu-entry' / name, 65536).replace(b'\r\n', b'\n')
        check_digest(data, pin, name)
        if name == 'link.ld':
            require(data.count(b'0x40080000') == 1, 'unexpected linker base')
            data = data.replace(b'0x40080000', hex(PROBE).encode('ascii'))
        (scratch / name).write_bytes(data)
    for command in (
        [zig, 'clang', '-target', 'aarch64-none-elf', f'-DBOOT_ARGS_PA={args:#x}',
         f'-DKERNEL_ENTRY_PA={entry:#x}', '-c', 'entry.S', '-o', 'entry.o'],
        [zig, 'ld.lld', '--oformat', 'binary', '-T', 'link.ld', 'entry.o', '-o', 'entry.bin'],
    ):
        subprocess.run(command, cwd=scratch, env=env, stdin=subprocess.DEVNULL,
                       check=True, timeout=45, creationflags=trace.CREATE_FLAGS)
    probe = wb.read_file(scratch / 'entry.bin', 65536)
    require(len(probe) == 4352 and struct.unpack_from('<QQ', probe, len(probe)-16) == (args, entry),
            'probe address literal mismatch')
    return hashlib.sha256(probe).hexdigest()


def run(options):
    # Validate all directory components before creating any temporary guest files.
    parent = new_output(options.scratch / 'cpu-diagnostic-parent-check').parent
    require(not parent.is_relative_to(DEVICE) and not parent.is_relative_to(FRAMEWORK),
            'use scratch space outside the source repositories')
    with tempfile.TemporaryDirectory(dir=parent, prefix='qemu-dagu-') as tmp:
        scratch = Path(tmp)
        env = dict(os.environ, TMP=tmp, TEMP=tmp, TMPDIR=tmp, ZIG_LOCAL_CACHE_DIR=str(scratch/'local'),
                   ZIG_GLOBAL_CACHE_DIR=str(scratch/'global'))
        qemu = local_tool(options.qemu, 'qemu-system-aarch64', rb'QEMU emulator version 11\.2\.0\s', env, scratch)
        zig = local_tool(options.zig, 'zig', rb'0\.15\.2\s', env, scratch)
        report = verified_files(options.boot, options.fat_dir, options.sha256, scratch)
        entry, args, pcs, symbols, layout_info = stage(scratch, report)
        layout_info['entry_sha256'] = build_probe(scratch, env, zig, args, entry)
        memory_info = memory(options.ram_mib)
        if options.platform_compare:
            import virt_platform
            return virt_platform.compare(qemu, scratch, env, pcs, symbols.kernel,
                                         layout_info, memory_info, options.timeout)
        observations = []
        for cpu in trace.CPUS:
            cmd = trace.command(qemu, cpu, options.ram_mib, pcs)
            parser = trace.Trace(pcs, args, int(layout_info['args_va'], 16))
            stop, size = trace.capture(cmd, scratch, env, parser, options.timeout)
            observation = parser.result(cpu, stop, symbols, size)
            observations.append(observation)
            print(f'{cpu} {stop} ({size} bytes)', file=sys.stderr, flush=True)
    return dict(qemu='11.2.0', zig='0.15.2', hardware_tested=False, macos_boot_confirmed=False,
                memory=memory_info, layout=layout_info, observations=observations,
                reproduced=all(o['matched_sixth_trace'] for o in observations))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument('--boot', type=Path, help='authenticated local dagu USB-RAM boot.img')
    source.add_argument('--fat-dir', type=Path, help='local verified payload files and receipt.json')
    cli.add_argument('--sha256', required=True, help='independent digest of boot.img or receipt.json')
    cli.add_argument('--qemu', required=True, type=Path)
    cli.add_argument('--zig', required=True, type=Path)
    cli.add_argument('--scratch', required=True, type=Path, help='existing private directory outside repositories')
    cli.add_argument('--ram-mib', type=int, choices=trace.RAM_MIB, default=8320)
    cli.add_argument('--timeout', type=int, default=35, help='per CPU, 1..60 seconds')
    cli.add_argument('--platform-compare', action='store_true',
                     help='compare the original and virtual platform using fixed A710 controls at 9216 MiB')
    opts = cli.parse_args()
    if not 1 <= opts.timeout <= 60:
        cli.error('--timeout must be 1..60')
    if opts.platform_compare and opts.ram_mib != 9216:
        cli.error('--platform-compare requires --ram-mib 9216')
    try:
        result = run(opts)
    except (ValueError, OSError, KeyError, ImportError, struct.error, subprocess.SubprocessError) as error:
        cli.exit(1, f'diagnostic failed: {error}\n')
    print(json.dumps(result, indent=2))
    if opts.platform_compare:
        return 0 if result['platform_difference_observed'] else 3
    return 0 if result['reproduced'] else 3


if __name__ == '__main__':
    sys.exit(main())
