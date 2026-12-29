#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Run dagu's patched 26C5035r refresh methods against a small IOKit fixture.

On Windows set ZIG to zig.exe or pass --zig. On other hosts use CXX.
This exercises the property contract on the host, without driving a panel.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile


DEVICE = Path(__file__).resolve().parents[3]
GOP = DEVICE.parent / 'UniXNU/drivers/GopFramebuffer'

FIXTURE = r'''
using uint64_t = unsigned long long;
using IOOptionBits = unsigned;
static unsigned rate, locked, observed, calls, publishes, registrations;
static bool configured, familyOK = true;
static uint64_t ns, properties[6];
static bool PE_parse_boot_argn(const char *name, unsigned *out, unsigned size) {
    if (size != sizeof(unsigned)) __builtin_trap();
    if (!__builtin_strcmp(name, "vsync") && configured) *out = rate;
    else if (!__builtin_strcmp(name, "vsync-fixed")) *out = locked;
    else return false;
    return true;
}
static void nanoseconds_to_absolutetime(uint64_t value, uint64_t *ticks) {
    ns = value;
    *ticks = value * 24 / 1000;  // deterministic 24 MHz fixture
}
static void native_legacy_vsync_observed(unsigned event, unsigned hz) {
    if (event != 5) __builtin_trap();
    observed = hz;
}
static void native_legacy_backend_guard(unsigned, void *, void *) { __builtin_trap(); }
static void native_legacy_registration_observed(void *) {}
static bool native_legacy_set_refresh_properties(void *);
struct IOService {
    virtual void registerService(IOOptionBits) { ++registrations; }
    void setProperty(const char *, const char *) {}
};
struct IOMobileFramebufferLegacy : IOService {
    virtual bool getRefreshAttributes(uint64_t *words, bool) {
        ++calls;
        if (!familyOK || !words) return false;
        for (unsigned i=0; i<6; ++i) words[i] = 100+i;
        return true;
    }
};
@RATE@
struct Display : IOMobileFramebufferLegacy {
    bool primary = true;
    void publishInitialLayerProperties() {}
@REGISTER@
@ATTRIBUTES@
};
static bool native_legacy_set_refresh_properties(void *display) {
    if (registrations) __builtin_trap();  // clients must see the property on registration
    ++publishes;
    return static_cast<Display *>(display)->getRefreshAttributes(properties, false);
}
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)
int main() {
    struct Mode { unsigned hz; bool present, publish; };
    const Mode cases[] = {{0,true,false},{59,true,false},{60,true,true},{61,true,true},
                          {120,true,true},{240,true,true},{241,true,false},{~0u,true,false},
                          {120,false,true}};
    Display display;
    for (const Mode &mode : cases) {
        rate = mode.hz;
        configured = mode.present;
        CHECK(native_legacy_refresh_hz() == mode.hz);
        for (unsigned bits=0; bits<4; ++bits) {
            const bool fixed = bits & 1;
            locked = bits >> 1;
            observed = calls = 0;
            ns = 0;
            uint64_t words[6] = {};
            CHECK(display.getRefreshAttributes(words, fixed) && calls == 1);
            if (!mode.publish) {
                CHECK(!observed && !ns);
                for (unsigned i=0; i<6; ++i) CHECK(words[i] == 100+i);
                continue;
            }
            CHECK(observed == rate && words[0] == (1ULL << 32) / rate);
            CHECK(ns == (words[0] * 1000000000ULL >> 32) && words[1] == ns * 24 / 1000);
            if (rate == 60) CHECK(words[0] == 71582788 && ns == 16666666);
            CHECK(words[2] == ((fixed || locked) ? words[0] : 102));
            CHECK(words[3] == ((fixed || locked) ? words[1] : 103));
            CHECK(words[4] == 104 && words[5] == 105);
        }
        for (unsigned primary=0; primary<2; ++primary) {
            display.primary = primary;
            publishes = registrations = observed = 0;
            display.registerService();
            CHECK(registrations == 1 && publishes == (primary && mode.publish));
            if (publishes) CHECK(observed == rate && properties[2] == properties[0]);
        }
    }
    calls = observed = 0;
    CHECK(!display.getRefreshAttributes(nullptr, false) && !calls);
    familyOK = false;
    uint64_t words[6] = {};
    CHECK(!display.getRefreshAttributes(words, true) && calls == 1 && !observed);
    for (auto word : words) CHECK(!word);
    return 0;
}
'''


def verify(work, zig):
    source = work / 'NativeLegacyDisplay.cpp'
    source.write_bytes((GOP / source.name).read_bytes().replace(b'\r\n', b'\n'))
    patch = DEVICE / 'patches/dagu-display-macos27-optional.patch'
    subprocess.run(['git', 'apply', '--no-index', patch], cwd=work, check=True)
    text = source.read_text(encoding='utf-8')

    def function(signature, indent=''):
        start = text.index(indent + signature)
        end = text.index('\n' + indent + '}', start) + len(indent) + 2
        return text[start:end]

    probe = work / 'refresh.cpp'
    fixture = FIXTURE.replace('@RATE@', function('extern "C" __attribute__((weak)) unsigned native_legacy_refresh_hz('))
    fixture = fixture.replace('@REGISTER@', function('void registerService(IOOptionBits', '    '))
    fixture = fixture.replace('@ATTRIBUTES@', function('bool getRefreshAttributes(uint64_t', '    '))
    probe.write_text(fixture, encoding='utf-8')
    flags = ['-std=c++17', '-Wall', '-Wextra', '-Werror', '-fno-exceptions', '-fno-rtti']
    exe = work / 'refresh.exe'
    if os.name == 'nt':
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from run_windows_drivers import windows_sdk
        _, libraries = windows_sdk()
        env = dict(os.environ, LIB=os.pathsep.join(map(str, libraries)))
        subprocess.run([zig, 'clang', '-target', 'x86_64-pc-windows-msvc', *flags, '-nostdinc',
                        '-c', probe, '-o', 'refresh.obj'], cwd=work, env=env, check=True)
        subprocess.run([zig, 'lld-link', '/NOLOGO', '/SUBSYSTEM:CONSOLE', '/DEFAULTLIB:libcmt.lib',
                        '/DEFAULTLIB:libvcruntime.lib', '/DEFAULTLIB:libucrt.lib', '/DEFAULTLIB:kernel32.lib',
                        'refresh.obj', '/OUT:' + str(exe)], cwd=work, env=env, check=True)
    else:
        subprocess.run([os.environ.get('CXX', 'c++'), *flags, probe, '-o', exe], cwd=work, check=True)
    result = subprocess.run([exe], cwd=work)
    if result.returncode:
        raise SystemExit(f'refresh fixture failed at C++ line or exit status {result.returncode}')
    print('PASS: 36 timing cases, 18 registrations, null output and family failure')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zig', default=os.environ.get('ZIG', 'zig'))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        verify(Path(temporary), args.zig)
