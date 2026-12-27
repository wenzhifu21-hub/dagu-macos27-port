#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Validate a dagu boot and SHNGROOT pair. No serial port opens by default.

Use --serve with --port COMn or --wait-device only on a trusted direct USB
connection. The USB peer can read the entire signed root file. A USB VID/PID
identifies a device type, not its owner. No other file is available to the peer.
Requires the same sources and OpenSSL 3 as windows_boot.py --root-dir. Only
live service needs Windows and pyserial. Ctrl+C stops service without retry.
"""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import time
import zlib

import windows_boot as boot

require = boot.require
ROOT_BYTES = 17603493888
PAGE = 4096
MAX_PAGES = 32
HELLO = b'DAGUHI01'
REQUEST = struct.Struct('<8sIIQ')
READ = b'DAGURD01'
DEVICE = (0x05ac, 0x8600)
VOLUMES = ('OS', 'SystemOS', 'App')
# The tablet allows 120 s for the handshake and 15 s for an individual read.
# Only the first request has a host deadline. A mounted root can idle indefinitely.
FIRST_REQUEST_TIMEOUT = 135


def readonly_opener(path, flags):
    """On Windows deny concurrent writes and deletions from verification through disconnect."""
    if os.name != 'nt':  # offline checks only
        return os.open(path, flags | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    import ctypes
    from ctypes import wintypes as wt
    import msvcrt

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
    create.restype = wt.HANDLE
    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT
    handle = create(path, 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == wt.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(wt.HANDLE(handle))
        raise


def hold(stack, path, limit):
    path, info = boot.file_info(path, limit)
    require(info.st_nlink == 1, 'linked input refused')
    stream = stack.enter_context(open(path, 'rb', buffering=0, opener=readonly_opener))
    opened = os.fstat(stream.fileno())
    require(stat.S_ISREG(opened.st_mode) and os.path.samestat(info, opened)
            and info.st_size == opened.st_size and opened.st_nlink == 1, 'input changed while opening')
    return path, stream, opened.st_size


@contextmanager
def verified_pair(boot_path, boot_sha256, root_dir, root_sha256=None):
    require(re.fullmatch('[0-9a-fA-F]{64}', boot_sha256), 'provide the trusted plaintext boot SHA-256')
    require(root_sha256 is None or re.fullmatch('[0-9a-fA-F]{64}', root_sha256), 'bad root SHA-256')
    with ExitStack() as stack:
        boot_path, source, _ = hold(stack, boot_path, 192 * boot.MIB)
        require(hashlib.file_digest(source, 'sha256').hexdigest() == boot_sha256.lower(),
                'plaintext boot SHA-256 mismatch')
        path, image, size = hold(stack, root_dir / 'unixnu-root.img', ROOT_BYTES)
        require(size == ROOT_BYTES, 'expected the full 26C5035r SHNGROOT file')
        hold(stack, path.parent / 'owner-public.pem', 4096)
        hold(stack, path.parent / 'root-report.json', boot.MIB)
        result = boot.verify(boot_path, root_dir=path.parent)
        require(result['pair_checked'] and result['input_sha256'] == boot_sha256.lower(),
                'boot and root pairing failed')
        switches = [arg for arg in result['kernel_args'].split() if arg.partition('=')[0] == 'dagu-usb-root']
        require(switches == ['dagu-usb-root=1'], 'boot requires exactly one dagu-usb-root=1')
        # Hash the retained descriptor itself, independently of the paths used by verify().
        actual = hashlib.file_digest(image, 'sha256').hexdigest()
        require(actual == result['root_sha256'] and (root_sha256 is None or actual == root_sha256.lower()),
                'root SHA-256 mismatch')
        image.seek(0)
        yield image, dict(boot_sha256=result['input_sha256'], root_sha256=actual, image_bytes=size,
                          pair_checked=True, read_only=True, hardware_tested=False)


def com_name(name):
    require(isinstance(name, str) and re.fullmatch('COM[1-9][0-9]*', name, re.ASCII | re.IGNORECASE),
            'expected a local COM number')
    return name.upper()


def wait_for_device(comports, wait_seconds=300):
    deadline = time.monotonic() + wait_seconds
    while True:
        require(time.monotonic() < deadline, 'USB enumeration timed out')
        matches = [p for p in comports() if (p.vid, p.pid) == DEVICE]
        require(len(matches) <= 1, 'multiple 05ac:8600 ports, choose one explicitly')
        # Windows may publish the USB interface before PortName is assigned.
        if matches and matches[0].device:
            return com_name(matches[0].device)
        time.sleep(0.25)


def open_port(port):
    require(sys.platform == 'win32', 'live service requires Windows')
    import serial
    if port is None:
        from serial.tools.list_ports import comports
        port = wait_for_device(comports)
        time.sleep(0.5)
        # Reject a COM number reused by a different device after enumeration.
        require([com_name(p.device) for p in comports() if (p.vid, p.pid) == DEVICE] == [port],
                'USB port changed before open')
    return serial.Serial(port=com_name(port), baudrate=115200, bytesize=serial.EIGHTBITS,
                         parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE,
                         xonxoff=False, rtscts=False, dsrdtr=False,
                         timeout=FIRST_REQUEST_TIMEOUT, write_timeout=30)


def read_request(channel, *, first=False):
    data = bytearray()
    deadline = time.monotonic() + FIRST_REQUEST_TIMEOUT if first else None
    while len(data) < REQUEST.size:
        chunk = channel.read(REQUEST.size - len(data))
        if first:
            remaining = deadline - time.monotonic()
            require(chunk and remaining > 0, 'first USB root request timed out or disconnected '
                    f'({len(data) + len(chunk)}/{REQUEST.size} bytes)')
        elif not chunk and not data:
            return None
        require(chunk and len(chunk) <= REQUEST.size - len(data), 'truncated or oversized request')
        data.extend(chunk)
        if first and hasattr(channel, 'timeout'):
            # pyserial applies the timeout per read. Fragments share one budget.
            # The offline C++ pipe has no timeout property.
            channel.timeout = remaining if len(data) < REQUEST.size else None
    return bytes(data)


def root_extents(image):
    """Return page ranges from an already authenticated SHNGROOT v2 image."""
    image.seek(0)
    header = image.read(PAGE)
    require(len(header) == PAGE and struct.unpack_from('<8sIIQ', header) == (b'SHNGROOT', 2, 6, ROOT_BYTES)
            and hashlib.sha256(header[:-32]).digest() == header[-32:], 'invalid root header')
    cursor = boot.MIB
    ranges = {}
    for i, name in enumerate(VOLUMES + tuple(n + '.vroot' for n in VOLUMES)):
        label, offset, size = struct.unpack_from('<32sQQ', header, 24 + i * 128)
        require(label == name.encode().ljust(32, b'\0') and offset == cursor and
                0 < size <= ROOT_BYTES - offset, 'invalid root extent')
        if i >= 3:
            require(size >= 544, 'truncated signed manifest')
        ranges[name] = (offset // PAGE, (size + PAGE - 1) // PAGE)
        cursor += (size + boot.MIB - 1) & -boot.MIB
    require(cursor == ROOT_BYTES, 'unexpected image length')
    return ranges


def milestones(extents):
    """Only log the first completed transfer per region, never any payload."""
    pending = {'directory': (0, 1), **extents}
    started = time.monotonic()

    def observe(sequence, page, count):
        for name, (first, pages) in list(pending.items()):
            if page < first + pages and first < page + count:
                del pending[name]
                elapsed = time.monotonic() - started
                print(f'USB +{elapsed:.3f}s: first response for {name}, request {sequence}',
                      file=sys.stderr, flush=True)
    return observe


def exchange(channel, image, observe=None):
    """One hello, then exactly one binary write per valid read. No command parser or resync."""
    channel.reset_input_buffer()
    channel.reset_output_buffer()
    require(channel.write(HELLO) == len(HELLO), 'incomplete handshake')
    if observe:
        print('USB host wrote the complete handshake. Waiting for the first read.', file=sys.stderr, flush=True)
    expected, requests, sent = 1, 0, 0
    next_progress = 256 * boot.MIB
    while (header := read_request(channel, first=requests == 0)) is not None:
        command, sequence, count, page = REQUEST.unpack(header)
        require(command == READ and sequence == expected, 'invalid read opcode or sequence')
        require(1 <= count <= MAX_PAGES and page + count <= ROOT_BYTES // PAGE,
                'invalid read count or extent')
        if observe and requests == 0:
            print(f'USB first valid read: request {sequence}, page {page}, count {count}',
                  file=sys.stderr, flush=True)
        start, size = page * PAGE, count * PAGE
        require(image.seek(start) == start, 'root seek failed')
        payload = image.read(size)
        require(len(payload) == size, 'short root read')
        response = header + payload
        require(channel.write(response) == len(response), 'short serial write')
        if observe:
            observe(sequence, page, count)
        expected += 1  # The target closes before sequence wrap.
        requests += 1
        sent += size
        if sent >= next_progress:
            print(f'Served {sent // boot.MIB} MiB in {requests} reads', file=sys.stderr, flush=True)
            next_progress += 256 * boot.MIB
    return dict(requests=requests, data_bytes=sent)


def run(boot_path, boot_sha256, root_dir, root_sha256=None, *, serve=False, port=None, wait_device=False):
    require((port is not None) + bool(wait_device) == int(serve),
            'use --serve and exactly one of --port COMn or --wait-device')
    if port is not None:
        port = com_name(port)
    with verified_pair(boot_path, boot_sha256, root_dir, root_sha256) as (image, result):
        result['serial_opened'] = False
        if serve:
            extents = root_extents(image)
            print('Verified USB root pair. Waiting for the selected serial port.', file=sys.stderr, flush=True)
            with open_port(port) as channel:
                result['serial_opened'] = True
                print('USB serial port opened. Sending the root handshake.', file=sys.stderr, flush=True)
                result.update(exchange(channel, image, milestones(extents)))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--boot', dest='boot_path', type=Path, required=True, help='local plaintext boot.img')
    parser.add_argument('--boot-sha256', required=True, help='plaintext digest from the trusted CI log')
    parser.add_argument('--root-dir', type=Path, required=True, help='verified SHNGROOT output directory')
    parser.add_argument('--root-sha256', help='additional pin from the local root recovery report')
    parser.add_argument('--serve', action='store_true', help='explicitly enable live Windows CDC service')
    ports = parser.add_mutually_exclusive_group()
    ports.add_argument('--port', help='specific trusted local COM number, e.g. COM9')
    ports.add_argument('--wait-device', action='store_true', help='wait for a unique 05ac:8600 serial port')
    args = parser.parse_args()
    try:
        result = run(**vars(args))
    except KeyboardInterrupt:
        parser.exit(130, 'Stopped.\n')
    except (OSError, ValueError, KeyError, IndexError, TypeError, ImportError, struct.error,
            zlib.error, subprocess.CalledProcessError) as error:
        parser.exit(1, f'FAIL: {error}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
