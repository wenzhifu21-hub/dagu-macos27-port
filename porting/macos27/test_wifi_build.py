"""Wi-Fi profile, network symbol and arm64e compile checks. Uses clang/ar or ZIG."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import plistlib
import runpy
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


DEVICE = Path(__file__).resolve().parents[2]
WIFI = DEVICE / 'package/drivers/Wifi'
SCRIPTS = DEVICE / 'scripts/dagu'
sys.path.insert(0, str(SCRIPTS))
driver = runpy.run_path(str(SCRIPTS / 'dagu-wifi.py'))
headers = runpy.run_path(str(WIFI / 'tests/kernel_network_headers.py'))
supplicant = runpy.run_path(str(WIFI / 'macos27/build-supplicant.py'))
addon = runpy.run_path(str(WIFI / 'macos27/build-addon.py'))
MachO = runpy.run_path(str(SCRIPTS / 'dagu-gop-display.py'))['MachO']
PROFILE = {'UNIXNU_XNU_TARGET': 'macosx', 'UNIXNU_XNU_ARCH': 'arm64e', 'UNIXNU_IOS_VERSION': '27.0'}


class WifiBuildTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)

    def test_network_header_selection(self):
        framework, fallback = self.work / 'Kernel.framework', self.work / 'overlay'
        private = framework / 'PrivateHeaders'
        source = self.work / 'xnu'
        digest = hashlib.sha256()
        # Synthetic content exercises selection only. A real build always uses
        # the Apple revision digest from kernel_network_headers.py.
        for name in sorted(headers['HEADERS']):
            path = source / 'bsd' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            data = name.encode() + b'\n'
            if name == 'sys/kern_event_private.h':
                data = (b'int\tkev_post_msg(struct kev_msg *event);\n'
                        b'struct kern_event_pcb { lck_mtx_t evp_mtx; };\n')
            path.write_bytes(data)
            digest.update(name.encode() + b'\0' + hashlib.sha256(data).digest())
        select = headers['select']
        with self.assertRaisesRegex(SystemExit, 'public SDK alone'):
            select(framework, fallback, [source])
        self.assertFalse(fallback.exists())
        with patch.dict(select.__globals__, SHA256=digest.hexdigest()):
            self.assertEqual(select(framework, fallback, [source]), fallback)
            self.assertTrue((fallback / 'sys/kern_control_private.h').is_file())
            events = (fallback / 'sys/kern_event_private.h').read_bytes()
            self.assertIn(b'int\tkev_post_msg(struct kev_msg *event);', events)
            self.assertNotIn(b'kern_event_pcb', events)
            self.assertNotIn(b'lck_mtx_t', events)
            (source / 'bsd/sys/kpi_mbuf.h').write_bytes(b'drift')
            with self.assertRaisesRegex(SystemExit, 'public SDK alone'):
                select(framework, self.work / 'bad', [source])
        framework.mkdir()
        fallback.rename(private)
        self.assertEqual(select(framework, fallback, []), private)

    def test_supplicant_control_contract(self):
        check = supplicant['check_contract']
        mirror = (WIFI / 'DaguWifiAbiMirror.h').read_text(encoding='utf-8')
        driver_source = 'os_strcmp(ifname, "en0"); .name = "sheng"'
        check(mirror, driver_source)
        with self.assertRaisesRegex(SystemExit, 'NW_CONTROL_VERSION'):
            check(mirror.replace('NW_CONTROL_VERSION 1', 'NW_CONTROL_VERSION 9'), driver_source)
        with self.assertRaisesRegex(SystemExit, 'en0'):
            check(mirror, driver_source.replace('en0', 'en1'))

    def test_supplicant_target(self):
        def image(subtype=2, platform=1):
            header = struct.pack('<8I', 0xfeedfacf, 0x100000c, subtype, 2, 1, 24, 0, 0)
            return header + struct.pack('<6I', 0x32, 24, platform, 27 << 16, 0, 0)
        check = supplicant['check_macho']
        check(image())
        for failure in (image(subtype=0), image(platform=2), image()[:-1], b''):
            with self.assertRaises(SystemExit):
                check(failure)

    def test_supplicant_staging_is_inactive_and_has_no_networks(self):
        spec = supplicant['daemon']()
        self.assertTrue(spec['Disabled'])
        self.assertFalse(spec['RunAtLoad'])
        self.assertEqual(spec['ProgramArguments'], [
            '/' + supplicant['PROGRAM'], '-i', 'en0', '-D', 'sheng', '-c',
            '/' + supplicant['CONFIG'], '-s'])
        self.assertEqual(supplicant['SETTINGS'], b'ap_scan=1\n')
        for key in ('PROGRAM', 'CONFIG', 'PLIST'):
            path = self.work / supplicant[key]
            path.parent.mkdir(exist_ok=True, parents=True)
            path.touch()
        (self.work / supplicant['PLIST']).write_bytes(plistlib.dumps(spec))
        (self.work / supplicant['CONFIG']).write_bytes(b'ap_scan=2\n')
        with self.assertRaisesRegex(SystemExit, 'network configuration'):
            supplicant['verify'](self.work)
        (self.work / 'unexpected').touch()
        with self.assertRaisesRegex(SystemExit, 'unexpected staged files'):
            supplicant['verify'](self.work)

    def test_optional_wifi_addon_is_separate_and_disabled(self):
        # Substitute only the three Xcode tools. Exercise the real staging
        # checks, arm64e deployment, binary codec and upstream addon reader.
        root, out = self.work / 'ROOT', self.work / 'wifi-only.bin'
        executable = (struct.pack('<8I', 0xfeedfacf, 0x100000c, 2, 2, 1, 24, 0, 0)
                      + struct.pack('<6I', 0x32, 24, 1, 27 << 16, 0, 0))
        daemon = supplicant['daemon']()
        expected = [(supplicant['PROGRAM'], 0o755, executable),
                    (supplicant['CONFIG'], 0o644, b'ap_scan=1\n'),
                    (supplicant['PLIST'], 0o644, plistlib.dumps(daemon))]
        for name, _, body in expected:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(body)
        symbols = '_wpa_driver_sheng_ops _nw_control_client_open _nw_control_client_exchange'
        reader = runpy.run_path(str(DEVICE.parent / 'UniXNU/scripts/addon-add-dir.py'))['read']
        process = addon['process']
        with patch.object(subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'codesign')):
            with self.assertRaises(subprocess.CalledProcessError):
                process(root, out, True)
            self.assertFalse(out.exists())
        with patch.object(subprocess, 'run'), patch.object(subprocess, 'check_output', return_value=''):
            with self.assertRaisesRegex(SystemExit, 'missing sheng backend symbol'):
                process(root, out, True)
            self.assertFalse(out.exists())
        with patch.object(subprocess, 'run') as tool, \
                patch.object(subprocess, 'check_output', return_value=symbols) as nm:
            digest = process(root, out, True)
            self.assertEqual([call.args[0][0] for call in tool.call_args_list], ['codesign', 'plutil'])
            self.assertEqual(nm.call_args.args[0][:3], ['xcrun', 'nm', '-gU'])
            self.assertEqual(reader(out), expected)
            self.assertTrue(daemon['Disabled'])
            self.assertFalse(daemon['RunAtLoad'])
            self.assertEqual(digest, hashlib.sha256(out.read_bytes()).hexdigest())
            self.assertEqual(digest, process(root, out, False))
            with self.assertRaisesRegex(SystemExit, 'preserving existing'):
                process(root, out, True)
            out.write_bytes(b'X' + out.read_bytes()[1:])
            with self.assertRaisesRegex(SystemExit, 'differs'):
                process(root, out, False)
            out.write_bytes(out.read_bytes() + b'extra')
            with self.assertRaisesRegex(SystemExit, 'differs'):
                process(root, out, False)

    def test_optional_wifi_addon_rejects_unsafe_inputs(self):
        root, out = self.work / 'ROOT', self.work / 'wifi-only.bin'
        files = {key: root / supplicant[key] for key in ('PROGRAM', 'CONFIG', 'PLIST')}
        for path in files.values():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        files['CONFIG'].write_bytes(supplicant['SETTINGS'])
        files['PLIST'].write_bytes(plistlib.dumps(supplicant['daemon']()))

        def rejected(reason):
            with self.assertRaisesRegex(SystemExit, reason):
                addon['process'](root, out, True)
            self.assertFalse(out.exists())

        rejected('Mach-O')
        files['PLIST'].write_bytes(plistlib.dumps(dict(supplicant['daemon'](), Disabled=False)))
        rejected('launchd')
        files['CONFIG'].write_bytes(b'network={}\n')
        rejected('network configuration')
        (root / 'firmware.bin').touch()
        rejected('unexpected staged files')
        files['PROGRAM'].unlink()
        rejected('missing or linked')

    def test_profile_selection_and_partial_abi(self):
        tree, checkout = self.work / 'tree', self.work / 'checkout'
        resolve = driver['resolve_abi']
        plan = driver['build_plan']
        self.assertEqual(resolve(tree, checkout), (None, None, []))
        self.assertEqual(plan(True, None)[2], ['-DDAGU_WIFI_PROBE_ONLY=1'])
        include = checkout / 'include'
        include.mkdir(parents=True)
        archive = checkout / driver['ATH11K_ARCHIVE']
        archive.touch()
        self.assertTrue(resolve(tree, checkout)[2])
        for name in driver['ATH11K_PROBE_HEADERS']:
            (include / name).touch()
        self.assertEqual(resolve(tree, checkout), (include, archive, []))
        self.assertEqual(plan(True, archive)[:2], plan(False, None)[:2])
        self.assertEqual(plan(True, archive)[2], ['-DDAGU_WIFI_MACOS_IFNET_ONLY=1'])
        self.assertEqual(plan(False, archive)[2], [])
        self.assertEqual(plan(False, None)[2], [])
        self.assertIn('DaguWifiNet.cpp', plan(True, archive)[0])
        self.assertIn('DaguWifiStack.cpp', plan(False, None)[0])
        (tree / 'include').mkdir(parents=True)
        (tree / 'include/nw_abi.h').touch()
        self.assertTrue(resolve(tree, checkout)[2])
        with patch.dict(os.environ, PROFILE):
            self.assertEqual(driver['toolchain_flags'](None),
                             ['-target', 'arm64e-apple-ios27.0', '-mkernel'])

    def test_firmware_assembly_flags(self):
        flags = driver['toolchain_flags']
        target = '--target=arm64e-apple-ios27.0.0'
        record = {'arguments': ['clang++', '-std=gnu++2b', target, '-mkernel', '-fapple-kext',
                                '-isysroot', '/sdk', '-Werror', '-DIGNORE=1']}
        with patch.dict(os.environ, PROFILE):
            self.assertEqual(flags(record), [target, '-isysroot', '/sdk', '-mkernel'])
            self.assertEqual(flags({'arguments': ['-isysroot', '/sdk']}),
                             ['-target', 'arm64e-apple-ios27.0', '-isysroot', '/sdk', '-mkernel'])
        with patch.dict(os.environ, {'UNIXNU_XNU_TARGET': 'iphoneos'}):
            ipad = '--target=arm64-apple-ios17.0.0'
            self.assertEqual(flags({'arguments': [ipad, '-mkernel']}), [ipad])

    def test_arm64e_abi_flags_must_match_xnu(self):
        # Both headers have the same arm64e CPU, low subtype, platform and deployment.
        # Only the kernel ABI bit differs. A subtype & 0xff comparison misses it.
        def image(subtype):
            header = struct.pack('<8I', 0xfeedfacf, 0x100000c, subtype, 1, 1, 24, 0, 0)
            return header + struct.pack('<6I', 0x32, 24, 2, 27 << 16, 0, 0)
        with patch.dict(os.environ, PROFILE):
            target = runpy.run_path(str(DEVICE.parent / 'UniXNU/scripts/kernel_target.py'))
        (self.work / 'IOPlatformExpert.cpo').write_bytes(image(0xc0000002))
        gate = driver['kernel_object_gate']({'directory': self.work}, target['check_object'])
        gate(image(0xc0000002), 'driver.o')
        for wrong in (0x80000002, 0xc1000002):
            with self.assertRaisesRegex(SystemExit, f'blob.o.*{wrong:#010x}.*0xc0000002'):
                gate(image(wrong), 'blob.o')

    def test_bsd_and_llvm_archive_indexes(self):
        names = driver['object_members']
        for index in ("", "__.SYMDEF\n", "__.SYMDEF SORTED\n", "__.SYMDEF_64 SORTED\n"):
            self.assertEqual(names(index + "a.o\nb.o\n", "probe.a"), ["a.o", "b.o"])
        for bad in ("", "__.SYMDEF", "a.o\na.o", "a.o\n__.SYMDEF", "other", "../a.o", "a\\b.o"):
            with self.assertRaises(SystemExit):
                names(bad, "probe.a")

    def test_network_contract(self):
        audit = driver['check_network_symbols']
        valid = 'U _nw_wifi_start\n0 T _nw_wifi_start\n0 S _nw_wifi_stats\nU _nw_wifi_stats'
        # UniXNU/Ath12kWifi 61c3fac, include/nw_abi.h: volatile uint64_t nw_wifi_where[4].
        valid += '\n0 S _nw_wifi_where'
        audit(valid, False)
        with self.assertRaises(SystemExit):
            audit(valid.replace('S _nw_wifi_where', 'T _nw_wifi_where'), False)
        for failure in (valid.replace('0 S', '0 T'), valid + '\nU _nw_wifi_poll',
                        valid + '\n0 T _nw_wifi_start'):
            with self.assertRaises(SystemExit):
                audit(failure, False)
        for network in ('U _nw_wifi_step', '0 T _dagu_wifi_stack_start', 'U _dagu_wifi_net_stop'):
            with self.assertRaises(SystemExit):
                audit(network, True)
        for name in driver['IPADOS_SHELLS']:
            for symbol in (f'__ZN{len(name)}{name}10gMetaClassE', f'__ZTV{len(name)}{name}'):
                with self.assertRaisesRegex(SystemExit, 'iPadOS networking class'):
                    audit(valid + f'\n0 S {symbol}', False)

    def test_ifnet_without_duplicate_macos_services(self):
        # Exercise conditional compilation of the entire TU. The BSD/XNU headers
        # are not in a host SDK, so this is a preprocessing test only.
        source = (WIFI / 'DaguWifiNet.cpp').read_text(encoding='utf-8')
        source = '\n'.join(line for line in source.splitlines() if not line.lstrip().startswith('#include'))
        if os.environ.get('ZIG'):
            clang = [os.environ['ZIG'], 'clang']
        else:
            clang = ['clang']

        def preprocess(macos):
            sources, _, flags = driver['build_plan'](macos, self.work / 'ath11k.a')
            self.assertIn('DaguWifiNet.cpp', sources)
            return subprocess.check_output([*clang, '-E', '-P', '-x', 'c++', *flags, '-'],
                                           text=True, input=source)

        mac, ipad = preprocess(True), preprocess(False)
        self.assertEqual(ipad.count('OSDefineMetaClassAndStructors('), 5)
        self.assertNotIn('OSDefineMetaClassAndStructors(', mac)
        for name in (*driver['IPADOS_SHELLS'], 'publishRegistry(', 'registerService(',
                     'DaguWLANController', 'DaguWLAN"'):
            self.assertIn(name, ipad)
            self.assertNotIn(name, mac)
        for network in ('ifnet_allocate_extended(', 'ifnet_attach(', 'ifnet_input(',
                        'nw_wifi_tx_packet(', 'nw_wifi_set_events(', 'params.ioctl = ifIoctl',
                        'dagu_wifi_net_start(', 'dagu_wifi_net_stop('):
            self.assertIn(network, mac)
            self.assertIn(network, ipad)

    def test_arm64e_probe_objects(self):
        # Real diagnostics and generated firmware assembly. Only IOKit APIs are test headers.
        if os.environ.get('ZIG'):
            zig = Path(os.environ['ZIG']).resolve(strict=True)
            clang = [zig, 'clang', '-isystem', zig.parent / 'lib/include']
            ar = [zig, 'ar']
        elif sys.platform == 'darwin':
            clang = ['xcrun', '--sdk', 'iphoneos', 'clang']
            ar = ['xcrun', '--sdk', 'iphoneos', 'ar']
        else:
            clang, ar = ['clang'], ['ar']
        with patch.dict(os.environ, PROFILE):
            target = runpy.run_path(str(DEVICE.parent / 'UniXNU/scripts/kernel_target.py'))
        sources, required, flags = driver['build_plan'](True, None)
        self.assertEqual(len(sources), 4)
        assembly, mask, size = driver['generate_blob'](self.work, self.work)
        self.assertEqual((mask, size), (0, 0))
        includes = [WIFI / 'tests/stubs', DEVICE / 'package', DEVICE / 'package/core/Common',
                    DEVICE / 'package/core', DEVICE / 'package/soc', DEVICE / 'package/drivers', WIFI]
        cxx = ['-target', target['TRIPLE'], '-mkernel', '-ffreestanding',
               '-fno-exceptions', '-fno-rtti', '-std=c++17',
               '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
               *(f'-I{path}' for path in includes), *flags]
        record = {'directory': self.work, 'arguments': cxx}
        with patch.dict(os.environ, PROFILE):
            assembler = driver['toolchain_flags'](record)
        reference = self.work / 'IOPlatformExpert.cpo'
        subprocess.run([*clang, *cxx, '-x', 'c++', '-c', '-', '-o', reference],
                       input=b'int probe(void) { return 1; }', check=True)
        gate = driver['kernel_object_gate'](record, target['check_object'])
        # The external library is C, compiled with its own flag list. Exercise
        # those flags without needing a downloaded Linux tree for this probe.
        builder = runpy.run_path(str(SCRIPTS / 'build-dagu-ath11k-wifi.py'))
        (self.work / 'shim/include').mkdir(parents=True)
        (self.work / 'shim/include/lx_pci.h').touch()
        cflags = builder['compile_flags'](self.work, target['TRIPLE'], str(self.work))
        self.assertIn('-mkernel', cflags)
        c_probe = self.work / 'ath11k_probe.o'
        subprocess.run([*clang, *cflags, '-x', 'c', '-c', '-', '-o', c_probe],
                       input=b'int ath11k_probe(void) { return 1; }', check=True)
        gate(c_probe.read_bytes(), c_probe.name)
        objects, listing, defined = [], [], set()
        for source in [*(WIFI / name for name in sources), assembly]:
            obj = self.work / (source.stem + '.o')
            options = cxx if source.suffix == '.cpp' else assembler
            subprocess.run([*clang, *options, '-c', source, '-o', obj], check=True)
            gate(obj.read_bytes(), obj.name)
            objects.append(obj)
            image = MachO(obj)
            if source.name == 'DaguWifiPhaseA.cpp':
                self.assertIn(b'unavailable: built without ath11k', image.blob)
                self.assertNotIn(b'bring en0 up', image.blob)
            for name, kind, _ in image.table():
                if kind & 1:
                    listing.append(('T ' if kind & 0xe == 0xe else 'U ') + name)
                    if kind & 0xe == 0xe:
                        defined.add(name)
        driver['check_network_symbols']('\n'.join(listing), True)
        self.assertFalse(set(required + driver['BLOB_SYMBOLS']) - defined)
        archive = self.work / 'probe.a'
        subprocess.run([*ar, 'rcs', archive, *objects, c_probe], check=True)
        driver['check_library_target'](archive, gate, ar)
        # Even a single old iPadOS object at the end of an otherwise valid archive is rejected.
        old = self.work / 'old.o'
        subprocess.run([*clang, '-target', 'arm64-apple-ios17.0', '-c', assembly, '-o', old], check=True)
        # cctools ranlib would automatically convert a mixed archive to a
        # universal binary. Append a standard ar member without rebuilding
        # the index so that we exercise validation of the actual object.
        data = old.read_bytes()
        header = f"{'old.o':16}{0:<12}{0:<6}{0:<6}{'100644':8}{len(data):<10}`\n"
        self.assertEqual(len(header), 60)
        with archive.open('ab') as stream:
            stream.write(header.encode('ascii') + data + b'\n' * (len(data) % 2))
        with self.assertRaisesRegex(SystemExit, 'old.o'):
            driver['check_library_target'](archive, gate, ar)

        archive.write_bytes(bytes.fromhex('cafebabe00000002'))
        with self.assertRaisesRegex(SystemExit, 'single-architecture'):
            driver['check_library_target'](archive, gate, ar)


if __name__ == '__main__':
    unittest.main()
