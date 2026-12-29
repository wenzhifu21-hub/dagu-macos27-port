"""Build dagu UEFI for the PC-backed root and check the FD inside Android boot v1.

Operates on a disposable Mu-Silicium checkout. Never opens any device or
changes the UniXNU tree. Keep EFI variables in RAM and keep the superfloppy
FAT/DiskIo stack. Exclude physical storage, GPT repair, logging to FAT, and
the mass-storage and FFU provisioning applications from the firmware volume.
"""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import lzma
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import uuid
import zlib

PKG = 'Platforms/Xiaomi/daguPkg/'
SIL = 'Silicon/Silicium/SiliciumPkg/'
CONFIG = PKG + 'Library/ConfigurationMapLib/ConfigurationMapLib.c'
RAM_DRIVER = 'Driver/UniXNURamDiskDxe/'
RAM_INF = RAM_DRIVER + 'UniXNURamDiskDxe.inf'
RAM_C = RAM_DRIVER + 'UniXNURamDiskDxe.c'
DISK = {'SdccDxe', 'UFSDxe', 'UsbMsdDxe', 'UsbMassStorageDxe', 'PartitionDxe'}
FILTERS = {
    PKG + 'Include/APRIORI.inc': DISK,
    PKG + 'Include/DXE.inc': DISK | {'DaguLogDxe'},
    'Silicon/Qualcomm/QcomPkg/Extra.fdf.inc': {'MassStorage'},
    SIL + 'Extra.fdf.inc': {'UFPLoader', 'ufpdevicefw'},
}
BLOCKED = {
    'SdccDxe': 'F10F76DB-42C1-533F-34A8-69BE24653110',
    'UFSDxe': '0D35CD8E-97EA-4F9A-96AF-0F0D89F76567',
    'UsbMsdDxe': '5AF77F10-90DF-4E7E-8325-A17EC09D5443',
    'UsbMassStorageDxe': '9FB4B4A7-42C0-4BCD-8540-9BCC6711F83E',
    'PartitionDxe': '1FA1F39E-FEFF-4AAE-BD7B-38A070A3B609',
    'DaguLogDxe': '3F8D2A61-9C47-4B15-8E63-7A2B5C4D9E08',
    'MassStorage': 'FB14ECD8-9432-48B8-A692-AE4BC19D568B',
    'UFPLoader': 'CC680C97-94CE-4C09-A377-4BED5E6E9CB9',
    'ufpdevicefw': '643D4788-63C8-40D2-BD7A-6842E66850D1',
}
NEEDED = {
    'UniXNURamDiskDxe': '75CA63AD-FBAE-4A06-92A0-F937C671251D',
    'UniXNUDxe': '29B950CF-586D-49EA-9D71-F88645CCDAF6',
    'UniXNU': '9B665204-A133-47A2-9396-9E2B370A4E25',
    'DarwinBoot': '1B64AF87-8415-4B57-9B16-680D70913B9F',
    'Fat': '961578FE-B6B7-44C3-AF35-6BC705CD2B1F',
    'DiskIoDxe': '6B38F7B4-AD98-40E9-9093-ACA2B5A253C4',
}
GUID = uuid.UUID('EE4E5898-3914-4259-9D6E-DC7BD79403CF').bytes_le
FD_SIZE = 3 << 20
DTB_SHA256 = '11debe3bfdbd6b3fde6ada8a70099736fd3795621a94eafdd225e2479b929784'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fix_chunk_cache(data):
    # A failed decoder may already have overwritten part of the previous chunk.
    # Only publish a new cache key after the entire decompression succeeds.
    start = b'  Status = mDecompress->Decompress (mDecompress, mRamBase + Offset, Length,'
    newline = b'\r\n' if b'\r\n' in data else b'\n'
    success = b'  if (!EFI_ERROR (Status)) {' + newline + b'    mCachedChunk = Index;'
    require(data.count(start) == 1 and data.count(success) == 1
            and data.count(b'mCachedChunk = MAX_UINT32;') == 1
            and data.index(start) < data.index(success),
            'unexpected UniXNURamDiskDxe chunk decoder')
    return data.replace(start, b'  mCachedChunk = MAX_UINT32;' + newline + start)


def update(name, data, *, panel=False):
    source = data.decode('utf-8')
    if name in (PKG + 'dagu.dsc', PKG + 'Include/DXE.inc'):
        # Use the same package root as DaguLogDxe, in both DSC and FDF.
        old = 'UniXNUPkg/' + RAM_INF
        require(source.count(old) == 1, 'unexpected RAM driver reference in ' + name)
        source = source.replace(old, 'daguPkg/' + RAM_INF)
        if name == PKG + 'dagu.dsc':
            return source.encode()
    if name == CONFIG:
        pattern = r'("EnableLogFsSyncInRetail",\s*)0x1(?=\s*})'
        result, n = re.subn(pattern, r'\g<1>0x0', source)
        require(n == 1, 'missing log sync setting')
        return result.encode()
    remove = FILTERS[name]
    if panel and name.startswith(PKG):
        from experiments.trace_dispatch import PARTITION_CLIENTS
        remove = remove | PARTITION_CLIENTS.keys()
    kept, dropped = [], []
    for line in source.splitlines(keepends=True):
        m = re.match(r'^\s*INF\s+\S*/([^/\s]+)\.inf\s*(?:#.*)?$', line)
        if m and m[1] in remove:
            dropped.append(m[1])
        else:
            kept.append(line)
    require(sorted(dropped) == sorted(remove), f'unexpected {name} entries: {dropped}')
    result = ''.join(kept)
    if name == PKG + 'Include/DXE.inc':
        for keep in (*NEEDED, 'EnglishDxe', 'BdsDxe', 'VariableRuntimeDxe'):
            require(result.count('/' + keep + '.inf') == 1, 'missing ' + keep)
    return result.encode()


@contextmanager
def staged(root, *, trace=False, panel_core=None, strict_ram=False):
    require(panel_core is None or trace, 'numbered trace requires --trace')
    root = root.resolve(strict=True)
    dsc = (root / (SIL + 'SiliciumPkg.dsc.inc')).read_text(encoding='utf-8')
    require(re.findall(r'^\s*\w+\.PcdEmuVariableNvModeEnable\s*\|\s*(\w+)', dsc, re.M) == ['TRUE'],
            'expected emulated EFI variables')
    plan = {}
    for name in (*FILTERS, CONFIG, PKG + 'dagu.dsc'):
        path = root / name
        require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_nlink == 1,
                'expected a regular firmware source file')
        old = path.read_bytes()
        plan[path] = old, update(name, old, panel=panel_core is not None)
    if strict_ram:
        # Keep earlier images reproducible. Verify the optional RAM probe
        # experiment against the pinned tree before touching any build input.
        from experiments.ram_manager import stage_plan
        plan.update(stage_plan(root))
    # UniXNU's assembled tree/package is a symlink to the upstream checkout.
    # Copy this standalone module into the disposable platform instead.
    package = root.parent / 'UniXNU/package/UniXNUPkg'
    inf = (package / RAM_INF).read_bytes()
    require(re.findall(rb'^\s*([^;\s]+\.c)\s*$', inf, re.M) == [b'UniXNURamDiskDxe.c']
            and NEEDED['UniXNURamDiskDxe'].encode() in inf, 'unexpected RAM driver INF')
    driver = fix_chunk_cache((package / RAM_C).read_bytes())
    if trace:
        from experiments.early_blockio import stage_apriori
        from experiments.stage_trace import trace_ram, trace_sec
        driver = trace_ram(driver)
        apriori = root / PKG / 'Include/APRIORI.inc'
        before, filtered = plan[apriori]
        plan[apriori] = before, stage_apriori(filtered)
        sec = root / SIL / 'Sec/Sec.c'
        require(sec.resolve(strict=True) == sec and sec.is_file() and sec.stat().st_nlink == 1,
                'expected regular SEC source')
        original = sec.read_bytes()
        plan[sec] = original, trace_sec(original)
        if panel_core is not None:
            from experiments import trace_dispatch as panel
            from experiments.trace_ranges import guard_ram
            driver = panel.numbered_ram(guard_ram(driver))
            plan[sec] = original, panel.numbered_sec(plan[sec][1])
            core = panel_core.resolve(strict=True)
            for rel in panel.PINS:
                src = (root if rel == panel.BDS else core) / rel
                require(src.resolve(strict=True) == src and src.is_file() and src.stat().st_nlink == 1,
                        'expected regular diagnostic source')
                before = src.read_bytes()
                plan[src] = before, panel.overlay(rel, before)
    target = root / (PKG + RAM_DRIVER)
    require(target.parent.resolve(strict=True) == target.parent and not target.exists(),
            'expected a new RAM driver directory')
    with ExitStack() as restore:
        target.mkdir()
        restore.callback(target.rmdir)
        for name, data in ((RAM_INF, inf), (RAM_C, driver)):
            path = root / (PKG + name)
            with path.open('xb') as stream:
                restore.callback(path.unlink, missing_ok=True)
                stream.write(data)
        for path, (old, new) in plan.items():
            restore.callback(path.write_bytes, old)
            path.write_bytes(new)
        yield


def check_volume(data):
    # FV_IMAGE can have a normal or extended section header and alignment pad.
    pos = data.find(b'_FVH', 40)
    require(40 <= pos <= 65576, 'missing FVMAIN')
    base = pos - 40
    size, = struct.unpack_from('<Q', data, base + 32)
    header, = struct.unpack_from('<H', data, base + 48)
    ext, = struct.unpack_from('<H', data, base + 52)
    require(56 <= header < size <= len(data)-base, 'bad FV geometry')
    fv = memoryview(data)[base:base+size]
    start = header
    if ext:
        require(ext + 20 <= size, 'bad FV extended header')
        start = max(start, ext + struct.unpack_from('<I', fv, ext+16)[0])
    cursor = (start + 7) & ~7
    names = set()
    while cursor + 24 <= size:
        h = fv[cursor:cursor+24]
        if bytes(h) == b'\xff'*24:
            break
        n = int.from_bytes(h[20:23], 'little')
        if h[19] & 1:
            n, = struct.unpack_from('<Q', fv, cursor+24)
            require(n >= 32, 'short extended FFS')
        require(24 <= n <= size-cursor, 'invalid FFS file length')
        if h[18] != 0xf0:  # FFS_PAD
            names.add(bytes(h[:16]))
        cursor += (n + 7) & ~7
    require(all(b == 0xff for b in fv[cursor:]), 'unexpected FV tail')
    for name, value in BLOCKED.items():
        require(uuid.UUID(value).bytes_le not in names, 'physical storage or logging driver present: ' + name)
    for name, value in NEEDED.items():
        require(uuid.UUID(value).bytes_le in names, 'missing RAM boot driver: ' + name)
    return len(names)


def check_fd(fd, *, trace=False, panel=False):
    require(len(fd) == FD_SIZE, 'unexpected dagu FD size')
    # The same codec GUID can also occur in SEC. Only decode GUID-defined sections.
    sections = []
    for match in re.finditer(re.escape(GUID), fd):
        i = match.start()
        if i < 4 or fd[i-1] != 2:
            continue
        start = i - 4
        size = int.from_bytes(fd[start:i-1], 'little')
        off, attrs = struct.unpack_from('<HH', fd, i+16)
        if 24 <= off < size <= len(fd)-start and attrs & 1:
            sections.append(fd[start+off:start+size])
    require(len(sections) == 1, 'expected one LZMA-guided FVMAIN')
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE, memlimit=128 << 20)
    try:
        raw = decoder.decompress(sections[0], max_length=32 << 20)
    except lzma.LZMAError as error:
        raise ValueError('bad LZMA firmware volume') from error
    require(decoder.eof and len(raw) < 32 << 20, 'incomplete or oversized FVMAIN')
    count = check_volume(raw)
    if trace:
        from experiments.early_blockio import verify_apriori
        verify_apriori(raw)
        print('PASS APRIORI: PCD before RAM before Scm and Tz', file=sys.stderr)
    if panel:
        from experiments.trace_dispatch import verify_panel
        verify_panel(raw)
        print('PASS panel: 84 DXE codes, no PILDxe or SPSSDxe', file=sys.stderr)
    digest = hashlib.sha256(fd).hexdigest()
    print(f'PASS RAM firmware: {count} files, {len(NEEDED)} required, {len(BLOCKED)} excluded, FD {digest}',
          file=sys.stderr)
    return digest


TRACE_SHIM_SHA256 = '340de4053687738ba4b99c0ee5cfd44d19738915cd88e5dea96de5df4bd3c830'


def check_boot(data, *, require_trace=False, panel=False):
    require(data[:8] == b'ANDROID!' and struct.unpack_from('<II', data, 36) == (4096, 1), 'expected boot v1')
    n, = struct.unpack_from('<I', data, 8)
    require(0 < n <= 8 << 20 and len(data) >= 4096+n, 'bad firmware transport')
    decoder = zlib.decompressobj(31)
    try:
        image = decoder.decompress(data[4096:4096+n], FD_SIZE + 1048576)
    except zlib.error as error:
        raise ValueError('bad gzip firmware transport') from error
    require(decoder.eof and FD_SIZE < len(image) < FD_SIZE + 1048576 and
            decoder.unused_data[:4] == b'\xd0\x0d\xfe\xed', 'bad BootShim, FD or DTB transport')
    trace = len(image) == FD_SIZE + 224 and hashlib.sha256(image[:224]).hexdigest() == TRACE_SHIM_SHA256
    require(trace or not (require_trace or panel), 'expected pinned diagnostic shim')
    require((trace or len(image) == FD_SIZE + 112) and image[56:60] == b'ARM\x64' and
            struct.unpack_from('<QQ', image, 8) == (0x9FC00000, len(image)), 'wrong dagu ARM64 image header')
    dtb = decoder.unused_data
    require(len(dtb) >= 40 and struct.unpack_from('>I', dtb, 4)[0] == len(dtb) and
            hashlib.sha256(dtb).hexdigest() == DTB_SHA256, 'wrong or concatenated dagu DTB')
    return check_fd(image[-FD_SIZE:], trace=trace, panel=panel)


@contextmanager
def staged_shim(root):
    from experiments.trace_shim import trace_shim
    path = root.resolve(strict=True) / 'BootShim/BootShim.S'
    require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_nlink == 1,
            'expected regular BootShim source')
    original = path.read_bytes()
    marked = trace_shim(original)
    try:
        path.write_bytes(marked)
        yield
    finally:
        path.write_bytes(original)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--build', type=Path, help='disposable uefi-dagu checkout')
    group.add_argument('--boot', type=Path)
    group.add_argument('--fd', type=Path)
    group.add_argument('--trace-pack', type=Path, help='stage diagnostic BootShim for the bootimg command')
    p.add_argument('--trace', action='store_true', help='enable or require the diagnostic profile')
    p.add_argument('--strict-ram', action='store_true',
                   help='build with checked EFI / Qualcomm memory discovery in a disposable checkout')
    p.add_argument('--panel-core', type=Path, help='Mu_Basecore tree for the numbered --trace --build profile')
    p.add_argument('--panel', action='store_true', help='require numbered trace on readback')
    args, command = p.parse_known_args()
    require(not args.strict_ram or args.build, 'use --strict-ram with --build')
    require(not args.panel_core or (args.build and args.trace), 'use --panel-core with --trace --build')
    require(not args.panel or args.boot or args.fd, 'use --panel with --boot or --fd')
    if args.trace_pack:
        require(command[:1] == ['--'] and len(command) > 1, 'supply bootimg command after --')
        with staged_shim(args.trace_pack):
            subprocess.run(command[1:], check=True)
    elif args.build:
        require(command[:1] == ['--'] and len(command) > 1, 'supply the firmware build after --')
        env = dict(os.environ, UNIXNU_FIRMWARE_DEFINES='DAGU_RAM_FIRMWARE=1')
        with staged(args.build, trace=args.trace, panel_core=args.panel_core, strict_ram=args.strict_ram):
            subprocess.run(command[1:], env=env, check=True)
        check_fd((args.build / 'Build/daguPkg/RELEASE_CLANGPDB/FV/SILICIUM_UEFI.fd').read_bytes(),
                 trace=args.trace, panel=args.panel_core is not None)
    else:
        require(not command, 'unexpected arguments')
        from windows_boot import read_file
        if args.fd:
            check_fd(read_file(args.fd, FD_SIZE), trace=args.trace or args.panel, panel=args.panel)
        else:
            check_boot(read_file(args.boot, 192 << 20), require_trace=args.trace, panel=args.panel)


if __name__ == '__main__':
    main()
