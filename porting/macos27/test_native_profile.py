"""Synthetic regressions for the native arm64e compile baseline."""
import copy
import hashlib
import tomllib
import unittest
from unittest.mock import Mock

import check_macos_static as profile
from check_final_kernel import check_native_link


class NativeProfile(unittest.TestCase):
    def setUp(self):
        self.inputs = [(profile.REPO / f).read_text(encoding='utf8') for f in (
            'configs/dagu_macos_defconfig', 'scripts/dagu/dagu.mk',
            'package/core/MacProviders/build.mk', 'package/core/Board/DaguBoardInit.cpp')]
        self.board = tomllib.loads((profile.REPO / 'board.toml').read_text(encoding='utf8'))

    def test_inputs(self):
        profile.validate_profile(self.board, *self.inputs)
        for index, suffix in ((0, 'CONFIG_XNU_SW_PAC=y'), (0, 'CONFIG_XNU_OWNER_ROOT_TRUST=n'),
                              (1, 'include $(DEVICE)/package/drivers/SwPac/build.mk'),
                              (2, 'SRCS += PipaSwPac.cpp'), (3, 'dagu_swpac_probe_and_init();')):
            with self.subTest(index=index, suffix=suffix), self.assertRaises(ValueError):
                inputs = self.inputs[:]
                inputs[index] += '\n' + suffix
                profile.validate_profile(self.board, *inputs)
        for name in ('OWNER_ROOT_TRUST', 'OWNER_BOOT_MANIFEST', 'OWNER_ROOT_AUDIT', 'KERNEL_CHAINED_FIXUPS'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                bad = self.inputs[0].replace('CONFIG_XNU_' + name + '=y', 'CONFIG_XNU_' + name + '=n')
                profile.validate_profile(self.board, bad, *self.inputs[1:])

    def test_boot_args_and_archive(self):
        for arg in ('swpac=1', 'sw-pac=1', 'nopac', 'cs_enforcement_disable=1'):
            board = copy.deepcopy(self.board)
            board['os_overrides'][profile.PROFILE]['payload']['kernel_args'].append(arg)
            with self.subTest(arg=arg), self.assertRaises(ValueError):
                profile.validate_profile(board, *self.inputs)
        with self.assertRaises(ValueError):
            bad = self.inputs[0].replace('/libMacProviders.a', '/libSwPac.a')
            profile.validate_profile(self.board, bad, *self.inputs[1:])

    def test_manifest_order_name_contents(self):
        data = [b'a\n', b'b\n']
        names = ['A', 'B']
        pin = hashlib.sha256(b'A\0' + hashlib.sha256(data[0]).digest() +
                             b'B\0' + hashlib.sha256(data[1]).digest()).hexdigest()
        profile.check_manifest(names, data, pin)
        profile.check_manifest(names, [b'a\r\n', b'b\n'], pin)
        for keys, patches in ((names[::-1], data[::-1]), (names, data[::-1]),
                              (['A', 'C'], data), (names, [b'a\n', b'b ']), (names, data[:1])):
            with self.subTest(keys=keys, patches=patches), self.assertRaises(ValueError):
                profile.check_manifest(keys, patches, pin)

    @staticmethod
    def image():
        image = Mock()
        image.symbols.return_value = {name: 256 for name in (
            '_arm_init', '_ml_enable_user_jop_key', '_ml_disable_user_jop_key', '_native_exit_trace',
            '_sheng_sched_has_active_gpu_render', '_vr_open', '_vr_verify_block', '_native_verified_block_root_authorized',
            '_native_verified_block_volume_device', '_native_verified_block_manifest_sha384')}
        image.symbols.return_value['_native_pac_keys'] = 4096
        image.executable.side_effect = lambda v: v == 256
        image.read.return_value = bytes(88)
        return image

    def test_link_and_all_required_symbols(self):
        image = self.image()
        check_native_link(image)
        image.read.assert_called_once_with(4096, 88)
        for symbol in image.symbols.return_value:
            with self.subTest(symbol=symbol), self.assertRaises(ValueError):
                bad = self.image()
                del bad.symbols.return_value[symbol]
                check_native_link(bad)

    def test_reject_mixed_or_malformed_kernel(self):
        for name, addr in (('_pipa_swpac_probe', 256), ('_PipaSwPac', 256),
                           ('_native_pac_keys', 256), ('_native_pac_keys', 4097), ('_vr_verify_block', 4096)):
            with self.subTest(name=name, addr=addr), self.assertRaises(ValueError):
                image = self.image()
                image.symbols.return_value[name] = addr
                check_native_link(image)
        for bad in (bytes(80), b'\x01' + bytes(87), bytes(87) + b'\x01'):
            with self.assertRaises(ValueError):
                image = self.image()
                image.read.return_value = bad
                check_native_link(image)


if __name__ == '__main__':
    unittest.main()
