// SPDX-License-Identifier: BSD-2-Clause-Patent
//
// Install XNU's PE_halt_restart platform shutdown/restart callback via SM8250 PSCI 1.1.
//
// Deliberately kept in its own zero-constructor translation unit (libDaguPowerReset.a), separate
// from ApplePMGRNub (libShengPlatformPower.a, gated by CONFIG_XNU_SHENG_PMGR=n), so the platform
// reset callback always links and runs without introducing an unverified ApplePMGRNub service or
// any __DATA,__mod_init_func static constructor. The SM8250-AC EPSS CPU-frequency driver moved out of
// package/Power entirely (it is package/Performance/epss with its own archive now, scripts/dagu/
// dagu-epss.py); this archive no longer compiles it, and the weak call below stays as the one link-time
// pull that keeps EPSS's boot hook attached to the always-linked board-power bring-up.

#include <IOKit/IOPlatformExpert.h>
#include <pexpert/device_tree.h>

#include "types.h"
#include "debug/DebugUtil.h"
#include "DaguPsci.h"

/* DaguUsbCdc.cpp owns the DWC3 controller and provides this. Weak so a build without USB
 * still links cleanly and shuts down normally. */
extern "C" VOID dagu_usb_quiesce_for_reset(VOID) __attribute__((weak));

/* SM8250-AC EPSS CPU frequency (package/Performance/epss, scripts/dagu/dagu-epss.py). It used to be an
 * object of this archive; it is its own archive now, and this weak call is what keeps its boot hook
 * attached to the one TU that always links, without either package depending on the other's headers.
 * Weak, so a build that does not carry the EPSS archive still links and simply skips it; dagu_epss_init()
 * is idempotent and reads `dagu-epss` itself, defaulting to the read-only probe. */
extern "C" VOID dagu_epss_init(VOID) __attribute__((weak));

/* PM8150 SPMI wall clock (package/Power/rtc/DaguRtc.cpp), in this same archive for the same reason:
 * this TU always links, so the clock is always reachable. Weak so dropping the object keeps this file
 * linkable; dagu_rtc_init() is idempotent, reads `dagu-rtc` itself (default 0 = inert, board.toml sets
 * 1) and, when it resolves a time, writes it into XNU's calendar before userland starts. It runs last
 * because it is the only probe here that touches the *global* clock: everything above must have
 * finished its own bring-up first, and a refused RTC must not be able to prevent it. */
extern "C" VOID dagu_rtc_init(VOID) __attribute__((weak));

namespace {
struct DaguArmPsci {
    static UINT64 call(DaguPsciMethod method, UINT64 fid, UINT64 a1);
    static UINT64 mask()
    {
        UINT64 saved;
        __asm__ volatile("mrs %0, daif\n\tmsr daifset, #3" : "=r"(saved) :: "memory");
        return saved;
    }
    static VOID restore(UINT64 saved)
    {
        __asm__ volatile("msr daif, %0" :: "r"(saved) : "memory");
    }
};

UINT64 DaguArmPsci::call(DaguPsciMethod method, UINT64 fid, UINT64 a1)
{
    register UINT64 x0 __asm__("x0") = fid;
    register UINT64 x1 __asm__("x1") = a1;
    register UINT64 x2 __asm__("x2") = 0;
    register UINT64 x3 __asm__("x3") = 0;
#define DAGU_PSCI_CALL(instruction) \
    __asm__ volatile(instruction " #0" \
                     : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3) \
                     : \
                     : "x4", "x5", "x6", "x7", "x8", "x9", "x10", "x11", "x12", "x13", "x14", \
                       "x15", "x16", "x17", "memory", "cc")
    if (method == DaguPsciMethod::Smc) {
        DAGU_PSCI_CALL("smc");
    } else if (method == DaguPsciMethod::Hvc) {
        DAGU_PSCI_CALL("hvc");
    } else {
        return ~UINT64(0);
    }
#undef DAGU_PSCI_CALL
    return x0;
}

static DaguPsci gPsci;
static UINT32 gInitDone;

static INT32 daguPlatformPowerInvoke(UINT32 fid)
{
    /* Stop DWC3 RUN_STOP before tearing the SoC down so the bootloader finds an idle PHY. */
    if (dagu_usb_quiesce_for_reset != nullptr) {
        dagu_usb_quiesce_for_reset();
    }

    const UINT64 status = gPsci.transition<DaguArmPsci>(fid);

    LOG_ERROR(TAG_CORE, CORE_POWER, "PSCI 0x%x returned 0x%llx; transition refused\n",
              fid, (unsigned long long)status);
    return -1;
}

/* Signature matches XNU's `extern int (*PE_halt_restart)(unsigned int type);`. */
static INT32 daguPlatformHaltRestart(unsigned int type)
{
    if (daguPowerRequestsTransition(type)) {
        LOG_INFO(TAG_CORE, CORE_POWER, "haltRestart type=%u off=%u reset=%u\n",
                 type, gPsci.off ? 1u : 0u, gPsci.reset ? 1u : 0u);
    }
    return daguPowerDispatch(type, gPsci.off, gPsci.reset, daguPlatformPowerInvoke);
}
} // namespace

/* Read the boot device tree before probing firmware. A failed lookup leaves
 * the slot free for the later L4 call. No mutable registry state is needed. */
extern "C" VOID dagu_power_install_psci(VOID)
{
    if (__atomic_load_n(&gPsci.claimed, __ATOMIC_ACQUIRE)) return;
    DTEntry node = nullptr;
    const VOID *property = nullptr;
    unsigned int size = 0;
    if (SecureDTLookupEntry(nullptr, "/psci", &node) != kSuccess || !node ||
        SecureDTGetProperty(node, "method", &property, &size) != kSuccess) return;
    (void)gPsci.install<DaguArmPsci>(&PE_halt_restart, daguPlatformHaltRestart,
                                     daguPsciMethod(property, size));
}

extern "C" VOID dagu_power_halt_restart_init(VOID)
{
    if (__atomic_exchange_n(&gInitDone, 1u, __ATOMIC_ACQ_REL) != 0u) {
        return;
    }

    /* Enable TAG_CORE::CORE_POWER without disturbing sibling CORE_* sub-masks. */
    constexpr UINT64 kOwn = DEBUGUTIL_SUB_BIT(CORE_POWER);
    constexpr UINT32 kLevels = MASK_I | MASK_W | MASK_E;
    for (UINT32 lvl = LVL_V; lvl < LVL_COUNT; lvl++) {
        if ((kLevels & (1u << lvl)) == 0u) continue;
        const LevelIdx level = static_cast<LevelIdx>(lvl);
        DebugUtil::SetMask(TAG_CORE, level, DebugUtil::GetMask(TAG_CORE, level) | kOwn);
    }
    DebugUtil::ApplyBootArgs(TAG_CORE, MASK_ALL);

    dagu_power_install_psci();
    const auto owner = __atomic_load_n(&PE_halt_restart, __ATOMIC_ACQUIRE);
    if (owner == daguPlatformHaltRestart) {
        LOG_INFO(TAG_CORE, CORE_POWER, "platform halt/restart installed; PSCI v%x off=%u reset=%u\n",
                 gPsci.version, gPsci.off ? 1u : 0u, gPsci.reset ? 1u : 0u);
    } else if (owner) {
        LOG_INFO(TAG_CORE, CORE_POWER, "platform halt/restart retained (already owned)\n");
    } else {
        LOG_WARN(TAG_CORE, CORE_POWER, "platform halt/restart unavailable\n");
    }

    /* The CPU-frequency tables, if the EPSS archive is in this build. Probe-only unless `dagu-epss`
     * says otherwise, and it must never be able to prevent the halt/restart install above, so a refused
     * or unmapped EPSS only logs (package/Performance/epss). */
    if (dagu_epss_init != nullptr) {
        dagu_epss_init();
    }

    /* Last: the wall clock. On this board IOKitInitializeTime() has already run (CONFIG_XNU_SHENG_PMGR
     * is n, so this init comes from the display late probe inside bsd_autoconf), which is exactly why
     * dagu_rtc_init() does not rely on its registered clock read but sets the calendar itself. */
    if (dagu_rtc_init != nullptr) {
        dagu_rtc_init();
    }
}
