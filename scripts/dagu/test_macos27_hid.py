# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Run with --candidate path/to/kernel.macho to exercise the real fileset."""

import argparse
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from macos27_fileset import Fileset
import macos27_hid as hid


CANDIDATE = os.environ.get('DAGU_MACOS27_CANDIDATE')


class HidHeaderTest(unittest.TestCase):
    def test_declaration(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = hid.write_hid_header(Path(tmp)).read_text(encoding='utf-8')
        self.assertIn('#define DAGU_MACOS27_HID 1', text)
        methods = [s.strip() for s in text.splitlines() if s.strip().startswith('virtual ')]
        self.assertEqual(len(methods), 62)
        self.assertIn('newReportDescriptor', methods[284 - 272])
        self.assertIn('handleReport(', methods[285 - 272])
        for slot in (286, 297):
            method = methods[slot - 272]
            self.assertIn('getReport(', method)
            self.assertEqual('IOHIDCompletion' in method, slot == 297)
            self.assertIn('protected:\n    ' + method + '\nprivate:', text)
        self.assertIn('_RESERVEDIOHIDDevice40', methods[-1])


class HidFilesetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not CANDIDATE:
            raise unittest.SkipTest('supply --candidate or DAGU_MACOS27_CANDIDATE')
        cls.image = Fileset(CANDIDATE)
        cls.family = cls.image.symbols(hid.FAMILY)
        cls.audit = hid.verify(cls.image)

    def test_candidate(self):
        self.assertEqual(len(self.audit['slots']), 334)
        self.assertEqual(self.audit['abstract'], [284])
        self.assertEqual(self.audit['instance_bytes'], 0xd0)
        self.assertEqual(self.audit['als_dispatch'], self.family[hid.ALS_DISPATCH])
        self.assertEqual(self.audit['als_create'], self.family[hid.ALS_CREATE])

    def test_reject_wrong_uuid(self):
        with patch.object(self.image, 'uuid', return_value='00' * 16):
            with self.assertRaisesRegex(ValueError, 'UUID'):
                hid.verify(self.image)

    def test_reject_displaced_pure_virtual(self):
        read_slots = self.image.slots

        def displaced(vtable, count):
            slots = read_slots(vtable, count)
            if vtable == self.audit['vtable']:
                slots[284], slots[285] = slots[285], slots[284]
            return slots

        with patch.object(self.image, 'slots', side_effect=displaced):
            with self.assertRaisesRegex(ValueError, 'abstract slots'):
                hid.verify(self.image)

    def test_reject_als_alias(self):
        with patch.dict(self.family, {hid.ALS_DISPATCH: self.family[hid.ALS_CREATE]}):
            with self.assertRaisesRegex(ValueError, 'dispatchEvent slot'):
                hid.verify(self.image)

    def test_reject_wrong_get_report_overload(self):
        read_slots = self.image.slots

        def swapped(vtable, count):
            slots = read_slots(vtable, count)
            if vtable == self.audit['vtable']:
                slots[286], slots[297] = slots[297], slots[286]
            return slots

        with patch.object(self.image, 'slots', side_effect=swapped):
            with self.assertRaisesRegex(ValueError, 'slot 286'):
                hid.verify(self.image)

    def test_reject_wrong_factory(self):
        with patch.dict(self.family, {hid.ALS_CREATE: self.family[hid.ALS_DISPATCH]}):
            with self.assertRaisesRegex(ValueError, 'integer-lux'):
                hid.verify(self.image)

    def test_reject_diversity_change(self):
        changed = self.audit['diversities'].copy()
        changed[275] ^= 1
        with patch.object(hid, '_diversities', return_value=changed):
            with self.assertRaisesRegex(ValueError, 'roster'):
                hid.verify(self.image)

    def test_probe_binding_gate(self):
        # Model compiler relocations, without treating this unit fixture as
        # a substitute for the real XNU-compiled probe in the build.
        reverse = {value: key for key, value in self.audit['known'].items()}
        names = [reverse.get(target) for target in self.audit['slots']]
        names[0] = '__ZN12DaguHidProbeD1Ev'
        names[1] = '__ZN12DaguHidProbeD0Ev'
        names[7] = '__ZNK12DaguHidProbe12getMetaClassEv'
        names[16] = '__ZN15OSMetaClassBase25_RESERVEDOSMetaClassBase3Ev'
        names[284] = '__ZNK12DaguHidProbe19newReportDescriptorEPP18IOMemoryDescriptor'
        self.assertTrue(all(names))
        words = [0x8001000000000000 | d << 32 for d in self.audit['diversities']]
        obj = Mock()
        obj.symbols.return_value = {'__ZTV12DaguHidProbe': 0}
        obj.vtable_names.return_value = names
        obj.read.return_value = struct.pack('<334Q', *words)
        obj.table.return_value = [(hid.CTOR, 1, 0)]
        bindings = hid.hid_bindings(self.audit, obj)
        self.assertEqual(bindings['_dagu_iokit_create_als_event'], self.family[hid.ALS_CREATE])
        self.assertEqual(bindings[hid.FIXED[190]], self.audit['slots'][190])
        self.assertNotIn(names[284], bindings)
        names[275], names[277] = names[277], names[275]
        with self.assertRaisesRegex(ValueError, 'method mismatch'):
            hid.hid_bindings(self.audit, obj)
        names[275], names[277] = names[277], names[275]
        words[285] ^= 1 << 32
        obj.read.return_value = struct.pack('<334Q', *words)
        with self.assertRaisesRegex(ValueError, 'diversity mismatch'):
            hid.hid_bindings(self.audit, obj)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--candidate', type=Path, default=CANDIDATE)
    args, rest = ap.parse_known_args()
    CANDIDATE = args.candidate
    unittest.main(argv=[sys.argv[0], *rest])
