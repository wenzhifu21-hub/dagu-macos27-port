// SPDX-License-Identifier: BSD-2-Clause-Patent
// Driver fragments from test_gop_lifetime.py run entirely on synthetic memory.
#include "types.h"
#include "DaguGopMapping.h"

#define NATIVE_LEGACY_MACOS 1
#define NATIVE_LEGACY_DEFAULT_SURFACE 1
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)
#define OSSafeReleaseNULL(p) do { if (p) (p)->release(); (p) = nullptr; } while (0)

template<typename... T> static VOID logMessage(T...) {}
#define LOG_VERBOSE(tag, sub, ...) logMessage(__VA_ARGS__)
#define LOG_ALWAYS(tag, sub, ...) logMessage(__VA_ARGS__)
#define LOG_DEBUG(tag, sub, ...) logMessage(__VA_ARGS__)
#define LOG_ERROR(tag, sub, ...) logMessage(__VA_ARGS__)
#define IOLog logMessage

constexpr UINT32 width = 8, height = 12, pitch = width * 4, length = height * pitch;
constexpr UINT64 physical = 0x98000000u;
using IOReturn = int;
enum { kIOReturnSuccess = 0, kIOReturnNotReady = 1, kIOMapInhibitCache = 2 };
struct PE_Video {
    UINT64 v_baseAddr = physical, v_width = width, v_height = height, v_rowBytes = pitch;
    UINT64 v_offset = 0, v_length = 0;
    UINT32 v_depth = 32, v_rotate = 0, v_display = 1;
};
static PE_Video videoState;
static int PE_current_console(PE_Video *out) { *out = videoState; return 0; }
static BOOL PE_parse_boot_argn(const CHAR8 *key, VOID *out, UINTN) {
    if (__builtin_strcmp(key, "dagu-paint")) return false;
    *static_cast<unsigned *>(out) = 1;
    return true;
}

struct IOMemoryMap {
    UINT32 pixels[width * height] = {};
    UINTPTR va = (UINTPTR)pixels;
    UINT64 pa = physical, size = length;
    unsigned releases = 0;
    UINTPTR getVirtualAddress() const { return va; }
    UINT64 getPhysicalAddress() const { return pa; }
    UINT64 getLength() const { return size; }
    VOID release() { ++releases; }
};
struct IOService {
    IOMemoryMap *candidate = nullptr;
    IOMemoryMap *mapDeviceMemoryWithIndex(int, int) { return candidate; }
    virtual BOOL startHardware() { return false; }
};

static unsigned gObsGop, gTransferCalls, hotplugs, hudInits, frames;
static BOOL gIosurfProbed, gHudInitialized;
static int dagu_video_console_active = 1;
static UINTPTR lastFrame;
static VOID RegisterDisplayNodes() {}
static VOID dagu_iosurface_probe() {}
static VOID native_legacy_hotplug_notify(IOService *, int) { ++hotplugs; }
static auto dagu_hud_init = +[] { ++hudInits; };
static auto dagu_hud_on_frame = +[](volatile UINT8 *base, UINT32 w, UINT32 h, UINT32 row, UINT64 n) {
    if (w == width && h == height && row == pitch && n == length) {
        lastFrame = (UINTPTR)base;
        ++frames;
    }
};

extern "C" {
#include "hooks.inc"
}

struct Display : IOService {
    UINT32 x = 0, y = 0;
    BOOL primary = false, surfaceReady = true;
    IOService *getProvider() { return this; }
    VOID installBootDimensions(UINT32 w, UINT32 h) { x = w; y = h; }
    VOID getDisplayDimensions(UINT32 *w, UINT32 *h) { *w = x; *h = y; }
    BOOL installDefaultSurface(UINT32, UINT32) { return surfaceReady; }
    BOOL publishDisplayAttributes(UINT32, UINT32) { return true; }
    VOID publishDisplayContainer(UINT32, UINT32) {}
    BOOL legacyRelbufInfoEnabled() { return false; }
    VOID setProperty(const CHAR8 *, UINT64, int) {}
#include "start.inc"
};

int main()
{
    IOMemoryMap oldMap, next;
    Display display;
    CHECK(dagu_gop_record_mode(&gMode, physical, width, height, pitch));
    display.candidate = &oldMap;
    CHECK(display.startHardware() && display.primary && display.bootMapping == &oldMap);
    display.native_legacy_transfer_observed(kIOReturnSuccess, nullptr, length);
    CHECK(frames == 1 && hudInits == 1 && lastFrame == oldMap.va);
    CHECK(gPainted && oldMap.pixels[0] == 0x00ff0000 && oldMap.pixels[width * height - 1] == 0x00ffffff);
    gPainted = false;

    for (unsigned i = 0; i < 12; ++i) {
        IOMemoryMap bad;
        display.candidate = &bad;
        videoState = {};
        display.surfaceReady = true;
        switch (i) {
        case 0: videoState.v_width = height; videoState.v_height = width; videoState.v_rowBytes = height * 4; break;
        case 1: --bad.size; break;
        case 2: ++bad.size; break;
        case 3: bad.pa += 4; break;
        case 4: bad.pa += 4; videoState.v_baseAddr = bad.pa; break;
        case 5: ++bad.va; break;
        case 6: bad.va = 0; break;
        case 7: display.surfaceReady = false; break;
        case 8: videoState.v_depth = 16; break;
        case 9: videoState.v_rotate = 1; break;
        case 10: videoState.v_length = length - 1; break;
        case 11: videoState.v_offset = 4; videoState.v_length = length + 4; break;
        }
        CHECK(!display.startHardware());
        CHECK(display.bootMapping == &oldMap && oldMap.releases == 0 && hotplugs == 1);
        CHECK(display.x == width && display.y == height);
        CHECK(bad.releases == (i == 8 || i == 9 ? 0u : 1u));
    }

    videoState = {};
    videoState.v_length = length + 4096;
    display.candidate = &next;
    CHECK(display.startHardware() && display.bootMapping == &next && hotplugs == 2);
    CHECK(oldMap.releases == 1 && next.releases == 0);
    display.native_legacy_transfer_observed(kIOReturnNotReady, nullptr, 0);
    CHECK(!gPainted && frames == 1 && next.pixels[0] == 0);
    --next.size;
    display.native_legacy_transfer_observed(kIOReturnSuccess, nullptr, length);
    CHECK(!gPainted && frames == 1 && next.pixels[0] == 0);
    ++next.size;
    display.native_legacy_transfer_observed(kIOReturnSuccess, nullptr, length);
    CHECK(gPainted && frames == 2 && hudInits == 1 && lastFrame == next.va && next.pixels[0] == 0x00ff0000);

    // Model the state after the family's stop/free path releases bootMapping.
    OSSafeReleaseNULL(display.bootMapping);
    gPainted = false;
    display.native_legacy_transfer_observed(kIOReturnSuccess, nullptr, length);
    CHECK(!gPainted && frames == 2 && next.releases == 1);
    return 0;
}
