"""Cross-compile the 211 Legacy declarations. Supply a real fileset for candidate tests.

The stand-in IOService below only positions slots. The actual 272 base methods
and the actual backend overrides are separately gated in dagu-gop-display.py
on the XNU build host. This probe is never linked into the kernel.
"""
import argparse
import json
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / 'scripts/dagu'
sys.path.insert(0, str(SCRIPTS))
import macos27_display as display
import macos27_accelerator as accel
from macos27_fileset import Fileset

MachO = runpy.run_path(str(SCRIPTS / 'dagu-gop-display.py'))['MachO']
PLAN = json.loads((ROOT.parent / 'UniXNU/scripts/data/ioaccelerator-base-abi-26C5035r.json').read_text())
CANDIDATE = os.environ.get('DAGU_MACOS27_CANDIDATE')


def compile_probe(root, src, obj):
    clang = ['xcrun', '--sdk', 'iphoneos', 'clang'] if sys.platform == 'darwin' else ['clang']
    if os.environ.get('ZIG'):
        clang = [os.environ['ZIG'], 'clang']
    subprocess.run([*clang, '-target', 'arm64e-apple-ios27.0', '-mkernel', '-ffreestanding',
                    '-nostdinc', '-fptrauth-calls', '-fno-rtti', '-fno-exceptions', '-std=c++17',
                    '-I', root, '-c', src, '-o', obj], check=True)
    return MachO(obj)


class DeclarationTests(unittest.TestCase):
    def test_arm64e_declarations(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'IOKit').mkdir()
            (root / 'libkern').mkdir()
            (root / 'libkern/libkern.h').write_text('#define memcpy __builtin_memcpy\n')
            service = """#pragma once
class OSObject; class OSDictionary; class IOWorkLoop; class IOUserClient;
using task_t = struct task *;
using IOReturn = int; using SInt32 = int; using UInt32 = unsigned;
using IOOptionBits = unsigned;
using uint8_t = unsigned char; using uint32_t = unsigned; using uint64_t = unsigned long long;
#define OSDeclareAbstractStructors(X) public: virtual ~X();
class IOService { public: virtual ~IOService(); char storage[128];
"""
            methods = {22: 'void free()', 77: 'bool init(OSDictionary *)',
                       100: 'IOReturn setProperties(OSObject *)', 135: 'void systemWillShutdown(IOOptionBits)',
                       189: 'IOService *probe(IOService *,SInt32 *)', 190: 'bool start(IOService *)',
                       191: 'void stop(IOService *)', 215: 'IOWorkLoop *getWorkLoop() const',
                       245: 'IOReturn newUserClient(task_t,void *,UInt32,IOUserClient **)',
                       259: 'IOReturn setPowerState(unsigned long,IOService *)'}
            for i in range(2, display.BASE):
                service += 'virtual ' + methods.get(i, f'void padding{i}()') + ';\n'
            (root / 'IOKit/IOService.h').write_text(service + '};\n')
            src = root / 'probe.cpp'
            (root / 'OriginalLegacyFramebufferABI.h').write_text(display.roster_header())
            overrides = []
            for name, i in display.ABI['methods'].items():
                if i in display.PURE or i == 471:
                    proto = display.ABI['prototypes'][name].removesuffix('=0')
                    overrides.append(proto + ' override;')
            src.write_text('#include "OriginalLegacyFramebufferABI.h"\n'
                           'class DisplayProbe : public IOMobileFramebufferLegacy {\n'
                           'public: ~DisplayProbe() override;\n' + '\n'.join(overrides) +
                           '\n};\nDisplayProbe::~DisplayProbe() {}\n')
            obj = compile_probe(root, src, root / 'probe.o')
            vt = obj.symbols()['__ZTV12DisplayProbe']
            names = obj.vtable_names(vt, display.SLOTS)
            for i in range(display.BASE, display.SLOTS):
                with self.subTest(slot=i):
                    self.assertEqual('12DisplayProbe' in names[i], i in display.PURE or i == 471)
                    word = obj.word(vt + 16 + 8*i)
                    self.assertEqual(word >> 48, 0x8001)
                    self.assertEqual((word >> 32) & 65535, int(display.ABI['slots'][i][1], 16))
            self.assertEqual(names[470], '__ZNK12DisplayProbe19are_timings_enabledEv')
            self.assertEqual(names[471], '__ZN12DisplayProbe25clear_up_swap_queue_gatedEv')

    def test_timing_query_is_not_cancellation(self):
        header = display.roster_header()
        self.assertIn('#define NATIVE_LEGACY_CLEAR_SWAP_QUEUE 1', header)
        self.assertNotIn('NATIVE_LEGACY_CANCEL_SWAPS', header)
        backend = ROOT.parent / 'UniXNU/drivers/GopFramebuffer/NativeLegacyDisplay.cpp'
        source = backend.read_text(encoding='utf-8')
        query = source.split('bool are_timings_enabled() const override {', 1)[1].split('}', 1)[0]
        self.assertEqual(query.strip(), 'return false;')
        self.assertIn('void clear_up_swap_queue_gated() override {', source)
        self.assertIn('IOMobileFramebufferLegacy::clear_up_swap_queue_gated();', source)

    def test_function_and_data_bindings(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            parts = display.assembly(accel.bindings(PLAN))
            for i, part in enumerate(parts):
                src = root / f'part{i}.S'
                src.write_text(part)
                obj = compile_probe(root, src, root / f'part{i}.o')
                exports = {n: v for n, k, v in obj.table() if k & 0x0e}
                if i == 0:
                    self.assertIn(accel.BASE + 'D2Ev', exports)
                    self.assertNotIn(accel.BASE + '10gMetaClassE', exports)
                else:
                    self.assertEqual(exports[accel.BASE + '10gMetaClassE'],
                                     int(PLAN['metaclass'], 16) + int(PLAN['collection_slide'], 16))

    def test_truncation_and_bad_architecture(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'bad.macho'
            for header in (b'', struct.pack('<8I', 0xfeedfacf, 0x100000c, 0, 12, 0, 0, 0, 0),
                           struct.pack('<8I', 0xfeedfacf, 0x100000c, 2, 12, 1, 8, 0, 0) + bytes(8)):
                path.write_bytes(header)
                with self.assertRaises(ValueError):
                    Fileset(path)


class CandidateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not CANDIDATE:
            raise unittest.SkipTest('pass --candidate to validate the prelink')
        cls.image = Fileset(CANDIDATE)

    def test_original_abi(self):
        check = display.verify(self.image)
        self.assertEqual(len(check['slots']), 483)
        self.assertEqual(check['instance_bytes'], 0x23a0)
        self.assertEqual(check['abstract'], [318, 320, 361, 362, 428, 429, 462, 463, 470])
        for i in (22, 100, 190, 191, 245, 259, 423, 471):
            self.assertIn(check['slots'][i], check['bindings'].values())
        accel.verify(self.image, PLAN)

    def test_wrong_targets_rejected(self):
        image = self.image
        mg = image.symbols(display.GRAPHICS)
        vt = mg[display.VTABLE]
        for va in [vt, vt+16+483*8, vt+16+318*8, vt+16+409*8,
                   mg['__ZN25IOMobileFramebufferLegacyC2EPK11OSMetaClass']+16,
                   mg['__ZN25IOMobileFramebufferLegacy9MetaClassC1Ev']+32]:
            with self.subTest(address=hex(va)):
                pos = image.offset(va, 1)
                original = image.blob
                try:
                    image.blob = original[:pos] + bytes([original[pos] ^ 4]) + original[pos+1:]
                    with self.assertRaises(ValueError):
                        display.verify(image)
                finally:
                    image.blob = original

    def test_wrong_accelerator_identity(self):
        with self.assertRaises(ValueError):
            accel.verify(self.image, dict(PLAN, base_class='IOAcceleratorES'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--candidate')
    args, rest = parser.parse_known_args()
    CANDIDATE = args.candidate or CANDIDATE
    unittest.main(argv=[sys.argv[0], *rest])
