"""Verify the linked Stage B kernel, including dagu providers absent in Stage A."""
import argparse
import hashlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts/dagu'))
from macos27_fileset import Fileset, require
import macos27_display as display
import macos27_hid as hid
import macos27_video as video


def check_native_link(image):
    """Check the compile baseline, without attempting to certify a CPU."""
    k = image.symbols('com.apple.kernel')
    require(not any('swpac' in symbol.lower() for symbol in k),
            'retired compatibility code linked, not a native arm64e baseline')
    # The native key storage (10 words and a ready indicator) must start
    # empty. Never read a running system or collect any runtime key material.
    addr = k.get('_native_pac_keys')
    require(addr and addr % 16 == 0 and not image.executable(addr) and image.read(addr, 88) == bytes(88),
            'missing or nonempty native arm64e startup data')
    for symbol in ('_arm_init', '_ml_enable_user_jop_key', '_ml_disable_user_jop_key',
                   '_native_exit_trace', '_sheng_sched_has_active_gpu_render', '_vr_open', '_vr_verify_block',
                   '_native_verified_block_root_authorized', '_native_verified_block_volume_device',
                   '_native_verified_block_manifest_sha384'):
        require(symbol in k and image.executable(k[symbol]), 'missing native link entry ' + symbol)
    print('PASS native arm64e and VerifiedRoot link checks (compile baseline only)')


def verify_classes(image):
    # IOBlockStorageDevice is compiled from Apple source under the distinct
    # registered name UniXNUBlockStorageDevice (dagu-ufs-disk.py).
    k = image.symbols('com.apple.kernel')
    classes = {name for name in k if name.endswith('10gMetaClassE')}
    for entry in image.entries:
        if entry == 'com.apple.kernel':
            continue
        shared = classes.intersection(image.symbols(entry))
        if entry == 'com.apple.iokit.IOStorageFamily':
            shared.discard('__ZN20IOBlockStorageDevice10gMetaClassE')
        require(not shared, f'duplicate kernel and {entry} metaclasses: {sorted(shared)}')
    require('__ZTV16IO80211Interface' not in k, 'unexpected iPadOS Wi-Fi marker')


def check_touch_reports(k, targets, *, cover=False):
    # These point at the kernel's named IOHIDFamily veneers. Only the
    # synchronous overload is implemented locally for the touch pad feature.
    sync = hid.FIXED[286].replace('11IOHIDDevice', '12DaguHidInput')
    if cover or sync in k:
        require(targets[286] == k.get(sync), 'missing dagu synchronous HID feature method')
    else:
        require(targets[286] == k.get(hid.FIXED[286]), 'unexpected legacy HID feature method')
    require(targets[297] == k.get(hid.FIXED[297]), 'changed asynchronous HID feature method')


def check(image, wifi=False, read_only=False, *, cover=False, video_surface=False):
    check_native_link(image)
    k = image.symbols('com.apple.kernel')
    pure = k['___cxa_pure_virtual']
    # Probe symbols also exist in Stage A. Require the concrete C++ providers.
    legacy = '__ZTV19NativeLegacyDisplay'
    require(legacy in k, 'no NativeLegacyDisplay in this kernel (Stage A?)')
    providers = {
        legacy: (display.SLOTS, [int(slot[1], 16) for slot in display.ABI['slots']]),
        '__ZTV14AGXAccelerator': (display.BASE, [int(slot[1], 16) for slot in display.ABI['slots'][:display.BASE]]),
    }
    handset = hid.verify(image)
    for name in ('__ZTV12DaguHidInput', '__ZTV13DaguSensorHid'):
        providers[name] = (hid.HID_SLOTS, handset['diversities'])
    for name, (count, diversity) in providers.items():
        require(name in k, f'missing provider {name}')
        table = k[name]
        targets = image.slots(table, count)
        require(pure not in targets, f'abstract provider: {name}')
        for i, expected in enumerate(diversity):
            require(image.word(table + 16 + i*8) >> 32 & 65535 == expected,
                    f'{name} slot {i} changed ABI')
        if name == legacy:
            owned = {v for s, v in k.items() if s.startswith(('__ZN19NativeLegacyDisplay', '__ZNK19NativeLegacyDisplay'))}
            for i in display.PURE:
                require(targets[i] in owned, f'unimplemented Legacy slot {i}')
            for i, method in ((470, '__ZNK19NativeLegacyDisplay19are_timings_enabledEv'),
                              (471, '__ZN19NativeLegacyDisplay25clear_up_swap_queue_gatedEv')):
                require(targets[i] == k.get(method), f'wrong display queue method at slot {i}: {method}')
        if name.endswith(('DaguHidInput', 'DaguSensorHid')):
            desc = '__ZNK' + name[5:] + '19newReportDescriptorEPP18IOMemoryDescriptor'
            require(targets[hid.DESCRIPTOR] == k.get(desc), f'missing report descriptor {desc}')
        if name == '__ZTV12DaguHidInput':
            check_touch_reports(k, targets, cover=cover)
        print(f'PASS {name}: {count} concrete slots')
    for name in ('_dagu_power_install_psci', '_dagu_ufs_macos_status_v1',
                 '_dagu_touch_probe', '_dagu_hid_button_send', '_dagu_sensors_probe',
                 '_dagu_sensor_motion_get_status', '_dagu_sensor_motion_set_enabled', '_dagu_sensor_motion_set_raw',
                 '_dagu_sensor_motion_set_orient', '_dagu_sensor_motion_set_ts_mode',
                 '_dagu_sensors_handle_command', '_native_legacy_direct_snapshot',
                 '_native_ufs_store_open', '_native_ufs_store_readv', '_dagu_accelerator_allocate', '_vr_open', '_vr_verify_block',
                 '_native_ram_block_gpu_addon', '_dagu_gpu_late_start',
                 '_dagu_accelerator_set_new_user_client', '_dagu_accelerator_create',
                 '_native_verified_block_root_authorized', '_native_verified_block_volume_device',
                 '_native_verified_block_manifest_sha384'):
        require(name in k and image.executable(k[name]), f'missing routine {name}')
    verify_classes(image)
    if video_surface or any(name.startswith(video.PREFIX) for name in k):
        video.check_link(image)
    usb = k.get('_dagu_usb_macos_read_only_v1')
    flag = b'DAGU_USB_MACOS_READ_ONLY_V1\0'
    require(usb and image.read(usb, len(flag)) == flag, 'missing macOS CDC read-only profile')
    monitor = k.get('_dagu_charger_observer')
    require(monitor and image.read(monitor, 4) == b'\x01\0\0\0', 'charging observer missing')
    cow = k.get('_dagu_data_cow_limit_bytes')
    require(cow and image.word(cow) == (512 << 20), 'missing 512 MiB volatile Data overlay')
    for value, name in enumerate(('writable', 'read_only')):
        require((f'_dagu_ufs_{name}_marker' in k) == (value == int(read_only)),
                'wrong UFS build mode or missing marker')
    if wifi:
        require('_nw_wifi_stats' in k and all(name in k and image.executable(k[name]) for name in
                ('_nw_wifi_start', '_dagu_wifi_stack_start', '_dagu_wifi_net_start')), 'ath11k missing')
    for symbol in ('_nw_wifi_stats', '_nw_wifi_where'):
        if wifi or symbol in k:
            require(symbol in k and not image.executable(k[symbol]), f'missing Wi-Fi data: {symbol}')
    print('PASS final providers, SHA-256', hashlib.sha256(image.blob).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--wifi', action='store_true')
    parser.add_argument('--read-only', action='store_true')
    parser.add_argument('--cover-hid', action='store_true', help='require the cover-aware HID provider')
    parser.add_argument('--video-surface', action='store_true', help='require verified IOSurface adapters')
    args = parser.parse_args()
    try:
        check(Fileset(args.candidate), args.wifi, args.read_only,
              cover=args.cover_hid, video_surface=args.video_surface)
    except (ValueError, KeyError) as exc:
        raise SystemExit(f'Stage B check failed: {exc}')
