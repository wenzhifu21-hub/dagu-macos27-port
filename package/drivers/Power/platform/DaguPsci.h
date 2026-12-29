/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#pragma once
#include "DaguPowerDispatch.h"

/* Follow the same /psci/method contract as ArmCpu. Do not try both
 * instructions: an unsupported conduit may trap before it returns. */
enum class DaguPsciMethod : UINT8 { Unavailable, Smc, Hvc };

static inline DaguPsciMethod daguPsciMethod(const VOID *data, UINTN size)
{
    if (!data || size != 4) return DaguPsciMethod::Unavailable;
    const UINT8 *p = static_cast<const UINT8 *>(data);
    if (p[2] != 'c' || p[3]) return DaguPsciMethod::Unavailable;
    if (p[0] == 's' && p[1] == 'm') return DaguPsciMethod::Smc;
    if (p[0] == 'h' && p[1] == 'v') return DaguPsciMethod::Hvc;
    return DaguPsciMethod::Unavailable;
}

/* No device MMIO, allocation, logging, EPSS or RTC dependencies. A single winner
 * probes PSCI. The callback is published only after capabilities are known. */
struct DaguPsci {
    using Handler = int (*)(unsigned int);
    UINT32 claimed;
    UINT32 version;
    bool off, reset;
    DaguPsciMethod method;

    template <typename Firmware>
    bool install(Handler *slot, Handler handler, DaguPsciMethod conduit)
    {
        if (conduit != DaguPsciMethod::Smc && conduit != DaguPsciMethod::Hvc) return false;
        if (!slot || !handler || __atomic_exchange_n(&claimed, 1U, __ATOMIC_ACQ_REL) ||
            __atomic_load_n(slot, __ATOMIC_ACQUIRE)) return false;
        method = conduit;
        version = static_cast<UINT32>(Firmware::call(method, DAGU_PSCI_VERSION, 0));
        // PSCI_FEATURES was introduced in 1.0. Reject SMCCC errors as well.
        if ((version & 0x80000000U) || version < 0x00010000U) return false;
        off = static_cast<UINT32>(Firmware::call(method, DAGU_PSCI_FEATURES, DAGU_PSCI_SYSTEM_OFF)) == 0;
        reset = static_cast<UINT32>(Firmware::call(method, DAGU_PSCI_FEATURES, DAGU_PSCI_SYSTEM_RESET)) == 0;
        if (!off && !reset) return false;
        Handler empty = nullptr;
        return __atomic_compare_exchange_n(slot, &empty, handler, false,
                                           __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    }

    /* Successful SYSTEM_OFF/RESET never returns. Even a zero return means
     * refusal. Restore every incoming mask bit before the caller can log. */
    template <typename Firmware>
    UINT64 transition(UINT32 fid) const
    {
        if ((method != DaguPsciMethod::Smc && method != DaguPsciMethod::Hvc) ||
            !((fid == DAGU_PSCI_SYSTEM_OFF && off) || (fid == DAGU_PSCI_SYSTEM_RESET && reset)))
            return ~UINT64(0);
        const UINT64 saved = Firmware::mask();
        const UINT64 status = Firmware::call(method, fid, 0);
        Firmware::restore(saved);
        return status;
    }
};
