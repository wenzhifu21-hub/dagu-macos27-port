// SPDX-License-Identifier: BSD-2-Clause-Patent
// Standalone host test. From the device root:
// clang++ -std=c++17 -Wall -Wextra -Werror -Ipackage -Ipackage/core/Common -Ipackage/core/Common/mmio
//   -Ipackage/soc/Qcom -Ipackage/soc/Qcom/geni package/drivers/Touch/tests/mac_pointer_test.cpp -o /tmp/dagu-pointer
#include "../DaguMacPointer.h"
#include "../DaguTouchRelease.h"
#include "../../Buttons/DaguMacButtons.h"
#include "../../Display/DaguPanelGeometry.h"

static_assert(dagu_panel_dot_pitch(DAGU_TOUCH_PANEL_W, DAGU_TOUCH_PANEL_H) == 243u,
              "HX83121A axes must match dagu's native portrait GOP");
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

static unsigned attempts, failures;
static INT32 cancel()
{
    return ++attempts <= failures ? -1 : 0;
}

namespace keys {
static UINT32 events[32];
static unsigned count;
static UINT32 failCommand;
static INT32 send(UINT32 command)
{
    if (count < 32) events[count] = command;
    ++count;
    if (command != failCommand) return 0;
    failCommand = ~0u;
    return -1;
}

static int test()
{
    const UINT32 up = DAGU_BTN_VOLUME_UP, down = DAGU_BTN_VOLUME_DOWN;
    const UINT32 both = up | down, power = DAGU_BTN_POWER;
    static_assert(DAGU_BUTTONS_POLL_MS == 10u, "timing checks use 10 ms samples");
    DaguMacButtons buttons;
    auto poll = [&](UINT32 mask, unsigned samples = 1) {
        while (samples--) buttons.sample(mask, send);
    };
    count = 0;
    failCommand = ~0u;
    poll(0, 200);
    poll(up, 9);
    poll(both, 21);
    poll(down, 5);
    poll(0, 15);
    CHECK(!count);  // no volume panel, no shortcut before both keys lift
    poll(0);
    CHECK(count == 1 && events[0] == DAGU_A11Y_DOWN);
    poll(0, 9);
    CHECK(count == 1);
    failCommand = DAGU_A11Y_UP;
    poll(0, 50);
    CHECK(count == 3 && events[1] == DAGU_A11Y_UP && events[2] == DAGU_A11Y_UP);

    UINT8 report[9];
    CHECK(dagu_mac_shortcut_report(events[0], report));
    CHECK(report[0] == 1 && report[1] == 0x0c && !report[2] && report[3] == 0x3e);
    for (unsigned i = 4; i < 9; ++i) CHECK(!report[i]);
    CHECK(dagu_mac_shortcut_report(events[1], report) && report[0] == 1);
    for (unsigned i = 1; i < 9; ++i) CHECK(!report[i]);
    CHECK(!dagu_mac_shortcut_report(power, report));
    CHECK(!dagu_mac_shortcut_report(up | DAGU_A11Y_DOWN, report));

    count = 0;
    poll(down, 4);
    poll(0);
    CHECK(count == 2 && events[0] == down && !events[1]);  // quick tap
    poll(up, 15);
    CHECK(count == 2);
    poll(up, 20);
    CHECK(count == 3 && events[2] == up);
    poll(both);
    CHECK(count == 4 && !events[3]);  // release a volume key already reported
    poll(0, 35);
    CHECK(count == 6 && events[4] == DAGU_A11Y_DOWN && events[5] == DAGU_A11Y_UP);

    count = 0;
    poll(power | both);
    poll(both);
    poll(0, 40);
    CHECK(count == 3 && events[0] == (power | both) && events[1] == both && !events[2]);
    poll(both);
    poll(0, 5);
    poll(power);
    poll(0, 40);
    CHECK(count == 5 && events[3] == power && !events[4]);

    count = 0;
    poll(both);
    CHECK(buttons.cancel(send));
    poll(0, 70);
    CHECK(!count);  // an all-clear caused by a failed PMIC read cannot trigger F5
    poll(both);
    poll(0, 16);
    CHECK(buttons.cancel(send));
    CHECK(count == 2 && events[0] == DAGU_A11Y_DOWN && events[1] == DAGU_A11Y_UP);
    failCommand = DAGU_A11Y_DOWN;
    poll(both);
    poll(0, 60);
    CHECK(count == 3 && events[2] == DAGU_A11Y_DOWN);  // no stale retry after a failed press
    failCommand = up;
    poll(up, 60);
    poll(0, 20);
    CHECK(count == 4 && events[3] == up);
    poll(down, 60);
    failCommand = 0;
    poll(0, 20);
    CHECK(count == 7 && events[4] == down && !events[5] && !events[6]);
    return 0;
}
}  // namespace keys

static int releaseTest()
{
    DaguTouchRelease release;
    HxTouchFrame down = {};
    down.points[7] = point(8, 500, 500);
    down.count = 1;
    release.submitted(down, true, 0);
    release.service(50000, cancel);
    CHECK(!attempts && !release.armed());  // a quiet long press is valid

    // A terminal HID failure must retry even when no further IRQ occurs. A burst
    // of controller faults cannot pull the next retry earlier or postpone it.
    failures = 1;
    release.submitted({}, false, 50000);
    CHECK(release.pending());
    release.fault(50002, true);
    release.service(50007, cancel);
    CHECK(!attempts);
    release.service(50008, cancel);
    CHECK(attempts == 1 && release.pending());
    release.service(50015, cancel);
    CHECK(attempts == 1);
    release.service(50016, cancel);
    CHECK(attempts == 2 && !release.armed());
    release.fault(51000, true);
    release.service(52000, cancel);
    CHECK(attempts == 2);  // no contact to release

    release.submitted(down, true, 53000);
    release.fault(53001, false);
    CHECK(release.armed() && !release.pending());
    release.submitted(down, true, 53010);
    release.service(54000, cancel);
    CHECK(attempts == 2 && !release.armed());  // a healthy frame cancels the timeout
    release.fault(54001, false);
    release.fault(54050, false);
    release.service(54064, cancel);
    CHECK(attempts == 2);
    release.service(54065, cancel);
    CHECK(attempts == 3 && !release.armed());  // damaged last packet, then silence

    release.submitted(down, true, 55000);
    release.fault(55001, false);
    release.fault(55002, true);
    release.service(55002, cancel);
    CHECK(attempts == 4 && !release.armed());  // reset bypasses grace

    release.submitted(down, true, 56000);
    HxTouchFrame replacement = {};
    replacement.count = 1;
    replacement.points[0] = point(1, 600, 600);
    release.submitted(replacement, false, 56001);
    CHECK(release.pending());  // a partial lift, even with the same advertised count
    release.service(56009, cancel);
    CHECK(attempts == 5 && !release.armed());
    return 0;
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

// Exercise both axes and both output orientations. HX samples have eight subpixels per pixel.
static int pointerMotion(bool flipY, bool scroll, bool vertical, int direction)
{
    HxTouchFrame f = {};
    f.count = 1;
    auto sample = [&](int distance) {
        f.points[0] = point(1, (UINT16)(3200 + (vertical ? 0 : direction * distance)),
                            (UINT16)(6800 + (vertical ? direction * distance : 0)));
    };
    auto at = [&](const DaguMacPointerStep &step, unsigned button) {
        const UINT16 y = dagu_hid_normalise(f.points[0].y, DAGU_TOUCH_MAX_Y);
        return mouse(step, button, dagu_hid_normalise(f.points[0].x, DAGU_TOUCH_MAX_X),
                     flipY ? 32767u - y : y);
    };
    DaguMacPointerState state = {};
    DaguMacPointerStep s;
    sample(0);
    dagu_mac_pointer_step(state, f, flipY, scroll, false, s);
    CHECK(at(s, 0) && s.again == !scroll && s.next.pending);
    state = s.next;
    if (scroll) {
        sample(63);  // still inside tap slop
        dagu_mac_pointer_step(state, f, flipY, scroll, false, s);
        CHECK(!s.length && !s.again && s.next.pending);
        state = s.next;
        sample(64);
    }
    dagu_mac_pointer_step(state, f, flipY, scroll, false, s);
    sample(0);
    CHECK(at(s, 1) && s.again == scroll && !s.next.pending);
    state = s.next;
    const int origin = scroll ? 64 : 0;
    if (scroll) {
        sample(origin);
        dagu_mac_pointer_step(state, f, flipY, scroll, false, s);
        CHECK(at(s, 1) && !s.again);
        state = s.next;
    }
    // Compare to the last committed report. A slow drag crosses the threshold even
    // when each individual packet moves by only one subpixel.
    for (int i = 0; i < 120; ++i) {
        sample(origin + (i % 7) - 3);
        dagu_mac_pointer_step(state, f, flipY, scroll, false, s);
        CHECK(!s.length && !s.again && s.next.mouse.count == 1 && !s.next.pending);
        state = s.next;
    }
    sample(origin + 4);
    for (int retry = 0; retry < 2; ++retry) {
        dagu_mac_pointer_step(state, f, flipY, scroll, false, s);
        CHECK(at(s, 1) && !s.again); // failed transfers leave the previous position committed
    }
    state = s.next;
    dagu_mac_pointer_step(state, {}, flipY, scroll, false, s);
    CHECK(at(s, 0) && !s.again && !s.next.mouse.count);
    return 0;
}

static int wheelDirection(bool flipY, int direction)
{
    HxTouchFrame f = {};
    f.count = 2;
    f.points[0] = point(1, 3200, 7600);
    f.points[4] = point(5, 6300, 7800);
    DaguMacPointerStep s;
    dagu_mac_pointer_step({}, f, flipY, true, false, s);
    CHECK(s.length == 6 && !s.bytes[1] && s.next.scrolling);
    auto state = s.next;
    for (int i = 1; i <= 256; ++i) {
        f.points[0].y += direction;
        f.points[4].y += direction;
        dagu_mac_pointer_step(state, f, flipY, true, false, s);
        if (i < 256) CHECK(!s.length);
        else CHECK(s.length == 2 && s.bytes[0] == 4 && (INT8)s.bytes[1] == -direction);
        state = s.next;
    }
    f.count = 3;  // third contact was advertised but rejected by the HX decoder
    f.points[0].y += 256;
    f.points[4].y += 256;
    dagu_mac_pointer_step(state, f, flipY, true, false, s);
    CHECK(!s.length && !s.next.pair && s.next.scrolling);
    state = s.next;
    f.count = 2;
    dagu_mac_pointer_step(state, f, flipY, true, false, s);
    CHECK(!s.length && s.next.pair && s.next.scrolling);
    return 0;
}

int main()
{
    CHECK(keys::test() == 0);
    CHECK(releaseTest() == 0);
    for (unsigned i = 0; i < 16; ++i)
        CHECK(pointerMotion(i & 1, i & 2, i & 4, (i & 8) ? -1 : 1) == 0);
    for (unsigned i = 0; i < 4; ++i)
        CHECK(wheelDirection(i & 1, (i & 2) ? -1 : 1) == 0);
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
    HxTouchFrame changed = {};
    changed.count = 1;  // all coordinates rejected by the decoder
    dagu_mac_pointer_step(state, changed, true, true, false, s);
    CHECK(!s.length && !s.again && s.next.scrolling);
    changed.points[4] = point(5, 100, 300);  // slot 1 disappeared before slot 5 arrived
    dagu_mac_pointer_step(state, changed, true, true, false, s);
    CHECK(!s.length && !s.again && s.next.scrolling);
    const DaguMacPointerState switched = s.next;
    dagu_mac_pointer_step(switched, changed, true, true, false, s);
    CHECK(!s.length && s.next.scrolling);
    dagu_mac_pointer_step(switched, {}, true, true, false, s);
    CHECK(!s.length && !s.next.scrolling);
    dagu_mac_pointer_step(state, {}, true, true, false, s);
    CHECK(mouse(s, 1, 0, 32767) && s.again);
    const DaguMacPointerState pressed = s.next;
    dagu_mac_pointer_step(pressed, {}, true, true, false, s);
    CHECK(mouse(s, 0, 0, 32767) && !s.again);
    dagu_mac_pointer_step(pressed, {}, true, true, true, s);
    CHECK(mouse(s, 0, 0, 32767) && !s.again && !s.next.mouse.count);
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

    // Replacing the dragging finger without an all-up packet releases the old button
    // once and must not turn the remaining contact into a new click.
    dagu_mac_pointer_step(drag, changed, true, true, false, s);
    CHECK(mouse(s, 0, 0, 32767 - dagu_hid_normalise(1024, 20480)) && s.next.scrolling);
    const DaguMacPointerState replacement = s.next;
    dagu_mac_pointer_step(replacement, changed, true, true, false, s);
    CHECK(!s.length && !s.again && s.next.scrolling);
    const DaguMacPointerState held = s.next;
    dagu_mac_pointer_step(held, {}, true, true, false, s);
    CHECK(!s.length && !s.again && !s.next.scrolling);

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
    puts("PASS: dagu macOS pointer, silent IRQ release retry, optional wheel and volume chord for Accessibility Shortcuts");
#endif
    return 0;
}
