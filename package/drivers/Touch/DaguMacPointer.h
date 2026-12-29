/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Pure macOS absolute-pointer policy. The caller commits each step only after its HID report succeeds.
 * A frame needs at most two reports (move then press, or a deferred press then release/drag). */
#ifndef DAGU_MAC_POINTER_H
#define DAGU_MAC_POINTER_H

#include "DaguHidReport.h"

struct DaguMacPointerState {
    DaguHidTouchState mouse;  // in panel coordinates, before the output Y transform
    bool pending;             // hover sent, button not yet pressed
    bool scrolling;           // suppress further clicks until every contact lifts
    UINT32 pair;
    INT32 scrollOrigin;
};

struct DaguMacPointerStep {
    DaguMacPointerState next;
    UINT8 bytes[DAGU_MOUSE_HID_REPORT_BYTES];
    UINT32 length;
    bool again;
};

static inline void dagu_mac_mouse_report(DaguMacPointerStep &step, UINT16 x, UINT16 y, bool down,
                                         bool flipY)
{
    if (flipY) y = (UINT16)(32767u - y);
    step.bytes[0] = (UINT8)DAGU_TOUCH_HID_REPORT_ID;
    step.bytes[1] = down ? 1u : 0u;
    step.bytes[2] = (UINT8)x;
    step.bytes[3] = (UINT8)(x >> 8);
    step.bytes[4] = (UINT8)y;
    step.bytes[5] = (UINT8)(y >> 8);
    step.length = DAGU_MOUSE_HID_REPORT_BYTES;
}

/* Use two actual HX slots, never an advertised count with stale coordinates. A different pair,
 * a third finger or a lone remaining finger clears the wheel baseline. A pinch with a stationary
 * midpoint produces no wheel events. No dependence on display vsync or the SPI polling rate. */
static inline bool dagu_mac_scroll(const DaguMacPointerState &prev, const HxTouchFrame &frame,
                                    bool flipY, DaguMacPointerStep &step)
{
    UINT32 mask = 0, count = 0;
    INT32 sumY = 0;
    const HxTouchPoint *first = nullptr;
    for (const HxTouchPoint &p : frame.points) {
        if (!p.down || !p.id || p.id > DAGU_TOUCH_HID_FINGERS) continue;
        const UINT32 bit = 1u << p.id;
        if (mask & bit) continue;
        mask |= bit;
        ++count;
        if (!first) first = &p;
        sumY += p.y;
    }
    // A valid HX packet can still lose a slot to the coordinate bounds check.
    // Cancel a pending tap or end an active drag once. A remaining contact
    // cannot start a new click before all fingers lift.
    const bool mismatch = frame.count && frame.count != count;
    const bool replaced = first && prev.mouse.count && first->id != prev.mouse.id[0];
    if (!prev.scrolling && count < 2u && !mismatch && !replaced) return false;
    step.next.scrolling = count > 0u || frame.count > 0u;
    if (prev.mouse.count && !prev.pending) {
        dagu_mac_mouse_report(step, prev.mouse.x[0], prev.mouse.y[0], false, flipY);
    }
    if (count != 2u || mismatch) return true;
    step.next.pair = mask;
    step.next.scrollOrigin = sumY;
    if (mask != prev.pair) {
        if (!prev.scrolling && !prev.mouse.count) {
            dagu_mac_mouse_report(step, dagu_hid_normalise(first->x, DAGU_TOUCH_MAX_X),
                                  dagu_hid_normalise(first->y, DAGU_TOUCH_MAX_Y), false, flipY);
        }
        return true;
    }
    // Report 4 is a signed 8-bit vertical wheel. Keep the fractional displacement for the next frame.
    constexpr INT32 units = 2 * (INT32)DAGU_TOUCH_RATIO * 32;  // 32 physical pixels per detent
    INT32 wheel = (prev.scrollOrigin - sumY) / units;
    if (wheel > 127) wheel = 127;
    if (wheel < -127) wheel = -127;
    step.next.scrollOrigin = prev.scrollOrigin - wheel * units;
    if (wheel) {
        step.bytes[0] = 4;
        step.bytes[1] = (UINT8)wheel;
        step.length = 2;
    }
    return true;
}

static inline void dagu_mac_pointer_step(const DaguMacPointerState &prev, const HxTouchFrame &frame,
                                          bool flipY, bool scroll, bool cancel, DaguMacPointerStep &step)
{
    step = {};
    // Bus resets and bad packets must never turn a pending hover into a click.
    if (cancel) {
        if (prev.mouse.count && !prev.pending)
            dagu_mac_mouse_report(step, prev.mouse.x[0], prev.mouse.y[0], false, flipY);
        return;
    }
    if (scroll && dagu_mac_scroll(prev, frame, flipY, step)) return;

    DaguHidTouchState &mouse = step.next.mouse;
    if (!dagu_hid_mouse_pack(&prev.mouse, &frame, step.bytes, sizeof step.bytes, &mouse, nullptr))
        return;
    if (!prev.mouse.count) {
        // macOS hit-tests the press at the current pointer position. Move first.
        dagu_mac_mouse_report(step, mouse.x[0], mouse.y[0], false, flipY);
        step.next.pending = true;
        step.again = !scroll;
        return;
    }
    if (mouse.count && (!prev.pending || scroll)) {
        // Keep the 8-pixel tap margin in scroll mode. During a drag filter
        // sub-half-pixel HX noise against the last published position so
        // slow movement accumulates. Never filter a button transition.
        const INT32 units = prev.pending ? 8 * DAGU_TOUCH_RATIO : DAGU_TOUCH_RATIO / 2;
        const INT32 slopX = units * 32767 / (INT32)(DAGU_TOUCH_MAX_X - 1u);
        const INT32 slopY = units * 32767 / (INT32)(DAGU_TOUCH_MAX_Y - 1u);
        const INT32 dx = (INT32)mouse.x[0] - prev.mouse.x[0];
        const INT32 dy = (INT32)mouse.y[0] - prev.mouse.y[0];
        if (dx > -slopX && dx < slopX && dy > -slopY && dy < slopY) {
            step.next = prev;
            return;
        }
    }
    if (prev.pending && scroll) {
        // Start the click or drag at the original hover before applying the new frame.
        mouse = prev.mouse;
        step.again = true;
    } else if (prev.pending && !mouse.count) {
        return;  // an earlier hover succeeded but its button-down failed
    }
    const DaguHidTouchState &position = mouse.count ? mouse : prev.mouse;
    dagu_mac_mouse_report(step, position.x[0], position.y[0], mouse.count != 0, flipY);
}

#endif /* DAGU_MAC_POINTER_H */
