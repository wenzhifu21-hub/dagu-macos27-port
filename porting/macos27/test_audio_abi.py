"""Device-free dagu HAL, shared-memory and optional prelinked IOUserClient ABI checks."""
from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

DEVICE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DEVICE / 'scripts/dagu'))
from macos27_fileset import Fileset, require

AUDIO = DEVICE / 'package/drivers/Audio'
SPEC = importlib.util.spec_from_file_location('dagu_hal', AUDIO / 'macos27/build-hal.py')
hal = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hal)
CANDIDATE = None


def check_kernel(image):
    symbols = image.symbols('com.apple.kernel')
    for name in ('probe', 'service_publish', 'stream_init', 'stream_request',
                 'stream_map_quad_to_tdm4', 'stream_consume_ring_to_tdm4',
                 'stream_produce_stereo_to_ring'):
        require(image.executable(symbols['_dagu_audio_' + name]), f'bad audio symbol {name}')

    def check_table(name, count):
        table = symbols['__ZTV' + name]
        result = image.slots(table, count)
        require(image.word(table + 16 + count * 8) == 0, f'unexpected slots for {name}')
        return result

    for derived, base, count, overrides in [
            ('9DaguAudio', '9IOService', 272, {190: '5startEP9IOService'}),
            ('19DaguAudioUserClient', '12IOUserClient', 306, {
                272: '14externalMethodEjP25IOExternalMethodArgumentsP24IOExternalMethodDispatchP8OSObjectPv',
                290: '12initWithTaskEP4taskPvjP12OSDictionary',
                292: '11clientCloseEv',
                298: '19clientMemoryForTypeEjPjPP18IOMemoryDescriptor'})]:
        parent = image.word(symbols['__ZN' + derived + '10superClassE'])
        require(image.base + (parent & 0xffffffff) == symbols['__ZN' + base + '10gMetaClassE'],
                f'wrong superclass for {derived}')
        child_slots, base_slots = check_table(derived, count), check_table(base, count)
        for index, method in overrides.items():
            base_method = '5startEPS_' if index == 190 else method
            require(child_slots[index] == symbols['__ZN' + derived + method]
                    and base_slots[index] == symbols['__ZN' + base + base_method],
                    f'{derived} slot {index}: {method}')
    return 'DaguAudio/IOService 272 slots, DaguAudioUserClient/IOUserClient 306 slots, 5 overrides'


class AudioTests(unittest.TestCase):
    def test_contract(self):
        report = hal.audit()
        self.assertFalse(report['board_probe_requested'])
        self.assertEqual(report['contract']['OUT_CHANNELS'], 4)
        self.assertEqual(report['contract']['IN_CHANNELS'], 2)
        self.assertEqual(report['contract']['ABI_MAGIC'].to_bytes(4, 'little'), b'DGAU')

    def test_plist(self):
        data = hal.plist()
        self.assertEqual(data['CFBundleSupportedPlatforms'], ['MacOSX'])
        self.assertEqual(data['LSMinimumSystemVersion'], '27.0')
        self.assertNotIn('MinimumOSVersion', data)
        self.assertTrue(data['DaguExperimentalOffline'])

    def test_bundle_architecture_and_load_commands(self):
        fields = [0xfeedfacf, 0x100000c, 0x80000002, 8, 1, 24, 0, 0, 0x32, 24, 1, 27 << 16, 0, 0]
        hal.check_macho(struct.pack('<14I', *fields))
        for index, value in [(2, 0), (3, 2), (4, 0), (5, 40), (9, 0), (10, 2), (11, 26 << 16), (13, 1)]:
            bad = fields.copy()
            bad[index] = value
            with self.subTest(index=index), self.assertRaises(ValueError):
                hal.check_macho(struct.pack('<14I', *bad))

    def test_signature_and_unexpected_files(self):
        report = f'Identifier={hal.LABEL}\nPage size=4096\nSignature=adhoc\n'
        hal.check_signature(report)
        for word in (hal.LABEL, '4096', 'adhoc'):
            with self.assertRaisesRegex(ValueError, 'signature'):
                hal.check_signature(report.replace(word, 'unexpected'))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / 'extra').touch()
            with self.assertRaisesRegex(ValueError, 'contents'):
                hal.verify(path)
            with patch.object(hal, 'OUTPUT', path), self.assertRaisesRegex(ValueError, 'preserving'):
                hal.build()

    @unittest.skipUnless(sys.platform == 'darwin', 'CoreAudio host callbacks require the macOS SDK')
    def test_macos_fake_rings(self):
        cc = [*hal.sdk_flags('macosx'), *hal.INCLUDES, *hal.WARNINGS, '-O1', '-UNDEBUG']
        with tempfile.TemporaryDirectory() as temp:
            obj = Path(temp) / 'stream.o'
            subprocess.run([*cc, '-std=c++17', '-c', AUDIO / 'dsp/DaguAudioStream.cpp', '-o', obj],
                           check=True)
            for src, extra in [('tests/audio_plugin_test.c', []), ('macos27/test-ring.c', [obj, '-lc++'])]:
                with self.subTest(source=src):
                    exe = Path(temp) / Path(src).stem
                    subprocess.run([*cc, '-std=c11', '-Wl,-adhoc_codesign', AUDIO / src, *extra,
                                    *hal.FRAMEWORKS, '-o', exe], check=True)
                    subprocess.run([exe], check=True)

    def test_candidate(self):
        if CANDIDATE is None:
            self.skipTest('pass --candidate kernel.macho for the fileset audit')
        image = Fileset(CANDIDATE)
        print('PASS', check_kernel(image))
        close = '__ZN19DaguAudioUserClient11clientCloseEv'
        with patch.dict(image.symbols('com.apple.kernel'), {close: 0}), \
                self.assertRaisesRegex(ValueError, 'slot 292'):
            check_kernel(image)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path)
    args, rest = parser.parse_known_args()
    CANDIDATE = args.candidate
    unittest.main(argv=[sys.argv[0], *rest])
