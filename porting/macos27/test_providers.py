"""Host checks for the Stage A -> B handoff. Requires ../UniXNU and clang++ or ZIG."""
from __future__ import annotations

import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest


DEVICE = Path(__file__).resolve().parents[2]
BRIDGE = DEVICE / 'package/core/MacProviders'
GOP = DEVICE.parent / 'UniXNU/drivers/GopFramebuffer'
SCRIPTS = DEVICE / 'scripts/dagu'
sys.path.insert(0, str(SCRIPTS))
MachO = runpy.run_path(str(SCRIPTS / 'dagu-gop-display.py'))['MachO']

HANDOFF = {
    'native_legacy_panel_off', 'native_legacy_formats', 'native_legacy_direct_snapshot',
    'dagu_touch_probe', 'dagu_hid_button_send', 'dagu_sensors_probe', 'dagu_sensors_handle_command',
}


def compile_object(source: Path, output: Path, *flags: str) -> set[str]:
    if os.environ.get('ZIG'):
        zig = Path(os.environ['ZIG']).resolve(strict=True)
        compiler = [str(zig), 'clang', '-isystem', str(zig.parent / 'lib/include')]
    else:
        compiler = ['clang++']
    subprocess.run([*compiler, '-target', 'arm64e-apple-macos', '-ffreestanding', '-std=c++17',
                    '-fno-rtti', '-fno-exceptions', '-Wall', '-Wextra', '-Werror',
                    '-I', DEVICE / 'package/core/Common', *flags, '-c', source, '-o', output],
                   check=True)
    # External section definitions (N_EXT | N_SECT), excluding local labels.
    return {name for name, kind, _ in MachO(output).table() if kind & 0x0f == 0x0f}


class ProviderTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)

    def test_provider_handoff(self):
        recipe = (BRIDGE / 'build.mk').read_text(encoding='utf-8').replace('\\\n', ' ')
        names = re.search(r'^_DISPLAY_PROVIDERS := (.+)$', recipe, re.M)[1].split()
        self.assertEqual(set(names), HANDOFF)
        self.assertIn('FORBID_DEFINED := $(_DISPLAY_PROVIDERS)', recipe)
        self.assertIn('OVERLAP_WITH := Display Touch Sensors', recipe)
        self.assertIn('DaguWeakProviderStubs.o: dagu-refresh-providers', recipe)
        flag = re.search(r'^FLAGS_DaguWeakProviderStubs := (\S+)$', recipe, re.M)[1]
        source = BRIDGE / 'DaguWeakProviderStubs.cpp'
        obj = self.work / 'bridge.o'
        candidate = compile_object(source, obj, flag)
        final = compile_object(source, obj)
        expected = {'_' + name for name in HANDOFF}
        self.assertEqual(candidate - final, expected)
        self.assertFalse(final & expected)
        self.assertFalse(final - candidate)
        self.assertEqual(final, {'_' + name for name in
                                 re.search(r'^EXPORTS := (.+)$', recipe, re.M)[1].split()})
        self.assertIn('_native_external_display_active', final)
        for exported in candidate | final:
            self.assertFalse(exported.startswith(('_native_verified_block_', '_native_ufs_store_')), exported)
            self.assertNotIn('IOAccelerator', exported)
            self.assertFalse(exported.startswith('_nw_wifi_'), exported)

    def test_charger_observer(self):
        import tomllib
        power = DEVICE / 'package/drivers/Power'
        charger = power / 'charging'
        profile = tomllib.loads((DEVICE / 'board.toml').read_text(encoding='utf8'))
        args = profile['os_overrides']['macos-27.3-26C5035r']['payload']['kernel_args']
        self.assertEqual([a for a in args if a.startswith('dagu-chg=')], ['dagu-chg=0'])
        for observer in (False, True):
            obj = self.work / 'charger.o'
            flags = ['-Wno-unused-parameter', '-Wno-c99-designator', '-Wno-reorder-init-list',
                     '-D__printflike(a,b)=__attribute__((format(printf,a,b)))',
                     '-I', charger / 'tests/stubs', '-I', DEVICE / 'package', '-I', charger]
            if observer:
                flags.append('-DDAGU_CHARGER_OBSERVER=1')
            exported = compile_object(charger / 'DaguCharging.cpp', obj, *flags)
            self.assertIn('_dagu_charging_init', exported)
            self.assertEqual('_dagu_charger_observer' in exported, observer)
            all_names = [name for name, _, _ in MachO(obj).table()]
            for symbol in ('transportWrite', 'daguSpmiV5WriteByte'):
                self.assertEqual(any(symbol in n for n in all_names), not observer, symbol)
            self.assertTrue(any('daguSpmiV5ReadByte' in n for n in all_names))

    def test_macos_motion_sink_is_strong(self):
        sensor = DEVICE / 'package/drivers/Sensors'
        src = self.work / 'motion.cpp'
        src.write_text("""#include "DaguSensorHub.h"
#include "DaguSensorHidSink.h"
extern "C" VOID dagu_sensor_motion_set_orient(UINT8) {}
extern "C" VOID dagu_sensor_motion_set_raw(INT16,INT16,INT16) {}
extern "C" VOID dagu_sensor_motion_set_enabled(BOOL) {}
extern "C" VOID dagu_sensor_motion_set_ts_mode(UINT8) {}
extern "C" BOOL dagu_sensor_motion_get_status(DaguMotionStatus*) { return false; }
""", encoding='utf8')
        for linked in (False, True):
            obj = self.work / 'motion.o'
            includes = [f'-I{sensor / name}' for name in ('hub', 'sink', 'simulated/motion')]
            compile_object(src, obj, *includes, *(['-DDAGU_LINK_MOTION_SINK=1'] if linked else []))
            macho = MachO(obj)
            at = next(offset for command, offset, _ in macho.commands if command == 2)
            start = struct.unpack_from('<I', macho.blob, at+8)[0]
            hooks = {name: struct.unpack_from('<H', macho.blob, start + 16*i + 6)[0]
                     for i, (name, kind, _) in enumerate(macho.table())
                     if name.startswith('_dagu_sensor_motion_') and kind & 15 == 15}
            self.assertEqual(len(hooks), 5)
            self.assertEqual({bool(desc & 0x80) for desc in hooks.values()}, {not linked})

    def test_optional_display_hooks(self):
        patch = DEVICE / 'patches/dagu-display-macos27-optional.patch'
        source = self.work / 'NativeLegacyDisplay.cpp'
        shutil.copyfile(GOP / source.name, source)
        subprocess.run(['git', 'apply', '--no-index', patch], cwd=self.work, check=True)
        text = source.read_text(encoding='utf-8')
        imports = set(re.findall(r'^extern "C" [^;]*?(\w+)\b(?:\([^;]*?\))? '
                                 r'__attribute__\(\(weak_import\)\);', text, re.M))
        self.assertEqual(imports, {
            'native_adreno_fences', 'native_adreno_fences_detail', 'native_adreno_surface_fence',
            'native_adreno_register_display_wake', 'native_adreno_arm_display_watch',
            'native_adreno_disarm_display_watch', 'native_ufs_dpu_map', 'native_ufs_dpu_state',
        })
        self.assertNotIn('weak_import', (GOP / 'NativeGOPPresenter.cpp').read_text(encoding='utf-8'))
        hooks = re.findall(r'^(static constexpr [^;]*?\(\*(\w+)\)\([^;]+?\) = nullptr;)', text, re.M)
        self.assertEqual(len(hooks), 21)
        for _, name in hooks:
            # &hook would test the address of the pointer variable, always true.
            self.assertNotRegex(text, r'(?<!&)&' + name + r'\b')
        props = text.split('IOReturn setProperties(OSObject *properties) override {', 1)[1].split('}', 1)[0]
        self.assertIn('return IOMobileFramebufferLegacy::setProperties(properties);', props)
        self.assertNotIn('kIOReturnSuccess', props)
        # Compile the actual pointer declarations and the YUV availability guard
        # without needing a generated Kernel.framework or any Apple SDK.
        probe = self.work / 'optional.cpp'
        guard = re.search(r'static inline bool nativeYuvPlaneBindingsPresent\(\) \{[^}]+\}', text)[0]
        probe.write_text('\n'.join([
            '#include <stdint.h>', 'class OSObject; class IOMemoryDescriptor;',
            *(decl for decl, _ in hooks), *(f'static_assert(!{name});' for _, name in hooks),
            guard, 'extern "C" bool has_planes() { return nativeYuvPlaneBindingsPresent(); }',
        ]), encoding='utf-8')
        self.assertEqual(compile_object(probe, self.work / 'optional.o'), {'_has_planes'})

    def test_usb_recovery_policy(self):
        # Evaluate the guard from the shipping patch. Apple NVRAM calls would
        # follow at result 1. Model panic as a distinct terminal return (2).
        series = DEVICE / 'patches/xnu-12377'
        patch = 'dagu-usb-root-recovery.patch'
        self.assertIn(patch, (series / 'storage-series').read_text().splitlines())
        lines = (series / patch).read_text().splitlines()
        guard = '\n'.join(s[1:] for s in lines if s.startswith('+') and not s.startswith('+++'))
        source = self.work / 'usb-recovery.cpp'
        source.write_text("""
#define PE_parse_boot_argn(name,dest,size) (present && ((*(dest) = value), true))
#define panic(...) return 2
#define IOLog(...) (void)0
static constexpr int recovery(bool present, int value, bool reboot) {
""" + guard + """
    return 1;
}
static_assert(recovery(false, 1, true) == 1);
static_assert(recovery(true, 0, true) == 1);
static_assert(recovery(true, 1, false) == 0);
static_assert(recovery(true, 1, true) == 2);
static_assert(recovery(true, 2, true) == 2);
extern "C" int check_recovery(int value) { return recovery(true, value, true); }
""", encoding='utf8')
        self.assertEqual(compile_object(source, self.work / 'recovery.o'), {'_check_recovery'})


if __name__ == '__main__':
    unittest.main()
