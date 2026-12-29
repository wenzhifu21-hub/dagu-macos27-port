// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../services/A650DcvsSamples.h"
#include "hwmonitor/core/HwMonRegistry.h"
#include <stdio.h>
using namespace dagu_gpu::dcvs;

static UINT64 nowUs = (1ULL << 32) * 1000 + 2300000u;
static UINT64 now() { return nowUs; }
static UINT32 checks;
#define CHECK(x) do { ++checks; if (!(x)) { printf("line %d failed %s\n", __LINE__, #x); return 1; } } while (0)

static HwMonHandle slot(const CHAR8 *path, const CHAR8 *group, const CHAR8 *unit, HwMonKind kind)
{
    HwMonValueDesc d{};
    d.path = path;
    d.group = group;
    d.unit = unit;
    d.kind = kind;
    return hw_mon_register_value(&d);
}

int main()
{
    hw_mon_registry_reset();
    hw_mon_set_clock_for_test(&now);
    SampleGuard guard{};
    State st{};
    Inputs in{};
    in.work_pending = true;
    auto tick = [&] {
        in.now_ns = nowUs * 1000;
        guard.read(in);
        return Step(&st, in);
    };
    CHECK(tick() == 1);
    const auto cap = slot("perf.cap.gpu_mhz", "perf", "MHz", HW_MON_U64);
    const auto die = slot("sensor.tsens.gpu", "sensor", "mC", HW_MON_I64);
    const auto touch = slot("touch.last_active_ms", "touch", "ms", HW_MON_U64);
    CHECK(cap && die && touch && tick() == 1);
    CHECK(hw_mon_publish_u64(cap, 670) && tick() == 7);
    CHECK(hw_mon_publish_i64(die, 94000) && tick() == 1);
    CHECK(hw_mon_publish_i64(die, -70000) && tick() == 1);
    CHECK(hw_mon_publish_i64(die, 204701) && tick() == 1);
    CHECK(hw_mon_publish_i64(die, 84000) && tick() == 4);
    CHECK(hw_mon_publish_i64(die, 80000) && tick() == 4);
    CHECK(hw_mon_publish_i64(die, 79999) && tick() == 7);
    CHECK(hw_mon_publish_u64(cap, 442) && tick() == 3);
    nowUs += 4500001;
    CHECK(tick() == 3);
    CHECK(hw_mon_publish_u64(cap, ~0ULL) && tick() == 3);
    CHECK(hw_mon_publish_u64(cap, 0) && tick() == 3);
    nowUs += 1999999;
    CHECK(tick() == 3);
    ++nowUs;
    CHECK(tick() == 1);
    CHECK(hw_mon_publish_i64(die, 33000) && tick() == 3);
    CHECK(hw_mon_publish_u64(cap, 670) && tick() == 7);
    CHECK(hw_mon_invalidate_handle(die) && tick() == 7);
    nowUs += 4500000;
    CHECK(tick() == 7);
    ++nowUs;
    CHECK(tick() == 1);
    CHECK(hw_mon_publish_u64(cap, 670));
    in.work_pending = false;
    CHECK(hw_mon_publish_u64(touch, nowUs / 1000 + 1) && tick() == 1);
    CHECK(hw_mon_publish_u64(touch, nowUs / 1000) && tick() == 7);
    CHECK(in.touch_last_active_ms > 0xffffffffULL);
    nowUs += 1500000;
    CHECK(tick() == 7);
    ++nowUs;
    CHECK(tick() == 1 && !in.touch_active && !in.touch_last_active_ms);
    for (UINT32 perf = 1; perf <= kTopPerf; ++perf) {
        for (UINT32 mhz = 305; mhz <= kTopMhz; ++mhz) {
            State s{};
            s.perf_index = perf;
            CHECK(!OnSwitchError(&s) && !OnSwitchError(&s) && OnSwitchError(&s));
            in.work_pending = true;
            in.perf_cap_mhz = mhz;
            CHECK(OppKhz(Step(&s, in)) <= mhz * 1000 && s.perf_index == perf);
            CHECK(Step(&s, in) == kIdlePerf);
        }
    }
    printf("A650 policy samples and switch failures: %u checks\n", checks);
    return 0;
}
