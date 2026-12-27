/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Run the bit-12 collector, real MMIO accessors, hub and HWMonitor against two local pages. */
#include "DaguSensorHub.h"
#include "../qcom/tsens/DaguTsens.h"
#include "mmio/DaguMmio.h"
#include "hwmonitor/HWMonitor.h"
#include "hwmonitor/core/HwMonRegistry.h"
#include <cstdio>
#include <cstring>

static int checks, failed;
#define CHECK(cond) do { ++checks; if (!(cond)) { ++failed; \
    std::printf("FAIL %s:%d  %s\n", __FILE__, __LINE__, #cond); } } while (0)

static UINT32 srot0[DAGU_TSENS_WINDOW_BYTES / sizeof(UINT32)];
static UINT32 tm0[DAGU_TSENS_WINDOW_BYTES / sizeof(UINT32)];
static UINT32 srotMaps, tmMaps;
static UINT64 nowUs = 1000000u;

static UINT64 NowUs(VOID) { return nowUs; }

static BOOL FakeMapper(DaguMmioWindow *win, UINT64 phys, UINT32 bytes, UINT32 mode)
{
    CHECK(bytes == DAGU_TSENS_WINDOW_BYTES && mode == DAGU_MMIO_CACHE_INHIBIT);
    if (phys == DAGU_TSENS0_SROT_BASE) {
        ++srotMaps;
        win->va = reinterpret_cast<UINT8 *>(srot0);
        return true;
    }
    if (phys == DAGU_TSENS0_TM_BASE) {
        if (++tmMaps == 1u) {
            return false;  // exercise retry after a failed mapping
        }
        win->va = reinterpret_cast<UINT8 *>(tm0);
        return true;
    }
    CHECK(false); // no TSENS1 or other peripheral
    return false;
}

static UINT32 &Channel(UINT32 sid)
{
    return tm0[(DAGU_TSENS_TM_SAMPLE_BASE + sid * DAGU_TSENS_TM_SAMPLE_STRIDE) / 4u];
}

static UINT32 Sample(INT32 tenths)
{
    return DAGU_TSENS_SAMPLE_VALID_BIT | ((UINT32)tenths & DAGU_TSENS_SAMPLE_RAW_MASK);
}

static VOID CaptureLine(VOID *ctx, const CHAR8 *str)
{
    std::snprintf(static_cast<CHAR8 *>(ctx), 128u, "%s", str);
}

static VOID ExpectReply(const CHAR8 *cmd, const CHAR8 *want)
{
    CHAR8 buf[128]{};
    CHECK(dagu_sensors_handle_command(cmd, CaptureLine, buf));
    CHECK(std::strstr(buf, want) != nullptr);
}

static VOID CheckPoll(BOOL valid, INT64 want = 0)
{
    UINT32 srotBefore[sizeof(srot0) / sizeof(UINT32)], tmBefore[sizeof(tm0) / sizeof(UINT32)];
    std::memcpy(srotBefore, srot0, sizeof(srot0));
    std::memcpy(tmBefore, tm0, sizeof(tm0));
    dagu_tsens_cpu_poll();
    CHECK(std::memcmp(srotBefore, srot0, sizeof(srot0)) == 0);
    CHECK(std::memcmp(tmBefore, tm0, sizeof(tm0)) == 0);
    CHECK(hw_mon_node_count() == 1u);
    CHECK(hw_mon_get_mask("sensor") == HW_MON_LVL_BASIC);
    INT64 value = -1;
    CHECK(hw_mon_read_i64(DAGU_TSENS_CPU_PATH, &value) == valid);
    if (valid) {
        CHECK(value == want);
    }
}

int main()
{
    CHECK(DAGU_SENS_TSENS_ONLY == 4096u);
    CHECK(dagu_sensor_effective_mask(0u) == 0u);
    CHECK(dagu_sensor_effective_mask(1663u) == 1663u); // iPadOS
    CHECK(dagu_sensor_effective_mask(4095u) == 4095u);
    CHECK(dagu_sensor_effective_mask(0xffffffffu) == 4096u);
    hw_mon_registry_reset();
    hw_mon_set_clock_for_test(NowUs);
    daguMmioSetMapper(FakeMapper);
    ExpectReply("sensor.slpi live", "inactive");
    ExpectReply("sensor.temp 30000", "inactive");
    dagu_sensor_hub_init(4096u | 1663u);
    dagu_sensor_hub_init(DAGU_SENS_AP_THERMAL);
    CHECK(hw_mon_node_count() == 0u);
    ExpectReply("sensor.status", "unavailable");
    ExpectReply("sensor.slpi live", "disabled");
    ExpectReply("sensor.slpi fastrpc", "disabled");
    ExpectReply("sensor.src temp sim", "disabled");
    ExpectReply("sensor.temp 35000", "disabled");
    ExpectReply("sensor.motion start", "disabled");
    CHAR8 passthrough[128]{};
    CHECK(!dagu_sensors_handle_command("hwmon.read sensor.tsens.cpu", CaptureLine, passthrough));
    DaguTempSample fake{};
    fake.valid = true;
    fake.milliC = 32100;
    dagu_sensor_hub_set_source(DAGU_SENSOR_KIND_TEMP, DAGU_SRC_SIM);
    dagu_sensor_hub_update_temp_sim(&fake);
    DaguSensorSnapshot snap{};
    dagu_sensor_hub_snapshot(&snap);
    CHECK(snap.activeMask == 4096u);
    CHECK(!snap.temp.sim.valid && !snap.als.sim.valid && !snap.compass.sim.valid);
    CHECK(!snap.prox.sim.valid && !snap.baro.sim.valid);
    DaguMotionHwSample motion{};
    DaguSensorActiveSource src = DAGU_ACTIVE_SIM;
    CHECK(!dagu_sensor_hub_get_effective_motion_hw(&motion, &src) && src == DAGU_ACTIVE_NONE);

    UINT32 &en = srot0[DAGU_TSENS_SROT_EN / 4u];
    UINT32 &ready = tm0[DAGU_TSENS_TM_TRDY / 4u];
    CheckPoll(false); // disabled
    en = 0xffffffffu;
    CheckPoll(false);
    CHECK(srotMaps == 1u && tmMaps == 0u);
    en = DAGU_TSENS_SROT_EN_BIT;
    Channel(0) = Sample(900);  // AOSS
    Channel(15) = Sample(950); // GPU
    Channel(1) = Sample(325);
    CheckPoll(false); // first TM map failed
    CheckPoll(false); // TRDY clear
    ready = 0xffffffffu;
    CheckPoll(false);
    ready = DAGU_TSENS_TM_TRDY_BIT;
    Channel(6) = Sample(417); // shared CPUSS zone probe
    Channel(14) = Sample(395);
    CheckPoll(true, 41700);
    ExpectReply("sensor.status all", "cpu=41700 mC");
    nowUs += 1000u * DAGU_TSENS_CPU_MAX_AGE_MS;
    ExpectReply("sensor.status", "cpu=41700 mC");
    nowUs += 1000u;
    ExpectReply("sensor.status", "stale");
    CheckPoll(true, 41700);
    ready = 0u;
    CheckPoll(false); // old sample must disappear on first missed round
    ready = DAGU_TSENS_TM_TRDY_BIT;
    Channel(1) = 325u; // missing VALID
    Channel(6) = 0xffffffffu;
    Channel(14) = Sample(1251);
    CheckPoll(false);
    Channel(6) = Sample(-401);
    CheckPoll(false);
    Channel(14) = Sample(-1); // real -0.1 C differs from an all-ones read
    CheckPoll(true, -100);
    Channel(1) = Sample(0);
    CheckPoll(true, 0);
    CHECK(hw_mon_set_mask("sensor", 0u));
    ready = 0u;
    dagu_tsens_cpu_poll();
    CHECK(hw_mon_set_mask("sensor", HW_MON_LVL_BASIC));
    INT64 old = 0;
    CHECK(!hw_mon_read_i64(DAGU_TSENS_CPU_PATH, &old));
    ready = DAGU_TSENS_TM_TRDY_BIT;
    CheckPoll(true, 0);
    en = 0u;
    CheckPoll(false);
    CHECK(srotMaps == 1u && tmMaps == 2u);
    dagu_sensor_hub_snapshot(&snap);
    CHECK(!snap.temp.hw.valid && !snap.temp.sim.valid);
    CHECK(hw_mon_node_count() == 1u);
    std::printf("%s: TSENS-only %d checks, %d failures\n", failed ? "FAIL" : "PASS", checks, failed);
    return failed ? 1 : 0;
}
