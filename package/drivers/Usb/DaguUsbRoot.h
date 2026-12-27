// SPDX-License-Identifier: BSD-2-Clause-Patent
// One outstanding read on a dedicated CDC-ACM interface.  No host-selected
// addresses or lengths, no storage writes.  VerifiedRoot authenticates the data.
#pragma once
#include "types.h"
#include "DaguUsbHw.h"
#include <string.h>

namespace dagu_cdc {
constexpr UINT64 rootBytes = 17603493888ULL;
constexpr UINT32 bulkBytes = 32768u;
constexpr UINT32 requestBytes = 24u;
constexpr UINT32 maxPages = 32u;
static_assert(rootBytes % 4096 == 0);

// dagu 22081281AC, hsphy@88e3000 qcom,param-override-seq. The fourth
// override register has no value in this DT. Leave its reset value alone.
template<class Phy>
void tuneHsPhy(const Phy &hw)
{
    hw.pwr(FEMTO_PARAM_OVERRIDE_X0, DAGU_HSLPHY_PARAM_OVRD_X0);
    hw.pwr(FEMTO_PARAM_OVERRIDE_X1, DAGU_HSLPHY_PARAM_OVRD_X1);
    hw.pwr(FEMTO_PARAM_OVERRIDE_X2, DAGU_HSLPHY_PARAM_OVRD_X2);
}

constexpr bool reuseHsPhy(bool alive, UINT32 initMode)
{
    return alive && initMode == 0;
}

// Only the USB pump may touch the controller. A caller on the mount path
// cancels via RootWire::abort(), including when the first reads succeeded
// but the root could not be verified or published.
template<class Controller, class Delay>
bool waitForCoreReset(Controller &hw, Delay delay)
{
    for (UINT32 i = 0; i < 100000u; ++i) {
        if (!(hw.rd(DWC3_DCTL) & DWC3_DCTL_CSFTRST)) return true;
        delay(5u);
    }
    return !(hw.rd(DWC3_DCTL) & DWC3_DCTL_CSFTRST);
}

template<class Controller, class Delay>
bool disconnectRoot(Controller &hw, Delay delay)
{
    hw.wr(DWC3_DCTL, hw.rd(DWC3_DCTL) & ~DWC3_DCTL_RUN_STOP);
    for (UINT32 i = 0; i < 100u; ++i) {
        if (hw.rd(DWC3_DSTS) & DWC3_DSTS_DEVCTRLHLT) return true;
        delay(50u);
    }
    return (hw.rd(DWC3_DSTS) & DWC3_DSTS_DEVCTRLHLT) != 0u;
}

// DWC3 normal XFERCOMPLETE. BUSERR is event status bit 0. A short
// OUT is normal. The device's fixed 24-byte IN request must fully complete.
constexpr bool validCompletion(UINT32 status, UINT32 size, UINT32 control, UINT32 residualLimit)
{
    return !(status & 1u) && !(control & 1u) && !(size >> 28) &&
           (size & 0x00ffffffu) <= residualLimit;
}

// Zero-initialized storage for the life of the kernel. The USB thread never
// dereferences the caller's pointer, including on late completions after timeout.
// Request producers are serialized with an IOLock. The event pump is the sole
// consumer. Neither endpoint is reused once the stream is lost.
struct RootWire {
    enum Phase : UINT32 { Waiting, Idle, Pending, Receiving, Done, Failed };
    UINT32 phase;
    UINT32 hello, sequence, received, length;
    UINT8 request[requestBytes];
    UINT8 reply[maxPages * 4096u];

    Phase state() const { return static_cast<Phase>(__atomic_load_n(&phase, __ATOMIC_ACQUIRE)); }
    bool advance(Phase from, Phase to)
    {
        UINT32 expected = from;
        return __atomic_compare_exchange_n(&phase, &expected, UINT32(to), false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    }
    void abort() { __atomic_store_n(&phase, UINT32(Failed), __ATOMIC_RELEASE); }
    void resetBus()
    {
        if (state() == Waiting) hello = 0;
        else abort();
    }

    // Producer. Pack the little-endian fields explicitly.
    bool begin(UINT64 first, UINT32 pages)
    {
        if (state() != Idle || sequence == 0xffffffffu || !pages || pages > maxPages ||
            first >= rootBytes / 4096 || pages > rootBytes / 4096 - first) return false;
        ++sequence;
        memcpy(request, "DAGURD01", 8);
        for (unsigned i = 0; i < 4; ++i) {
            request[8+i] = UINT8(sequence >> (8*i));
            request[12+i] = UINT8(pages >> (8*i));
        }
        for (unsigned i = 0; i < 8; ++i) request[16+i] = UINT8(first >> (8*i));
        length = pages * 4096;
        received = 0;
        return advance(Idle, Pending);
    }
    bool take(VOID *dst, UINT32 pages)
    {
        if (state() != Done || !dst || pages > maxPages || length != pages * 4096) return false;
        memcpy(dst, reply, length);
        return advance(Done, Idle);
    }

    // Consumer. A single WriteFile on the host may arrive as many completions.
    void feed(const UINT8 *p, UINT32 n)
    {
        if (!n) return;
        if (!p || n > bulkBytes) return abort();
        if (state() == Waiting) {
            if (n > 8 - hello || memcmp(p, &"DAGUHI01"[hello], n)) return abort();
            hello += n;
            if (hello == 8) (void)advance(Waiting, Idle);
            return;
        }
        if (state() != Receiving || n > requestBytes + length - received) return abort();
        if (received < requestBytes) {
            UINT32 k = requestBytes - received;
            if (n < k) k = n;
            if (memcmp(p, request + received, k)) return abort();
            p += k;
            n -= k;
            received += k;
        }
        if (n) {
            memcpy(reply + (received - requestBytes), p, n);
            received += n;
        }
        if (received == requestBytes + length) (void)advance(Receiving, Done);
    }
};
} // namespace dagu_cdc
