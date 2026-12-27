#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check saved dagu LUN 0 GPT files offline. No devices, mounts or writes.

--gpt-head starts at byte zero. Supply either a whole LUN image or a prefix
and --gpt-tail ending at the last byte of the LUN. A prefix alone yields a
provisional report. GPT does not identify the UFS LUN. Use a known LUN 0
backup. The Android super and userdata names are additional sanity checks.

Exit 0 requires both matching GPTs and an existing 48 GiB unixnu partition.
Exit 1 means no matching partition, 2 means missing backup GPT, 3 means
invalid input. Gaps are unallocated bytes, never free space in Android files.
This checks geometry only. It cannot certify partition contents or bootability.
"""
import argparse
import json
import os
from pathlib import Path
import runpy
import struct
import sys
import zlib

_IMAGE = Path(__file__).resolve().parents[2] / 'scripts/dagu/build-macos27-image.py'
regular_input = runpy.run_path(str(_IMAGE))['regular_input']
SECTOR = 4096
TARGET = 48 << 30
HEADER = struct.Struct('<8s4I4Q16sQ3I')
ENTRY = struct.Struct('<16s16sQQQ72s')


class Rejected(ValueError):
    """Only constant, non-identifying diagnostics may reach the console."""


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        # argparse would otherwise echo unknown arguments, including private paths.
        self.exit(3, 'Expected --gpt-head FILE [--gpt-tail FILE]\n')


def require(ok, reason):
    if not ok:
        raise Rejected(reason)


def read_at(stream, offset, length):
    require(offset >= 0, 'truncated GPT capture')
    stream.seek(offset)
    data = stream.read(length)
    require(len(data) == length, 'truncated GPT capture')
    return data


def read_gpt(stream, backup_lba=None):
    """Return comparable metadata plus the exact table, including unused slots."""
    size = os.fstat(stream.fileno()).st_size
    secondary = backup_lba is not None
    sector = read_at(stream, size - SECTOR if secondary else SECTOR, SECTOR)
    (signature, revision, length, crc, reserved, here, other, first, last,
     disk_id, table_lba, count, stride, table_crc) = HEADER.unpack_from(sector)
    require(signature == b'EFI PART' and revision == 0x10000 and reserved == 0
            and HEADER.size <= length <= 512, 'unsupported 4 KiB GPT header')
    require(zlib.crc32(sector[:16] + bytes(4) + sector[20:length]) == crc, 'GPT header CRC32 mismatch')
    # Match UfsPartitionTable::parseLunGpt, kPartitionMaxRecords and READ(10).
    require(any(disk_id) and 1 <= count <= 128 and stride == ENTRY.size, 'unsupported GPT geometry')
    end = backup_lba if secondary else other
    table_blocks = (count * stride + SECTOR - 1) // SECTOR
    require(2 + table_blocks <= first <= last < end - table_blocks and end <= 0xffffffff,
            'invalid GPT usable range')
    require(size <= (end + 1) * SECTOR, 'capture exceeds declared LUN')
    if secondary:
        require((here, other) == (end, 1) and last < table_lba <= end - table_blocks,
                'invalid backup GPT location')
        offset = size - (end + 1 - table_lba) * SECTOR
    else:
        require(here == 1 and 2 <= table_lba <= first - table_blocks, 'invalid primary GPT location')
        offset = table_lba * SECTOR
    table = read_at(stream, offset, count * stride)
    require(zlib.crc32(table) == table_crc, 'GPT entry CRC32 mismatch')
    return end, first, last, disk_id, sector[HEADER.size:length], table


def inspect_gpt(head, tail=None):
    """Return four aggregate fields. Never include file paths, labels, LBAs or IDs."""
    try:
        with regular_input(Path(head)) as stream:
            primary = read_gpt(stream)
            end, first, last, _, _, table = primary
            length = os.fstat(stream.fileno()).st_size
            if length == (end + 1) * SECTOR:
                require(tail is None, 'whole image and separate backup supplied together')
                backup = read_gpt(stream, end)
            else:
                require(length <= end * SECTOR, 'truncated backup GPT header')
                backup = None
                if tail is not None:
                    with regular_input(Path(tail)) as mirror:
                        backup = read_gpt(mirror, end)
    except Rejected:
        raise
    except (OSError, ValueError, RuntimeError, OverflowError):
        raise Rejected('expected readable local regular files') from None
    require(backup is None or backup == primary, 'primary and backup GPT disagree')

    extents, sizes, ids = [], {}, set()
    for kind, identity, start, stop, _, raw in ENTRY.iter_unpack(table):
        if not any(kind):
            continue
        require(first <= start <= stop <= last, 'partition outside usable range')
        require(any(identity) and identity not in ids, 'missing or duplicate partition ID')
        ids.add(identity)
        try:
            name = raw.decode('utf-16-le').rstrip('\0')
        except UnicodeDecodeError:
            raise Rejected('invalid partition name') from None
        require(name and '\0' not in name and name not in sizes, 'invalid or duplicate partition name')
        sizes[name] = (stop - start + 1) * SECTOR
        extents.append((start, stop))
    require('super' in sizes and 'userdata' in sizes, 'expected an Android LUN 0 capture')
    cursor, gap = first, 0
    for start, stop in sorted(extents):
        require(start >= cursor, 'overlapping partitions')
        gap = max(gap, start - cursor)
        cursor = stop + 1
    return dict(partitions=len(extents), lun0_unixnu_48gib=sizes.get('unixnu') == TARGET,
                backup_gpt_missing=backup is None, largest_gap_bytes=max(gap, last + 1 - cursor) * SECTOR)


def main(argv=None):
    parser = Arguments(prog='check_dualboot.py', description=__doc__, allow_abbrev=False,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--gpt-head', required=True, type=Path, metavar='FILE')
    parser.add_argument('--gpt-tail', type=Path, metavar='FILE')
    args = parser.parse_args(argv)
    try:
        report = inspect_gpt(args.gpt_head, args.gpt_tail)
    except Rejected as exc:
        print(f'GPT rejected ({exc})', file=sys.stderr)
        return 3
    print(json.dumps(report))
    if report['backup_gpt_missing']:
        return 2
    return 0 if report['lun0_unixnu_48gib'] else 1


if __name__ == '__main__':
    sys.exit(main())
