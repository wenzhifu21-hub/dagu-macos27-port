/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* One poll thread owns this state. No new contact may overtake a failed HID lift.
 * A corrupt last packet can also leave IRQ quiet. Only a fault starts that timer:
 * a clean stationary press may last indefinitely. */
#ifndef DAGU_TOUCH_RELEASE_H
#define DAGU_TOUCH_RELEASE_H
#include "Hx83121.h"

class DaguTouchRelease {
    enum Mode { Idle, Grace, Retry };
    Mode mode = Idle;
    UINT32 contacts = 0;
    UINT64 dueMs = 0;

public:
    static constexpr UINT32 graceMs = 64u;
    static constexpr UINT32 retryMs = 8u;

    bool armed() const { return mode != Idle; }
    bool pending() const { return mode == Retry; }

    void fault(UINT64 now, bool force)
    {
        if (!contacts || pending()) return;
        if (force) {
            mode = Retry;
            dueMs = now;
        } else if (mode == Idle) {
            mode = Grace;
            dueMs = now + graceMs;
        }
    }

    void submitted(const HxTouchFrame &frame, bool success, UINT64 now)
    {
        UINT32 mask = 0;
        for (const HxTouchPoint &point : frame.points) {
            if (point.down && point.id && point.id <= HX83121_MAX_POINTS)
                mask |= 1u << point.id;
        }
        if (success) {
            contacts = mask;
            mode = Idle;
        } else if (contacts & ~mask) {
            // At least one tip vanished. Never retry a full frame: it may contain a deferred tap.
            mode = Retry;
            dueMs = now + retryMs;
        } else {
            fault(now, false);
        }
    }

    void service(UINT64 now, INT32 (*cancel)())
    {
        if (!armed() || now < dueMs) return;
        if (cancel() == 0) {
            contacts = 0;
            mode = Idle;
        } else {
            mode = Retry;
            dueMs = now + retryMs;
        }
    }
};
#endif /* DAGU_TOUCH_RELEASE_H */
