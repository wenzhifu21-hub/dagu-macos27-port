/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Dagu macOS27 SW-PAC bootstrap: register PipaSwPac's OSMetaClass (compiled as a
 * staged late source, so its __GLOBAL__sub_I constructor is not automatic). The
 * sequence mirrors DaguBacklightProbe.cpp: preModLoad, static init, postModLoad,
 * then pipa's existing probe(). Calls are weak-imported from DaguBoardInit. */
#include <libkern/OSKextLib.h>
#include <mach/kmod.h>
#include <libkern/c++/OSMetaClass.h>

extern kmod_info_t g_kernel_kmod_info;
extern "C" void pipa_swpac_static_init(void) __asm__("__GLOBAL__sub_I_PipaSwPac.cpp");
extern "C" void pipa_swpac_probe(void);

static bool g_dagu_swpac_bootstrapped;

extern "C" void dagu_swpac_probe_and_init(void)
{
    if (g_dagu_swpac_bootstrapped) return;
    g_dagu_swpac_bootstrapped = true;
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) return;
    pipa_swpac_static_init();
    (void)OSMetaClass::postModLoad(handle);
    pipa_swpac_probe();
}
