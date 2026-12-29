// SPDX-License-Identifier: BSD-2-Clause-Patent
// SM8250-AC CPU DVFS governor driver for dagu (Xiaomi Pad 5 Pro 12.4).
//
// One 50 ms kernel thread drives the pure policy in DaguCpuDvfsCore.h:
//
//   every tick     sample per-cluster max CPU busy%  (dagu_epss_sample_cpu_load)
//                  read touch.last_active_ms         (HWMonitor, lock-free SeqLock read)
//                  check the age of the worker's coherent Gold/Prime ceiling pair
//                  run dagu_cpu_dvfs_step() and program the domains that should change
//   every 40 ticks (2 s) get both ceilings directly from one Performance thermal poll
//
// The worker is created only when enabled, exits when disabled (hot stop),
// and is recreated on the next enable (hot start); one atomic token guarantees a single worker.
//
// State is POD and lives in .bss; there are no static constructors and no heap allocations here.

#include "DaguCpuDvfs.h"

#include "DaguCpuDvfsCore.h"
#include "debug/DebugUtil.h"
#include "hwmonitor/HWMonitor.h"
#include "../epss/DaguEpssCore.h" /* DaguCpuLoadSample, DAGU_EPSS_DOMAIN_COUNT (pure, no IOKit) */
#include "../thermal/DaguThermal.h" /* DaguThermalCaps: exact dagu_thermal_poll_once() signature */

#include <IOKit/IOLib.h>
#include <kern/thread.h>
#include <mach/mach_time.h>

static_assert(DAGU_CPU_DVFS_DOMAIN_COUNT == DAGU_EPSS_DOMAIN_COUNT,
              "governor and EPSS must agree on the three CPU clusters");
static_assert(DAGU_CPU_DVFS_DYNAMIC_MODE == DAGU_EPSS_MODE_DYNAMIC,
              "governor and EPSS must agree that mode 4 is the dynamic governor");

// ---------------------------------------------------------------------------------------------
// Optional EPSS hooks. The thermal provider is built in this same archive.
extern "C" {
INT32 snprintf(CHAR8 *, UINTN, const CHAR8 *, ...);

BOOL   dagu_epss_is_ready(VOID) __attribute__((weak));
UINT32 dagu_epss_get_boot_mode(VOID) __attribute__((weak));
UINT32 dagu_epss_get_current_mhz(UINT32 domain) __attribute__((weak));
UINT32 dagu_epss_read_actual_mhz(UINT32 domain) __attribute__((weak));
BOOL   dagu_epss_set_domain_mhz(UINT32 domain, UINT32 targetMhz, UINT32 *outAppliedMhz)
    __attribute__((weak));
BOOL   dagu_epss_sample_cpu_load(DaguCpuLoadSample *out) __attribute__((weak));
}

namespace {

constexpr UINT32 kDomainCount = DAGU_CPU_DVFS_DOMAIN_COUNT;
constexpr UINT32 kThermalPollTicks = DAGU_CPU_DVFS_THERMAL_TICKS; /* 40 * 50 ms = 2 s */

// Every access to the diagnostic copy is atomic. The console never reads
// the worker's policy state while the worker is updating or replacing it.
struct DvfsStatus {
    UINT64 ticks;
    UINT64 writes;
    UINT64 touchBoostHits;
    UINT64 writeErrors;
    UINT64 loadSkips;
    UINT32 requestMhz[kDomainCount];
    UINT32 effectiveCapMhz[kDomainCount];
    UINT32 busyPct[kDomainCount];
    BOOL   thermalValid;
    BOOL   loadValid;
};

struct DvfsRuntime {
    DvfsStatus status;
    DaguCpuDvfsState core;                      // worker-owned after init
    DaguCpuDvfsCaps thermal;                    // last coherent pair, retained on sensor loss
    BOOL   writeErrorLogged[kDomainCount];      // rate-limit one error line per domain
    UINT32 initClaim;                           // 0 uninitialised, 1 initialising, 2 ready
    UINT64 generation;                          // odd = enabled, changes on each transition
    UINT64 workerGeneration;                    // worker's last hardware re-seed
    UINT32 workerRunning;                       // atomic single-worker token
    UINT64 threadStarts;                        // successful kernel_thread_start calls
    UINT64 thermalPolls;                        // dagu_thermal_poll_once calls
};

DvfsRuntime gDvfs;

// ---------------------------------------------------------------------------------------------
// Small helpers.

static inline UINT64 DvfsGeneration(VOID)
{
    return __atomic_load_n(&gDvfs.generation, __ATOMIC_SEQ_CST);
}

// A disable followed immediately by an enable must still invalidate an
// in-flight sample, even when the same worker remains scheduled.
static BOOL DvfsSetEnabled(BOOL enabled)
{
    UINT64 old = DvfsGeneration();
    while (((old & 1u) != 0u) != enabled) {
        if (__atomic_compare_exchange_n(&gDvfs.generation, &old, old + 1u, false,
                                        __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST)) return true;
    }
    return false;
}

template <typename T>
static inline T DvfsStatusRead(const T &field)
{
    return __atomic_load_n(&field, __ATOMIC_RELAXED);
}

static inline BOOL DvfsEpssReady(VOID)
{
    return (dagu_epss_is_ready != nullptr) && dagu_epss_is_ready();
}

static inline UINT32 DvfsEpssBootMode(VOID)
{
    return (dagu_epss_get_boot_mode != nullptr) ? dagu_epss_get_boot_mode() : 0u;
}

// Monotonic uptime in milliseconds, identical to Touch's touchNowMs(): mach_absolute_time() is
// the absolute-time clock clock_get_uptime() returns (osfmk/kern/clock.c: *result =
// mach_absolute_time()), and absolutetime_to_nanoseconds() converts it to ns before the /1e6.
// touch.last_active_ms is published with the exact same expression in the same unit (ms), so the
// subtraction in DvfsTouchActive() compares two readings of one clock.
static UINT64 DvfsNowMs(VOID)
{
    UINT64 ns = 0u;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000000ULL;
}

// The real REG_DOMAIN_STATE clock as EPSS decodes it; 0 when the hook is not linked.
static UINT32 DvfsReadActualMhz(UINT32 domain)
{
    if (dagu_epss_read_actual_mhz != nullptr) {
        return dagu_epss_read_actual_mhz(domain);
    }
    return 0u;
}

// Current frequency to seed the state machine with: the actual hardware readback first, then the
// last requested frequency, then the cluster minimum.
static UINT32 DvfsReadCurrentMhz(UINT32 domain)
{
    UINT32 mhz = DvfsReadActualMhz(domain);
    if (mhz == 0u && dagu_epss_get_current_mhz != nullptr) {
        mhz = dagu_epss_get_current_mhz(domain);
    }
    if (mhz == 0u) {
        mhz = daguCpuDvfsMinMhz(domain);
    }
    return mhz;
}

// Timestamp the start so a delayed call cannot extend the age of its result.
static VOID DvfsRefreshThermalCaps(UINT64 generation)
{
    const UINT64 atMs = DvfsNowMs();
    DaguThermalCaps caps{};
    const BOOL ok = dagu_thermal_poll_once(&caps);
    ++gDvfs.thermalPolls;
    if (generation != DvfsGeneration()) return;
    daguCpuDvfsRecordCaps(gDvfs.thermal, atMs, ok && caps.valid, caps.tsensFallback,
                          caps.goldCapMhz, caps.primeCapMhz);
}

// A touch timestamp within [now - 1500 ms, now] activates the 1.5 s touch floor. A future
// timestamp (clock skew) is treated as inactive rather than underflowing the unsigned subtraction.
static BOOL DvfsTouchActive(UINT64 nowMs)
{
    UINT64 touchMs = 0u;
    const BOOL ok = hw_mon_read_u64_sample("touch.last_active_ms", "touch", "ms",
                                            DAGU_CPU_DVFS_TOUCH_WINDOW_MS, &touchMs) == HW_MON_OK;
    return daguCpuDvfsRecentTouch(ok, touchMs, nowMs);
}

// ---------------------------------------------------------------------------------------------
// Policy loop.

static VOID DvfsTick(UINT32 tickIndex)
{
    const UINT64 generation = DvfsGeneration();
    if (!(generation & 1u)) return;
    DvfsStatus &status = gDvfs.status;
    if (!DvfsEpssReady()) {
        gDvfs.thermal.trusted = false;
        gDvfs.workerGeneration = 0u;
        __atomic_store_n(&status.thermalValid, false, __ATOMIC_RELAXED);
        __atomic_store_n(&status.loadValid, false, __ATOMIC_RELAXED);
        return;
    }

    const BOOL restart = gDvfs.workerGeneration != generation;
    if (restart) {
        // Only the worker touches the policy state. A manual mode may have
        // changed all three rows, even during a single 50 ms sleep.
        for (UINT32 d = 0u; d < kDomainCount; ++d)
            (VOID)dagu_cpu_dvfs_sync_actual(&gDvfs.core, d, DvfsReadCurrentMhz(d));
        gDvfs.core.touchActive = false;
        gDvfs.workerGeneration = generation;
    }
    if (restart || (tickIndex % kThermalPollTicks) == 0u) DvfsRefreshThermalCaps(generation);
    if (generation != DvfsGeneration()) return;

    DaguCpuLoadSample sample{};
    const BOOL sampled = dagu_epss_sample_cpu_load && dagu_epss_sample_cpu_load(&sample);
    const BOOL validLoad = daguCpuDvfsHaveLoad(sampled, sample.valid, sample.max_busy_pct);
    const UINT64 nowMs = DvfsNowMs();
    DaguCpuDvfsInput in{};
    daguCpuDvfsResolveCaps(gDvfs.thermal, nowMs, in);
    in.loadMissing = !validLoad;
    if (validLoad) {
        for (UINT32 d = 0u; d < kDomainCount; ++d) in.maxBusyPct[d] = sample.max_busy_pct[d];
        in.touchActive = DvfsTouchActive(nowMs);
    }
    if (generation != DvfsGeneration()) return;

    DaguCpuDvfsState next = gDvfs.core;
    DaguCpuDvfsDecision dec{};
    if (!dagu_cpu_dvfs_step(&next, &in, &dec)) return;

    for (UINT32 d = 0u; d < kDomainCount; d++) {
        const DaguCpuDvfsDomainDecision *dom = &dec.domain[d];
        if (!dom->shouldWrite) {
            continue;
        }

        if (generation != DvfsGeneration()) return;
        UINT32 applied = 0u;
        const BOOL ok = (dagu_epss_set_domain_mhz != nullptr) &&
                        dagu_epss_set_domain_mhz(d, dom->targetMhz, &applied);
        const BOOL confirmed = daguCpuDvfsWriteConfirmed(d, dom->targetMhz, ok, applied);
        const UINT32 actual = confirmed ? 0u : DvfsReadActualMhz(d);
        if (!daguCpuDvfsReconcile(next, d, gDvfs.core.curMhz[d], dom->targetMhz,
                                  ok, applied, actual)) {
            __atomic_fetch_add(&status.writeErrors, 1u, __ATOMIC_RELAXED);
            if (!gDvfs.writeErrorLogged[d]) {
                gDvfs.writeErrorLogged[d] = true;
                LOG_ERROR(TAG_CPU, CPU_FREQ,
                          "DVFS cluster %u: unconfirmed write %u MHz, readback %u MHz\n",
                          d, dom->targetMhz, actual);
            }
            continue;
        }

        gDvfs.writeErrorLogged[d] = false;
    }
    if (generation != DvfsGeneration()) return;
    gDvfs.core = next;
    __atomic_store_n(&status.ticks, next.ticks, __ATOMIC_RELAXED);
    __atomic_store_n(&status.writes, next.writes, __ATOMIC_RELAXED);
    __atomic_store_n(&status.touchBoostHits, next.touchBoostHits, __ATOMIC_RELAXED);
    __atomic_store_n(&status.thermalValid, in.thermalValid, __ATOMIC_RELAXED);
    __atomic_store_n(&status.loadValid, validLoad, __ATOMIC_RELAXED);
    if (!validLoad) __atomic_fetch_add(&status.loadSkips, 1u, __ATOMIC_RELAXED);
    for (UINT32 d = 0u; d < kDomainCount; ++d) {
        __atomic_store_n(&status.requestMhz[d], dec.domain[d].targetMhz, __ATOMIC_RELAXED);
        __atomic_store_n(&status.effectiveCapMhz[d], dec.domain[d].effectiveCapMhz, __ATOMIC_RELAXED);
        if (validLoad) __atomic_store_n(&status.busyPct[d], dec.domain[d].busyPct, __ATOMIC_RELAXED);
    }
}

// ---------------------------------------------------------------------------------------------
// Worker thread lifecycle: at most one worker; exits when disabled and is recreated on enable.

static VOID DvfsWorker(VOID *arg, wait_result_t waitResult)
{
    (VOID)arg;
    (VOID)waitResult;

    UINT32 tick = 0u;
    for (;;) {
        if (!dagu_cpu_dvfs_is_enabled()) {
            __atomic_store_n(&gDvfs.workerRunning, 0u, __ATOMIC_SEQ_CST);
            // Re-check after releasing the token: an enable that raced with this exit either
            // sees workerRunning == 1 (and relies on the re-check below) or claims the token via
            // DvfsEnsureWorker and starts a fresh worker (this one must then exit).
            if (!dagu_cpu_dvfs_is_enabled()) {
                return;
            }
            UINT32 expected = 0u;
            if (!__atomic_compare_exchange_n(&gDvfs.workerRunning, &expected, 1u, false,
                                             __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST)) {
                return;
            }
            tick = 0u;
            continue;
        }

        DvfsTick(tick);
        tick++;
        IOSleep(DAGU_CPU_DVFS_TICK_MS);
    }
}

static VOID DvfsEnsureWorker(VOID)
{
    // workerRunning covers creation too. A separate start flag could drop
    // a restart if the first thread exits before its creator returns.
    // Order this claim against the exit path's generation re-check.
    UINT32 expected = 0u;
    if (!__atomic_compare_exchange_n(&gDvfs.workerRunning, &expected, 1u, false,
                                     __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST)) {
        return;
    }

    thread_t worker = THREAD_NULL;
    const kern_return_t created = kernel_thread_start(DvfsWorker, nullptr, &worker);
    if (created == KERN_SUCCESS) {
        thread_deallocate(worker);
        __atomic_fetch_add(&gDvfs.threadStarts, 1u, __ATOMIC_RELAXED);
        LOG_INFO(TAG_CPU, CPU_FREQ, "DVFS: 50 ms governor thread started\n");
    } else {
        __atomic_store_n(&gDvfs.workerRunning, 0u, __ATOMIC_SEQ_CST);
        LOG_ERROR(TAG_CPU, CPU_FREQ, "DVFS: kernel_thread_start failed rc=%d\n",
                  (INT32)created);
    }
}

}  // namespace

// ---------------------------------------------------------------------------------------------
// Public exports.

extern "C" VOID dagu_cpu_dvfs_init(VOID)
{
    UINT32 expected = 0u;
    if (!__atomic_compare_exchange_n(&gDvfs.initClaim, &expected, 1u, false,
                                     __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        return;
    }

    // Open TAG_CPU::CPU_FREQ I/W/E without disturbing a sibling TAG_CPU sub-module, then let
    // dagu-log-cpu-{v,d,i,w,e} override per level. Same contract as DaguEpss.cpp.
    {
        constexpr UINT64 kOwn = DEBUGUTIL_SUB_BIT(CPU_FREQ);
        constexpr UINT32 kLevels = MASK_I | MASK_W | MASK_E;
        for (UINT32 lvl = LVL_V; lvl < LVL_COUNT; lvl++) {
            if ((kLevels & (1u << lvl)) == 0u) {
                continue;
            }
            const LevelIdx level = static_cast<LevelIdx>(lvl);
            DebugUtil::SetMask(TAG_CPU, level, DebugUtil::GetMask(TAG_CPU, level) | kOwn);
        }
        DebugUtil::ApplyBootArgs(TAG_CPU, MASK_ALL);
    }

    UINT32 initial[kDomainCount];
    for (UINT32 d = 0u; d < kDomainCount; d++) {
        initial[d] = DvfsReadCurrentMhz(d);
    }
    (VOID)dagu_cpu_dvfs_state_init(&gDvfs.core, initial);
    for (UINT32 d = 0u; d < kDomainCount; d++) {
        initial[d] = gDvfs.core.curMhz[d];
        __atomic_store_n(&gDvfs.status.requestMhz[d], initial[d], __ATOMIC_RELAXED);
        __atomic_store_n(&gDvfs.status.effectiveCapMhz[d],
                         daguCpuDvfsConservativeMaxMhz(d), __ATOMIC_RELAXED);
    }

    const UINT32 mode = DvfsEpssBootMode();
    const BOOL ready = DvfsEpssReady();
    if (mode == DAGU_CPU_DVFS_DYNAMIC_MODE) {
        (VOID)DvfsSetEnabled(true);
        if (ready) gDvfs.workerGeneration = DvfsGeneration();
    }
    __atomic_store_n(&gDvfs.initClaim, 2u, __ATOMIC_RELEASE);
    if (dagu_cpu_dvfs_is_enabled()) DvfsEnsureWorker();

    LOG_INFO(TAG_CPU, CPU_FREQ,
             "CPU DVFS governor init: mode=%u epssReady=%u enabled=%u cur=%u/%u/%u MHz\n",
             (UINT32)mode, (UINT32)ready,
             (UINT32)dagu_cpu_dvfs_is_enabled(), initial[0], initial[1], initial[2]);
}

extern "C" VOID dagu_cpu_dvfs_set_enabled(BOOL enabled)
{
    if (__atomic_load_n(&gDvfs.initClaim, __ATOMIC_ACQUIRE) == 0u) {
        dagu_cpu_dvfs_init();
    }
    if (__atomic_load_n(&gDvfs.initClaim, __ATOMIC_ACQUIRE) != 2u) return;

    if (enabled) {
        if (!DvfsEpssReady()) {
            LOG_WARN(TAG_CPU, CPU_FREQ, "DVFS: enable requested but EPSS is not ready\n");
            return;
        }
        const BOOL changed = DvfsSetEnabled(true);
        DvfsEnsureWorker();
        if (changed) {
            LOG_INFO(TAG_CPU, CPU_FREQ, "DVFS: enabled (50 ms governor, re-seed on next tick)\n");
        }
        return;
    }

    if (DvfsSetEnabled(false)) {
        LOG_INFO(TAG_CPU, CPU_FREQ, "DVFS: disabled (worker stopping)\n");
    }
}

extern "C" BOOL dagu_cpu_dvfs_is_enabled(VOID)
{
    return (DvfsGeneration() & 1u) != 0u;
}

// Status text for `cpu.freq` / `perf.status`. Atomic fields are diagnostic
// samples and can span adjacent ticks. The worker never reads these back as policy.
extern "C" VOID dagu_cpu_dvfs_format_status(CHAR8 *buf, UINTN cap)
{
    if (buf == nullptr || cap == 0u) {
        return;
    }
    buf[0] = '\0';

    UINTN at = 0u;
    CHAR8 line[320];

    const DvfsStatus &status = gDvfs.status;
    const UINT32 enabled = dagu_cpu_dvfs_is_enabled();
    const UINT64 ticks = DvfsStatusRead(status.ticks);
    const UINT64 writes = DvfsStatusRead(status.writes);
    const UINT64 touchHits = DvfsStatusRead(status.touchBoostHits);
    const UINT64 errors = DvfsStatusRead(status.writeErrors);
    const UINT64 skips = DvfsStatusRead(status.loadSkips);
    UINT32 requested[kDomainCount], caps[kDomainCount], busy[kDomainCount];
    for (UINT32 d = 0u; d < kDomainCount; ++d) {
        requested[d] = DvfsStatusRead(status.requestMhz[d]);
        caps[d] = DvfsStatusRead(status.effectiveCapMhz[d]);
        busy[d] = DvfsStatusRead(status.busyPct[d]);
    }

    INT32 n = snprintf(line, sizeof(line),
                       "DVFS enabled=%u ticks=%llu writes=%llu touchBoostHits=%llu "
                       "errors=%llu loadSkips=%llu thermal=%s load=%s\r\n",
                       (UINT32)enabled, (unsigned long long)ticks, (unsigned long long)writes,
                       (unsigned long long)touchHits, (unsigned long long)errors,
                       (unsigned long long)skips,
                       DvfsStatusRead(status.thermalValid) ? "valid" : "fallback",
                       DvfsStatusRead(status.loadValid) ? "valid" : "missing(last busy)");
    if (n > 0) {
        for (UINTN i = 0u; line[i] != '\0' && at + 1u < cap; i++) {
            buf[at++] = line[i];
        }
    }

    n = snprintf(line, sizeof(line), "DVFS caps=%u/%u/%u MHz (effective; fallback=conservative or lower)\r\n",
                 caps[0], caps[1], caps[2]);
    if (n > 0) {
        for (UINTN i = 0u; line[i] != '\0' && at + 1u < cap; i++) {
            buf[at++] = line[i];
        }
    }

    UINT32 hw[kDomainCount] = {0u, 0u, 0u};
    if (DvfsEpssReady()) {
        for (UINT32 d = 0u; d < kDomainCount; d++) {
            hw[d] = DvfsReadActualMhz(d);
        }
    }
    n = snprintf(line, sizeof(line),
                 "DVFS L req=%u hw=%u cap=%u busy=%u | G req=%u hw=%u cap=%u busy=%u | "
                 "P req=%u hw=%u cap=%u busy=%u\r\n",
                 requested[0], hw[0], caps[0], busy[0], requested[1], hw[1], caps[1], busy[1],
                 requested[2], hw[2], caps[2], busy[2]);
    if (n > 0) {
        for (UINTN i = 0u; line[i] != '\0' && at + 1u < cap; i++) {
            buf[at++] = line[i];
        }
    }
    buf[at] = '\0';
}
