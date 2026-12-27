"""Recover a signed fixture via an Android/UNXNFAT1/FAT/fileset round trip without the private key."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch
import uuid

import recover_signed_root as recovery
import test_macos_root as fixtures
import test_windows_boot as transport

boot = recovery.boot
root = recovery.root


def fileset(values):
    """One arm64e kernel entry with four externally visible N_SECT constants."""
    base = 0x100000
    blob = bytearray(3200)
    struct.pack_into('<8I', blob, 0, 0xfeedfacf, 0x100000c, 2, 12, 2, 72+56, 0, 0)
    struct.pack_into('<II16x4Q2I', blob, 32, 0x19, 72, base, len(blob), 0, len(blob), 1, 1)
    struct.pack_into('<IIQQI4x24s', blob, 104, 0x80000035, 56, base+256, 256, 32, b'com.apple.kernel')
    struct.pack_into('<8I', blob, 256, 0xfeedfacf, 0x100000c, 2, 2, 1, 24, 0, 0)
    names = bytearray(b'\0')
    data = 1024
    for i, (name, value) in enumerate(values.items()):
        struct.pack_into('<IBBHQ', blob, 512 + 16*i, len(names), 0xf, 1, 0, base + data)
        names += name.encode('ascii') + b'\0'
        blob[data:data + len(value)] = value
        data += len(value)
    blob[640:640+len(names)] = names
    struct.pack_into('<6I', blob, 288, 2, 24, 512, len(values), 640, len(names))
    return blob


def android(kernel):
    """Replace the split kernel in test_windows_boot and encode a literal-only EFI stream."""
    first = boot.decode_chunk(transport.FIRST, boot.MIB)
    entry = first.index(struct.pack('<HI', 7, 2053))
    struct.pack_into('<I', first, entry+2, len(kernel))
    start = first.index(b'K' * 2048)
    tail = first.index(b'Dagu!')
    first[start:start+2048] = kernel[:2048]
    first[tail:tail+len(kernel)-2048] = kernel[2048:]
    bits = 0
    # Each block supplies 256 literals of length 8, then 32768 output bytes.
    prefix = int('1000000000000000' '00000' '01010' '100000000' '00000000', 2)
    for pos in range(0, boot.MIB, 32768):
        bits = (bits << 43) | prefix
        bits = (bits << (32768 * 8)) | int.from_bytes(first[pos:pos+32768], 'big')
    packed = bits.to_bytes(boot.MIB + 32 * 43 // 8, 'big') + b'\0'
    chunk = struct.pack('<II', len(packed), boot.MIB) + packed
    return transport.android(transport.pack(chunk, *([transport.ZERO] * 223)))


class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.RootTests.setUpClass.__func__(cls)
        cls.images = cls.top / 'raw'
        cls.images.mkdir()
        cls.reference = cls.top / 'reference'
        cls.reference.mkdir()
        root.assemble(cls.report, cls.top, cls.top, cls.public, cls.reference)
        rows = cls.report['inputs'].values()
        for row in rows:
            shutil.copyfile(cls.top / row['filename'], cls.images / row['filename'])
        cls.records = [(cls.top / ('verified-root-' + name) / 'manifest.bin').read_bytes()[:544]
                       for name in root.NAMES]
        cls.values = {
            '_verified_root_key': root.anchor(cls.public, root.UNIXNU / 'kits/VerifiedRoot'),
            '_dagu_root_signed_headers': b''.join(cls.records),
            '_dagu_root_sha256': b''.join(bytes.fromhex(row['sha256']) for row in rows),
            '_dagu_root_uuid': b''.join(uuid.UUID(row['volume_uuid']).bytes for row in rows),
        }
        cls.source = cls.top / 'boot.img'
        cls.source.write_bytes(android(fileset(cls.values)))
        cls.digest = hashlib.sha256(cls.source.read_bytes()).hexdigest()
        # None of the recovery tests have access even to the disposable signing key.
        (cls.top / 'owner.pem').unlink()

    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(dir=self.top)))
        self.output = self.work / 'root'
        self.enterContext(patch.dict(root.image, {'plan': lambda: deepcopy(self.report)}))

    def test_end_to_end(self):
        # These unrelated hardware/runtime objects are not in the synthetic payload.
        # Leave the FAT, kernel constants, APFS pins, check_pair and verify_root intact.
        with patch.object(boot, 'check_runtime', return_value=1), \
                patch('check_final_kernel.check') as stage, \
                patch.object(boot, 'check_seed', return_value='fixture'):
            result = recovery.recover(self.source, self.digest.upper(), self.images, self.output)
        stage.assert_called_once()
        self.assertTrue(result['pair_checked'] and result['public_readback_verified'])
        self.assertFalse(result['hardware_tested'] or result['device_access'] or result['deployable'])
        self.assertEqual(result['boot_sha256'], self.digest)
        self.assertEqual(set(self.work.iterdir()), {self.output})
        self.assertEqual({p.name for p in self.output.iterdir()},
                         {'owner-public.pem', 'unixnu-root.img', 'root-report.json'})
        image = (self.output / 'unixnu-root.img').read_bytes()
        self.assertEqual(image, (self.reference / 'unixnu-root.img').read_bytes())
        self.assertEqual(result['root_sha256'], hashlib.sha256(image).hexdigest())
        self.assertEqual(json.loads((self.output / 'root-report.json').read_text())['sha256'],
                         result['root_sha256'])
        self.assertEqual(root.anchor(self.output / 'owner-public.pem', root.UNIXNU / 'kits/VerifiedRoot'),
                         self.values['_verified_root_key'])

    def test_wrong_hash_stops_before_parsing_or_disk_access(self):
        with patch.object(boot, 'ramdisk', side_effect=AssertionError), \
                patch.object(recovery.subprocess, 'run', side_effect=AssertionError):
            for expected in ('', self.digest[:63], '0' * 64):
                with self.subTest(expected=expected), self.assertRaisesRegex(ValueError, 'SHA-256'):
                    recovery.recover(self.source, expected, self.work / 'missing', self.output)
        self.assertFalse(list(self.work.iterdir()))

    def test_preserve_existing_output_and_decline_device_names(self):
        self.output.mkdir()
        with patch.object(boot, 'ramdisk', side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, 'preserving existing'):
                recovery.recover(self.source, self.digest, self.images, self.output)
        self.assertTrue(self.output.is_dir())
        for name in ('NUL', 'COM1.txt', 'root:ads'):
            with self.subTest(output=name), self.assertRaisesRegex(ValueError, 'invalid local'):
                root.new_local(self.work / name)
        for source in (r'\\.\PhysicalDrive0', r'\\server\folder\boot.img', 'NUL', 'boot.img:ads'):
            with self.subTest(path=source), self.assertRaises(ValueError):
                recovery.recover(Path(source), self.digest, self.images, self.output)

    def test_bad_constants(self):
        def parse(values):
            kernel = self.work / 'kernel.macho'
            data = fileset(values)
            kernel.write_bytes(data)
            return recovery.credentials(kernel, hashlib.sha256(data).hexdigest(), self.report)

        for name, at, message in [('_dagu_root_signed_headers', 543, 'invalid signed header'),
                                  ('_dagu_root_signed_headers', 544+120, 'invalid signed header'),
                                  ('_verified_root_key', 394, 'public anchor'),
                                  ('_dagu_root_sha256', 65, 'disk hashes'), ('_dagu_root_uuid', 3, 'UUIDs')]:
            with self.subTest(name=name, at=at), self.assertRaisesRegex(ValueError, message):
                value = bytearray(self.values[name])
                value[at] ^= 1
                parse({**self.values, name: value})
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            parse({k: v for k, v in self.values.items() if k != '_dagu_root_signed_headers'})
        with self.assertRaisesRegex(ValueError, 'unexpected signed policy'):
            parse({**self.values, '_dagu_root_signed_headers': b''.join(reversed(self.records))})

    def test_wrong_table_and_changed_input(self):
        row = self.report['inputs']['OS']
        path = self.images / row['filename']
        record = bytearray(self.records[0])
        record[88] ^= 1
        with self.assertRaisesRegex(ValueError, 'hash table mismatch'):
            recovery.recover_manifest(path, row, record, self.work / 'wrong-table')
        different = self.work / 'changed.raw.dmg'
        different.write_bytes(path.read_bytes()[:-1] + b'X')
        with self.assertRaisesRegex(ValueError, 'source disk changed'):
            recovery.recover_manifest(different, row, self.records[0], self.work / 'changed')

    def test_bad_input_leaves_no_output(self):
        damaged = self.top / 'damaged'
        shutil.copytree(self.images, damaged)
        with (damaged / 'App.raw.dmg').open('r+b') as stream:
            stream.seek(-1, 2)
            stream.write(b'X')
        with self.assertRaisesRegex(ValueError, 'raw SHA-256 mismatch'):
            recovery.recover(self.source, self.digest, damaged, self.output)
        self.assertFalse(list(self.work.iterdir()))

    def test_failed_pair_check_never_publishes(self):
        with patch.object(boot, 'check_runtime', side_effect=ValueError('fixture runtime rejected')), \
                self.assertRaisesRegex(ValueError, 'fixture runtime rejected'):
            recovery.recover(self.source, self.digest, self.images, self.output)
        self.assertFalse(list(self.work.iterdir()))


if __name__ == '__main__':
    unittest.main()
