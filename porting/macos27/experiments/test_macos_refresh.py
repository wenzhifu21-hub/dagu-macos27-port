#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Exercise dagu's patched 26C5035r refresh methods, RGhA and touch display identity.

On Windows set ZIG to zig.exe or pass --zig. On other hosts use CXX.
Uses host memory only. Neither device scanout nor frame rate is measured.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


DEVICE = Path(__file__).resolve().parents[3]
GOP = DEVICE.parent / 'UniXNU/drivers/GopFramebuffer'

FIXTURE = r'''
#include "NativeLegacyRequest.h"
#include "NativeHalfCodes.h"
#include "DaguMacScreen.h"
#include <string.h>
namespace panel {
// Run the actual framebuffer UUID method against synthetic /chosen data,
// including its short/absent-data behavior. No access to host identifiers.
struct OSData {
    UINT64 seed;
    UINT32 size;
    UINT32 getLength() const { return size; }
    const VOID *getBytesNoCopy() const { return &seed; }
};
static OSData chip;
static bool present;
constexpr int gIODTPlane = 1;
struct IORegistryEntry {
    static IORegistryEntry *fromPath(const char *path, int plane) {
        static IORegistryEntry chosen;
        if (strcmp(path, "/chosen") || plane != gIODTPlane) __builtin_trap();
        return present ? &chosen : nullptr;
    }
    OSData *getProperty(const char *name) {
        if (strcmp(name, "unique-chip-id")) __builtin_trap();
        return chip.size ? &chip : nullptr;
    }
    void release() {}
};
#define OSDynamicCast(type, x) static_cast<type *>(x)
@CONTAINER@
#undef OSDynamicCast
static bool verify() {
    UINT64 input = 1;
    for (UINT32 i=0; i<4096; ++i) {
        input = input * 6364136223846793005ULL + 1442695040888963407ULL;
        present = i % 17 != 0;
        chip = {input, i % 12};
        UINT8 bytes[16];
        containerID(bytes);
        CHAR8 output[37];
        dagu_screen_uuid(present && chip.size >= 8 ? input : 0, output);
        const char *hex = "0123456789ABCDEF";
        UINT32 cursor = 0;
        for (UINT32 j=0; j<16; ++j) {
            if ((j==4 || j==6 || j==8 || j==10) && output[cursor++] != '-') return false;
            if (output[cursor++] != hex[bytes[j] >> 4] || output[cursor++] != hex[bytes[j] & 15]) return false;
        }
        if (output[cursor]) return false;
    }
    return true;
}
}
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
namespace halfPixels {
static unsigned mode, allocations;
static uint8_t storage[65536];
static void *IOMalloc(unsigned length) {
    if (length != sizeof(storage)) __builtin_trap();
    return ++allocations == 1 ? nullptr : storage;
}
static void IOFree(void *, unsigned) { __builtin_trap(); }
static void PE_parse_boot_argn(const char *name, unsigned *out, unsigned size) {
    if (__builtin_strcmp(name, "fb-half") || size != sizeof(unsigned)) __builtin_trap();
    *out = mode;
}
@HALF_TABLE@
@HALF_ROWS@
static int verify(unsigned encoding) {
    mode = encoding;
    alignas(8) uint8_t src[192] = {}, dst[128] = {}, ref[128] = {};
    CHECK(!convertHalfRows(dst, 24, 8, src, 51, 17, 2, 3));  // allocation failure
    CHECK(allocations == 1);
    CHECK(!convertHalfRows(dst + 1, 24, 8, src, 51, 17, 2, 3));
    CHECK(!convertHalfRows(dst, 27, 9, src, 51, 17, 2, 3));
    CHECK(!convertHalfRows(dst, 23, 8, src, 51, 17, 2, 3));
    CHECK(!convertHalfRows(dst, 24, 8, src, 50, 17, 2, 3));
    CHECK(!convertHalfRows(dst, 24, 8, src, UINT64_MAX, UINT64_MAX, 2, 3));
    CHECK(!convertHalfRows(dst, 24, 8, src, 51, 17, 0, 3));
    CHECK(!__builtin_memcmp(dst, ref, sizeof(dst)));

    // Independent reference: a positive-only LUT and the existing scaled blit at 1:1.
    static uint8_t positive[32768];
    const uint16_t *thresholds = mode == 2 ? native_half::kEncoded : native_half::kLinear;
    for (unsigned bits=0, code=0; bits<=0x7c00; ++bits) {
        while (code < 255 && thresholds[code] <= bits) ++code;
        positive[bits] = uint8_t(code);
    }
    static uint64_t pixels[65536];
    static uint32_t actual[65536], expected[65536];
    for (unsigned i=0; i<65536; ++i) {
        // Permute the entire half domain independently in each color channel.
        pixels[i] = i | (uint64_t(uint16_t(13*i + 7)) << 16) |
                    (uint64_t(uint16_t(23*i + 19)) << 32) | (uint64_t(65535-i) << 48);
    }
    const uint32_t full[4] = {0,0,256,256};
    CHECK(convertHalfRows(actual, sizeof(actual), 1024, pixels, sizeof(pixels), 2048, 256, 256));
    CHECK(native_legacy_blit_scaled_half(expected, sizeof(expected), 1024, 256, 256,
           pixels, sizeof(pixels), 2048, full, full, positive, 0));
    CHECK(!__builtin_memcmp(actual, expected, sizeof(actual)));

    // Padded source rows, pair and scalar stores, odd tails and both guard regions.
    for (unsigned i=0; i<sizeof(src); ++i) src[i] = uint8_t(i*13 + 7);
    for (unsigned off=0; off<=4; off+=4) {
        for (unsigned stride=24; stride<=28; stride+=4) {
            for (unsigned width=1; width<=5; ++width) {
                const uint32_t rect[4] = {0,0,width,3};
                __builtin_memset(dst, 0xa5, sizeof(dst));
                __builtin_memset(ref, 0xa5, sizeof(ref));
                CHECK(convertHalfRows(dst + 8 + off, stride*3, stride, src + 1, 123, 41, width, 3));
                CHECK(native_legacy_blit_scaled_half(ref + 8 + off, stride*3, stride, width, 3,
                       src + 1, 123, 41, rect, rect, positive, 0));
                CHECK(!__builtin_memcmp(dst, ref, sizeof(dst)));
            }
        }
    }
    CHECK(allocations == 2);
    return 0;
}
}
int main(int argc, char **) {
    CHECK(panel::verify());
    if (int result = halfPixels::verify(argc > 1 ? 2 : 1)) return result;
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
    fixture = fixture.replace('@CONTAINER@', function('static void containerID(', '    '))
    fixture = fixture.replace('@REGISTER@', function('void registerService(IOOptionBits', '    '))
    fixture = fixture.replace('@ATTRIBUTES@', function('bool getRefreshAttributes(uint64_t', '    '))
    fixture = fixture.replace('@HALF_TABLE@', function('static uint8_t *halfTable()'))
    fixture = fixture.replace('@HALF_ROWS@', function('static bool convertHalfRows('))
    probe.write_text(fixture, encoding='utf-8')
    flags = ['-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-fno-exceptions', '-fno-rtti', '-I', GOP]
    pkg = DEVICE / 'package'
    for include in (pkg, pkg / 'core/Common', pkg / 'core/Common/mmio', pkg / 'soc/Qcom',
                    pkg / 'soc/Qcom/geni', pkg / 'drivers/Touch'):
        flags += ['-I', include]
    exe = work / 'refresh.exe'
    if os.name == 'nt':
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from run_windows_drivers import windows_sdk
        includes, libraries = windows_sdk()
        zig = Path(shutil.which(zig) or zig).resolve(strict=True)
        for include in [zig.parent / 'lib/include', *includes]:
            flags += ['-isystem', include]
        env = dict(os.environ, LIB=os.pathsep.join(map(str, libraries)))
        subprocess.run([zig, 'clang', '-target', 'x86_64-pc-windows-msvc', *flags, '-nostdinc',
                        '-c', probe, '-o', 'refresh.obj'], cwd=work, env=env, check=True)
        subprocess.run([zig, 'lld-link', '/NOLOGO', '/SUBSYSTEM:CONSOLE', '/DEFAULTLIB:libcmt.lib',
                        '/DEFAULTLIB:libvcruntime.lib', '/DEFAULTLIB:libucrt.lib', '/DEFAULTLIB:kernel32.lib',
                        'refresh.obj', '/OUT:' + str(exe)], cwd=work, env=env, check=True)
    else:
        subprocess.run([os.environ.get('CXX', 'c++'), *flags, probe, '-o', exe], cwd=work, check=True)
    for args in ([], ['encoded']):
        result = subprocess.run([exe, *args], cwd=work)
        if result.returncode:
            raise SystemExit(f'display fixture failed at C++ line or exit status {result.returncode}')
    print('PASS: 36 timing cases, 18 registrations, null output and family failure')
    print('PASS: 4096 synthetic touch identifiers agree with the patched framebuffer containerID')
    print('PASS: all 65536 half patterns per channel in both encodings, 40 padded layouts, bounds and OOM')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zig', default=os.environ.get('ZIG', 'zig'))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        verify(Path(temporary), args.zig)
