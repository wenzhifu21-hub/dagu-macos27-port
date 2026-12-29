#!/usr/bin/env python3
"""Offline tests for dagu on a Windows development PC. Does not open a device."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

DEVICE = Path(__file__).resolve().parents[2]
HERE = 'porting/macos27/'
DAGU = 'scripts/dagu/'
UFS = 'package/drivers/UfsDisk/tests/'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zig', default=os.environ.get('ZIG', 'zig'))
    parser.add_argument('--candidate', type=Path, help='optional 26C5035r prelink for display and HID ABI tests')
    parser.add_argument('--final', action='store_true', help='also require Stage B providers and the three storage pins')
    parser.add_argument('--xnu', type=Path, help='optional standalone XNU checkout for exact patch replay')
    parser.add_argument('--mu', type=Path, help='Mu_Basecore cfb93724 for the EFI cross-build and C tests')
    parser.add_argument('--gop', type=Path, help='separate pinned GraphicsOutput.h for a partial Mu checkout')
    args = parser.parse_args()
    if os.name != 'nt' or sys.version_info < (3, 11) or not __debug__:
        parser.error('use Windows Python 3.11+ without -O')
    if args.final and not args.candidate:
        parser.error('--final needs --candidate')
    if args.gop and not args.mu:
        parser.error('--gop needs --mu')
    zig = shutil.which(args.zig)
    if not zig or not shutil.which('git') or not shutil.which('openssl'):
        parser.error('install Zig 0.15.2, Git and OpenSSL 3, or set their paths')
    if not (DEVICE.parent / 'UniXNU/kits/VerifiedRoot/src/verified_root.c').is_file():
        parser.error('missing sibling UniXNU or submodules')
    jobs = [
        [HERE + 'check_macos_static.py'],
        [DAGU + 'check-modules.py', '--defconfig', 'configs/dagu_macos_defconfig', '--check-unixnu-clean'],
        [HERE + 'test_native_profile.py'],
        [HERE + 'test_patch_chain.py'],
        [HERE + 'experiments/cpu_diagnostic/test_diagnose.py'],
        [HERE + 'experiments/efi_probe/test_read_report.py'],
        [HERE + 'experiments/efi_probe/test_pack.py'],
        [UFS + 'test_build_mode.py'],
        [HERE + 'test_trust.py'],
        [HERE + 'test_dualboot.py'],
        [HERE + 'test_gpu_abi.py', '--unixnu', '../UniXNU'],
        [HERE + 'test_a650_firmware.py'],
        [HERE + 'experiments/test_macos_refresh.py'],
        ['package/drivers/Display/tests/test_gop_lifetime.py'],
        ['package/drivers/Touch/tests/test_hid_model.py'],
        *[[HERE + 'test_' + name + '.py'] for name in (
            'modules', 'providers', 'ath11k_sources', 'wifi_build', 'macos_hooks',
            'macos_image', 'macos_root', 'local_root', 'windows_boot', 'windows_ipsw', 'recover_signed_root',
            'receive_sealed_boot', 'serve_usb_root', 'ram_firmware', 'storage_abi')],
        [UFS + 'test_mac_windows.py'],
        [UFS + 'test_data_cow.py'],
        ['package/drivers/UfsDisk/experimental/test_usb_root.py'],
        ['package/drivers/UfsDisk/experimental/test_usb_bot.py'],
        ['package/drivers/UfsDisk/experimental/UsbStorage/tests/test_usb_storage.py'],
        [HERE + 'check_usb_roundtrip.py'],
        [HERE + 'run_windows_drivers.py'],
    ]
    audio = [HERE + 'test_audio_abi.py']
    jobs.append(audio)
    if args.xnu:
        jobs.append([HERE + 'check_patch_chain.py', '--framework', '../UniXNU', '--device', '.',
                     '--xnu', args.xnu.resolve(strict=True), '--temp-root', DEVICE.parent])
    if args.mu:
        probe = [HERE + 'experiments/efi_probe/test_probe.py', '--mu', args.mu.resolve(strict=True)]
        if args.gop:
            probe += ['--gop', args.gop.resolve(strict=True)]
        jobs.append(probe)
    if args.candidate:
        kernel = args.candidate.resolve(strict=True)
        audio += ['--candidate', kernel]
        jobs += [[HERE + 'test_darwinboot_parser.py', '--candidate', kernel],
                 [DAGU + 'test_macos27_hid.py', '--candidate', kernel],
                 [DAGU + 'test_macos27_video.py', '--candidate', kernel],
                 [HERE + 'test_display_abi.py', '--candidate', kernel],
                 [HERE + 'test_usb_host.py', '--candidate', kernel],
                 ['package/drivers/UfsDisk/experimental/UsbStorage/tests/check_usb_components.py', kernel]]
        if args.final:
            jobs += [[HERE + 'test_storage_abi.py', '--candidate', kernel],
                     [HERE + 'check_final_kernel.py', '--wifi', '--read-only', kernel]]
    out = DEVICE / 'out'
    out.mkdir(exist_ok=True)
    failed = []
    with tempfile.TemporaryDirectory(prefix='host-', dir=out) as work:
        env = dict(os.environ, ZIG=str(Path(zig).resolve()), TEMP=work, TMP=work, PYTHONUTF8='1',
                   PYTHONDONTWRITEBYTECODE='1', ZIG_LOCAL_CACHE_DIR=str(Path(work) / 'local'),
                   ZIG_GLOBAL_CACHE_DIR=str(Path(work) / 'global'))
        for job in jobs:
            print('==', *job, flush=True)
            if subprocess.run([sys.executable, *job], cwd=DEVICE, env=env).returncode:
                failed.append(job[0])
    if failed:
        raise SystemExit('FAILED: ' + ', '.join(failed))
    print(f'PASS: {len(jobs)} host commands. No XNU build, boot or hardware test.')


if __name__ == '__main__':
    main()
