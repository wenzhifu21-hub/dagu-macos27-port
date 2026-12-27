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
    CHECK(BaseAdrenoFlags() == abi::kParamsHostImport);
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
    puts("PASS: macOS A650 opt-in, plugin properties, no owned coherence");
#endif
#else
    CHECK(BaseAdrenoFlags() == (abi::kParamsHostImport | abi::kParamsOwnedCoherent));
#if __STDC_HOSTED__
    puts("PASS: iPadOS A650 existing capabilities");
#endif
#endif
    return 0;
}
