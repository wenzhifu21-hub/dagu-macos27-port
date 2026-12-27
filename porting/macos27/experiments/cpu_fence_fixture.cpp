// SPDX-License-Identifier: BSD-2-Clause-Patent
// The driver methods in methods.inc come from the patched NativeLegacyDisplay.
// Only the work loop, GPU, family, and the final pixel copy are simulated.
#include <stdint.h>
#include <stddef.h>
#include "NativeDpuBackend.h"
#include "NativeScanReturn.h"
#include "NativeSnapshotPin.h"
#include "NativeTimedPresent.h"
#include "guard.inc"

using IOReturn = int;
enum { kIOReturnSuccess, kIOReturnTimeout, kIOReturnNotReady, kTimerError };
struct OSObject {};
struct OriginalLegacySwapRequest {};
struct IOMemoryDescriptor { uint64_t getLength() const { return 4096; } };
struct NativeAdrenoSurfaceFenceInfo {
    uint32_t global_submitted, global_retired, ring_done[2], surf_target[2];
    uint32_t recovery_epoch, detail_state, flags;
};
static uint64_t clockNow = 1000000;
static uint64_t mach_absolute_time() { return clockNow; }
static void absolutetime_to_nanoseconds(uint64_t n, uint64_t *out) { *out = n; }
static uint64_t nowUs() { return clockNow / 1000; }
static uint32_t native_legacy_direct[14];
static uint64_t native_legacy_e1_stats[16], native_legacy_last_display_wait, native_legacy_swap_timeouts;
static const NativeDpuBackendOps *gDpuBackendOps = nullptr;
static IOReturn transferStatus;
static unsigned failures, mode;
static void native_legacy_transfer_observed(IOReturn status, const void *, uint64_t) {
    transferStatus = status; ++failures;
}
static bool PE_parse_boot_argn(const char *, unsigned *dest, size_t) { *dest = mode; return true; }
enum { GpuTraceDisplayFence };
template <class... Args> static void gpuTraceEvent(Args...) {}
struct Phase1Write { ~Phase1Write() {} };
static void obsInc(unsigned) {}

struct Query { bool known; uint32_t issued, retired; };
static Query query;
static bool progress(uint32_t *issued, uint32_t *retired, uint32_t *) {
    if (!query.known) return false;
    *issued = query.issued; *retired = query.retired; return true;
}
static auto detail = progress;
static bool (*legacy)(uint32_t *, uint32_t *);
static bool (*surface)(uint64_t, uint64_t, uint64_t, NativeAdrenoSurfaceFenceInfo *);
static void (*watch)(uint32_t, uint32_t, uint32_t, bool);
#define native_adreno_fences_detail (*::detail)
#define native_adreno_fences (*legacy)
#define native_adreno_surface_fence (*surface)
#define native_adreno_arm_display_watch (*watch)
static constexpr bool (*native_adreno_both_rings_fences)(uint32_t *,uint32_t *,uint32_t *,uint32_t *) = nullptr;
static constexpr bool (*native_adreno_ring_done_lockfree)(uint32_t *,uint32_t *) = nullptr;
static constexpr void (*sheng_gpu_note_display_wait)() = nullptr;

struct IOTimerEventSource {
    using Action = void (*)(OSObject *, IOTimerEventSource *);
    OSObject *owner = nullptr;
    Action callback = nullptr;
    static IOTimerEventSource *timerEventSource(OSObject *, Action);
    unsigned delay = 0, releases = 0;
    IOReturn status = kIOReturnSuccess;
    IOReturn setTimeoutUS(unsigned us) { delay = us; return status; }
    void cancelTimeout() { delay = 0; }
    void release() { ++releases; }
    void fire() { delay = 0; callback(owner, this); }
};
static IOTimerEventSource timer;
IOTimerEventSource *IOTimerEventSource::timerEventSource(OSObject *o, Action action) {
    timer.owner = o; timer.callback = action; return &timer;
}
struct IOWorkLoop {
    IOReturn addResult = kIOReturnSuccess;
    IOReturn addEventSource(IOTimerEventSource *) { return addResult; }
};
struct IOMobileFramebufferLegacy : OSObject {
    unsigned cancellations = 0;
    void clear_up_swap_queue_gated() { ++cancellations; }
};
struct NativeLegacyDisplay : IOMobileFramebufferLegacy {
    struct DirectSlot { OSObject *surface; IOMemoryDescriptor *memory; uint32_t iova; uint64_t used, physical, midPhysical, lastPhysical; };
    struct E1Snapshot { bool valid; uint32_t globalTarget, surfTarget[2]; uint64_t startUs, surfReadyUs, globalReadyUs; uint16_t flags; uint32_t fenceWaitUs; };
    struct Taken { const OriginalLegacySwapRequest *request; uint64_t seq; };
    const OriginalLegacySwapRequest *fenceFor = nullptr, *gpuRequest = nullptr, *latchRequest = nullptr, *validated[8] = {};
    uint64_t validatedAt[8] = {}, validatedAtMach[8] = {}, traceRequestIds[8] = {};
    uint32_t fenceTarget = 0, fenceTarget1 = 0, lastFenceWaitUs = 0;
    uint64_t fenceSince = 0, vsyncPllAnchor = 0, measuredPeriod = 0, lastConfirmedLatchAbs = 0, pendingSwapTime = 0;
    int pendingSlot = -1;
    bool fenceCaptured = false, fenceSlow = false, traceGpuComplete = false, gpuRetired = false, transferred = false;
    bool gopSurfaceFence = false, gopFenceIrq = false, e1HaveSurf = false, fenceWatchArmed = false;
    bool phase1 = false, latchCoarseWake = false, timedKickDeferred = false, hasBackendLayout = false;
    uint32_t e1SurfTarget[2] = {0, 0}, e1SurfEpoch = 0;
    uint64_t e1StartUs = 0, e1SurfReadyUs = 0, e1GlobalReadyUs = 0;
    uint16_t e1Flags = 0;
    E1Snapshot pendingE1 = {};
    Taken takenSwaps[8] = {};
    native_timed_present::PeriodEstimator periodEst = {};
    native_display::ScanReturn scanReturn;
    native_display::SnapshotPin snapshotPin;
    IOWorkLoop loop;
    IOTimerEventSource *fenceTimer = nullptr, *latchTimer = nullptr;
    void *fenceWakeSource = nullptr;
    bool primary = true, gpuBypass = false;
    unsigned copies = 0;
    IOWorkLoop *getWorkLoop() { return &loop; }
    void publishOneLayer() {}
    void removeProperty(const char *) {}
    void armVsync() {}
    void disarmFenceWatch() { fenceWatchArmed = false; }
    void clearStaged() {}
    void resetMultiLayerOnCancel() {}
    uint64_t traceId(const OriginalLegacySwapRequest *) { return 1; }
    void stat(unsigned) {}
    void note(unsigned, int, const OriginalLegacySwapRequest *) {}
    const OriginalLegacySwapRequest *pendingSwapRequest() { return validated[0]; }
    bool isValidated(const OriginalLegacySwapRequest *request) { return request == validated[0]; }
    void kickOnce() {
        auto *head = pendingSwapRequest();
        if (!head || transferred || !daguProducerReady(head)) return;
        ++copies; validated[0] = nullptr;
    }
#include "methods.inc"
};

// Keep the same checks on the host and in the arm64e translation unit.
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (false)
int main() {
    NativeLegacyDisplay d;
    OriginalLegacySwapRequest a, b;
    mode = 2; d.startDirect(); CHECK(!d.fenceTimer);
    mode = 0; detail = nullptr; d.startDirect(); CHECK(!d.fenceTimer);
    detail = progress; d.loop.addResult = kTimerError; d.startDirect();
    CHECK(!d.fenceTimer && timer.releases == 1);
    d.loop.addResult = kIOReturnSuccess; d.startDirect(); CHECK(d.fenceTimer == &timer);

    // Pre-publication 0/0 is valid. A pending frame waits for its own captured
    // target even when a query fails and later submissions arrive.
    query = {true, 0, 0}; d.validated[0] = &a; d.kickSwapQueue();
    CHECK(d.copies == 1 && !timer.delay);
    query = {true, 89, 88}; d.validated[0] = &b; d.kickSwapQueue();
    CHECK(d.copies == 1 && d.fenceFor == &b && d.fenceTarget == 89 && timer.delay == 200);
    CHECK(!d.are_timings_enabled() && d.fenceFor == &b && d.transferred);
    query = {false, 0, 0}; timer.fire(); CHECK(d.fenceTarget == 89 && d.copies == 1);
    query = {true, 99, 88}; timer.fire(); CHECK(d.copies == 1 && d.fenceTarget == 89);
    query = {true, 99, 89}; timer.fire(); CHECK(d.copies == 2 && !timer.delay && !d.transferred);
    timer.fire(); CHECK(d.copies == 2);

    // A stale wake must not release a new head against the previous target.
    d.validated[0] = &a; d.kickSwapQueue();
    d.validated[0] = &b; query = {true, 101, 99}; timer.fire();
    CHECK(d.fenceTarget == 101 && d.fenceFor == &b && d.copies == 2);
    d.clear_up_swap_queue_gated(); timer.fire();
    CHECK(!d.transferred && !timer.delay && !d.fenceFor && d.copies == 2 && d.cancellations == 1);

    // A late success cannot bypass the deadline. Keep the last frame; only
    // the real family cleanup is allowed to release the pending request.
    query = {false, 0, 0}; d.validated[0] = &a; d.kickSwapQueue();
    CHECK(!d.fenceCaptured); clockNow += 249999999; timer.fire();
    CHECK(timer.delay == 200 && !failures);
    ++clockNow; query = {true, 101, 101}; timer.fire();
    CHECK(transferStatus == kIOReturnTimeout && failures == 1 && d.copies == 2 && !timer.delay);
    d.kickSwapQueue(); timer.fire();
    CHECK(d.validated[0] == &a && d.transferred && failures == 1 && d.copies == 2);
    d.clear_up_swap_queue_gated();
    query = {true, 1, 0xffffffffu}; d.validated[0] = &a; d.kickSwapQueue();
    CHECK(d.transferred && d.fenceTarget == 1);
    query = {true, 2, 1}; timer.fire(); CHECK(d.copies == 3);

    timer.status = kTimerError; d.validated[0] = &b; d.kickSwapQueue();
    CHECK(transferStatus == kTimerError && failures == 2 && !timer.delay && d.transferred);
    CHECK(!d.fenceFor && d.validated[0] == &b && d.copies == 3);
    d.clear_up_swap_queue_gated(); timer.status = kIOReturnSuccess;
    detail = nullptr; d.validated[0] = &b; d.kickSwapQueue();
    CHECK(transferStatus == kIOReturnNotReady && failures == 3 && d.copies == 3);
    return 0;
}
