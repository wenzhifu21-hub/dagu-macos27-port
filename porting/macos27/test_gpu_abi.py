# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Read-only checks of the dagu A650 user client, independent of the display build.

Run with --unixnu PATH to require both upstream C and Rust ABI references.
Without that option, sibling checkouts are detected and missing references
are explicitly skipped. A matching wire layout does not imply a usable GPU.
"""
import argparse
from pathlib import Path
import re
import sys
import unittest
import tempfile


DEVICE = Path(__file__).resolve().parents[2]
GPU = DEVICE / 'package/drivers/Adreno650'
UNIXNU = DEVICE.parent / 'UniXNU'
REQUIRED = False
METHODS = (
    'Query BoAlloc BoMap BoFree Submit WaitFence GetTimestamp GetStatus SetMetadata '
    'GetMetadata CreateQueue CloseQueue BoCpuMap BoCpuUnmap GetDeviceInfo BoImport '
    'SetPriority Note SubmitManifest GetSurfaceGen'
).split()
FIELDS = ('HostImport', 'OwnedCoherent', 'MemoryPressure', 'SubmitManifest',
          'SubmitManifestSeed', 'StatusPage')
WIRE_SIZES = {
    'Params': 24, 'BoAlloc': 16, 'BoAllocReply': 8, 'BoImport': 16,
    'BoMap': 32, 'BoMapReply': 8, 'BoFree': 8, 'SubmitBuffer': 24,
    'Submit': 3104, 'SubmitReply': 8, 'WaitFence': 16, 'Timestamp': 8,
    'Status': 16, 'Metadata': 80, 'BoCpuMap': 8, 'BoCpuMapReply': 16,
    'BoCpuUnmap': 16, 'Queue': 8, 'QueueReply': 8, 'Priority': 8, 'Note': 128,
    'SubmitAccessLegacy': 16, 'SubmitAccess': 24, 'SubmitManifest': 4080,
    'SurfaceGenQuery': 8, 'SurfaceGenReply': 8, 'DeviceInfo': 64, 'SharedStatus': 64,
}


def source(path):
    return re.sub(r'/\*.*?\*/|//[^\n]*', '', path.read_text(encoding='utf-8'), flags=re.S)


def number(text, name):
    match = re.search(r'\b' + re.escape(name) + r'\b(?:\s*:\s*\w+)?\s*=\s*'
                      r'(0x[\da-fA-F_]+|[\d_]+)[uUlL]*\s*[,;}]', text)
    if not match:
        raise ValueError(f'missing numeric constant {name}')
    return int(match[1], 0)


def record(text, name, *, upstream=False, rust=False):
    """Canonical field names, primitive/nested types and array extents, in declaration order."""
    prefix = ('NativeAdreno' if name == 'SharedStatus' else 'NativeAdrenoAbi') if upstream else ''
    found = re.search(r'\bstruct\s+' + prefix + name + r'\s*\{([^{}]*)\}', text)
    if not found:
        raise ValueError(f'missing record {prefix}{name}')
    fields = []
    for field in found[1].split(',' if rust else ';'):
        if not field.strip():
            continue
        if rust:
            m = re.fullmatch(r'pub\s+(\w+):\s*(?:\[(\w+);\s*(\w+)\]|(\w+))', field.strip())
            if not m:
                raise ValueError(f'unrecognized Rust field in {name}: {field!r}')
            key, typ, extent = m[1], m[2] or m[4], m[3]
            if name == 'SurfaceGenReply' and key == 'surface_gen':
                key = 'gen'
        else:
            m = re.fullmatch(r'(?:struct\s+)?(\w+)\s+(\w+)(?:\[(\w+)\])?', field.strip())
            if not m:
                raise ValueError(f'unrecognized C field in {name}: {field!r}')
            typ, key, extent = m.groups()
        typ = {'char': 'u8', 'UINT32': 'u32', 'UINT64': 'u64',
               'uint32_t': 'u32', 'uint64_t': 'u64'}.get(typ, typ.removeprefix('NativeAdrenoAbi'))
        count = 1 if not extent else int(extent) if extent.isdigit() else number(text, extent)
        fields.append((key, typ, count))
    return fields


def rust_name(name):
    return re.sub(r'([a-z])([A-Z])', r'\1_\2', name).upper()


class GpuWireTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.abi = source(GPU / 'include/A650Abi.h')
        cls.client = source(GPU / 'services/A650UserClient.cpp')
        cls.publish = source(GPU / 'services/A650Publish.cpp')

    def upstream(self, relative):
        path = UNIXNU / relative
        if not path.is_file():
            if REQUIRED:
                self.fail(f'upstream source required: {path}')
            self.skipTest(f'no upstream source: {path}')
        return source(path)

    def test_dispatch(self):
        self.assertEqual(number(self.abi, 'kVersion'), 2)
        self.assertEqual(number(self.abi, 'kPluginOpenType'), 0x4147)
        self.assertEqual(number(source(GPU / 'services/A650LogPolicy.h'), 'kTunnelMagic'), 0x4e544e4c)
        self.assertEqual(number(self.client, 'kProbe'), 0xffffffff)
        for method_id, name in enumerate(METHODS, 1):
            self.assertEqual(number(self.abi, 'kMethod' + name), method_id)
            self.assertRegex(self.client, r'case\s+abi::kMethod' + name + r'\s*:')
        for bit, name in enumerate(FIELDS):
            self.assertEqual(number(self.abi, 'kParams' + name), 1 << bit)
        self.assertEqual(number(self.abi, 'kStatusPageType'), 0x53544154)
        self.assertEqual(number(self.abi, 'kStatusPageMagic'), 0x41445253)
        self.assertRegex(self.client, r'type\s*==\s*abi::kStatusPageType')
        # STAT uses memory mapping. A separate capability gates method 21.
        if 'kParamsSubmitManifestFlex' in self.publish:
            self.assertEqual(number(self.abi, 'kMethodSubmitManifestFlex'), 21)
            self.assertEqual(number(self.abi, 'kParamsSubmitManifestFlex'), 64)
            self.assertIn('case abi::kMethodSubmitManifestFlex:', self.client)

    def test_a650_geometry(self):
        for field, expected in {'chip_id': 0x06050002, 'gmem_bytes': 0x120000,
                                'highest_bank_bit': 16, 'ubwc_swizzle': 6,
                                'macrotile_mode': 1, 'ubwc_version': 4}.items():
            self.assertEqual(number(self.publish, field), expected, field)

    def test_first_open_after_initialization(self):
        publish = self.publish.split('Result PublishAccelerator(GpuDevice *device)', 1)[1]
        operations = ('gArena.Init(', 'SelfTestPerProcIsolation()', 'gInfo.params.flags = flags',
                      'FillDeviceInfoAbi(&gInfo.info)', '__atomic_store_n(&gAuxClientReady, true, __ATOMIC_RELEASE)',
                      'dagu_accelerator_set_new_user_client(&MakeUserClient)',
                      'PublishMetalAccelerator();', 'service->registerService();')
        positions = [publish.index(operation) for operation in operations]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn('agx->registerService()', publish)
        auxiliary = self.publish.split('IOReturn A650AcceleratorService::newUserClient(', 1)[1]
        self.assertLess(auxiliary.index('__atomic_load_n(&gAuxClientReady, __ATOMIC_ACQUIRE)'),
                        auxiliary.index('return MakeUserClient('))
        staged = source(GPU / 'services/AGXAccelerator.cpp')
        self.assertIn('__atomic_store_n(&gNewUserClient, fn, __ATOMIC_RELEASE)', staged)
        self.assertIn('create = __atomic_load_n(&gNewUserClient, __ATOMIC_ACQUIRE)', staged)

    def test_opt_in_before_metal_discovery(self):
        helper = self.publish.split('static void PublishMetalAccelerator()', 1)[1].split(
            'Result PublishAccelerator(', 1)[0]
        operations = ('MacMetalRequested(PE_parse_boot_argn)', 'dagu_accelerator_create()',
                      'ConfigureMacMetal(agx)', 'agx->attach(', 'agx->registerService()')
        positions = [helper.index(operation) for operation in operations]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('UINT32 flags = BaseAdrenoFlags()', self.publish)
        self.assertNotIn('flags |= abi::kParamsOwnedCoherent', self.publish)
        staged = source(GPU / 'services/AGXAccelerator.cpp')
        self.assertLess(staged.index('MacMetalRequested(PE_parse_boot_argn)'),
                        staged.index('ConfigureMacMetal(this)'))
        policy = source(GPU / 'services/A650MetalPolicy.h')
        self.assertNotIn('NativeSandboxGrantProcess', policy)
        self.assertIn('return abi::kParamsHostImport;', policy)
        self.assertRegex(policy, r'parse\("dagu-metal",[^)]*\) && metal == 1u &&\s+'
                                 r'parse\("gpu-addon",[^)]*\) && addon == 1u')

    def test_fixed_record_sizes(self):
        # Wire field widths are fixed on both platforms. No host pointer-size assumptions.
        layout = {'u8': (1, 1), 'u32': (4, 4), 'u64': (8, 8)}
        for name, expected in WIRE_SIZES.items():
            offset, align = 0, 1
            for _, typ, count in record(self.abi, name):
                size, a = layout[typ]
                align = max(align, a)
                offset = ((offset + a - 1) // a) * a + size * count
            size = ((offset + align - 1) // align) * align
            self.assertEqual(size, expected, name)
            layout[name] = (size, align)
        self.assertLessEqual(WIRE_SIZES['SubmitManifest'] + 8, 4096)

    def test_upstream_c_wire(self):
        c = self.upstream('drivers/Adreno740/NativeAdrenoABI.h')
        self.assertEqual(number(c, 'NativeAdrenoAbiVersion'), number(self.abi, 'kVersion'))
        for name in METHODS:
            self.assertEqual(number(c, 'NativeAdrenoMethod' + name), number(self.abi, 'kMethod' + name))
        for name in WIRE_SIZES:
            self.assertEqual(record(self.abi, name), record(c, name, upstream=True), name)

    def test_upstream_native_metal_wire(self):
        rust = self.upstream('drivers/NativeMetal/rust/backend-xnu-adreno/src/abi.rs')
        for key, value in {'NATIVE_ADRENO_ABI_VERSION': 2, 'NATIVE_ADRENO_PLUGIN_OPEN_TYPE': 0x4147,
                           'NATIVE_ADRENO_TUNNEL_MAGIC': 0x4e544e4c}.items():
            self.assertEqual(number(rust, key), value)
        methods = rust.split('pub mod method {', 1)[1].split('}', 1)[0]
        flags = rust.split('pub mod params_flags {', 1)[1].split('}', 1)[0]
        for name in METHODS:
            self.assertEqual(number(methods, rust_name(name)), number(self.abi, 'kMethod' + name))
        for name in FIELDS:
            self.assertEqual(number(flags, rust_name(name)), number(self.abi, 'kParams' + name))
        self.assertEqual(number(methods, 'SUBMIT_MANIFEST_FLEX'), 21)
        self.assertEqual(number(flags, 'SUBMIT_MANIFEST_FLEX'), 64)
        for name in WIRE_SIZES:
            self.assertEqual(record(self.abi, name), record(rust, name, upstream=True, rust=True), name)

    def test_staged_desktop_frontend(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/dagu"))
        from macos27_metal import stage_frontend
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in ('NativeAdrenoMetalPlugin.mm', 'NativeBridgeMetalFrontend.mm'):
                (folder / name).write_text(self.upstream('drivers/AdrenoMetal/' + name), encoding='utf8')
            stage_frontend(folder)
            frontend = (folder / 'NativeBridgeMetalFrontend.mm').read_text(encoding='utf8')
            self.assertIn('if(family>=1001 && family<2000)return NO;', frontend)
            self.assertIn('if(!strcmp(name,"supportsExtendedXR10Formats"))value=0;', frontend)
            plugin = (folder / 'NativeAdrenoMetalPlugin.mm').read_text(encoding='utf8')
            for option in ('tu_allow_concurrent_binning', 'tu_enable_fast_border_color_for_undefined_formats'):
                self.assertIn('setenv("' + option + '", "false", 1);', plugin)
            with self.assertRaises(ValueError):
                stage_frontend(folder)

    def test_native_runtime_chip_gate(self):
        root = 'drivers/NativeMetal/'
        schema = self.upstream(root + 'schema/rust/src/resource.rs')
        backend = self.upstream(root + 'rust/backend-xnu-adreno/src/lib.rs')
        self.assertIn('!is_supported_adreno_chip(dev_info.chip_id)', backend)
        body = schema.split('fn is_supported_adreno_chip(', 1)[1].split('{', 1)[1].split('}', 1)[0]
        # Report the actual whitelist separately from ABI success. Reject a new expression
        # until this audit understands it, rather than guessing which GPUs are accepted.
        self.assertRegex(body.strip(), r'^chip_id == \w+(?:\s*\|\|\s*chip_id == \w+)*$')
        chips = [number(schema, k) for k in re.findall(r'chip_id == (\w+)', body)]
        supported = number(self.publish, 'chip_id') in chips
        print('NativeMetal backend chip IDs:', ', '.join(hex(chip) for chip in chips))
        print('A650 chip gate:', 'accepted, execution still untested' if supported else
              'REJECTED by NativeMetal. Matching ABI fields do not enable rendering.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--unixnu', type=Path, help='require a checkout with Adreno740 and NativeMetal')
    args, rest = parser.parse_known_args()
    if args.unixnu:
        UNIXNU = args.unixnu.resolve()
        REQUIRED = True
    unittest.main(argv=[sys.argv[0], *rest])
