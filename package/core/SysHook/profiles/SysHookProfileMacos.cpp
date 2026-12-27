/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* macOS 27.3 uses UniXNU's own Data, APFS boot shim and signed runtime inputs.
 * The iPadOS hook manifest, process grants and Metal bundle do not apply. */
#include "core/DaguTrustCache.h"
#include "profiles/SysHookProfile.h"

namespace {

const SysHookProfile gMacosProfile = {
    "macos-27.3-26C5035r",
    {},              /* no additional sandbox clients */
    nullptr,         /* MetalPluginName */
    nullptr,         /* MetalPluginClassName */
    nullptr, 0u,     /* no built-in mounts */
    FALSE,           /* never read a leftover iPadOS hooks.manifest */
};

}  // namespace

extern "C" const SysHookProfile *SysHookProfileActive(VOID)
{
    return &gMacosProfile;
}

/* Keep the Board archive's existing entry point resolvable at static prelink.
 * The macOS profile has no dynamic trust-cache sysctls. Boot trust validation
 * remains the responsibility of the selected UniXNU runtime and XNU. */
extern "C" VOID dagu_trust_cache_init(VOID) {}
