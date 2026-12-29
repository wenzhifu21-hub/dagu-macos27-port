/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef DAGU_MAC_PEN_H
#define DAGU_MAC_PEN_H

#include "types.h"
#include "HxPen.h"
#include "DaguHidReport.h"
#include "DaguTouchRelease.h"

// Independent digitizer application. Tip, In Range and two barrel switches,
// a stable transducer ID, XY, 12-bit pressure and signed tilt in degrees.
static constexpr UINT8 kDaguPenDescriptor[] = {
    0x05,0x0d, 0x09,0x04, 0xa1,0x01, 0x85,0x05,
    0x09,0x20, 0xa1,0x00,
    0x09,0x42, 0x09,0x32, 0x09,0x44, 0x09,0x5a,
    0x15,0x00, 0x25,0x01, 0x75,0x01, 0x95,0x04, 0x81,0x02,
    0x81,0x03, // 4 bits of padding
    0x09,0x51, 0x25,0x01, 0x75,0x08, 0x95,0x01, 0x81,0x02,
    0x05,0x01, 0x09,0x30, 0x09,0x31, 0x26,0xff,0x7f,
    0x75,0x10, 0x95,0x02, 0x81,0x02,
    0x05,0x0d, 0x09,0x30, 0x26,0xff,0x0f, 0x95,0x01, 0x81,0x02,
    0x09,0x3d, 0x09,0x3e, 0x15,0xc4, 0x25,0x3c, 0x35,0xc4, 0x45,0x3c,
    0x65,0x14, 0x75,0x08, 0x95,0x02, 0x81,0x02, 0xc0,0xc0
};
static constexpr UINT32 kDaguPenBytes = 11;

static inline bool dagu_pen_report_valid(const UINT8 *data, UINT32 length)
{
    if (!data || length != kDaguPenBytes || data[0] != 5 || data[2] != 1 ||
        data[4] > 127 || data[6] > 127 || data[8] > 15) return false;
    if (!data[1]) return !data[7] && !data[8] && !data[9] && !data[10];
    if ((data[1] & 0xf3) != 3) return false;
    for (UINT32 axis = 9; axis < 11; ++axis)
        if (data[axis] > 60 && data[axis] < 196) return false;
    return true;
}

static inline bool dagu_pen_pack(const HxPenSample &contact, bool lift, UINT8 (&out)[kDaguPenBytes])
{
    if (contact.state != HX_PEN_CONTACT || contact.x >= DAGU_TOUCH_MAX_X ||
        contact.y >= DAGU_TOUCH_MAX_Y || contact.pressure > 4095u || contact.buttons > 3u ||
        contact.tiltX < -60 || contact.tiltX > 60 || contact.tiltY < -60 || contact.tiltY > 60)
        return false;
    const UINT16 x = dagu_hid_normalise(contact.x, DAGU_TOUCH_MAX_X);
    const UINT16 y = dagu_hid_normalise(contact.y, DAGU_TOUCH_MAX_Y);
    out[0] = 5;
    out[1] = lift ? 0 : (UINT8)(3u | (contact.buttons << 2));
    out[2] = 1;
    out[3] = (UINT8)x;
    out[4] = (UINT8)(x >> 8);
    out[5] = (UINT8)y;
    out[6] = (UINT8)(y >> 8);
    out[7] = lift ? 0 : (UINT8)contact.pressure;
    out[8] = lift ? 0 : (UINT8)(contact.pressure >> 8);
    out[9] = lift ? 0 : (UINT8)contact.tiltX;
    out[10] = lift ? 0 : (UINT8)contact.tiltY;
    return true;
}

// SPI owner only. Never replay a stroke after transport failure, a missed
// lift or an event-service replacement. A hover finishes a contact. It does
// not generate a second pointer. Quiet, healthy stationary holds stay down.
class DaguPenStream {
    HxPenSample committed = {};
    UINT64 service = 0;
    UINT64 due = 0;
    bool retry = false;
    bool waitForLift = false;

    bool current(UINT64 published)
    {
        if (service && service != published) {
            waitForLift = !retry || waitForLift;
            committed = {};
            service = due = 0;
            retry = false;
        }
        return service != 0;
    }

    template <class Submit>
    VOID lift(UINT64 now, Submit submit)
    {
        UINT8 report[kDaguPenBytes];
        if (dagu_pen_pack(committed, true, report) && !submit(service, report, sizeof report)) {
            committed = {};
            service = due = 0;
            retry = false;
        } else {
            retry = true;
            due = now + DaguTouchRelease::retryMs;
        }
    }

public:
    bool armed() const { return due != 0; }
    bool pending() const { return retry; }
    bool active() const { return service != 0; }
    UINT64 owner() const { return service; }

    VOID fault(UINT64 now, bool force)
    {
        if (!service || retry) return;
        if (force) {
            waitForLift = retry = true;
            due = now ? now : 1;
        } else if (!due) due = now + DaguTouchRelease::graceMs;
    }

    template <class Submit>
    VOID tick(UINT64 now, UINT64 published, Submit submit)
    {
        if (!current(published) || !due || now < due) return;
        if (!retry) waitForLift = true;
        lift(now, submit);
    }

    // The main device can stop first. Finish only on the still-attached pen,
    // preserving the retry deadline if a previous lift failed.
    template <class Attached, class Submit>
    VOID serviceLifts(UINT64 now, UINT64 published, Attached attached, Submit submit)
    {
        if (!service) return;
        if (!published && attached(service)) {
            fault(now, true);
            published = service;
        }
        tick(now, published, submit);
    }

    template <class Submit>
    VOID sample(UINT64 now, UINT64 published, const HxPenSample &pen, Submit submit)
    {
        current(published);
        if (pen.state == HX_PEN_HOVER || pen.state == HX_PEN_LEAVE) {
            waitForLift = false;
            if (service && !retry) lift(now, submit);
            return;
        }
        if (pen.state != HX_PEN_CONTACT) {
            fault(now, false);
            return;
        }
        if (!published || retry || waitForLift) {
            waitForLift = true;
            return;
        }
        if (!hx83121_pen_has_change(&committed, &pen)) {
            due = 0;
            return;
        }
        UINT8 report[kDaguPenBytes];
        if (!dagu_pen_pack(pen, false, report) || submit(published, report, sizeof report)) {
            fault(now, false);
            return;
        }
        service = published;
        committed = pen;
        due = 0;
    }
};

#endif /* DAGU_MAC_PEN_H */
