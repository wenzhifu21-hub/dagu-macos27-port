#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Test the independent decoder with the public C host fixture and synthetic variations."""
import unittest
import zlib

from read_report import BASE, HEAD, WIN_KIB, cpu_assessment, parse

FULL = """DAGU 07 / EFI / BOOT CPU ONLY
EL1 MIDR 412FD050
ISAR1 0000000000100001
ISAR2 0000000000000000
MMFR0 0000000000101122
PAUTH ADDR NO GENERIC NO
PAGE 4K YES 16K YES
COUNTER 19200000 HZ
MAP 1 / END EXCLUSIVE / KIB
LOW  C0000000-100000000
HIGH 100000000-3C0000000
LOW 1048576 HIGH 11534336
V6 C1004000 6G HEAD FREE YES
USABLE 6291456 SLOTS 0
GAPS 0 OTHER 0
AFTER EXCLUSIONS 6291456
FIRST 0+0
BEST C1004000 FREE+LDR 6291456
SNAPSHOT ONLY / NO XNU
CRC32 9995ACFC / MENU IN 45 S"""


def recalc(text):
    body = text.rsplit('CRC32 ', 1)[0]
    return body + f'CRC32 {zlib.crc32(body.encode("ascii")):08X} / MENU IN 45 S'


def replace(*pairs):
    text = FULL
    for old, new in pairs:
        if old not in text:
            raise ValueError('bad test fixture ' + old)
        text = text.replace(old, new)
    return recalc(text)


class Screen(unittest.TestCase):
    def test_public_fixture_and_crlf(self):
        report = parse(FULL)
        self.assertEqual(report, parse(FULL.replace('\n', '\r\n') + '\r\n'))
        self.assertFalse(report['native_boot_confirmed'])
        self.assertEqual(report['memory']['best_usable_kib'], WIN_KIB)
        self.assertEqual(cpu_assessment(report)['missing'], ['address', 'generic'])
        self.assertFalse(cpu_assessment(report)['eligible_for_native_boot'])

    def test_bad_transcription(self):
        for bad in (FULL.replace('MIDR 4', 'MIDR 5'), FULL[:-1], ' ' + FULL, FULL + '\n\n',
                    FULL.replace('LOW  ', 'LOW '), FULL.replace('ISAR2 ', 'ISAR2 PENDING '),
                    FULL.replace('\n', '\v'), FULL.replace('YES', '✓'), 'X' * 4096):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_inconsistent_fields_even_with_matching_crc(self):
        for old, new in (('EL1 ', 'EL0 '), ('ISAR2 0000000000000000', 'ISAR2 PENDING'),
                         ('ADDR NO', 'ADDR YES'), ('GENERIC NO', 'GENERIC ?'),
                         ('4K YES', '4K NO'), ('16K YES', '16K ?'), ('19200000', '4294967296'),
                         ('DAGU 07', 'DAGU 06'), ('NO XNU', 'XNU'), ('MAP 1 ', 'MAP 513 '),
                         ('MAP 1 ', 'MAP 0 '), ('LOW  C0000000-100000000', 'LOW  NONE'),
                         ('C0000000-', 'C0000001-'), ('100000000-3C', '80000000-3C'),
                         ('11534336', '11534340'), ('11534336', '11534335'),
                         ('LOW 1048576', 'LOW 4'), ('SLOTS 0', 'SLOTS 65'), ('SLOTS 0', 'SLOTS 1'),
                         ('USABLE 6291456', 'USABLE 6291452'), ('GAPS 0', 'GAPS 4'),
                         ('OTHER 0', 'OTHER 4'), ('FIRST 0+0', 'FIRST C1004000+1000'),
                         ('EXCLUSIONS 6291456', 'EXCLUSIONS 1'), ('HEAD FREE YES', 'HEAD FREE NO'),
                         ('BEST C1004000', 'BEST C2004000'), ('BEST C1004000', 'BEST 0'),
                         ('BEST C1004000', 'BEST 410004000'), ('FREE+LDR 6291456', 'FREE+LDR 6291452')):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                parse(replace((old, new)))

    def test_uniform_features_and_unknown(self):
        for a, b, label in ((0x1000010, 0, 'YES'), (0x10000100, 0, 'YES'),
                            (0, 0x1100, 'YES'), (0x11000110, 0, '?'), (0, 0xff00, '?')):
            with self.subTest(a=a, b=b):
                report = parse(replace(('ISAR1 0000000000100001', f'ISAR1 {a:016X}'),
                                       ('ISAR2 0000000000000000', f'ISAR2 {b:016X}'),
                                       ('ADDR NO GENERIC NO', f'ADDR {label} GENERIC {label}')))
                audit = cpu_assessment(report)
                self.assertEqual(audit['boot_cpu'], 'unverified')
                self.assertEqual(bool(audit['unknown']), label == '?')
                self.assertFalse(audit['eligible_for_native_boot'])

    def test_error_screen(self):
        rows = FULL.splitlines()
        data = recalc('\n'.join(rows[:8] + ['MAP ERROR 8000000000000005', 'NO MEMORY RESULT'] + rows[-2:]))
        self.assertEqual(parse(data)['memory'], {'error': '8000000000000005'})
        for bad in (data.replace('8000000000000005', '0'*16), data.replace('NO MEMORY', 'OK MEMORY')):
            with self.assertRaises(ValueError):
                parse(recalc(bad))

    def test_exclusions_and_selector(self):
        gap = BASE + HEAD
        first = f'FIRST {gap:X}+1000'
        one = replace(('MAP 1 ', 'MAP 3 '), ('LOW 1048576', 'LOW 1048572'),
                      ('6291456', '6291452'), ('SLOTS 0', 'SLOTS 1'),
                      ('OTHER 0', 'OTHER 4'), ('FIRST 0+0', first))
        self.assertEqual(parse(one)['memory']['v6_slots'], 1)
        for bad in (one.replace(first, f'FIRST {gap-4096:X}+1000'), one.replace(first, 'FIRST 0+0'),
                    one.replace(first, f'FIRST {gap:X}+2000'), one.replace('SLOTS 1', 'SLOTS 2'),
                    one.replace('LOW 1048572', 'LOW 1048576')):
            with self.assertRaises(ValueError):
                parse(recalc(bad))
        full = replace(('MAP 1 ', 'MAP 132 '), ('LOW 1048576', 'LOW 1048316'),
                       ('6291456', '6291196'), ('EXCLUSIONS 6291196', 'EXCLUSIONS 6291192'),
                       ('SLOTS 0', 'SLOTS 64'), ('OTHER 0', 'OTHER 260'), ('FIRST 0+0', first))
        self.assertEqual(parse(full)['memory']['v6_slots'], 64)

    def test_no_usable_memory(self):
        rows = FULL.splitlines()
        rows[9:18] = ['LOW  NONE', 'HIGH NONE', 'LOW 0 HIGH 0', 'V6 C1004000 6G HEAD FREE NO',
                      'USABLE 0 SLOTS 1', 'GAPS 6291456 OTHER 0', 'AFTER EXCLUSIONS 0',
                      'FIRST C1004000+180000000', 'BEST 0 FREE+LDR 0']
        self.assertIsNone(parse(recalc('\n'.join(rows)))['memory']['low_range'])


if __name__ == '__main__':
    unittest.main()
