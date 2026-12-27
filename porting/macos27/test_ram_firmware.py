"""Exercise the UEFI source selection and the compressed FD verifier offline."""
import gzip
import hashlib
from unittest.mock import patch
import lzma
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
import uuid

import ram_firmware as ram


def fixture(files):
    vol = bytearray(b'\xff' * 4096)
    struct.pack_into('<Q4s', vol, 32, len(vol), b'_FVH')
    struct.pack_into('<HHH', vol, 48, 72, 0, 0)
    at = 72
    for value in files:
        struct.pack_into('<16sHBBI', vol, at, uuid.UUID(value).bytes_le, 0, 7, 0, 24)
        at += 24
    body = lzma.compress(b'\x04\0\0\x17' + vol, format=lzma.FORMAT_ALONE)
    section = struct.pack('<I16sHH', (2 << 24) + 24 + len(body), ram.GUID, 24, 1) + body
    return section.ljust(ram.FD_SIZE, b'\xff')


class FirmwareTests(unittest.TestCase):
    def test_restore_staging(self):
        source = Path(__file__).resolve().parents[3] / 'uefi-dagu'
        if not source.is_dir():
            self.skipTest('uefi-dagu needed for source checks')
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        original = {}
        for rel in (*ram.FILTERS, ram.CONFIG, ram.SIL+'SiliciumPkg.dsc.inc'):
            target = tmp / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / rel, target)
            original[target] = target.read_bytes()
        with self.assertRaisesRegex(RuntimeError, 'compiler'):
            with ram.staged(tmp):
                for rel, names in ram.FILTERS.items():
                    data = (tmp / rel).read_bytes()
                    for name in names:
                        self.assertNotIn(('/' + name + '.inf').encode(), data)
                self.assertIn(b'"EnableLogFsSyncInRetail", 0x0', (tmp / ram.CONFIG).read_bytes())
                raise RuntimeError('compiler')
        for file, old in original.items():
            self.assertEqual(old, file.read_bytes())
        bad = tmp / (ram.PKG+'Include/DXE.inc')
        bad.write_bytes(bad.read_bytes().replace(b'DiskIoDxe.inf', b'Gone.inf'))
        with self.assertRaisesRegex(ValueError, 'DiskIoDxe'), ram.staged(tmp):
            self.fail('accepted an incomplete tree')

    def test_boot_round_trip(self):
        fd = fixture(ram.NEEDED.values())
        head = bytearray(4096)
        head[:8] = b'ANDROID!'
        shim = bytearray(112)
        shim[56:60] = b'ARM\x64'
        struct.pack_into('<QQ', shim, 8, 0x9fc00000, len(shim)+len(fd))
        dtb = struct.pack('>II32x', 0xd00dfeed, 40)
        self.enterContext(patch.object(ram, 'DTB_SHA256', hashlib.sha256(dtb).hexdigest()))
        data = gzip.compress(shim + fd) + dtb
        struct.pack_into('<I', head, 8, len(data))
        struct.pack_into('<II', head, 36, 4096, 1)
        self.assertEqual(ram.check_boot(head+data), ram.check_fd(fd))
        with self.assertRaisesRegex(ValueError, 'DTB'):
            ram.check_boot(head + data[:-4] + b'xxxx')
        with self.assertRaisesRegex(ValueError, 'transport'):
            ram.check_boot(head + data[:-40] + bytes(40))
        shim[56] ^= 1
        data = gzip.compress(shim + fd) + dtb
        struct.pack_into('<I', head, 8, len(data))
        with self.assertRaisesRegex(ValueError, 'ARM64'):
            ram.check_boot(head + data)

    def test_reject_unsafe_drivers(self):
        for name, value in ram.BLOCKED.items():
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                ram.check_fd(fixture([*ram.NEEDED.values(), value]))

    def test_required_drivers(self):
        for name in ram.NEEDED:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                ram.check_fd(fixture(v for k, v in ram.NEEDED.items() if k != name))

    def test_bad_volume(self):
        for fd in (bytes(8), bytes(ram.FD_SIZE)):
            with self.assertRaises(ValueError):
                ram.check_fd(fd)
        with self.assertRaisesRegex(ValueError, 'length'):
            v = bytearray(b'\xff'*512)
            struct.pack_into('<Q4s', v, 32, len(v), b'_FVH')
            struct.pack_into('<HHH', v, 48, 72, 0, 0)
            v[72:96] = bytes(24)
            ram.check_volume(v)


if __name__ == '__main__':
    unittest.main()
