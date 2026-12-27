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
// NativeAdrenoUserTest.h Gpu::mark sends 0x4147xxxx as an IOServiceOpen
// progress report. Only the short type 0x4147 opens the Turnip connection.
// Counters are independent, untrusted observations, never authorization or
// evidence of a completed submission. Do not retain the plugin's text stream.
struct MacMetalProgress {
    UINT64 markers, wsEnter, wsTurnip, wsDevice, wsReturning, wsNoTurnip, wsNoDevice;

    template <typename IsRenderServer>
    bool consume(UINT32 type, IsRenderServer isRenderServer)
    {
        if ((type >> 16) != abi::kPluginOpenType) return false;
        const UINT32 code = type & 0xffffu;
        if (!code) return true; // Reserved. Reject without counting a report.
        __atomic_add_fetch(&markers, 1u, __ATOMIC_RELAXED);
        UINT64 *counter;
        // NativeAdrenoMetalPlugin.mm deviceForPort, macOS render server branch.
        switch (code) {
            case 0x6800: counter = &wsEnter; break;
            case 0x6801: counter = &wsTurnip; break;
            case 0x6802: counter = &wsDevice; break;
            case 0x6803: counter = &wsReturning; break; // Before iogpu::install.
            case 0x68f1: counter = &wsNoTurnip; break;
            case 0x68f2: counter = &wsNoDevice; break;
            default: return true; // Text, telemetry or another progress code.
        }
        if (isRenderServer()) __atomic_add_fetch(counter, 1u, __ATOMIC_RELAXED);
        return true;
    }
};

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
