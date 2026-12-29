// SPDX-License-Identifier: BSD-2-Clause-Patent
// Only the optional DCVS worker calls this adapter. No polling or device writes.
#ifndef DAGU_A650_DCVS_SAMPLES_H
#define DAGU_A650_DCVS_SAMPLES_H
#include "types.h"
#include "../kernel/board/A650DcvsCore.h"
#include "hwmonitor/HWMonitor.h"

namespace dagu_gpu::dcvs {

struct SampleGuard {
    UINT32 last_cap_mhz = 0;

    VOID read(Inputs &in)
    {
        // The only activity producer is touch.last_active_ms, an uptime in ms.
        // Keep all 64 bits across the 49.7-day boundary. TouchBoost also checks
        // the value against the start of this tick, independent of slot age.
        in.touch_active = false;
        in.touch_last_active_ms = 0;
        (VOID)hw_mon_read_u64_sample("touch.last_active_ms", "touch", "ms",
                                     kTouchWindowMs, &in.touch_last_active_ms);

        // Two 2 s policy intervals plus jitter. Losing the cap source must never
        // undo a hot limit even if another source still reports a cool die.
        UINT64 cap = 0;
        const BOOL haveCap =
            hw_mon_read_u64_sample("perf.cap.gpu_mhz", "perf", "MHz", 4500, &cap) ==
                HW_MON_OK && cap != 0 && cap <= kTopMhz;
        if (haveCap) last_cap_mhz = (UINT32)cap;

        // The GPU die is signed and uses the same 12-bit TSENS limits and
        // sample lifetime as DaguThermal. Nonpositive values cannot release
        // a latched hot state. Missing all live sources selects the lowest OPP.
        INT64 mc = 0;
        const BOOL haveDie =
            hw_mon_read_i64_sample("sensor.tsens.gpu", "sensor", "mC", 6500, &mc) ==
                HW_MON_OK && mc > 0 && mc <= 204700;
        in.tsens_gpu_mc = haveDie ? (UINT32)mc : 0;
        in.perf_cap_mhz = !haveDie && !haveCap ? OppMhz(kIdlePerf) : last_cap_mhz;
    }
};

} // namespace dagu_gpu::dcvs
#endif
