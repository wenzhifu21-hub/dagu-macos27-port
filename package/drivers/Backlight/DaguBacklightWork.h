/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#pragma once
#include "types.h"
#include "DualKtz8866.h"

/* macOS only. Producers publish one coalesced request and wake the work
 * loop. The loop alone owns the remaining fields and polls the I2C buses.
 * A separate atomic lid state also stops an already running positive write. */
struct DaguBacklightWork {
    enum Result { Idle, Waiting, Observed, Written, Unconfirmed };
    static constexpr UINT32 maxLevel = 2047;
    static constexpr UINT32 fadeStepMs = 16;
    /* MiCode/kernel_devicetree, dagu-s-oss, qcom/xiaomi-sm8250-common.dtsi
     * dsi_l81a_42_04_0a_dual_dphy_video, qcom,mdss-brightness-init-level.
     * Only an explicit display restore may use this fallback. */
    static constexpr UINT32 restoreDefault = 307;
    static constexpr UINT64 valid = (UINT64)1 << 63;
    static constexpr UINT64 restore = (UINT64)1 << 62;

    volatile UINT64 pending = 0;
    volatile UINT32 *lid = nullptr;
    UINT32 desired = 0;
    UINT32 applied = 0;
    UINT32 lastNonZero = 0;
    UINT32 delayMs = 0;
    BOOL known = false;

    VOID begin(volatile UINT32 *lidState)
    {
        lid = lidState;
        if (!observe()) {
            probing = true;
            retryLater();
        }
    }

    VOID post(UINT32 level, UINT32 fadeMs)
    {
        if (level > maxLevel) level = maxLevel;
        if (fadeMs > 5000) fadeMs = 5000;
        __atomic_store_n(&pending, valid | ((UINT64)level << 16) | fadeMs, __ATOMIC_RELEASE);
    }

    BOOL postRestore()
    {
        if (closed()) return false;
        UINT64 empty = 0;
        // A display wake must not overwrite an explicit slider or blank request.
        return __atomic_compare_exchange_n(&pending, &empty, restore, false,
                                           __ATOMIC_RELEASE, __ATOMIC_RELAXED);
    }

    Result step(BOOL timer)
    {
        const UINT64 request = __atomic_exchange_n(&pending, (UINT64)0, __ATOMIC_ACQ_REL);
        const BOOL shut = closed();
        const BOOL changed = shut != wasClosed;
        wasClosed = shut;
        if (request & valid) desired = (UINT32)((request >> 16) & 0xffffu);

        if (shut) {
            // Writes while shut only change the eventual open target. A failed
            // close keeps its own bounded retries, even during slider activity.
            if (changed) reset();
            if (changed || (timer && delayMs)) return program(0);
            return Idle;
        }
        if (request & valid) {
            reset();
            const UINT32 ms = (UINT32)(request & 0xffffu);
            if (!changed && known && desired != applied && ms >= fadeStepMs) {
                fadeFrom = applied;
                fadeDuration = ms;
                delayMs = fadeStepMs;
                return Waiting;
            }
            return program(desired);
        }
        // A real wake can arrive while the old screen-off fade is still
        // running. Do not let a stale timer subsequently darken the panel.
        if ((request & restore) && (!desired || (!fadeDuration && (!known || applied == 0)))) {
            reset();
            if (!desired) desired = lastNonZero ? lastNonZero : restoreDefault;
            return program(desired);
        }
        if (changed) {
            reset();
            // Reopening a lid is not permission to light a previously dark
            // or unknown panel. Only restore a known or explicitly queued goal.
            if (!desired && known && !applied) return Waiting;
            return program(desired);
        }
        if (!timer || !delayMs) return Idle;
        if (probing) {
            if (dagu_bl_init() && observe()) {
                reset();
                return Observed;
            }
            retryLater();
            return Unconfirmed;
        }
        if (fadeDuration) {
            fadeElapsed += fadeStepMs;
            if (fadeElapsed < fadeDuration) {
                const INT32 delta = (INT32)desired - (INT32)fadeFrom;
                return program((UINT32)((INT32)fadeFrom +
                    delta * (INT32)fadeElapsed / (INT32)fadeDuration));
            }
            fadeDuration = 0;
        }
        return program(desired);
    }

private:
    BOOL wasClosed = false;
    BOOL probing = false;
    UINT32 retries = 0;
    UINT32 fadeFrom = 0;
    UINT32 fadeElapsed = 0;
    UINT32 fadeDuration = 0;

    BOOL closed() const { return __atomic_load_n(lid, __ATOMIC_ACQUIRE) != 0; }

    static BOOL interrupted(VOID *context)
    {
        auto *self = static_cast<DaguBacklightWork *>(context);
        const UINT64 request = __atomic_load_n(&self->pending, __ATOMIC_ACQUIRE);
        return self->closed() || ((request & valid) && !(request & (0xffffull << 16)));
    }

    BOOL observe()
    {
        known = dagu_bl_confirmed(&applied);
        if (known) desired = lastNonZero = applied;
        return known;
    }

    VOID reset()
    {
        probing = false;
        retries = delayMs = fadeElapsed = fadeDuration = 0;
    }

    VOID retryLater()
    {
        // No spinning or periodic polling when a chip is absent.
        delayMs = retries == 0 ? 20u : retries == 1 ? 80u : 0u;
        if (delayMs) ++retries;
    }

    Result program(UINT32 level)
    {
        if (!dagu_bl_apply(level, &interrupted, this)) {
            known = false;
            // Never replay an obsolete intermediate fade step.
            fadeDuration = 0;
            retryLater();
            return Unconfirmed;
        }
        known = true;
        applied = level;
        // Intermediate values during fade-to-black are not wake targets.
        if (level && desired) lastNonZero = level;
        retries = 0;
        delayMs = fadeDuration ? fadeStepMs : 0;
        return Written;
    }
};
