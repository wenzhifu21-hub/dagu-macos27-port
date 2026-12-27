#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Offline regression tests. All disk content is synthetic and stored only in a temporary directory."""
import base64
import hashlib
import json
from pathlib import Path
import stat
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import windows_boot as boot


# Golden data produced independently by BaseTools/Source/C/Common/EfiCompress.c
# from microsoft/mu_basecore cfb93724a06ff86ff5ba971413368a7809ee42a5.
# The first block holds a synthetic 224 MiB FAT32 boot sector, two allocation
# tables, EFI/UniXNU, the menu and five files. kernel.macho spans clusters 7 and 12.
FIRST = base64.b64decode(
    'GAYAAAAAEAAReWtwwA1bT/3+AMGmEoMs2mjezKOBhLbSqoLSqlqWyqqR/p72lisklXp6CKxq3AbNxhuFGbjIZ+/kIqjY'
    'tWtSErwW3AvcKdwUGG4AHAE22+4i7SPQS6HtdjtWIdiHQ7kPx7Oivgf23vzYAgAAAAAAAAAAAAAAAAAAAHrqqr1e/nvS'
    'r+qnYZgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAB8Hrqqr1e/nvSr+qnYZgAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAB8Gt4dixod/3VPZYNAAfFvbWx9u1vdW//2mDQAHxbdz7vH5Lmr5f33/+3n8bmWGKF+Hol41'
    '4fplhahTDHDDDBnraqvZ0H/Lb3fJs2Pdf/nh+TFwAD+lzihPCiW+7PLff+rBLffwwjC7DhlV45c+LW3NrW8fLb2bmpz7'
    '7/ch2+7CGnTK+5YZJdAtXh6rui9z6Ogdqq+b9Y/6uiP2uaP7u5vc8f7ufogdO9DjlH4wmlf7U0rni0Rnpj9rrj+vt9Ef'
    '+j2R/NGac8Srw9NXtdMf9PXH7mru88frZ/5QdO/K4XtEf83TH8koZRKJZsP/Nmi+lL4hHP8SjKP+XU3Lm7qctvY2dfnj'
    '/0vxoQA/h556Ml/HiseCxbrb/348dPBWmn/COXBTKis+jFls1t/fnxU0cnBwVr83NSU8nHPzezjjTw5vZtx5MGOM2T7O'
    'KejFPgtYY3eHHZrX8V+mib9rBku0Rpu8OlNGmNq/hvWa0aL2TNYtLz2MmHj8FuzWZNAAfy8QAB/6mjLkpdIIAB8kZpse'
    'JgIAB/u/+7/0AD/k0aYsAwAP8asb2X62AgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAHyAA='
)
ZERO = bytes.fromhex('0b020000000010001001280847fcbcec02') + bytes(511) + bytes.fromhex('018000')
SHORT = bytes.fromhex('0c00000000020000000328044bfc16ed35805800')
REPORT = {
    'payload_sha256': '0972bb1ea2c5f7924b1b8537bb7e7c120b9cc64640a2b3e06b5b72f9b4faa262',
    'payload_bytes': 224 * boot.MIB,
    'kernel_args': '-v smp=1',
    **{name + '_sha256': hashlib.sha256(data).hexdigest() for name, data in {
        'payload_kernel': b'K' * 2048 + b'Dagu!', 'trust_cache': b'trust', 'data_ramdisk': b'data',
        'gpu_addon': b'addon', 'adt': b'adt',
    }.items()},
}


def pack(*chunks):
    size = sum(struct.unpack_from('<I', item, 4)[0] for item in chunks)
    result = bytearray(struct.pack('<8sQII', b'UNXNFAT1', size, 1 << 20, len(chunks)))
    result.extend(bytes(8 * len(chunks)))
    for index, item in enumerate(chunks):
        struct.pack_into('<II', result, 24 + index*8, len(result), len(item))
        result.extend(item)
        result.extend(bytes(-len(result) % 8))
    return result


def android(payload):
    header = bytearray(4096)
    kernel = b'Synthetic BootShim' * 300
    struct.pack_into('<8s9I', header, 0, b'ANDROID!', len(kernel), 0x8000, len(payload),
                     0x1000000, 0, 0, 0x1e00000, 4096, 1)
    struct.pack_into('<I', header, 1644, 1648)
    content = kernel + struct.pack('<I', len(kernel)) + payload + struct.pack('<I', len(payload)) + bytes(8)
    header[576:596] = hashlib.sha1(content, usedforsecurity=False).digest()
    return header + kernel + bytes(-len(kernel) % 4096) + payload + bytes(-len(payload) % 4096)


def changed(blob, at, value):
    copy = bytearray(blob)
    struct.pack_into('<I', copy, at, value)
    return copy


class ChunkTests(unittest.TestCase):
    def test_reference_vectors(self):
        self.assertEqual(boot.decode_chunk(SHORT, 512), b'A' * 512)
        self.assertEqual(boot.decode_chunk(ZERO, boot.MIB), bytes(boot.MIB))
        mixed = bytes.fromhex('29000000620200000016408e88ffb0748c07bb2155320ec03753303e90008002'
                              '4d6f8b6b963262fd5985674cf13d0de600')
        self.assertEqual(boot.decode_chunk(mixed, 610), b'abcde12345' + b'Q'*300 + b'12345abcdefghij'*20)

    def test_final_partial_chunk(self):
        blob = pack(ZERO, SHORT)
        self.assertEqual(boot.decode(blob), bytes(boot.MIB) + b'A' * 512)
        with self.assertRaisesRegex(ValueError, '224 MiB'):
            boot.decode(blob, dagu=True)

    def test_table_bounds_alignment_and_lengths(self):
        b = pack(ZERO, SHORT)
        for broken in (b[:23], b[:32], b[:-1], b + bytes(8), changed(b, 0, 0),
                       changed(b, 8, 1), changed(b, 12, 1), changed(b, 16, 512),
                       changed(b, 20, 3), changed(b, 24, 39), changed(b, 28, 7),
                       changed(b, 32, 40), changed(b, 32, 576 + 8), changed(b, 36, 0xffffffff),
                       changed(b, 40, 1), changed(b, 44, 512), changed(b, len(b)-4, 1)):
            with self.assertRaises(ValueError):
                boot.layout(broken)

    def test_malformed_bitstreams(self):
        # Truncated and trailing streams have internally consistent byte counts.
        for bad in (SHORT[:7], changed(SHORT, 0, 9), changed(SHORT, 4, 7),
                    SHORT[:-1]+b'!', changed(SHORT[:-2]+b'\0', 0, len(SHORT)-9),
                    changed(SHORT + b'\0', 0, len(SHORT)-7),
                    SHORT[:8] + bytes(12), SHORT[:10] + b'\xff' + SHORT[11:]):
            with self.assertRaises(ValueError):
                boot.decode_chunk(bad, 512)

    def test_invalid_match_and_tree(self):
        # A match before the first literal and an oversubscribed meta tree.
        for bits in ('0000000000000001' + '0'*10 + '0'*9 + '100000000' + '0'*8,
                     '0000000000000001' + '00011' + '001'*3 + '00'):
            payload = int(bits.ljust(56, '0'), 2).to_bytes(7, 'big') + b'\0'
            with self.assertRaises(ValueError):
                boot.decode_chunk(struct.pack('<II', len(payload), 512) + payload, 512)

    def test_android_header_and_content_id(self):
        payload = pack(SHORT)
        b = android(payload)
        self.assertEqual(boot.ramdisk(b), payload)
        for broken in (b[:24], b[:-1], b + bytes(4096), changed(b, 0, 0), changed(b, 8, 0xffffffff),
                       changed(b, 12, 0), changed(b, 16, 0), changed(b, 24, 1), changed(b, 36, 8192),
                       changed(b, 40, 3), changed(b, 576, 0), changed(b, 1632, 1),
                       changed(b, 1644, 0), changed(b, 4096, 4), changed(b, len(b)-4, 3)):
            with self.assertRaises(ValueError):
                boot.ramdisk(broken)


class FileTests(unittest.TestCase):
    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work).resolve()
            boot_file, report_file = Path(work)/'boot.img', Path(work)/'payload.json'
            packed = pack(FIRST, *([ZERO]*223))
            boot_file.write_bytes(android(packed))
            report_file.write_text(json.dumps(REPORT), encoding='utf-8')
            info = boot.verify(boot_file, report=report_file)
            self.assertEqual(info['chunks'], 224)
            self.assertTrue(info['report_checked'])
            self.assertFalse(info['hardware_tested'])
            for key, value in REPORT.items():
                self.assertEqual(info[key], value)
            self.assertEqual(set(Path(work).iterdir()), {boot_file, report_file})

    def test_fat_corruption(self):
        raw = boot.decode_chunk(FIRST, boot.MIB)
        # Smaller but still valid FAT32 geometry. Missing data clusters are all zero.
        raw.extend(bytes(134 * boot.MIB))
        struct.pack_into('<I', raw, 32, len(raw) // 512)
        self.assertEqual(boot.check_fat(raw)['payload_kernel_sha256'], REPORT['payload_kernel_sha256'])
        with self.assertRaisesRegex(ValueError, 'payload_sha256'):
            boot.check_fat(raw, {**REPORT, 'payload_bytes': len(raw)})
        expected = {**REPORT, 'payload_bytes': len(raw), 'payload_sha256': hashlib.sha256(raw).hexdigest()}
        for key in ('kernel_args', 'payload_kernel_sha256', 'adt_sha256', 'gpu_addon_sha256',
                    'trust_cache_sha256', 'data_ramdisk_sha256'):
            with self.assertRaisesRegex(ValueError, key):
                boot.check_fat(raw, {**expected, key: 'wrong'})
        # Signature, mirror, LFN checksum, default menu path.
        for offset in (510, 32*512 + 4, 1824*512 + 3*2048 + 13, raw.index(b'Payloads/kernel.macho')):
            raw[offset] ^= 1
            with self.assertRaises(ValueError):
                boot.check_fat(raw)
            raw[offset] ^= 1
        for following in (7, 8, 0, 0xfffffff, 0xffffff7):
            for start in (32, 928):
                struct.pack_into('<I', raw, start*512 + 7*4, following)
            with self.assertRaises(ValueError):
                boot.check_fat(raw)

    def test_file_gate(self):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work).resolve()
            path = Path(work) / 'small'
            path.write_bytes(b'data')
            self.assertEqual(boot.read_file(path, 4), b'data')
            for bad in (path, Path(work)):
                with self.assertRaises(ValueError):
                    boot.read_file(bad, 3)
            # Namespace checks must precede even a stat of any device path.
            with patch.object(Path, 'lstat', side_effect=AssertionError('unexpected filesystem access')):
                for bad in (r'\\.\PhysicalDrive0', r'\\?\GLOBALROOT\Device\Harddisk0',
                            r'\\server\share\file', 'NUL', 'COM1', str(path) + ':stream'):
                    with self.assertRaises(ValueError):
                        boot.read_file(bad, 128)

    def test_reject_links(self):
        # Windows can require extra privileges to create links. Substitute only
        # the stat result, and check both leaf and directory reparse points.
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work).resolve()
            path = folder / 'file'
            path.write_bytes(b'data')
            lstat = Path.lstat
            for target, mode, tag in ((path, stat.S_IFLNK, 0), (folder, stat.S_IFDIR, 0xa0000003)):
                def linked(item):
                    return SimpleNamespace(st_mode=mode, st_reparse_tag=tag) if item == target else lstat(item)
                with patch.object(Path, 'lstat', linked), self.assertRaisesRegex(ValueError, 'reparse'):
                    boot.read_file(path, 4)


class PairTests(unittest.TestCase):
    DATA = 'DEAD0000-1111-2222-3333-444444444444'

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    @staticmethod
    def kernel(identity):
        # One mapped kernel string section. Appending a UUID outside that
        # section must not allow a different installation's seed to pass.
        text = identity.encode() + b'\0'
        blob = bytearray(152)
        struct.pack_into('<I', blob, 64, 1)
        blob[72:81] = b'__cstring'
        struct.pack_into('<QQ', blob, 104, 0x1000, len(text))
        return SimpleNamespace(entries={'com.apple.kernel': (0, 0)},
                               _commands=lambda off, kinds: [(0x19, 0, 152)],
                               blob=bytes(blob) + text + PairTests.DATA.encode() + b'\0',
                               read=lambda address, size: text[:size])

    def seed(self, identity):
        import uuid

        def superblock(magic):
            block = bytearray(4096)
            block[32:36] = magic
            if magic == b'NXSB':
                struct.pack_into('<IQ', block, 36, 4096, 1 << 22)
            else:
                block[240:256] = uuid.UUID(identity).bytes
            words = struct.unpack('<1022I', block[8:])
            mod = 0xffffffff
            a, b = sum(words), sum(i * word for i, word in enumerate(reversed(words), 1))
            struct.pack_into('<II', block, 0, mod - (a + b) % mod, mod - (-b) % mod)
            return block

        path = self.folder / 'scratch-data.img'
        header = struct.pack('<8sIIQQQQ', b'DBRDISK1', 1, 4096, 16 << 30, 1, 0, 8192)
        path.write_bytes(header + superblock(b'NXSB') + superblock(b'APSB'))
        return path

    def test_seed_binding(self):
        import check_handoff as handoff
        import check_final_kernel  # Adds the device scripts to the trusted host search path.
        import macos27_root as root

        def inspect(path, identity):
            return boot.check_seed(path, self.kernel(identity), handoff.UNIXNU, handoff.runtime, root)

        path = self.seed(self.DATA)
        self.assertEqual(inspect(path, self.DATA), self.DATA)
        with self.assertRaisesRegex(ValueError, 'kernel UUID mismatch'):
            inspect(path, 'FFFF0000-1111-2222-3333-444444444444')
        data = path.read_bytes()
        for location in (16, 48, 48 + 4096):
            path.write_bytes(changed(data, location, 5))
            with self.assertRaises(ValueError):
                inspect(path, self.DATA)
        for identity in ('00000000-0000-0000-0000-000000000000', handoff.ROOT):
            with self.assertRaisesRegex(ValueError, 'invalid or reused'):
                inspect(self.seed(identity), identity)

    def test_transport_cannot_skip_pair(self):
        with self.assertRaisesRegex(ValueError, 'cannot skip'):
            boot.verify(self.folder / 'unused', root_dir=self.folder, transport_only=True)

    def test_missing_root_components(self):
        with self.assertRaises(FileNotFoundError):
            boot.check_installation(self.folder, self.folder, '-v')
        self.fake_root()
        (self.folder / 'unixnu-root.img').write_bytes(b'short')
        with self.assertRaisesRegex(ValueError, 'wrong root image length'):
            boot.check_installation(self.folder, self.folder, '-v')

    def fake_root(self):
        (self.folder / 'unixnu-root.img').write_bytes(bytes(4096))
        (self.folder / 'owner-public.pem').write_bytes(b'invalid fixture')
        report = {'image_bytes': 4096, 'owner_anchor_sha256': '00' * 32}
        (self.folder / 'root-report.json').write_text(json.dumps(report))

    def test_wrong_pair_and_mode(self):
        import check_handoff as handoff
        import check_final_kernel as final
        import macos27_fileset
        self.fake_root()
        self.seed(self.DATA)
        (self.folder / 'kernel.macho').write_bytes(b'mock')
        with patch.object(boot, 'check_runtime', return_value=2), \
                patch.object(final, 'Fileset', return_value=self.kernel(self.DATA)), \
                patch.object(final, 'check') as stage, \
                patch.object(macos27_fileset, 'Fileset') as root_kernel:
            root_kernel.return_value.symbols.return_value = {'_verified_root_key': 1}
            root_kernel.return_value.read.return_value = b'VROOTKEY' + bytes(387)
            with self.assertRaisesRegex(ValueError, 'different owner anchor'):
                boot.check_installation(self.folder, self.folder, '-v')
            stage.assert_called_once_with(final.Fileset.return_value, wifi=True, read_only=True)

    def test_no_payload_report_still_validates_adt(self):
        import check_handoff as handoff
        self.fake_root()
        image = self.folder / 'boot.img'
        image.write_bytes(android(pack(FIRST, *([ZERO] * 223))))
        with patch.object(handoff, 'check_adt', wraps=handoff.check_adt) as adt, \
                patch.object(boot, 'check_installation', wraps=boot.check_installation) as pair:
            with self.assertRaises((ValueError, struct.error)):
                boot.verify(image, root_dir=self.folder)
            adt.assert_called_once_with(b'adt', ['-v', 'smp=1'])
            self.assertFalse(pair.call_args.args[0].exists())

    def test_addon_and_trust_count(self):
        import runpy
        import check_final_kernel
        import macos27_runtime as runtime
        from test_trust import fixture, page_fixture

        hooks = runpy.run_path(str(Path(runtime.__file__).with_name('compose-hooks.py')))
        tools = [page_fixture(4100 + i) for i in range(len(runtime.EXECUTABLES))]
        addon = hooks['write_addon']([dict(name=name, body=bytes(tool[0]), mode=0o755)
                                      for name, tool in zip(sorted(runtime.EXECUTABLES), tools)])
        (self.folder / 'kernel.macho.adt').write_bytes(b'adt')
        (self.folder / 'kernel.macho.gpuaddon').write_bytes(addon)
        cache = self.folder / 'kernel.macho.trustcache'
        bundle = fixture()
        for i, digest in enumerate(sorted(tool[1] for tool in tools)):
            start = len(bundle) - 24 * (len(tools) - i)
            bundle[start:start+20] = bytes.fromhex(digest)
        cache.write_bytes(bundle)
        handoff = SimpleNamespace(check_adt=lambda *args: None)
        self.assertEqual(boot.check_runtime(self.folder, '-v', handoff, runtime), 2)
        with self.assertRaisesRegex(ValueError, 'incomplete desktop'):
            boot.check_runtime(self.folder, '-v dagu-metal=1', handoff, runtime)
        cache.write_bytes(fixture())
        with self.assertRaisesRegex(ValueError, 'owner trust'):
            boot.check_runtime(self.folder, '-v', handoff, runtime)
        cache.write_bytes(fixture((1, 1, 1, 1)))
        with self.assertRaisesRegex(ValueError, 'owner CDHashes'):
            boot.check_runtime(self.folder, '-v', handoff, runtime)
        for bad in (addon[:-1], changed(addon, 32, 1), changed(addon, 32, 0xffffffff)):
            with self.assertRaises(ValueError):
                boot.check_addon_bounds(bad)


if __name__ == '__main__':
    unittest.main()
