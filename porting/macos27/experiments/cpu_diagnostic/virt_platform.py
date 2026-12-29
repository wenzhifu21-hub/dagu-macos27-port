# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Three platform controls for QEMU virt. Inputs are always read-only."""
import hashlib
import struct
import sys

from check_handoff import check_arm_platform, devicetree, unpack_adt
from macos27_fileset import require
from receive_sealed_boot import check_digest
import qemu_trace as trace
import windows_boot as wb


KERNEL_MARKS = {
    '_PE_init_iokit': 'iokit',
    '_arm_vm_prot_finalize': 'vm_prot_finalize',
    '__ZN6ArmCpu5startEP9IOService': 'armcpu_start',
    '__ZN6ArmCpu6mapGicEv': 'gic_map',
    '__ZN6ArmCpu15initDistributorEv': 'gic_distributor',
    '__ZN6ArmCpu17wakeRedistributorEb': 'gic_redistributor',
    '__ZN6ArmCpu9enableGicEv': 'gic_enable',
    '__ZN6ArmCpu8startCPUEmm': 'start_secondary',
    '_ml_processor_register': 'processor_register',
    '_bsd_init': 'bsd_init',
    '_IOKitInitializeTime': 'iokit_clock',
    '_dagu_board_init_run_bsd': 'board_bsd',
    '_dagu_power_install_psci': 'psci_probe',
    '__ZN12dagu_ufsdisk17macPrepareUsbRootERNS_9MacLayoutE': 'usb_prepare',
    '_dagu_usb_root_read_pages': 'usb_read',
    '_IOKitBSDInit': 'iokit_bsd',
    '_IOFindBSDRoot': 'find_root',
    '_vfs_mountroot': 'vfs_mountroot',
    '_load_init_program': 'load_init',
    '_handle_uncategorized': 'uncategorized_exception',
    '_kern_timeout_try_panic': 'kernel_timeout',
}


def virt_adt(source, *, single):
    """Change GICv3 alone, then optionally describe a single CPU with HVC."""
    require(type(single) is bool, 'invalid topology request')
    tree = unpack_adt(source)
    check_arm_platform(tree)
    expected = dict(tree)
    node = devicetree.node

    def encode(path, props):
        return node(path.rsplit('/', 1)[1], [(k, v) for k, v in props.items() if k != 'name'])

    def replace(blob, old, new):
        require(len(new) <= len(old) and blob.count(old) == 1, 'ambiguous or missing ADT node')
        return blob.replace(old, new)

    # UniXNU ccd2dc1b scripts/qemu-entry/make-dt.py:114-127 describes the
    # virtual GIC at physical 0x08000000/0x080a0000. Keep our existing bus
    # translation and adjust only the child, never all other peripherals.
    data = bytes(source)
    changes = [('/device-tree/arm-io/intc', 'reg', struct.pack('<4Q', 0x07000000, 0x10000, 0x070a0000, 0xf60000))]
    if single:
        changes.append(('/device-tree/psci', 'method', b'hvc\0'))
    for path, prop, value in changes:
        expected[path] = {**tree[path], prop: value}
        data = replace(data, encode(path, tree[path]), encode(path, expected[path]))

    if single:
        paths = [f'/device-tree/cpus/cpu{i}' for i in range(8)]
        children = [encode(path, tree[path]) for path in paths]
        data = replace(data, node('cpus', children=children), node('cpus', children=children[:1]))
        for path in paths[1:]:
            del expected[path]
    require(unpack_adt(data) == expected, 'unexpected virtual platform difference')
    return data


def guest_copy(guest, boot_args, adt, original_length, *, single):
    """Change the bounded in-memory ADT slot and its length, leaving asset addresses unchanged."""
    size = len(guest)
    require(0 < boot_args and not boot_args % 0x4000 and adt == boot_args + 0x4000 and
            0 < original_length <= 16 << 20 and adt + original_length <= size and
            struct.unpack_from('<I', guest, boot_args + 0x68)[0] == original_length,
            'invalid guest ADT bounds')
    replacement = virt_adt(guest[adt:adt+original_length], single=single)
    require(0 < len(replacement) <= original_length and (len(replacement) < original_length) == single,
            'virtual ADT must fit the original slot')
    result = bytearray(guest)
    struct.pack_into('<I', result, boot_args + 0x68, len(replacement))
    result[adt:adt+original_length] = replacement + bytes(original_length - len(replacement))
    require(len(result) == size, 'guest layout drift')
    return result


def marks(kernel, entry_pcs):
    pcs = dict(entry_pcs)
    for family, symbols in (
        ('com.apple.kernel', KERNEL_MARKS),
        ('com.apple.driver.AppleARMPlatform', {'__ZN11AppleARMCPU5startEP9IOService': 'apple_cpu_start'}),
    ):
        addresses = kernel.symbols(family)
        for symbol, label in symbols.items():
            addr = addresses.get(symbol)
            require(addr and kernel.executable(addr) and addr not in pcs, 'missing or ambiguous ' + label)
            pcs[addr] = label
    return pcs


def ordered(stages, names):
    it = iter(stages)
    return all(item in it for item in names)


def difference(control, gic, virtual):
    """Evidence of distinct driver paths, never a boot verdict."""
    a, b, c = control['stages'], gic['stages'], virtual['stages']
    common = ['__start', '_start_first_cpu', '_arm_init', '_kernel_bootstrap_thread',
              'iokit', 'vm_prot_finalize', 'armcpu_start', 'gic_map']
    mapped = common + ['gic_distributor', 'gic_redistributor', 'processor_register', 'gic_enable']
    return (control['stop'] == 'panic' and ordered(a, common + ['apple_cpu_start', '_panic']) and
            'gic_distributor' not in a and 'apple_cpu_start' not in b and 'apple_cpu_start' not in c and
            ordered(b, mapped + ['start_secondary']) and 'bsd_init' in b and
            ordered(c, mapped + ['board_bsd', 'psci_probe']) and 'bsd_init' in c and 'start_secondary' not in c)


def compare(qemu, scratch, env, entry_pcs, kernel, layout, memory, timeout):
    require(memory['qemu_ram_mib'] == 9216 and memory['adt_tail_outside_qemu'] == 0,
            'full ADT DRAM range required')
    pcs = marks(kernel, entry_pcs)
    data = wb.read_file(scratch / 'guest.bin', 320 << 20)
    check_digest(data, layout['guest_sha256'], 'guest.bin')
    args, va = int(layout['args_pa'], 16), int(layout['args_va'], 16)
    base, adt = int(layout['kernel_pa'], 16), int(layout['adt_pa'], 16)
    size = (scratch / 'kernel.macho.adt').stat().st_size
    digests = {'physical-map-control': layout['guest_sha256']}
    for name in ('virt-gic-only', 'virt-single-cpu'):
        virtual = guest_copy(data, args-base, adt-base, size, single=name == 'virt-single-cpu')
        with (scratch / trace.PLATFORM_FILES[name]).open('xb') as fp:
            require(fp.write(virtual) == len(virtual), 'short virtual guest write')
        digests[name] = hashlib.sha256(virtual).hexdigest()
        del virtual
    del data
    results = []
    for name in digests:
        cmd = trace.platform_command(qemu, pcs, platform=name)
        parser = trace.Trace(pcs, args, va)
        stop, count = trace.capture(cmd, scratch, env, parser, timeout)
        require(parser.entering and parser.stages, 'no confirmed EL1 handoff')
        results.append(dict(platform=name, stop=stop, bytes_read=count, stages=parser.stages))
        print(f'{name} {stop} ({count} bytes)', file=sys.stderr, flush=True)
    return dict(qemu='11.2.0', zig='0.15.2', cpu='cortex-a710', counter_hz=trace.FREQUENCY,
                hardware_tested=False, macos_boot_confirmed=False, memory=memory, layout=layout,
                guest_digests=digests, observations=results,
                platform_difference_observed=difference(*results))
