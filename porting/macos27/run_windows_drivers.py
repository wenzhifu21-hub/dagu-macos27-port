"""Run the device-free dagu driver tests on Windows x64.

Set ZIG to zig.exe (tested with 0.15.2), and install the MSVC x64 tools
and Windows 10/11 SDK. This runner uses Zig's Clang frontend and lld-link.
The macOS scripts remain authoritative for sanitizers, Mach-O and kernel builds.
"""

import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / 'package'
COMMON = PKG / 'core/Common'
TOUCH = PKG / 'drivers/Touch'
SENSORS = PKG / 'drivers/Sensors'
DISPLAY = PKG / 'drivers/Display'
QCOM = PKG / 'soc/Qcom'


def windows_sdk():
    import winreg

    vswhere = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft Visual Studio/Installer/vswhere.exe'
    result = subprocess.check_output([
        vswhere, '-latest', '-products', '*', '-requires', 'Microsoft.VisualStudio.Component.VC.Tools.x86.x64',
        '-property', 'installationPath', '-utf8'], encoding='utf-8-sig').strip()
    if not result:
        raise SystemExit('MSVC x64 build tools were not found by vswhere.')
    vc = Path(result) / 'VC'
    version = (vc / 'Auxiliary/Build/Microsoft.VCToolsVersion.default.txt').read_text().strip()
    tools = vc / 'Tools/MSVC' / version
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows Kits\Installed Roots') as key:
        sdk = Path(winreg.QueryValueEx(key, 'KitsRoot10')[0])
    versions = [p.name for p in (sdk / 'Include').glob('10.*') if
                (p / 'ucrt/stdio.h').is_file() and (sdk / 'Lib' / p.name / 'um/x64/kernel32.lib').is_file()
                and (sdk / 'Lib' / p.name / 'ucrt/x64/libucrt.lib').is_file()]
    if not versions:
        raise SystemExit('Missing Windows SDK UCRT or x64 libraries.')
    version = max(versions, key=lambda v: tuple(map(int, v.split('.'))))
    inc = sdk / 'Include' / version
    lib = sdk / 'Lib' / version
    return [tools / 'include', inc / 'ucrt', inc / 'shared'], [tools / 'lib/x64', lib / 'ucrt/x64', lib / 'um/x64']


def run_tests(out):
    zig = shutil.which(os.environ.get('ZIG', 'zig'))
    if not zig:
        raise SystemExit('Set ZIG to the full path to zig.exe.')
    headers, libraries = windows_sdk()
    builtin = Path(zig).resolve().parent / 'lib/include'
    if not (builtin / 'stdint.h').is_file():
        raise SystemExit(f'Missing Zig builtin headers under {builtin}')
    env = dict(os.environ, TEMP=str(out), TMP=str(out), LIB=os.pathsep.join(map(str, libraries)),
               ZIG_LOCAL_CACHE_DIR=str(out / 'local'), ZIG_GLOBAL_CACHE_DIR=str(out / 'global'))

    def run(*args):
        subprocess.run(args, cwd=out, env=env, check=True)

    def compile_unit(src, standard, includes, *options):
        obj = out / (src.name + '.obj')
        command = [zig, 'clang', '-target', 'x86_64-pc-windows-msvc', '-nostdinc',
                   '-Wall', '-Wextra', '-Werror', '-O1', '-std=' + standard]
        if standard.startswith('c++'):
            command += ['-fno-exceptions', '-fno-rtti']
        for path in (builtin, *headers):
            command += ['-isystem', path]
        run(*command, *(f'-I{path}' for path in includes), *options, '-c', src, '-o', obj)
        return obj

    def suite(name, *objects, args=()):
        print(f'== {name}', flush=True)
        exe = out / (name + '.exe')
        run(zig, 'lld-link', '/NOLOGO', '/SUBSYSTEM:CONSOLE', '/DEFAULTLIB:libcmt.lib',
            '/DEFAULTLIB:libvcruntime.lib', '/DEFAULTLIB:libucrt.lib', '/DEFAULTLIB:kernel32.lib',
            *objects, '/OUT:' + str(exe))
        run(exe, *args)

    # HWMonitor uses a monotonic clock. DebugTrace only needs getpid from unistd.
    (out / 'win_clock.h').write_text('''#include <time.h>
extern "C" __declspec(dllimport) unsigned long long __stdcall GetTickCount64();
#define CLOCK_MONOTONIC 1
static inline int clock_gettime(int clock, struct timespec *ts) {
    if (clock != CLOCK_MONOTONIC) return -1;
    const unsigned long long ms = GetTickCount64();
    ts->tv_sec = static_cast<time_t>(ms / 1000);
    ts->tv_nsec = static_cast<long>((ms % 1000) * 1000000);
    return 0;
}
''', encoding='ascii')
    (out / 'unistd.h').write_text('#include <process.h>\n#define getpid _getpid\n', encoding='ascii')
    registry = compile_unit(COMMON / 'hwmonitor/core/HwMonRegistry.cpp', 'c++20', [COMMON],
                            '-DHW_MONITOR_HOST_TEST', '-include', out / 'win_clock.h',
                            '-Wdeprecated-enum-compare-conditional')
    monitor = COMMON / 'hwmonitor'
    monitor_sources = ['core/KlogRing.cpp', 'core/HwMonLogHub.cpp', 'export/HwMonConsole.cpp',
                       'export/HwMonSysctl.cpp', 'providers/HwMonSysProviders.cpp',
                       'hud/DaguHud.cpp', 'tests/test_hwmonitor.cpp']
    suite('hwmonitor', registry, *(compile_unit(monitor / name, 'c++20', [COMMON, out],
          '-DHW_MONITOR_HOST_TEST', '-Wdeprecated-enum-compare-conditional',
          '-D_CRT_SECURE_NO_WARNINGS') for name in monitor_sources))
    concurrency = compile_unit(monitor / 'tests/test_hwmonitor_mt.cpp', 'c++20', [COMMON, out],
                               '-DHW_MONITOR_HOST_TEST', '-Wdeprecated-enum-compare-conditional')
    suite('hwmonitor_mt', registry, concurrency)
    board = PKG / 'core/Board'
    board_includes = [COMMON, COMMON / 'init', PKG, PKG / 'soc/Qcom', COMMON / 'mmio',
                      PKG / 'drivers/Video/include', SENSORS / 'hub', PKG / 'drivers/Power/battery']
    for profile in ('ipados', 'macos'):
        defs = ['-DDAGU_BOARD_INIT_HOST_TEST=1']
        if profile == 'macos':
            defs.append('-DDAGU_MACOS_EARLY_PSCI=1')
        sources = [board / 'tests/board_init_test.cpp', board / 'DaguBoardInit.cpp',
                   COMMON / 'init/DaguInitTable.cpp']
        suite('board_init_' + profile, *(compile_unit(src, 'c++20', board_includes, *defs)
                                         for src in sources))
    gpu = PKG / 'drivers/Adreno650'
    suite('dcvs_samples', registry, compile_unit(gpu / 'tests/dcvs_samples_test.cpp',
          'c++20', [COMMON], '-DHW_MONITOR_HOST_TEST'))
    for profile in ('ipados', 'macos'):
        flags = ['-DDAGU_MACOS27_ACCELERATOR=1'] if profile == 'macos' else []
        suite('metal_policy_' + profile, compile_unit(gpu / 'tests/metal_policy_test.cpp', 'c++17',
                                                     [gpu / 'include', gpu / 'services', COMMON], *flags))
    usb = PKG / 'drivers/Usb'
    suite('usb_root', compile_unit(usb / 'tests/usb_root_test.cpp', 'c++17', [COMMON, usb]))
    suite('usb_cdc', compile_unit(usb / 'tests/readonly_cdc_test.cpp', 'c++17', [COMMON, usb]))
    power = PKG / 'drivers/Power'
    charger = power / 'charging'
    suite('power_dispatch', compile_unit(power / 'tests/power_host_test.cpp', 'c++17',
                                        [COMMON, power / 'platform'], '-DDAGU_POWER_HOSTED'))
    suite('charging', registry, compile_unit(charger / 'tests/charging_host_tests.cpp', 'c++20',
                                            [PKG, COMMON, charger], '-DHW_MONITOR_HOST_TEST',
                                            '-Wdeprecated-enum-compare-conditional'))
    battery = power / 'battery'
    suite('fuel_and_pmic', compile_unit(battery / 'tests/battery_hw_test.cpp', 'c++17', [PKG, COMMON, battery]))
    suite('battery_hub', registry, compile_unit(battery / 'tests/battery_hub_test.cpp', 'c++20',
                                               [PKG, COMMON, battery], '-DHW_MONITOR_HOST_TEST',
                                               '-Wdeprecated-enum-compare-conditional'))
    for profile in ('macos', 'ipados'):
        defs = ['-DDAGU_MACOS27_BATTERY_DISPLAY=1'] if profile == 'macos' else []
        suite('power_source_' + profile, compile_unit(battery / 'tests/power_source_test.cpp',
                                                     'c++20', [COMMON, battery], *defs))
    suite('rtc', compile_unit(power / 'rtc/tests/rtc_host_tests.cpp', 'c++17', [COMMON, power / 'rtc']))
    syshook = PKG / 'core/SysHook'

    def hook_unit(relative):
        return compile_unit(syshook / relative, 'c++20', [COMMON, syshook],
                            '-DHW_MONITOR_HOST_TEST', '-DDAGU_SYSHOOK_HOST_TEST',
                            '-Wdeprecated-enum-compare-conditional', '-D_CRT_SECURE_NO_WARNINGS')

    hook_core = [registry, hook_unit('core/SysHookMount.cpp'), hook_unit('core/SysHookConsole.cpp')]
    ipados = hook_unit('profiles/SysHookProfileIpados17.cpp')
    macos = hook_unit('profiles/SysHookProfileMacos.cpp')
    profiles = hook_unit('tests/test_profiles.cpp')
    suite('syshook', *hook_core, ipados, hook_unit('tests/test_syshook.cpp'))
    suite('syshook_mac', *hook_core, macos, profiles, args=['macos-27.3-26C5035r'])
    suite('syshook_ipad', *hook_core, ipados, profiles, args=['ipados-17.7.11-21H461'])

    audio = PKG / 'drivers/Audio'
    audio_headers = [COMMON, audio / 'board', audio / 'dsp']
    def audio_unit(path):
        return compile_unit(audio / path, 'c++17', audio_headers, '-include', out / 'win_clock.h')

    suite('audio_abi', audio_unit('tests/audio_abi_test.cpp'))
    suite('audio_stream', audio_unit('tests/audio_stream_test.cpp'), audio_unit('dsp/DaguAudioStream.cpp'))

    for suffix, std in [('c', 'c11'), ('cpp', 'c++20')]:
        probe = out / ('fps.' + suffix)
        probe.write_text('''#include "DaguDispFpsTracker.h"
int fps(DaguDispFpsTracker *tracker, UINT64 now) {
    DaguDispFpsSample sample;
    dagu_disp_fps_tracker_record(tracker, now);
    dagu_disp_fps_tracker_sample(tracker, now, &sample);
    return (int)sample.fps;
}
''', encoding='ascii')
        compile_unit(probe, std, [DISPLAY, COMMON])
    suite('display', registry, compile_unit(DISPLAY / 'tests/test_dagu_disp_fps_tracker.cpp',
          'c++20', [DISPLAY, COMMON], '-DHW_MONITOR_HOST_TEST', '-Wdeprecated-enum-compare-conditional'))
    suite('display_gop_mapping', compile_unit(DISPLAY / 'tests/test_dagu_gop_mapping.cpp',
          'c++20', [DISPLAY, COMMON]))
    backlight = PKG / 'drivers/Backlight'
    backlight_includes = [backlight / 'tests/stubs', backlight, PKG, COMMON, COMMON / 'mmio']
    for profile in ('ipados', 'macos'):
        defs = ['-DDAGU_MACOS27_BACKLIGHT=1'] if profile == 'macos' else []
        suite('backlight_' + profile, compile_unit(backlight / 'tests/backlight_host_test.cpp',
              'c++20', backlight_includes, *defs))
    touch_includes = [PKG, COMMON, COMMON / 'mmio', QCOM / 'geni', QCOM, TOUCH]
    traps = ('-fsanitize=undefined', '-fsanitize-trap=undefined')
    geni = QCOM / 'geni'
    i2c = [compile_unit(geni / file, lang, touch_includes, *traps)
           for file, lang in (('QcomGeniSe.c', 'c11'), ('QcomGeniI2c.c', 'c11'),
                              ('QcomGeniI2cBus.cpp', 'c++17'))]
    suite('geni', *i2c, compile_unit(geni / 'QcomGeniSpi.c', 'c11', touch_includes, *traps),
          compile_unit(geni / 'tests/geni_test.cpp', 'c++20', touch_includes, *traps))
    amp = PKG / 'drivers/Audio'
    amp_includes = [*touch_includes, amp / 'amp']
    suite('audio_amp', *i2c,
          compile_unit(amp / 'amp/DaguCs35l41Core.c', 'c11', amp_includes, *traps),
          compile_unit(amp / 'tests/audio_amp_test.cpp', 'c++17', amp_includes, *traps))
    for test, file, language in (('cover_parse', 'test_nanosic803.c', 'c11'),
                                 ('cover_hid', 'cover_stream_test.cpp', 'c++17')):
        suite(test, compile_unit(TOUCH / 'cover' / file, language, touch_includes,
                                 '-fsanitize=undefined', '-fsanitize-trap=undefined'))
    suite('cover_bus', *i2c, compile_unit(TOUCH / 'cover/cover_bus_test.cpp', 'c++17',
                                        touch_includes, *traps))
    suite('mac_pointer', compile_unit(TOUCH / 'tests/mac_pointer_test.cpp', 'c++17', touch_includes))
    suite('mac_screen', compile_unit(TOUCH / 'tests/mac_screen_test.cpp', 'c++17', touch_includes))
    suite('pen_v2', compile_unit(TOUCH / 'tests/test_hx_pen.c', 'c11', touch_includes))
    suite('mac_pen', compile_unit(TOUCH / 'tests/mac_pen_test.cpp', 'c++17', touch_includes))
    sources = [TOUCH / 'Hx83121.c', QCOM / 'geni/QcomGeniSe.c', QCOM / 'geni/QcomGeniSpi.c']
    touch = [compile_unit(src, 'c11', touch_includes, '-ffreestanding') for src in sources]
    suite('touch', *touch, compile_unit(TOUCH / 'tests/touch_test.cpp', 'c++20', touch_includes))

    for name, deps in {
        'hw': [PKG, SENSORS / 'qcom/hall'], 'tsens': [SENSORS / 'qcom/tsens'],
        'adc5': [SENSORS / 'qcom/adc'], 'slpi': [QCOM / 'ipc', SENSORS / 'qcom/slpi'],
        'see': [QCOM / 'ipc'], 'hexfs': [SENSORS / 'qcom/slpi/fastrpc'],
        'iobuf': [SENSORS / 'qcom/slpi/fastrpc'],
        'slpi_bridge': [SENSORS / 'hub', SENSORS / 'simulated/motion', SENSORS / 'qcom/slpi'],
    }.items():
        suite('sensors_' + name, compile_unit(SENSORS / f'tests/sensors_{name}_test.cpp',
                                             'c++17', [COMMON, *deps]))

    includes = [ROOT, COMMON, COMMON / 'debug', QCOM / 'ipc', SENSORS / 'hub',
                SENSORS / 'simulated/motion', SENSORS / 'sink', out]
    opts = ['-DDAGU_SENSORS_HOSTED', '-DDEBUGUTIL_HOSTED', '-include', 'cstdlib']
    debug = [compile_unit(COMMON / f'debug/{name}.cpp', 'c++17', includes, *opts)
             for name in ('DebugUtil', 'DebugConsole', 'DebugTrace')]
    # Video host fixtures include the IO-free device/session sources directly.
    # Link the common parser, HFI, power, SCM and memory helpers just once.
    video = PKG / 'drivers/Video'
    video_includes = [video / p for p in ('include', 'codec', 'codec/H264', 'codec/HEVC',
                                          'hfi', 'core', 'services')]
    video_includes += [PKG, COMMON, COMMON / 'mmio', QCOM, QCOM / 'smmu']
    video_flags = ['-DDAGU_MMIO_HOST=1', '-fsanitize=undefined', '-fsanitize-trap=undefined',
                   '-D_CRT_SECURE_NO_WARNINGS']

    def video_unit(src):
        return compile_unit(src, 'c11' if src.suffix == '.c' else 'c++17',
                            video_includes, *video_flags)

    video_objects = [video_unit(p) for p in [
        *sorted((video / 'codec').glob('*.cpp')), *sorted((video / 'hfi').glob('*.cpp')),
        QCOM / 'rpmh/DaguRpmh.cpp', QCOM / 'scm/QcomScm.cpp', QCOM / 'scm/QcomPas.cpp',
        QCOM / 'scm/QcomMdt.c', COMMON / 'mmio/DaguMmio.cpp', QCOM / 'smmu/IoSmmuPgtable.cpp',
        QCOM / 'smmu/QcomAppsSmmu.cpp']]
    video_tests = sorted((video / 'tests').glob('test_*.cpp'))
    if len(video_tests) < 13 or video / 'tests/test_macos_surface.cpp' not in video_tests:
        raise SystemExit('Video host tests missing')
    for src in video_tests:
        suite('video_' + src.stem, video_unit(src), *video_objects, '/STACK:16777216')

    # These plists are created under the per-run temporary directory. Validate
    # all expected names even when creation or native plutil is unavailable.
    expected = {'full', 'tiny-string', 'tiny-bool', 'tiny-data', 'empty-array',
                'encs.enc', 'decs.dec', 'epba.pba', 'efds.ext'}
    samples = {f.name for f in out.glob('dagu-vtpv-*.bplist')}
    if samples != {f'dagu-vtpv-{name}.bplist' for name in expected}:
        raise SystemExit('Missing or unexpected VideoToolbox sample')
    decoded = {}
    for sample in sorted(samples):
        data = (out / sample).read_bytes()
        value = plistlib.loads(data, fmt=plistlib.FMT_BINARY)
        if not data.startswith(b'bplist00') or value is None:
            raise SystemExit('Invalid VideoToolbox plist ' + sample)
        decoded[sample.removeprefix('dagu-vtpv-').removesuffix('.bplist')] = value
    if (decoded['tiny-string'] != 'SampleDescriptionExtensionAtoms' or
            decoded['tiny-bool'] is not True or decoded['tiny-data'] != b'B' * 20 or
            decoded['empty-array'] != [] or decoded['decs.dec'] != [] or
            len(decoded['encs.enc']) != 2 or decoded['full']['Str'] != 'hello bplist' or
            decoded['full']['Real'] != 1.5 or decoded['full']['Nested']['flag'] is not False or
            not all(isinstance(decoded[k], dict) and decoded[k] for k in ('epba.pba', 'efds.ext'))):
        raise SystemExit('VideoToolbox sample contents changed')
    print(f'PASS: {len(video_tests)} Video suites and {len(samples)} binary plist samples')

    perf = PKG / 'drivers/Performance'
    perf_flags = ['-DHW_MONITOR_HOST_TEST', '-DDEBUGUTIL_HOSTED', '-Wdeprecated-enum-compare-conditional']
    for area, name in (('governor', 'dvfs'), ('epss', 'epss'), ('thermal', 'thermal')):
        deps = [PKG, COMMON, perf / area]
        obj = compile_unit(perf / area / f'tests/{name}_core_test.cpp', 'c++20', deps, *perf_flags)
        if name == 'thermal':
            shell = compile_unit(perf / area / 'DaguThermal.cpp', 'c++20', deps, *perf_flags)
            suite(name, obj, registry, shell, debug[0])
        elif name == 'epss':
            suite(name, obj, registry)
        else:
            suite(name, obj)
    # COFF rejects duplicate weak externals from the hub header. Compile each
    # suite with its original hub implementation in a single translation unit.
    for name in ('sink', 'motion', 'hub', 'tsens_only'):
        source = out / f'sensors_{name}.cpp'
        collector = ''
        extra = []
        if name == 'tsens_only':
            collector = '#include "package/drivers/Sensors/qcom/tsens/DaguTsens.cpp"\n'
            extra.append(compile_unit(COMMON / 'mmio/DaguMmio.cpp', 'c++17', includes, *opts))
        source.write_text('#include "package/drivers/Sensors/hub/DaguSensorHub.cpp"\n'
                          + collector + f'#include "package/drivers/Sensors/tests/sensors_{name}_test.cpp"\n',
                          encoding='ascii')
        suite(source.stem, compile_unit(source, 'c++17', includes, *opts), registry, *debug, *extra)
    print('PASS: Windows logic tests (HWMonitor and concurrency, Board and SysHook including both OS profiles, '
          'USB CDC, Power, Charging, Battery, RTC, Audio ABI and stream, Display, Backlight, macOS pointer and direct touch, '
          'Touch, Nanosic cover, CPU governor, EPSS, GPU DCVS, thermal and 12 Sensors suites). '
          'UBSan traps on Video, GENI, audio amp and cover tests. No IOKit runtime.')


if __name__ == '__main__':
    if os.name != 'nt':
        raise SystemExit('Use tests/run-host-tests.sh on macOS.')
    output = ROOT / 'out'
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='host-drivers-', dir=output) as temp:
        run_tests(Path(temp))
