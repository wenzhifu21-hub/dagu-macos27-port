#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Host-only pack tests. Set DAGU_PROBE_FIRMWARE to test actual run 52292869485 too."""
import hashlib
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pack

boot = pack.boot
FIRMWARE = os.environ.get('DAGU_PROBE_FIRMWARE')


def fixture():
    # Synthetic PE geometry with arbitrary non-program bytes. Never execute it.
    p = bytearray(2048)
    p[:2] = b'MZ'
    struct.pack_into('<I', p, 60, 128)
    struct.pack_into('<4sHH12xHH', p, 128, b'PE\0\0', 0xaa64, 1, 240, 0x22)
    struct.pack_into('<H14xI36xII4xH', p, 152, 0x20b, 4096, 8192, 512, 10)
    struct.pack_into('<8s4I12xI', p, 392, b'.text', 1536, 4096, 1536, 512, 0x60000020)
    p[512:] = bytes(range(256)) * 6
    return bytes(p)


APP = fixture()
APP_SHA256 = '13a948510a272bdf2c73bf113a35b39755d313928a4a2f82919a248ed57d5742'


def changed(data, offset, value, fmt='<I'):
    copy = bytearray(data)
    struct.pack_into(fmt, copy, offset, value)
    return copy


class Application(unittest.TestCase):
    def test_invalid_pe(self):
        self.assertEqual(hashlib.sha256(APP).hexdigest(), APP_SHA256)
        for bad in (b'', APP[:63], APP[:-1], changed(APP, 0, 0), changed(APP, 60, 0xffffffff),
                    changed(APP, 128, 1), changed(APP, 132, 0x8664, '<H'),
                    changed(APP, 134, 0, '<H'), changed(APP, 148, 100, '<H'),
                    changed(APP, 150, 0, '<H'), changed(APP, 152, 0x10b, '<H'),
                    changed(APP, 220, 11, '<H'), changed(APP, 168, 4097),
                    changed(APP, 168, 5640), changed(APP, 208, 4096),
                    changed(APP, 212, 200), changed(APP, 412, 0xfffffff0),
                    changed(APP, 428, 0x40000040)):
            with self.assertRaises(ValueError):
                pack.pack_fat(bad)

    def test_duplicate_sections(self):
        dup = changed(APP, 134, 2, '<H')
        dup[432:472] = dup[392:432]
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            pack.pack_fat(dup)


class Fat(unittest.TestCase):
    def test_menu_and_geometry(self):
        raw = pack.pack_fat(APP)
        pack._verify_fat(raw, APP)
        self.assertEqual(len(raw), 64 * boot.MIB)
        self.assertEqual(raw[:1024], raw[3072:4096])
        self.assertEqual(struct.unpack_from('<I', raw, 512)[0], 0x41615252)
        self.assertEqual(struct.unpack_from('<I', raw, 1020)[0], 0xaa550000)
        fat = boot.Fat32(raw)
        entries = fat.subdir(fat.subdir(fat.directory(fat.root), 'efi'), 'unixnu')
        self.assertEqual(set(entries), {'unixnu.toml', 'unixnu~1.tom', 'probe.efi'})
        menu = fat.file(entries, 'unixnu.toml', menu=True)
        self.assertEqual(menu, {'version': 1, 'boot': {'default': 'probe', 'timeout': 2,
                          'fallback_timeout': 3600, 'connect_all': False},
                          'entry': [{'id': 'probe', 'title': 'dagu read-only EFI probe',
                                     'type': 'efi', 'path': 'PROBE.EFI'}]})
        self.assertEqual(fat.file(entries, 'probe.efi'), APP_SHA256)
        self.assertEqual(struct.unpack_from('<III', raw, 996),
                         (0x61417272, fat.limit - 2 - len(fat.used), max(fat.used) + 1))
        self.assertEqual(raw[fat.base + 2*512 + 3*32 + 11], 0x21)
        self.assertEqual(raw[fat.base + 2*512 + 4*32 + 11], 0x21)
        with self.assertRaises(ValueError):
            boot.check_fat(raw)  # existing macOS verifier rejects the diagnostic menu

    def test_standalone(self):
        raw = pack.pack_fat(APP, standalone=True)
        pack._verify_fat(raw, APP, standalone=True)
        with self.assertRaises(ValueError):
            pack._verify_fat(raw, APP)
        fat = boot.Fat32(raw)
        entries = fat.subdir(fat.subdir(fat.directory(fat.root), 'efi'), 'boot')
        self.assertEqual(set(entries), {'bootaa64.efi'})
        self.assertEqual(fat.file(entries, 'bootaa64.efi'), APP_SHA256)

    def test_fat_corruption(self):
        raw = bytearray(pack.pack_fat(APP))
        directory = pack.DATA + 2*512
        for offset in (510, 512 + 488, 6*512, pack.RESERVED*512 + 8, directory + 2*32 + 13,
                       directory + 3*32 + 11, directory + 4*32 + 11, directory + 6*32,
                       pack.DATA + 3*512 + pack.MENU.index(b'3600'), pack.DATA + 4*512, len(raw) - 2):
            raw[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                pack._verify_fat(raw, APP)
            raw[offset] ^= 1


class Transport(unittest.TestCase):
    def test_efi_streams(self):
        literal = bytes(range(256)) * 4096
        for source in (bytes(boot.MIB), literal, (literal[:32768] + bytes(32768))*16):
            encoded = pack._efi_chunk(source)
            self.assertEqual(boot.decode_chunk(encoded, boot.MIB), source)
            with self.assertRaises(ValueError):
                boot.decode_chunk(encoded[:-1], boot.MIB)
        with self.assertRaises(ValueError):
            pack._efi_chunk(literal[:-1])

    def test_unxnfat(self):
        disk = pack._packed(pack.pack_fat(APP))
        self.assertEqual(hashlib.sha256(disk).hexdigest(),
                         'b04d1486553c8ae77518325334177f1527e68744fe4cccd580016e42e93952b9')
        size, chunks = boot.layout(disk)
        self.assertEqual((size, len(chunks)), (64*boot.MIB, 64))
        pack._verify_fat(boot.decode(disk), APP)
        with self.assertRaisesRegex(ValueError, '224 MiB'):
            boot.decode(disk, dagu=True)
        for bad in (disk[:-1], disk + b'\0', changed(disk, 0, 0), changed(disk, 24, 0),
                    changed(disk, 28, 0xfffffffe), changed(disk, chunks[0][0], 0)):
            with self.assertRaises(ValueError):
                boot.layout(bad)

    def test_firmware_id_and_padding(self):
        fw = bytearray(2*boot.PAGE)
        fw[:8] = b'ANDROID!'
        struct.pack_into('<I', fw, 8, 64)
        fw[576:608] = pack._content_id(bytes(64), b'')
        for bad in (b'', fw[:-1], changed(fw, 8, 0), changed(fw, 16, 1), changed(fw, 576, 0),
                    changed(fw, boot.PAGE, 1), changed(fw, len(fw)-4, 1)):
            with self.assertRaises(ValueError):
                pack._android(bad, b'fixture')

    def test_authentication(self):
        for digest in ('', 'z'*64, 'a'*64):
            with self.assertRaisesRegex(ValueError, 'EFI SHA-256'):
                pack.build(b'', APP, digest)
        with self.assertRaisesRegex(ValueError, 'firmware-only'):
            pack.build(b'ANDROID!' + bytes(4096), APP, APP_SHA256)

    @unittest.skipUnless(FIRMWARE, 'set DAGU_PROBE_FIRMWARE to test the fixed local firmware')
    def test_real_firmware(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            source = root / 'synthetic.efi'
            dest = root / 'synthetic.img'
            source.write_bytes(APP)
            inputs = dict(firmware_only=Path(FIRMWARE), efi=source, efi_sha256=APP_SHA256)
            report = pack.run(**inputs, output=dest)
            self.assertEqual(report['boot_sha256'],
                             '7642828851fcdc9626aa77d077facb3b8ae46e0b451353710bb4ed7073f2dfc2')
            self.assertFalse(report['xnu_included'] or report['hardware_tested'])
            self.assertEqual(report, pack.run(**inputs, verify=dest))
            with self.assertRaisesRegex(ValueError, 'preserving'):
                pack.run(**inputs, output=dest)
            img = dest.read_bytes()
            for offset in (16, 64, 576, 4300, len(img)-1):
                bad = bytearray(img)
                bad[offset] ^= 1
                dest.write_bytes(bad)
                with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, 'canonical'):
                    pack.run(**inputs, verify=dest)


if __name__ == '__main__':
    unittest.main()
