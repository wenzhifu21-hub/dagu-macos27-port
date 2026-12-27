/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef DAGU_GPU_A650_METAL_POLICY_H
#define DAGU_GPU_A650_METAL_POLICY_H

#include "A650Abi.h"

namespace dagu_gpu {

static inline UINT32 BaseAdrenoFlags()
{
#if defined(DAGU_MACOS27_ACCELERATOR)
    // No SM8250 cache-coherence proof for this macOS backend. The Turnip bridge
    // must support host-visible, write-combined memory without HOST_CACHED.
    return abi::kParamsHostImport;
#else
    return abi::kParamsHostImport | abi::kParamsOwnedCoherent;
#endif
}

#if defined(DAGU_MACOS27_ACCELERATOR)
template <typename Parse>
static inline bool MacMetalRequested(Parse parse)
{
    UINT32 metal = 0, addon = 0;
    return parse("dagu-metal", &metal, sizeof metal) && metal == 1u &&
           parse("gpu-addon", &addon, sizeof addon) && addon == 1u;
}

// Call on an unpublished accelerator. Discard the whole instance on failure.
// These properties select pipa's A650-capable Turnip bridge, not the A7xx-only
// native PM4 emitter. The bundle must implement the family and format policy.
template <typename Service>
static inline bool ConfigureMacMetal(Service *service)
{
    return service->setProperty("NativeTurnipDebug", "nocb") &&
           service->setProperty("NativeMetalWithhold", "apple-families") &&
           service->setProperty("MetalPluginClassName", "NativeAdrenoMetalDevice") &&
           service->setProperty("MetalPluginName", "NativeAdrenoMetal");
}
#endif

} // namespace dagu_gpu

#if defined(DAGU_GPU_KERNEL)
// Keep the arm64e callback type identical in the publisher and the staged TU.
using DaguNewUserClientFn = IOReturn (*)(IOService *, task_t, void *, UInt32, OSDictionary *, IOUserClient **);
#endif
#endif /* DAGU_GPU_A650_METAL_POLICY_H */
