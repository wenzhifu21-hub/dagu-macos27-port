// SPDX-License-Identifier: BSD-2-Clause-Patent
// Compile once with DAGU_MACOS27_ACCELERATOR and once without it.
#include "A650MetalPolicy.h"
#if __STDC_HOSTED__
#include <stdio.h>
#define CHECK(expr) do { if (!(expr)) { printf("FAIL line %d: %s\n", __LINE__, #expr); return 1; } } while (0)
#else
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)
#endif

using namespace dagu_gpu;

#if defined(DAGU_MACOS27_ACCELERATOR)
#include "../kernel/board/A650DcvsCore.h"
namespace dagu_gpu::dcvs { UINT64 gLastSubmitNs = 0; }

static bool same(const char *a, const char *b)
{
    while (*a && *a == *b) { ++a; ++b; }
    return *a == *b;
}

struct MockAccelerator {
    unsigned failAt, calls = 0;
    bool setProperty(const char *key, const char *value)
    {
        const char *keys[] = {"NativeTurnipDebug", "NativeMetalWithhold",
                              "MetalPluginClassName", "MetalPluginName"};
        const char *values[] = {"nocb", "apple-families", "NativeAdrenoMetalDevice", "NativeAdrenoMetal"};
        const unsigned i = calls++;
        return i < 4 && same(key, keys[i]) && same(value, values[i]) && i != failAt;
    }
};
#endif

int main()
{
#if defined(DAGU_MACOS27_ACCELERATOR)
    CHECK(!dcvs::RecentRender(0));
    CHECK(!dcvs::RecentRender(1));
    dcvs::NoteSubmit(900);
    CHECK(dcvs::RecentRender(899)); // concurrent submit
    CHECK(dcvs::RecentRender(900));
    dcvs::NoteSubmit(500);          // delayed older producer
    dcvs::NoteSubmit(0);
    CHECK(dcvs::RecentRender(900 + dcvs::kActiveHoldNs - 1));
    CHECK(!dcvs::RecentRender(900 + dcvs::kActiveHoldNs));
    CHECK(!dcvs::RecentRender(~0ULL));
    dcvs::NoteSubmit(~0ULL - 10u);
    CHECK(dcvs::RecentRender(~0ULL));
    CHECK(BaseAdrenoFlags() == abi::kParamsHostImport);
    MacMetalProgress progress{};
    unsigned lookups = 0;
    auto windowServer = [&] { ++lookups; return true; };
    CHECK(!progress.consume(0x4147, windowServer)); // Real Turnip open.
    CHECK(!progress.consume(1, windowServer));      // Native IOGPU, rejected separately.
    CHECK(!progress.consume(0x41466802, windowServer));
    CHECK(!progress.consume(0x41486802, windowServer));
    CHECK(progress.consume(0x41470000, windowServer));
    CHECK(!progress.markers && !lookups);

    // Every encoded marker must stop before user-client allocation, including
    // text, diagnostic rows and codes added by later versions of the plugin.
    for (UINT32 code = 1; code <= 0xffff; ++code)
        CHECK(progress.consume(0x41470000u | code, windowServer));
    CHECK(progress.markers == 65535 && lookups == 6);
    CHECK(progress.wsEnter == 1 && progress.wsTurnip == 1 && progress.wsDevice == 1);
    CHECK(progress.wsReturning == 1 && progress.wsNoTurnip == 1 && progress.wsNoDevice == 1);

    MacMetalProgress session{};
    CHECK(session.consume(0x41476802, [] { return false; }));
    CHECK(session.markers == 1 && session.wsDevice == 0);
    CHECK(session.consume(0x41476800, windowServer) && session.wsEnter == 1);
    CHECK(session.consume(0x414768f1, windowServer) && session.wsNoTurnip == 1);
    CHECK(session.consume(0x41476800, windowServer) && session.wsEnter == 2);
    CHECK(session.consume(0x41476801, windowServer) && session.wsTurnip == 1);
    CHECK(session.consume(0x414768f2, windowServer) && session.wsNoDevice == 1);
    CHECK(!session.wsDevice && !session.wsReturning);
    CHECK(session.consume(0x41476802, windowServer) && session.wsDevice == 1);
    CHECK(session.consume(0x41476803, windowServer) && session.wsReturning == 1);
    CHECK(!session.consume(0x4147, windowServer) && session.markers == 8);
    for (int metal = -1; metal <= 2; ++metal) {
        for (int addon = -1; addon <= 2; ++addon) {
            auto parse = [&](const char *name, void *value, int bytes) {
                const int arg = same(name, "dagu-metal") ? metal : same(name, "gpu-addon") ? addon : -1;
                if (arg < 0 || bytes != (int)sizeof(UINT32)) return false;
                *static_cast<UINT32 *>(value) = (UINT32)arg;
                return true;
            };
            MockAccelerator service{4};
            const bool enabled = MacMetalRequested(parse) && ConfigureMacMetal(&service);
            CHECK(enabled == (metal == 1 && addon == 1));
            CHECK(service.calls == (enabled ? 4u : 0u));
        }
    }
    for (unsigned i = 0; i < 4; ++i) {
        MockAccelerator service{i};
        CHECK(!ConfigureMacMetal(&service));
        CHECK(service.calls == i + 1u);
    }
#if __STDC_HOSTED__
    puts("PASS: macOS A650 opt-in, properties, coherence, marker rejection and WindowServer counters");
#endif
#else
    CHECK(BaseAdrenoFlags() == (abi::kParamsHostImport | abi::kParamsOwnedCoherent));
#if __STDC_HOSTED__
    puts("PASS: iPadOS A650 existing capabilities");
#endif
#endif
    return 0;
}
