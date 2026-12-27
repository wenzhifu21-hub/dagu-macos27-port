/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef DAGU_SYSHOOK_GPU_H
#define DAGU_SYSHOOK_GPU_H

#include "SysHook.h"

/* Some profiles ship no Metal bundle. Only publish the matched name/class pair
 * when both are present. The auxiliary NativeAdrenoGpu service never gets a
 * sandbox grant. Only the accelerator uses the profile's process list. */
template <class Service>
static inline VOID dagu_syshook_publish_gpu_properties(Service *service, bool accelerator)
{
    const CHAR8 *name = dagu_syshook_gpu_metal_plugin_name();
    const CHAR8 *deviceClass = dagu_syshook_gpu_metal_plugin_class();
    if (name && *name && deviceClass && *deviceClass) {
        service->setProperty("MetalPluginName", name);
        service->setProperty("MetalPluginClassName", deviceClass);
    }
    if (accelerator) {
        const CHAR8 *clients = dagu_syshook_sandbox_clients(SYSHOOK_ROLE_GPU);
        if (clients && *clients) service->setProperty("NativeSandboxGrantProcess", clients);
    }
}

#endif
