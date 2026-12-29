#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Exercise the pinned UniXNU menu and diagnostic with QEMU virt, offline."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import uuid

import pack
from build import inspect_efi
import read_report
from experiments.early_blockio import _files
from experiments.verify_loader_handoff_trace import boot_fd, fv_from_fd
import ram_firmware

require = pack.require
MIB = pack.boot.MIB
QEMU = 'abdf15e01074df2509a12b96e57f09e40c649f21bba9a8cb77b89b1412c0ebc6'
BIOS = '67b319d14dc0d20333950b22df5732c8f1a5d39de22208783341be2f9052d3c0'
APP = '3234d94d41ecb697511221b82b54d6bfbebb22cf73818c160fc055002626eb02'
IMAGE = '071c0e82dd67353b6838a906b9ac64313b210536aceab8e4fac95fee2b829891'
MENU = 'cb7f4d08f6325004caedf34bb0565186f0f14d9b3fa41d3cff913f53bf4aaa88'
FONT = '69c5ee38b8ac1a38297533e24389540ab05300aedfce5dca46bdba3004c2524c'
MENU_FRAME = 'fec7b8f7cdddcfa7f4713caf899385b9ad6d72cc74ed30b2ea225b83bae1186f'
CASES = {'cortex-a55': (9216, '412FD050', 'NO'), 'max': (6144, '000F0510', 'YES')}
DISKS = ('fallback.img', 'probe.img')
CLEAR = b'\x1b[2J\x1b[001;001H'
START = (
    b'UNIXNU: UniXNU 0.1.0 starting as application, firmware EDK II rev 0x10000\r\n'
    b'UNIXNU: config: loaded \\EFI\\UniXNU\\unixnu.toml\r\n'
    b'UNIXNU: config: 1 entries, 0 drivers, 0 dt patches, 0 acpi tables, 0 slices, 0 kits loaded, 0 skipped\r\n'
    b'UNIXNU: ui: graphics 1280x800, scale 1, landscape layout, default theme\r\n'
)
SHOWN = b"UNIXNU: menu: shown 1 entries, default 0 'probe', timeout 2000 ms, input yes, rotate 0 ms\r\n"
BOOT = (b'UNIXNU: menu: timeout, booting default 0\r\n'
        b"UNIXNU: boot: entry 'probe' (dagu read-only EFI probe)\r\n"
        b'UNIXNU: boot: starting \\EFI\\UniXNU\\PROBE.EFI\r\n')
RETURN = (b'UNIXNU: boot: \\EFI\\UniXNU\\PROBE.EFI returned Success\r\n'
          b'UNIXNU: menu: entry 0 returned Success\r\n')
AGAIN = SHOWN.replace(b'2000 ms', b'-1 ms')
MARKERS = (SHOWN, b'READING CPU IDS\r\n', b' / MENU IN 45 S\r\n', RETURN, AGAIN)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path, limit, expected):
    data = pack.boot.read_file(pack.single_file(path, limit), limit)
    pack.check_digest(data, expected, 'pinned input')
    return data


def extract_menu(firmware):
    ident = uuid.UUID(ram_firmware.NEEDED['UniXNU']).bytes_le
    files = [(kind, data) for guid, kind, data in _files(fv_from_fd(boot_fd(firmware))) if guid == ident]
    require(len(files) == 1 and files[0][0] == 9, 'expected one UniXNU application')
    data = files[0][1]
    images = []
    pos = 0
    while pos < len(data):
        n = int.from_bytes(data[pos:pos+3], 'little')
        require(4 <= n <= len(data)-pos, 'bad menu FFS section')
        if data[pos+3] == 0x10:
            images.append(bytes(data[pos+4:pos+n]))
        pos = (pos + n + 3) & ~3
    require(len(images) == 1 and digest(images[0]) == MENU, 'unexpected menu PE')
    return images[0]


def check_serial(raw, cpu):
    """Only discard the EDK2 preamble. Demand the two exact clear-screen boundaries."""
    prefix, _, log = raw.partition(b'UNIXNU:')
    require(b'DAGU 07' not in prefix and b'CRC32' not in prefix, 'unexpected previous page')
    launch = START + SHOWN + BOOT + CLEAR
    log = b'UNIXNU:' + log
    require(log.startswith(launch) and log.endswith(RETURN + AGAIN), 'menu launch or return mismatch')
    pages = log[len(launch):-len(RETURN + AGAIN)].split(CLEAR)
    require(len(pages) == 2 and all(p.endswith(b'\r\n') for p in pages), 'missing or extra page')
    rows = pages[1][:-2].split(b'\r\n')
    require(len(rows) == 20 and all(r and all(32 <= c <= 126 for c in r) for r in rows),
            'expected a complete printable 20-line report')
    early = rows[:8]
    early[3] = b'ISAR2 PENDING'
    early[5] = b'READING CPU IDS'
    require(pages[0] == b'\r\n'.join(early) + b'\r\n', 'bad preliminary page')
    report = read_report.parse(pages[1].decode('ascii'))
    ram, midr, auth = CASES[cpu]
    require(report['el'] == 1 and report['counter_hz'] == 19200000 and report['midr'] == midr
            and report['address'] == report['generic'] == auth
            and report['page4k'] == report['page16k'] == 'YES', 'unexpected virtual CPU')
    mem = report['memory']
    end = (1024 + ram) * MIB - 8192
    usable = min(read_report.WIN_KIB, (end - read_report.BASE) // 1024)
    require(mem['high_range'] == ['0x100000000', hex(end)] and mem['high_kib'] == (ram-3072)*1024-8
            and mem['v6_head_free'] and mem['best_start'] == hex(read_report.BASE)
            and mem['v6_usable_kib'] == mem['v6_after_exclusions_kib'] == mem['best_usable_kib'] == usable
            and mem['v6_slots'] == int(usable < read_report.WIN_KIB), 'unexpected virtual RAM map')
    return rows, report


def check_frame(frame, rows, font):
    """Reconstruct the 1280x800 GOP image independently using the embedded 8x19 font."""
    bg, white = bytes((10, 19, 30)), bytes((231, 245, 249))
    aqua, gold = bytes((93, 235, 218)), bytes((255, 205, 82))
    header = b'P6\n1280 800\n255\n'
    pixels = bytearray(bg * (1280 * 800))
    left = (1280 - max(map(len, rows)) * 16) // 2
    for i, row in enumerate(rows):
        ink = gold if i == 5 else aqua if i in (0, 8, 19) else white
        for line in range(19):
            mask = [font[(char - 32) * 19 + line] for char in row]
            span = b''.join((ink if bits & (128 >> x) else bg) * 2 for bits in mask for x in range(8))
            for dy in range(2):
                y = 20 + 38*i + line*2 + dy
                index = (y*1280 + left)*3
                pixels[index:index+len(span)] = span
    require(frame == header + pixels, 'GOP framebuffer differs from serial report')


def timing(stamps):
    require(len(stamps) == len(MARKERS), 'missing timed event')
    menu, early, hold, redraw = (b-a for a, b in zip(stamps, stamps[1:]))
    require(1.5 <= menu <= 10 and 1.5 <= early <= 10 and 43 <= hold <= 55 and 0 <= redraw <= 5,
            'unexpected menu, early page, snapshot or redraw timing')
    return dict(menu_s=round(menu, 3), early_s=round(early, 3),
                hold_s=round(hold, 3), redraw_s=round(redraw, 3))


def qmp(process, command=None, **args):
    if command:
        request = dict(execute=command, arguments=args, id=command)
        process.stdin.write(json.dumps(request).encode('ascii') + b'\n')
        process.stdin.flush()
    for _ in range(16):
        line = process.stdout.readline(65537)
        require(len(line) <= 65536 and line.endswith(b'\n'), 'QMP stream closed or oversized')
        reply = json.loads(line)
        if not command:
            require('QMP' in reply, 'no QMP greeting')
            return reply['QMP']['version']['qemu']
        if 'event' not in reply:
            require(reply.get('id') == command and 'return' in reply, 'QMP failure: ' + command)
            return reply['return']
    raise ValueError('too many QMP events')


def observe(p, tmp, cpu, font):
    version = qmp(p)
    qmp(p, 'qmp_capabilities')
    disks = qmp(p, 'query-block')
    require(len(disks) == 2 and {d['device'] for d in disks} == {'d0', 'd1'}
            and all(d['inserted']['ro'] and d['inserted']['drv'] == 'raw' for d in disks),
            'expected two read-only raw disks')
    start = time.monotonic()
    stamps = []
    serial = tmp / 'serial.log'
    frame = None
    previous = b''
    while len(stamps) < len(MARKERS):
        require(p.poll() is None, 'VM exited early')
        now = time.monotonic()
        require(now - start < (35 if len(stamps) < 3 else 95), 'VM timed out')
        with serial.open('rb') as stream:
            raw = stream.read(MIB + 1)
        require(len(raw) <= MIB and raw.startswith(previous), 'serial overflow or truncation')
        previous = raw
        while len(stamps) < len(MARKERS) and MARKERS[len(stamps)] in raw:
            stamps.append(now)
        if len(stamps) == 3 and not frame and now - stamps[2] >= 1:
            qmp(p, 'screendump', filename='probe.ppm', format='ppm')
            frame = pack.boot.read_file(tmp / 'probe.ppm', 4*MIB)
        time.sleep(0.1)
    durations = timing(stamps)
    # Also require the visible menu with the returned-success footer, not only a log line.
    time.sleep(0.5)
    qmp(p, 'screendump', filename='returned.ppm', format='ppm')
    read(tmp / 'returned.ppm', 4*MIB, MENU_FRAME)
    qmp(p, 'quit')
    require(p.wait(timeout=5) == 0, 'unclean VM exit')
    final = pack.boot.read_file(serial, MIB)
    require(final.startswith(previous), 'serial changed at exit')
    rows, report = check_serial(final, cpu)
    check_frame(frame, rows, font)
    return dict(cpu=cpu, ram_mib=CASES[cpu][0], qemu=version, **durations, menu_returned=True,
                frame_sha256=digest(frame), menu_frame_sha256=MENU_FRAME,
                report_sha256=digest(b'\n'.join(rows)+b'\n'), report=report)


def run_case(qemu, bios, disks, cpu, font, tmp):
    # The pinned Windows QEMU does not resolve a non-ASCII -bios path.
    # Only hand it the checked copy in our private working directory.
    (tmp / 'edk2.fd').write_bytes(bios)
    args = [qemu, '-no-user-config', '-nodefaults', '-display', 'none', '-monitor', 'none',
            '-qmp', 'stdio', '-machine', 'virt,gic-version=3,virtualization=off,secure=off',
            '-accel', 'tcg,thread=single', '-m', f'{CASES[cpu][0]}M', '-smp', '1',
            '-cpu', cpu + ',cntfrq=19200000', '-serial', 'file:serial.log', '-nic', 'none',
            '-bios', 'edk2.fd', '-no-reboot', '-device', 'virtio-gpu-pci']
    for ix, name in enumerate(DISKS):
        (tmp / name).write_bytes(disks[ix])
        args += ['-drive', f'if=none,id=d{ix},format=raw,file={name},readonly=on',
                 '-device', f'virtio-blk-pci,drive=d{ix},bootindex={ix+1}']
    with subprocess.Popen(args, cwd=tmp, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as p:
        watchdog = threading.Timer(105, p.kill)
        watchdog.start()
        try:
            result = observe(p, tmp, cpu, font)
        finally:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=5)
            watchdog.cancel()
            watchdog.join()
    read(tmp / 'edk2.fd', 64*MIB, BIOS)
    for name, data in zip(DISKS, disks):
        read(tmp / name, pack.FAT_SIZE, digest(data))
    return result


def run(qemu, bios, firmware_only, efi, boot):
    qemu = pack.single_file(qemu, 64*MIB)
    read(qemu, 64*MIB, QEMU)
    bios = read(bios, 64*MIB, BIOS)
    firmware = read(firmware_only, 8*MIB + pack.boot.PAGE, pack.FIRMWARE_SHA256)
    app = read(efi, pack.EFI_LIMIT, APP)
    inspect_efi(app)
    font = app[0x2000:0x2000+95*19]
    pack.check_digest(font, FONT, 'embedded font')
    image, receipt = pack.build(firmware, app, APP, existing=read(boot, 16*MIB, IMAGE))
    menu = extract_menu(firmware)
    fallback = pack.pack_fat(menu, standalone=True)
    pack._verify_fat(fallback, menu, standalone=True)
    disks = fallback, pack.boot.decode(pack.boot.ramdisk(image))
    results = []
    for cpu in CASES:
        with tempfile.TemporaryDirectory(prefix='dagu-vm-') as tmp:
            results.append(run_case(qemu, bios, disks, cpu, font, Path(tmp)))
    return dict(boot_sha256=receipt['boot_sha256'], menu_pe_sha256=MENU, disk_sha256=list(map(digest, disks)),
                hardware_tested=False, xnu_started=False, cases=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('qemu', 'bios', 'firmware-only', 'efi', 'boot'):
        parser.add_argument('--' + name, type=Path, required=True)
    try:
        print(json.dumps(run(**vars(parser.parse_args())), indent=2))
    except ValueError as error:
        parser.exit(1, f'FAIL: {error}\n')
    except (OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f'FAIL: {type(error).__name__}\n')


if __name__ == '__main__':
    main()
