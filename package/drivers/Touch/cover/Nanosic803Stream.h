/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Serialized host-side policy. No hardware access or asynchronous storage.
 * Each callback returns INT32 zero on synchronous success and rechecks the
 * current receiving service before delivering the supplied short-lived bytes. */
#ifndef DAGU_NANOSIC803_STREAM_H
#define DAGU_NANOSIC803_STREAM_H

#include "Nanosic803Hid.h"

class N803Stream {
    friend class N803InputBus;
    struct Endpoint {
        UINT64 service;
        UINT32 channels;
    };
    struct Busy {
        bool &value;
        explicit Busy(bool &v) : value(v) { value = true; }
        ~Busy() { value = false; }
    };

    Endpoint keyboard = {}, pointer = {};
    N803Held held = {};
    UINT64 epoch = 1, padAt = 0, failedAt[4] = {};
    UINT32 armed = 0, retry = 0;
    bool asleep = false, busy = false, reading = false;

    bool accepts(UINT64 captured) const
    {
        return !busy && !reading && !asleep && (keyboard.channels | pointer.channels) &&
               captured == epoch;
    }

    static UINT32 channelFor(UINT8 id)
    {
        switch (id) {
            case 5: return N803_KEYS;
            case 6: return N803_CONSUMER;
            case 2: return N803_MOUSE;
            case 0x19: return N803_PAD;
            default: return 0;
        }
    }

    static UINT32 indexFor(UINT32 channel)
    {
        return channel == N803_KEYS ? 0 : channel == N803_CONSUMER ? 1 : channel == N803_MOUSE ? 2 : 3;
    }

    static N803Report neutral(UINT32 channel)
    {
        N803Report r = {};
        switch (channel) {
            case N803_KEYS: r.id = 5; r.data.keys = N803Keys{}; break;
            case N803_CONSUMER: r.id = 6; r.data.consumer = 0; break;
            case N803_MOUSE: r.id = 2; r.data.mouse = N803Mouse{}; break;
            case N803_PAD: r.id = 0x19; r.data.pad = N803Pad{}; break;
        }
        return r;
    }

    static bool isNeutral(const N803Report &r)
    {
        const N803Held empty = {};
        N803Held next;
        return !n803_step(&empty, &r, &next);
    }

    void invalidate()
    {
        if (!++epoch) ++epoch;
    }

    // sheng separates a large contact jump after a gap, not a stationary hold.
    // Keep dagu's coordinates, contact IDs and regular HID representation.
    N803Pad survivors(const N803Pad &now, UINT64 ms) const
    {
        N803Pad keep = {};
        keep.buttons = held.pad.buttons;
        for (UINT32 i = 0; i < held.pad.count; ++i) {
            const auto &old = held.pad.points[i];
            const auto *p = n803_hid::find(now, old.id);
            if (!p) continue;
            const INT32 x = (INT32)p->x - old.x, y = (INT32)p->y - old.y;
            const INT32 distance = (x < 0 ? -x : x) + (y < 0 ? -y : y);
            if ((ms < padAt || ms - padAt > gapMs) && distance > jumpCounts) continue;
            keep.points[keep.count++] = old;
        }
        return keep;
    }

    template<class Send>
    bool emit(const N803Report &r, UINT64 ms, bool force, Send &send)
    {
        const UINT32 channel = channelFor(r.id);
        const bool isKey = (channel & (N803_KEYS | N803_CONSUMER)) != 0;
        const Endpoint &ep = isKey ? keyboard : pointer;
        if (!ep.service || !(ep.channels & channel)) return false;
        N803Held next;
        if (!n803_step(&held, &r, &next) && !force) return true;
        N803HidReport report;
        if (!n803_hid_encode(held, r, report) ||
            send(isKey ? N803Port::Keyboard : N803Port::Pointer,
                 ep.service, report.bytes, report.length) != 0) {
            // Discard new input. Never enqueue a press, wheel delta or movement.
            armed &= ~channel;
            failedAt[indexFor(channel)] = ms;
            retry |= channel;
            return false;
        }
        held = next;
        retry &= ~channel;
        return true;
    }

    template<class Send>
    bool handle(const N803Report &r, UINT64 ms, Send &send)
    {
        const UINT32 channel = channelFor(r.id);
        if (retry & channel) return false;
        if (!(armed & channel)) {
            // A held physical control must lift before a new binding or resumed
            // endpoint can accept a press. Each channel needs its own neutral.
            if (isNeutral(r)) armed |= channel;
            return true;
        }
        if (channel == N803_PAD) {
            const N803Pad keep = survivors(r.data.pad, ms);
            padAt = ms; // a valid stationary sample also refreshes continuity
            if (keep.count < held.pad.count && keep.count < r.data.pad.count) {
                // Retire vanished or discontinuous contacts before reusing IDs.
                // Three old and three new contacts never share one report.
                N803Report first = neutral(N803_PAD);
                first.data.pad = keep;
                if (!emit(first, ms, false, send)) return false;
            }
        }
        return emit(r, ms, false, send);
    }

    template<class Send>
    bool reset(UINT64 ms, Send &send)
    {
        invalidate();
        armed = 0;
        padAt = 0;
        const UINT32 mask = keyboard.channels | pointer.channels;
        for (UINT32 channel = 1; channel <= N803_PAD; channel <<= 1) {
            if (!(mask & channel) || (retry & channel)) continue;
            (void)emit(neutral(channel), ms, false, send);
        }
        return !retry;
    }

public:
    static constexpr UINT64 gapMs = 60, retryMs = 8;
    static constexpr INT32 jumpCounts = 300;

    N803Stream() = default;
    N803Stream(const N803Stream &) = delete;
    N803Stream &operator=(const N803Stream &) = delete;

    UINT64 generation() const { return epoch; }
    UINT32 pending() const { return retry; }
    UINT32 ready() const { return armed; }
    bool suspended() const { return asleep; }

    bool bind(N803Port port, UINT64 service, UINT32 channels)
    {
        if (busy || asleep || !service || !n803_hid_descriptor(port, channels).length) return false;
        Endpoint &ep = port == N803Port::Keyboard ? keyboard : pointer;
        if (ep.service) return ep.service == service && ep.channels == channels;
        if (service == keyboard.service || service == pointer.service) return false;
        ep = {service, channels};
        invalidate();
        return true;
    }

    // Call only after the old recipient has actually gone. If still alive,
    // suspend and finish pending releases before taking it down. Never bind
    // the replacement until this succeeds.
    bool detach(N803Port port, UINT64 service)
    {
        if (busy || !service || (port != N803Port::Keyboard && port != N803Port::Pointer)) return false;
        Endpoint &ep = port == N803Port::Keyboard ? keyboard : pointer;
        if (ep.service != service) return false;
        armed &= ~ep.channels;
        retry &= ~ep.channels;
        if (port == N803Port::Keyboard) {
            held.keys = {};
            held.consumer = 0;
        } else {
            held.pad = {};
            held.mouseButtons = 0;
            padAt = 0;
        }
        ep = {};
        invalidate();
        return true;
    }

    // Capture generation before starting a receive. On false never replay the
    // packet. Service pending releases with tick even if the input goes quiet.
    template<class Send>
    bool receive(UINT64 captured, UINT64 ms, const UINT8 *bytes, UINTN length, BOOL complete, Send &&send)
    {
        const UINT32 channels = keyboard.channels | pointer.channels;
        if (!accepts(captured)) return false;
        Busy guard(busy);
        N803Batch batch;
        const auto rc = n803_decode(bytes, length, complete, channels, &batch);
        if (rc == N803_NO_INPUT) return true;
        if (rc != N803_OK) {
            (void)reset(ms, send);
            return false;
        }
        bool ok = true;
        for (UINT32 i = 0; i < batch.count; ++i)
            if (!handle(batch.reports[i], ms, send)) ok = false;
        if (!ok) invalidate();
        return ok;
    }

    template<class Send>
    bool fault(UINT64 ms, Send &&send)
    {
        if (busy) return false;
        Busy guard(busy);
        return reset(ms, send);
    }

    template<class Send>
    bool suspend(UINT64 ms, Send &&send)
    {
        if (busy) return false;
        if (asleep) return !retry;
        Busy guard(busy);
        asleep = true;
        return reset(ms, send);
    }

    bool resume()
    {
        if (busy || !asleep || retry) return false;
        asleep = false;
        invalidate();
        return true;
    }

    template<class Send>
    bool tick(UINT64 ms, Send &&send)
    {
        if (busy) return false;
        Busy guard(busy);
        for (UINT32 channel = 1; channel <= N803_PAD; channel <<= 1) {
            const UINT64 attempted = failedAt[indexFor(channel)];
            if ((retry & channel) && ms >= attempted && ms - attempted >= retryMs)
                (void)emit(neutral(channel), ms, true, send);
        }
        return !retry;
    }
};

#endif /* DAGU_NANOSIC803_STREAM_H */
