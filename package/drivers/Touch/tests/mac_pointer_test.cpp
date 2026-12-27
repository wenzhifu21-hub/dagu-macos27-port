// SPDX-License-Identifier: BSD-2-Clause-Patent
// Standalone host test. From the device root:
// clang++ -std=c++17 -Wall -Wextra -Werror -Ipackage -Ipackage/core/Common -Ipackage/core/Common/mmio
//   -Ipackage/soc/Qcom -Ipackage/soc/Qcom/geni package/drivers/Touch/tests/mac_pointer_test.cpp -o /tmp/dagu-pointer
#include "../DaguMacPointer.h"
#if __STDC_HOSTED__
#include <stdio.h>
#define CHECK(x) do { if (!(x)) { printf("FAIL line %d: %s\n", __LINE__, #x); return 1; } } while (0)
#else
#define CHECK(x) do { if (!(x)) return __LINE__; } while (0)
#endif

static bool mouse(const DaguMacPointerStep &s, unsigned button, unsigned x, unsigned y)
{
    return s.length == 6 && s.bytes[0] == 3 && s.bytes[1] == button &&
           s.bytes[2] == (x & 255) && s.bytes[3] == (x >> 8) &&
           s.bytes[4] == (y & 255) && s.bytes[5] == (y >> 8);
}

static HxTouchPoint point(UINT8 id, UINT16 x, UINT16 y)
{
    return {id, 1, x, y, 20};
}

static int wheelOverOneSecond(unsigned samples)
{
    DaguMacPointerState state = {};
    DaguMacPointerStep s;
    int ticks = 0;
    for (unsigned i = 0; i <= samples; ++i) {
        HxTouchFrame frame = {};
        UINT16 y = (UINT16)(4096 + 8 * 320 * i / samples);
        frame.points[0] = point(1, 1600, y);
        frame.points[1] = point(7, 3200, y);
        dagu_mac_pointer_step(state, frame, true, true, false, s);
        if (s.length == 2 && s.bytes[0] == 4) ticks += (INT8)s.bytes[1];
        state = s.next;
    }
    return ticks;
}

int main()
{
    static_assert(DAGU_TOUCH_MAX_X == 12800 && DAGU_TOUCH_MAX_Y == 20480, "portrait 1600x2560");
    DaguMacPointerState state = {};
    DaguMacPointerStep s;
    HxTouchFrame f = {};
    dagu_mac_pointer_step(state, f, true, false, false, s);
    CHECK(!s.length && !s.again);

    // A move must reach the HID stack before pressing. An uncommitted report can be retried.
    f.points[7] = point(8, 12799, 0);
    dagu_mac_pointer_step(state, f, true, false, false, s);
    CHECK(mouse(s, 0, 32767, 32767) && s.again && s.next.pending);
    state = s.next;
    for (int retry = 0; retry < 2; ++retry) {
        dagu_mac_pointer_step(state, f, true, false, false, s);
        CHECK(mouse(s, 1, 32767, 32767) && !s.again && !s.next.pending);
    }
    state = s.next;
    f.points[0] = point(2, 12807, 20487);
    f.points[7] = point(8, 0, 20479);
    dagu_mac_pointer_step(state, f, true, false, false, s);
    CHECK(mouse(s, 1, 0, 0) && s.next.mouse.id[0] == 8);
    state = s.next;
    f.points[7] = {};
    for (int retry = 0; retry < 2; ++retry) {
        dagu_mac_pointer_step(state, f, true, false, false, s);
        CHECK(mouse(s, 0, 0, 0) && !s.next.mouse.count);
    }
    state = s.next;
    dagu_mac_pointer_step(state, f, false, false, false, s);
    CHECK(mouse(s, 0, 32767, 32767) && s.again);  // flip disabled, +7 edge slack
    state = s.next;
    dagu_mac_pointer_step(state, {}, false, false, false, s);
    CHECK(!s.length && !s.next.mouse.count);  // failed press, then lift

    // With scroll enabled, defer a click until a real lift. A forced cancel never clicks.
    state = {};
    f.points[0] = point(1, 0, 0);
    dagu_mac_pointer_step(state, f, true, true, false, s);
    CHECK(mouse(s, 0, 0, 32767) && !s.again && s.next.pending);
    state = s.next;
    dagu_mac_pointer_step(state, {}, true, true, true, s);
    CHECK(!s.length && !s.next.pending && !s.next.mouse.count);
    dagu_mac_pointer_step(state, {}, true, true, false, s);
    CHECK(mouse(s, 1, 0, 32767) && s.again);
    const DaguMacPointerState pressed = s.next;
    dagu_mac_pointer_step(pressed, {}, true, true, false, s);
    CHECK(mouse(s, 0, 0, 32767) && !s.again);
    f.points[0].y = 32;
    dagu_mac_pointer_step(state, f, true, true, false, s);
    CHECK(!s.length && s.next.pending);
    f.points[0].y = 1024;
    dagu_mac_pointer_step(state, f, true, true, false, s);
    CHECK(mouse(s, 1, 0, 32767) && s.again);
    dagu_mac_pointer_step(pressed, f, true, true, false, s);
    CHECK(mouse(s, 1, 0, 32767 - dagu_hid_normalise(1024, 20480)) && !s.again);
    const DaguMacPointerState drag = s.next;
    dagu_mac_pointer_step(drag, {}, true, true, true, s);
    CHECK(mouse(s, 0, 0, 32767 - dagu_hid_normalise(1024, 20480)));

    // A second contact cancels a deferred tap, or terminates an existing drag before scrolling.
    f.points[1] = point(2, 2000, 2048);
    dagu_mac_pointer_step(drag, f, true, true, false, s);
    CHECK(mouse(s, 0, 0, 32767 - dagu_hid_normalise(1024, 20480)) && s.next.scrolling);
    dagu_mac_pointer_step(state, f, true, true, false, s);
    CHECK(!s.length && s.next.scrolling && !s.next.mouse.count);
    state = s.next;
    f.points[0] = point(2, 2000, 2304);
    f.points[1] = point(1, 0, 768);  // same midpoint, contact order reversed
    dagu_mac_pointer_step(state, f, true, true, false, s);
    CHECK(!s.length && s.next.scrolling);
    f.points[0].y -= 256;
    f.points[1].y -= 256;
    dagu_mac_pointer_step(state, f, true, true, false, s);
    CHECK(s.length == 2 && s.bytes[0] == 4 && s.bytes[1] == 1);
    state = s.next;
    f.points[0] = point(3, 100, 18000);
    dagu_mac_pointer_step(state, f, true, true, false, s);
    CHECK(!s.length && s.next.pair != state.pair);
    state = s.next;
    f.points[1] = {};
    dagu_mac_pointer_step(state, f, true, true, false, s);
    CHECK(!s.length && s.next.scrolling && !s.next.pair);
    state = s.next;
    dagu_mac_pointer_step(state, {}, true, true, false, s);
    CHECK(!s.length && !s.next.scrolling);
    CHECK(wheelOverOneSecond(60) == -10 && wheelOverOneSecond(120) == -10);
#if __STDC_HOSTED__
    puts("PASS: dagu macOS absolute pointer, retry, cancellation and optional two-finger wheel");
#endif
    return 0;
}
