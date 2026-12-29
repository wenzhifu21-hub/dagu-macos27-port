# SPDX-License-Identifier: BSD-2-Clause-Patent
"""26C5035r IOSurface checks using a local symbolized kernel collection."""

import argparse
import os
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

from macos27_fileset import Fileset
import macos27_display as display
import macos27_video as video

CANDIDATE = os.environ.get('DAGU_MACOS27_CANDIDATE')


class ConsumerTests(unittest.TestCase):
    def test_consumer_stage(self):
        names = [video.PREFIX + key for key in video.METHODS]
        self.assertEqual(video.check_object(['_memcpy'], 'bootstrap'), 0)
        self.assertEqual(video.check_object(names + ['_memcpy'], 'linked'), 17)
        for stage, imports in [('bootstrap', names), ('linked', names[:-1]),
                               ('linked', names + [video.PREFIX + 'unknown']),
                               ('linked', names + ['_vm_kernel_slide']),
                               ('bootstrap', ['_vm_kernel_slide']), ('other', [])]:
            with self.subTest(stage=stage, imports=imports), self.assertRaises(ValueError):
                video.check_object(imports, stage)


class SurfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not CANDIDATE:
            raise unittest.SkipTest('supply --candidate or DAGU_MACOS27_CANDIDATE')
        cls.image = Fileset(CANDIDATE)
        cls.family = cls.image.symbols(video.FAMILY)
        cls.bindings = video.verify(cls.image)

    def test_methods(self):
        self.assertEqual(len(self.bindings), 17)
        self.assertEqual(len(set(self.bindings.values())), len(self.bindings))
        header = (Path(__file__).resolve().parents[2] /
                  'package/drivers/Video/services/DaguMacSurface.h').read_text(encoding='utf8')
        text, data = display.assembly(self.bindings)
        for symbol, address in self.bindings.items():
            self.assertIn(symbol[1:] + '(', header)
            self.assertIn(symbol + ':\n bti c\n b ' + symbol + '.original\n', text)
            self.assertIn(f'.set {symbol}.original, {address:#x}\n', data)

    def test_wrong_family(self):
        with patch.object(self.image, 'uuid', return_value='00' * 16):
            with self.assertRaisesRegex(ValueError, 'UUID'):
                video.verify(self.image)

    def test_missing_alias_wrong_member(self):
        lo = video.METHODS['lookup'][0]
        mem = video.METHODS['memory'][0]
        for address in (0, self.family[lo], self.image.symbols('com.apple.kernel')['_arm_init']):
            with patch.dict(self.family, {mem: address}), self.assertRaises(ValueError):
                video.verify(self.image)
        a, b = (video.METHODS[name][0] for name in ('width', 'height'))
        with patch.dict(self.family, {a: self.family[b], b: self.family[a]}):
            with self.assertRaisesRegex(ValueError, 'unrecognized'):
                video.verify(self.image)

    def test_altered_prologue(self):
        read = self.image.read
        for where in self.bindings.values():
            def corrupt(va, size):
                data = read(va, size)
                return bytes(4) + data[4:] if va == where else data
            with patch.object(self.image, 'read', side_effect=corrupt), self.assertRaises(ValueError):
                video.verify(self.image)

    def test_linked_targets(self):
        # Supply virtual addresses for the adapters only. Leave the kext
        # symbols and function bytes from the real build untouched.
        kernel = self.image.symbols('com.apple.kernel')
        base = kernel['_arm_init']
        table = {name: base + i * 8 for i, name in enumerate(self.bindings)}
        thunks = {}
        for name, entry in table.items():
            delta = self.bindings[name] - (entry + 4)
            self.assertEqual(delta % 4, 0)
            self.assertTrue(-(1 << 27) <= delta < 1 << 27)
            thunks[entry] = struct.pack('<II', 0xd503245f, 0x14000000 | (delta // 4 & 0x3ffffff))
        read = self.image.read

        def overlay(va, size):
            return thunks[va] if va in thunks and size == 8 else read(va, size)

        with patch.dict(kernel, table), patch.object(self.image, 'read', side_effect=overlay):
            with patch('builtins.print'):
                video.check_link(self.image)
            first = thunks[base]
            for word in (0, 4):
                bad = bytearray(first)
                bad[word] ^= 1
                with patch.dict(thunks, {base: bytes(bad)}):
                    with self.assertRaisesRegex(ValueError, 'incorrect video adapter'):
                        video.check_link(self.image)
            with patch.dict(kernel, {next(iter(table)): 0}):
                with self.assertRaisesRegex(ValueError, 'missing video adapter'):
                    video.check_link(self.image)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--candidate', type=Path, default=CANDIDATE)
    args, rest = ap.parse_known_args()
    CANDIDATE = args.candidate
    unittest.main(argv=[sys.argv[0], *rest])
