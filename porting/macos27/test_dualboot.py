#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Synthetic GPTs only. This suite never opens a device or a real backup."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_dualboot as check

BS = 4096
NEED = 12_582_912
LAST = NEED + 105
READY = [('super', 6, 55), ('userdata', 56, 105), ('unixnu', 106, LAST)]


def fixtures(parts=READY, last=LAST, *, disk=1, duplicate_id=False, count=64):
    """Build tiny prefix and suffix captures for an otherwise virtual LUN."""
    table = bytearray(128 * count)
    for i, (name, start, stop) in enumerate(parts):
        identity = (9 if duplicate_id else i + 9).to_bytes(16, 'little')
        struct.pack_into('<16s16sQQQ72s', table, 128 * i, b'type', identity, start, stop,
                         0, name.encode('utf-16-le'))
    end = last + 8
    pages = (len(table) + BS - 1) // BS

    def header(here, other, entries):
        block = bytearray(BS)
        struct.pack_into('<8s4I4Q16sQ3I', block, 0, b'EFI PART', 0x10000, 92, 0, 0, here, other,
                         6, last, disk.to_bytes(16, 'little'), entries, count, 128, zlib.crc32(table))
        struct.pack_into('<I', block, 16, zlib.crc32(block[:92]))
        return block

    padded = table.ljust(pages * BS, b'\0')
    return (bytearray(BS) + header(1, end, 2) + padded,
            padded + header(end, 1, end - pages))


def change_header(data, key, value, *, backup=False):
    block = len(data) - BS if backup else BS
    raw = data.copy()
    struct.pack_into('<Q' if key in (24, 32, 40, 48, 72) else '<I', raw, block + key, value)
    struct.pack_into('<I', raw, block + 16, 0)
    struct.pack_into('<I', raw, block + 16, zlib.crc32(raw[block:block + 92]))
    return raw


class DualBootTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.head = folder / 'private-head.bin'
        self.tail = folder / 'private-tail.bin'

    def run_cli(self, head, tail=None, status=0):
        self.head.write_bytes(head)
        args = ['--gpt-head', str(self.head)]
        if tail is not None:
            self.tail.write_bytes(tail)
            args += ['--gpt-tail', str(self.tail)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(check.main(args), status)
        self.assertEqual(self.head.read_bytes(), head)
        if tail is not None:
            self.assertEqual(self.tail.read_bytes(), tail)
        self.assertNotIn('private-', stdout.getvalue() + stderr.getvalue())
        if status == 3:
            self.assertFalse(stdout.getvalue())
            self.assertIn('GPT rejected', stderr.getvalue())
            return
        self.assertFalse(stderr.getvalue())
        report = json.loads(stdout.getvalue())
        self.assertEqual(set(report), {'partitions', 'lun0_unixnu_48gib', 'backup_gpt_missing', 'largest_gap_bytes'})
        return report

    def test_split_aligned_and_unaligned_captures(self):
        head, tail = fixtures(list(reversed(READY)))
        report = self.run_cli(head + bytes(1024), bytes(1024) + tail)
        self.assertEqual(report, dict(partitions=3, lun0_unixnu_48gib=True,
                                     backup_gpt_missing=False, largest_gap_bytes=0))
        self.assertEqual(self.run_cli(*fixtures(count=128)), report)
        self.assertEqual(self.run_cli(*fixtures(count=33)), report)

    def test_no_space_and_missing_mirror(self):
        head, tail = fixtures([('super', 6, 55), ('userdata', 56, LAST)])
        self.assertEqual(self.run_cli(head, tail, status=1)['largest_gap_bytes'], 0)
        self.assertEqual(self.run_cli(head, status=2), dict(partitions=2, lun0_unixnu_48gib=False,
                                                          backup_gpt_missing=True, largest_gap_bytes=0))
        self.assertTrue(self.run_cli(fixtures()[0], status=2)['backup_gpt_missing'])

    def test_largest_gap_and_exact_capacity(self):
        for parts, gap in ((READY[:2], NEED), ([('super', 8, 11), ('userdata', 14, LAST - 1)], 2),
                           ([('super', 6, 55), ('userdata', 56, LAST - NEED//2)], NEED//2),
                           ([('super', 6, 8), ('userdata', 20, LAST - 7)], 11)):
            with self.subTest(gap=gap):
                self.assertEqual(self.run_cli(*fixtures(parts), status=1)['largest_gap_bytes'], gap * BS)
        for label, start in [('unixnu', 105), ('unixnu', 107), ('Unixnu', 106), ('unixnu2', 106)]:
            parts = [('super', 6, 55), ('userdata', 56, start - 1), (label, start, LAST)]
            self.assertFalse(self.run_cli(*fixtures(parts), status=1)['lun0_unixnu_48gib'])

    def test_whole_lun_file(self):
        head, tail = fixtures(READY[:2], last=105)
        full = head + bytes((105 + 9) * BS - len(head) - len(tail)) + tail
        self.assertFalse(self.run_cli(full, status=1)['backup_gpt_missing'])
        self.run_cli(full, tail, status=3)
        self.run_cli(full[:-1], status=3)
        self.run_cli(full + bytes(BS), status=3)

    def test_crc_damage_and_truncation_on_both_copies(self):
        for copy, positions in ((0, (BS + 16, 2 * BS + 56)), (1, (-BS + 16, 56))):
            for position in positions:
                images = list(fixtures())
                images[copy][position] ^= 1
                self.run_cli(*images, status=3)
        head, tail = fixtures()
        for a, b in ((head[:-1], tail), (head, tail[1:]), (head, b''), (head[BS:], tail), (b'', tail)):
            self.run_cli(a, b, status=3)

    def test_individually_valid_tables_or_metadata_disagree(self):
        head, _ = fixtures()
        for _, tail in (fixtures(list(reversed(READY))), fixtures(disk=2), fixtures(count=33)):
            self.run_cli(head, tail, status=3)
        self.run_cli(head, change_header(fixtures()[1], 40, 5, backup=True), status=3)

    def test_recomputed_crc_does_not_authorize_invalid_geometry(self):
        head, tail = fixtures()
        for key, value in ((8, 2), (20, 1), (24, 2), (32, 2**32), (40, 3), (48, LAST + 7),
                           (72, 1), (72, 5), (80, 129), (84, 256)):
            self.run_cli(change_header(head, key, value), tail, status=3)
        for key, value in ((24, LAST + 9), (32, 2), (72, LAST), (72, LAST + 7)):
            self.run_cli(head, change_header(tail, key, value, backup=True), status=3)
        self.run_cli(*fixtures(disk=0), status=3)

    def test_partition_overlap_bounds_and_identity(self):
        for part in (('unixnu', 105, LAST), ('unixnu', 110, 108), ('other', LAST, LAST + 1),
                     ('other', 5, 5), ('super', 106, LAST), ('unixnu\0alias', 106, LAST)):
            self.run_cli(*fixtures(READY[:2] + [part]), status=3)
        self.run_cli(*fixtures(duplicate_id=True), status=3)
        self.run_cli(*fixtures([('unixnu', 106, LAST)]), status=3)
        self.run_cli(*fixtures(READY[:2] + [('unixnu', 106, 120), ('unixnu', 121, LAST)]), status=3)

    def test_paths_are_rejected_before_open_and_errors_are_anonymous(self):
        with patch('builtins.open', side_effect=AssertionError('unexpected file access')):
            for path in (self.head, self.head.parent):
                with self.assertRaisesRegex(check.Rejected, '^expected readable local regular files$'):
                    check.inspect_gpt(path)
            with patch.object(Path, 'lstat', side_effect=AssertionError('unexpected device stat')):
                with self.assertRaises(check.Rejected):
                    check.inspect_gpt(r'\\.\PhysicalDrive0' if os.name == 'nt' else '/dev/rdisk0')
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(check.main(['--gpt-head', str(self.head)]), 3)
            with self.assertRaises(SystemExit) as exc:
                check.main(['--gpt-head', str(self.head), '--typo', str(self.head)])
            self.assertEqual(exc.exception.code, 3)
        self.assertNotIn(str(self.head), err.getvalue())

    def test_backup_must_also_be_a_regular_file(self):
        self.head.write_bytes(fixtures()[0])
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(check.main(['--gpt-head', str(self.head), '--gpt-tail', str(self.tail.parent)]), 3)
        self.assertNotIn(str(self.tail.parent), err.getvalue())


if __name__ == '__main__':
    unittest.main()
