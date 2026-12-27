# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Offline APRIORI regression tests. No firmware rebuild or device access."""
from pathlib import Path
import struct
import sys
import unittest
from uuid import UUID

if __package__:
    from . import early_blockio as early
else:
    import early_blockio as early

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import ram_firmware as ram


PCD, RAM, SCM, TZ = early.DRIVERS.values()
ORDER = (PCD, RAM, SCM, TZ)
SOURCE = (b'APRIORI DXE {\n  INF ' + early.PCD_INF + b'\n  INF Other/Platform.inf\n  INF '
          + early.SCM_INF + b' # SCM\n  INF ' + early.TZ_INF + b'\n}\n')


def ffs(guid, kind=7, data=b'', extended=False):
    length = (32 if extended else 24) + len(data)
    h = struct.pack('<16sHBBI', guid, 0, kind, int(extended), 0 if extended else length)
    if extended:
        h += struct.pack('<Q', length)
    return h + data + b'\xff' * (-length % 8)


def volume(order=ORDER, *, extra=b'', extended=False, file_kind=2, section_kind=0x19,
           driver_files=None, contents=None):
    payload = b''.join(order) if contents is None else contents
    n = len(payload) + (8 if extended else 4)
    section = struct.pack('<I', (section_kind << 24) | (0xffffff if extended else n))
    if extended:
        section += struct.pack('<I', n)
    apriori = ffs(early.APRIORI, file_kind, section + payload, extended)
    if driver_files is None:
        driver_files = b''.join(ffs(g) for g in ORDER)
    vol = bytearray(120 if extended else 72)
    if extended:
        struct.pack_into('<I', vol, 96 + 16, 20)
    vol += apriori + driver_files + extra + b'\xff' * 48
    struct.pack_into('<Q4s', vol, 32, len(vol), b'_FVH')
    struct.pack_into('<HHH', vol, 48, 72, 0, 96 if extended else 0)
    return b'\x04\x00\x00\x17' + vol


class StagingTests(unittest.TestCase):
    def test_exact_insertion(self):
        for eol in (b'\n', b'\r\n'):
            data = SOURCE.replace(b'\n', eol)
            i = data.index(b'  INF ' + early.SCM_INF)
            result = early.stage_apriori(data)
            self.assertEqual(result, data[:i] + b'  INF ' + early.RAM_INF + eol + data[i:])
            with self.assertRaisesRegex(ValueError, 'already'):
                early.stage_apriori(result)

    def test_reject_anchor_drift(self):
        for path in (early.PCD_INF, early.SCM_INF, early.TZ_INF):
            for replacement in (b'Gone.inf', path + b'\n  INF ' + path,
                                b'Other.inf\n!if 1\n  INF ' + path + b'\n!endif'):
                with self.subTest(path=path, replacement=replacement), self.assertRaises(ValueError):
                    early.stage_apriori(SOURCE.replace(path, replacement))
        for data in (b'', SOURCE[:-2], SOURCE.replace(early.PCD_INF, b'x').replace(
                early.SCM_INF, early.PCD_INF).replace(b'INF x', b'INF ' + early.SCM_INF)):
            with self.assertRaises(ValueError):
                early.stage_apriori(data)

    def test_preserve_exclusions(self):
        for name in ram.BLOCKED:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'filtered'):
                early.stage_apriori(SOURCE.replace(b'Platform.inf', name.encode() + b'.inf'))
        self.assertEqual(RAM, UUID(ram.NEEDED['UniXNURamDiskDxe']).bytes_le)
        self.assertEqual(early.RAM_INF, ('daguPkg/' + ram.RAM_INF).encode())

    def test_filtered_dagu_source(self):
        path = ram.PKG + 'Include/APRIORI.inc'
        source = HERE.parents[3] / 'uefi-dagu' / path
        if not source.is_file():
            self.skipTest('uefi-dagu checkout needed for the source test')
        original = source.read_bytes()
        with self.assertRaisesRegex(ValueError, 'filtered'):
            early.stage_apriori(original)
        filtered = ram.update(path, original)
        result = early.stage_apriori(filtered)
        lines = result.splitlines(keepends=True)
        i = next(i for i, line in enumerate(lines) if early.SCM_INF in line)
        self.assertEqual(lines.pop(i - 1).strip(), b'INF ' + early.RAM_INF)
        self.assertEqual(b''.join(lines), filtered)


class VerificationTests(unittest.TestCase):
    def test_normal_and_extended_headers(self):
        for extended in (False, True):
            self.assertIsNone(early.verify_apriori(volume(extended=extended)))
        # Non-driver padding does not count as a second APRIORI file.
        early.verify_apriori(volume(extra=ffs(early.APRIORI, 0xf0)))

    def test_previous_schedule(self):
        # RAM is present in the volume, but absent from the APRIORI list.
        with self.assertRaisesRegex(ValueError, 'UniXNURamDiskDxe'):
            early.verify_apriori(volume((PCD, SCM, TZ)))

    def test_missing_duplicate_or_misordered(self):
        for i in range(4):
            with self.subTest(i=i), self.assertRaises(ValueError):
                early.verify_apriori(volume(ORDER[:i] + ORDER[i + 1:]))
            with self.subTest(i=i), self.assertRaisesRegex(ValueError, 'duplicate APRIORI'):
                early.verify_apriori(volume(ORDER + (ORDER[i],)))
        for order in ((RAM, PCD, SCM, TZ), (PCD, SCM, RAM, TZ), (PCD, RAM, TZ, SCM)):
            with self.assertRaisesRegex(ValueError, 'order'):
                early.verify_apriori(volume(order))
        with self.assertRaisesRegex(ValueError, 'missing FFS'):
            early.verify_apriori(volume(ORDER + (bytes(16),)))
        for guid in (RAM, early.APRIORI):
            with self.assertRaisesRegex(ValueError, 'duplicate FFS'):
                early.verify_apriori(volume(extra=ffs(guid)))

    def test_bad_file_or_section(self):
        wrong_kind = b''.join(ffs(g, 2 if g == RAM else 7) for g in ORDER)
        for raw in (b'', volume()[:-1], volume(file_kind=7), volume(section_kind=0x10),
                    volume(contents=b''), volume(contents=b''.join(ORDER) + b'x'),
                    volume(driver_files=wrong_kind), volume(driver_files=ffs(PCD))):
            with self.assertRaises(ValueError):
                early.verify_apriori(raw)
        raw = bytearray(volume())
        off = raw.index(early.APRIORI)
        for offset, value in ((20, 23), (24, 255)):
            bad = raw.copy()
            bad[off + offset] = value
            with self.assertRaises(ValueError):
                early.verify_apriori(bad)


if __name__ == '__main__':
    unittest.main()
