"""Read-only SM8250 USB wiring and optional 26C5035r USB host ABI audit.

Inputs are two saved FDT files and, optionally, a prelinked kernel.macho.
Nothing here opens a controller, changes port roles, or creates a driver.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import struct
import sys
import tomllib
import unittest
from unittest.mock import patch


DEVICE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(DEVICE / 'scripts/dagu'), str(DEVICE.parent / 'UniXNU/scripts')]
from macos27_fileset import Fileset, require
from unixnu.devicetree import read_fdt

DTBS = DEVICE.parent / 'uefi-dagu/Resources/DTBs'
CANDIDATE = None
PMIC = '/soc/qcom,spmi@c440000/qcom,pm8150b@2'
USB = '/soc/ssusb@a600000'
HS = '/soc/hsphy@88e3000'
SS = '/soc/ssphy@88e8000'
BOARDS = {
    # HS override at +0x70, SS tuple count and raw ordered sequence digest,
    # followed by three charger properties for comparison only (not OTG settings).
    'dagu': (0xcf, 148, 'd4abb28aea61af2d9ba35d391c3a59c1f5b23946e81970023795adc1971b349c',
             (6200000, 12400000, 4500000)),
    'pipa': (0xc8, 154, 'fa5b9190435dbf8c40b6b74288be97047febef4256f4771e16c0406b9d568e47',
             (3000000, 5900000, 4470000)),
}


def read_nodes(blob):
    root = read_fdt(blob)
    nodes = {}

    def visit(node, path):
        require(path not in nodes, f'duplicate node {path}')
        nodes[path] = node
        for child in node.children:
            visit(child, path + '/' + child.name)

    visit(root, '')
    return nodes


def check_tree(nodes, board):
    def node(path):
        n = nodes.get(path)
        require(n and n.enabled(), f'{board}: missing or disabled {path}')
        return n

    def cells(path, key, expected):
        actual = node(path).cells(key)
        require(actual == expected, f'{board}: {path} {key} = {actual}, expected {expected}')

    def handle(path):
        return node(path).scalar('phandle')

    require(node('').strings('model') == [f'Qualcomm Technologies, Inc. xiaomi {board}'],
            f'wrong model for {board}')
    dwc = USB + '/dwc3@a600000'
    cells(USB, 'reg', [0xa600000, 0x100000])
    cells(USB, 'iommus', [handle('/soc/apps-smmu@15000000'), 0, 0])
    cells(dwc, 'reg', [0xa600000, 0xd93c])
    cells(dwc, 'interrupts', [0, 133, 4])
    cells(dwc, 'usb-phy', [handle(HS), handle(SS)])
    require(node(dwc).strings('compatible') == ['snps,dwc3'] and
            node(dwc).strings('dr_mode') == ['drd'] and
            node(dwc).strings('maximum-speed') == ['super-speed'], 'unexpected DWC3 capability')
    require(node(HS).strings('compatible') == ['qcom,usb-hsphy-snps-femto'] and
            node(SS).strings('compatible') == ['qcom,usb-ssphy-qmp-dp-combo'], 'unexpected PHY')
    cells(HS, 'reg', [0x88e3000, 0x110, 0x88e2000, 4])
    cells(SS, 'reg', [0x88e8000, 0x3000])
    for path, rail, number in [(HS, 'vdd', 5), (HS, 'vdda18', 12), (HS, 'vdda33', 2),
                               (SS, 'vdd', 18), (SS, 'core', 9)]:
        regulator = f'/soc/rsc@18200000/rpmh-regulator-ldoa{number}/regulator-pm8150-l{number}'
        cells(path, rail + '-supply', [handle(regulator)])
    eud = '/soc/qcom,msm-eud@ff0000'
    require('qcom,secure-eud-en' in node(eud).properties, 'EUD ownership changed')
    cells(eud, 'reg', [0x88e0000, 0x2000, 0x88e2000, 0x1000])
    hs_value, triples, digest, charger = BOARDS[board]
    for key, first in [('qcom,param-override-seq', 0x67), ('qcom,global-param-override-seq', 0xfb)]:
        cells(HS, key, [first, 0x6c, hs_value, 0x70, 0x73, 0x74])
    sequence = node(SS).properties['qcom,qmp-phy-init-seq']
    require(len(sequence) == triples * 12 and hashlib.sha256(sequence).hexdigest() == digest,
            f'{board}: changed QMP PHY tuning')
    for path, prop in [(USB, 'qcom,force-gen1'), (dwc, 'snps,close-u1u2-function'),
                       (SS, 'usb3,eyegram-tuning')]:
        require((prop in node(path).properties) == (board == 'pipa'), f'{board}: changed {prop}')

    pd, smb = PMIC + '/qcom,usb-pdphy@1700', PMIC + '/qcom,qpnp-smb5'
    cells(PMIC, 'reg', [2, 0])
    cells(smb + '/qcom,typec@1500', 'reg', [0x1500, 0x100])
    cells(pd, 'reg', [0x1700, 0x100])
    cells(USB, 'extcon', [handle(pd), handle(eud)])
    cells(smb, 'qcom,usbpd-phandle', [handle(pd)])
    for name in ('vbus', 'vconn'):
        cells(pd, name + '-supply', [handle(smb + '/qcom,smb5-' + name)])
    pins = '/soc/pinctrl@f000000'
    cells(smb, 'vbus-disable-gpio', [handle(pins), 74, 0])
    cells(smb, 'pinctrl-0', [handle(pins + '/vbus_disable/usb_vbus_suspend')])
    for state, level in [('active', 'high'), ('suspend', 'low')]:
        path = pins + '/vbus_disable/usb_vbus_' + state
        config = node(path + '/config')
        require(config.strings('pins') == ['gpio74'] and 'output-' + level in config.properties,
                f'{board}: VBUS inhibit pin changed')
        cells(smb, 'pinctrl-' + ('1' if state == 'active' else '2'), [handle(path)])
    for key, value in zip(('qcom,usb-icl-ua', 'qcom,fcc-max-ua', 'qcom,fv-max-uv'), charger):
        cells(smb, key, [value])
    mux = '/soc/i2c@884000/fsa4480@42'
    cells(mux, 'reg', [0x42])
    require(node(mux).strings('compatible') == ['qcom,fsa4480-i2c'], 'unexpected Type-C mux')
    return f'{board}: HS +0x70={hs_value:#x}, SS {triples} tuples, PM8150B, GPIO74, FSA4480'


HOST = 'com.apple.iokit.IOUSBHostFamily'
XHCI = 'com.apple.driver.usb.AppleUSBXHCI'
UUIDS = {
    HOST: '006f5088f6b03868b32a87cecc603d6c',
    XHCI: 'aee2f9cc8388377f8f4199f7dfb327ec',
    'com.apple.driver.usb.AppleUSBHub': '3716f420c9c833e48e9fb3da1c530ac1',
    'com.apple.driver.usb.AppleUSBHostCompositeDevice': '81d940ba98073bd29b2aeca81247dd20',
    'com.apple.driver.usb.IOUSBHostHIDDevice': '562ca3ced7e730d3914f8f5ba841a057',
    'com.apple.iokit.IOHIDFamily': '80a0d112be3237aca58e70e2e290c596',
    'com.apple.driver.AppleHIDKeyboard': '8bbdba54816b3376bc59c9180c780862',
}
CONTROLLER = '22AppleUSBHostController'
CHIP = '12AppleUSBXHCI'


def page_address(image, pc, reg):
    """Decode a 26C5035r ADRP/ADD pair without using any fixed virtual address."""
    adrp, add = struct.unpack('<II', image.read(pc, 8))
    require(adrp & 0x9f00001f == 0x90000000 | reg and
            add & 0xffc003ff == 0x91000000 | (reg << 5) | reg, 'unexpected ADRP/ADD pair')
    delta = (adrp >> 29 & 3) | ((adrp >> 5 & 0x7ffff) << 2)
    return (pc & ~4095) + (((delta ^ 0x100000) - 0x100000) << 12) + (add >> 10 & 4095)


def check_class(image, entry, name, parent, size, count):
    symbols = image.symbols(entry)
    table = symbols['__ZTV' + name]
    slots = image.slots(table, count)
    require(image.word(table + 16 + 8 * count) == 0, f'{name}: extra vtable slot')
    super_class = image.word(symbols['__ZN' + name + '10superClassE'])
    require(image.base + (super_class & 0xffffffff) == parent, f'{name}: wrong superclass')
    for ctor in ('C1', 'C2'):
        # Both 26C5035r MetaClass constructors pass the instance size in w3.
        # Check the MOVZ immediate immediately before the call, never a guessed
        # padding size or the first matching integer in the kext.
        pc = symbols[f'__ZN{name}9MetaClass{ctor}Ev']
        label = name.lstrip('0123456789').encode('ascii') + b'\0'
        require(image.read(page_address(image, pc + 16, 1), len(label)) == label,
                f'{name}: wrong metaclass name in {ctor}')
        mov, call = struct.unpack('<II', image.read(pc + 32, 8))
        require(image.executable(pc) and mov == (0x52800003 | (size << 5))
                and call >> 26 == 0x25, f'{name}: unexpected instance size in {ctor}')
        # Follow BL through the fileset import stub to the constructor that
        # takes (this, class name, parent metaclass, instance size).
        stub = pc + 36 + (((call & 0x3ffffff) ^ 0x2000000) - 0x2000000) * 4
        require(image.executable(stub) and struct.unpack('<II', image.read(stub + 8, 8))
                == (0xf9400230, 0xd71f0a11), f'{name}: unexpected constructor stub')
        target = image.base + (image.word(page_address(image, stub, 17)) & 0xffffffff)
        require(target == image.symbols('com.apple.kernel')['__ZN11OSMetaClassC2EPKcPKS_j'],
                f'{name}: wrong OSMetaClass constructor')
    for index, method in [(22, '4freeEv'), (77, '4initEP12OSDictionary'), (190, '5startEP9IOService')]:
        require(slots[index] == symbols['__ZN' + name + method], f'{name}: slot {index}')
    return slots


def check_kernel(image):
    for entry, uuid in UUIDS.items():
        require(image.uuid(entry) == uuid, f'{entry}: wrong 26C5035r UUID')
    kernel = image.symbols('com.apple.kernel')
    host = image.symbols(HOST)
    xhci = image.symbols(XHCI)
    a = check_class(image, HOST, CONTROLLER, kernel['__ZN9IOService10gMetaClassE'], 0x600, 385)
    b = check_class(image, XHCI, CHIP, host['__ZN22AppleUSBHostController10gMetaClassE'], 0xf88, 427)
    require(a[292] == b[292] == host['__ZNK22AppleUSBHostController17defaultPowerStateEv'],
            'defaultPowerState slot changed')
    require(a[336] == kernel['___cxa_pure_virtual'], 'host DMA slot is no longer abstract')
    for index, method in [(336, '13getDMACommandEjj'), (417, '9regRead16Eyj'),
                          (418, '9regRead32Eyj'), (419, '9regRead64Eyj'),
                          (420, '10regWrite32Eyjj'), (421, '10regWrite64Eyjy'),
                          (426, '22executePendingCommandsEP18AppleUSBXHCIDevice')]:
        require(b[index] == xhci['__ZN' + CHIP + method], f'xHCI slot {index}: {method}')
    return '26C5035r: 7 kext UUIDs, AppleUSBHostController 0x600/385, AppleUSBXHCI 0xf88/427'


class HostTests(unittest.TestCase):
    def test_device_trees(self):
        for board in BOARDS:
            with self.subTest(board=board):
                nodes = read_nodes((DTBS / (board + '.dtb')).read_bytes())
                print('PASS', check_tree(nodes, board))

    def test_wrong_phy_and_inhibit_are_rejected(self):
        nodes = read_nodes((DTBS / 'dagu.dtb').read_bytes())
        pipa = read_nodes((DTBS / 'pipa.dtb').read_bytes())
        for path, prop, error in [(HS, 'qcom,param-override-seq', 'param-override'),
                                  (SS, 'qcom,qmp-phy-init-seq', 'QMP PHY'),
                                  (PMIC + '/qcom,qpnp-smb5', 'vbus-disable-gpio', 'vbus-disable')]:
            value = pipa[path].properties[prop] if path in (HS, SS) else bytes(12)
            with patch.dict(nodes[path].properties, {prop: value}), self.assertRaisesRegex(ValueError, error):
                check_tree(nodes, 'dagu')

    def test_console_remains_the_only_requested_usb_role(self):
        board = tomllib.loads((DEVICE / 'board.toml').read_text(encoding='utf-8'))
        args = board['os_overrides']['macos-27.3-26C5035r']['payload']['kernel_args']
        controls = [a for a in args if any(word in a.lower() for word in ('usb', 'xhci', 'otg', 'vbus'))]
        self.assertCountEqual(controls, ['dagu-usb=1', 'dagu-usb-id=apple'])

    def test_candidate(self):
        if CANDIDATE is None:
            self.skipTest('pass --candidate kernel.macho for the fileset audit')
        image = Fileset(CANDIDATE)
        print('PASS', check_kernel(image))
        # Negative controls change only the in-memory lookup, never the fileset.
        xhci = image.symbols(XHCI)
        with patch.dict(xhci, {'__ZN12AppleUSBXHCI9regRead64Eyj': 0}), \
                self.assertRaisesRegex(ValueError, 'slot 419'):
            check_kernel(image)
        parent = image.symbols('com.apple.kernel')['__ZN9IOService10gMetaClassE']
        with self.assertRaisesRegex(ValueError, 'instance size'):
            check_class(image, HOST, CONTROLLER, parent, 0x8b8, 385)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dtb-dir', type=Path, default=DTBS)
    parser.add_argument('--candidate', type=Path)
    args, rest = parser.parse_known_args()
    DTBS, CANDIDATE = args.dtb_dir, args.candidate
    unittest.main(argv=[sys.argv[0], *rest])
