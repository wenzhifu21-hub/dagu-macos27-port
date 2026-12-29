// SPDX-License-Identifier: BSD-2-Clause-Patent
// Link against DaguHidInput.cpp as a separate, unmodified translation unit.
#include "hid_model.h"
#include "DaguHidInput.h"
#include "DaguMacButtons.h"
#include "DaguTouchRelease.h"
#include <initializer_list>

Host host;
static IOService *gateService = nullptr;
static IOService *resource = nullptr;

static HxTouchFrame sample(UINT8 count = 1)
{
    HxTouchFrame result = {};
    result.count = count;
    for (UINT8 i = 0; i < count; ++i)
        result.points[i] = {(UINT8)(i+1), 1, (UINT16)(i*500+100), (UINT16)(i*700+300), 10};
    return result;
}

static void unpublished()
{
    HxTouchFrame touch = sample();
    REQUIRE(!dagu_hid_ready() && !dagu_hid_device());
    REQUIRE(dagu_hid_touch_send(&touch) == kIOReturnNotReady);
    REQUIRE(dagu_hid_touch_release_all() == kIOReturnNotReady);
    REQUIRE(dagu_hid_button_send(DAGU_BTN_VOLUME_UP) == kIOReturnNotReady);
    if (host.is("reentrant")) REQUIRE(!dagu_hid_input_start(resource));
}

static const Capture &report(unsigned which, unsigned index, UINTN length, UINT8 id,
                             UINT8 flags, IOReturn result = 0)
{
    REQUIRE(which < host.reportCount);
    const Capture &r = host.reports[which];
    REQUIRE(r.index == index && r.length == length && r.outcome == result);
    REQUIRE(r.bytes[0] == id && r.bytes[1] == flags);
    return r;
}

static void pointerClick()
{
    unsigned start = host.reportCount;
    HxTouchFrame down = sample(), up = {};
    REQUIRE(!dagu_hid_touch_send(&down));
    REQUIRE(!dagu_hid_touch_send(&down));
    REQUIRE(!dagu_hid_touch_send(&up));
    REQUIRE(!dagu_hid_touch_send(&up));
    REQUIRE(host.reportCount == start+3);
    const Capture &hover = report(start, 1, 6, 3, 0);
    const Capture &press = report(start+1, 1, 6, 3, 1);
    const Capture &lift = report(start+2, 1, 6, 3, 0);
    REQUIRE(!memcmp(hover.bytes+2, press.bytes+2, 4));
    REQUIRE(!memcmp(hover.bytes, lift.bytes, 6));
}

static void screenClick(UINT8 contacts = 1)
{
    unsigned start = host.reportCount;
    HxTouchFrame down = sample(contacts), up = {};
    REQUIRE(!dagu_hid_touch_send(&down));
    REQUIRE(!dagu_hid_touch_send(&up));
    REQUIRE(!dagu_hid_touch_release_all());
    REQUIRE(host.reportCount == start+2);
    const Capture &press = report(start, 2, 62, 3, 3);
    const Capture &lift = report(start+1, 2, 62, 3, 2);
    REQUIRE(press.bytes[61] == contacts && lift.bytes[61] == contacts);
    for (UINT32 i = 0; i < contacts; ++i) {
        REQUIRE(press.bytes[1+6*i] == 3 && lift.bytes[1+6*i] == 2);
        REQUIRE(!memcmp(press.bytes+2+6*i, lift.bytes+2+6*i, 5));
    }
}

static void bind(IOService &event)
{
    signalEvent(gIOPublishNotification, &event);
    REQUIRE(event.integrated && event.builtIn);
    REQUIRE(!strcmp(event.uuid, host.device[2]->uuid));
}

static void staleGate()
{
    REQUIRE(gateService);
    signalEvent(gIOTerminatedNotification, gateService);
}

static void stopPrimary()
{
    host.device[1]->stop(resource);
}

static void behaviors(IOService &event)
{
    HxTouchFrame down = sample(), up = {};
    if (host.is("cap-exact") || host.is("cap-extra") || host.is("cap-padded")) {
        bind(event);
        screenClick(2);
        return;
    }
    if (!strncmp(host.scenario, "gate-", 5)) {
        bind(event);
        if (!host.is("gate-press")) {
            REQUIRE(!dagu_hid_touch_send(&down));
            down.points[0].x += 600;
        }
        host.beforeGate = stopPrimary;
        if (host.is("gate-up")) REQUIRE(!dagu_hid_touch_send(&up));
        else if (host.is("gate-reset")) REQUIRE(!dagu_hid_touch_release_all());
        else REQUIRE(dagu_hid_touch_send(&down) == kIOReturnNotReady);
        REQUIRE(!dagu_hid_ready() && !host.beforeGate);
        REQUIRE(!dagu_hid_touch_release_all());
        REQUIRE(!dagu_hid_touch_release_all());
        if (host.is("gate-press")) REQUIRE(!host.reportCount);
        else {
            REQUIRE(host.reportCount == 2);
            const auto &press = report(0, 2, 62, 3, 3);
            const auto &lift = report(1, 2, 62, 3, 2);
            REQUIRE(!memcmp(press.bytes+2, lift.bytes+2, 5));
        }
        return;
    }
    if (!strncmp(host.scenario, "primary-", 8)) {
        const bool pointer = host.is("primary-pointer");
        const bool prior = host.is("primary-drag") || host.is("primary-lift-retry") ||
                           host.is("primary-empty") || pointer;
        if (!host.is("primary-before-bind") && !pointer) bind(event);
        if (prior) {
            REQUIRE(!dagu_hid_touch_send(&down));
            down.points[0].x += 512;
        }
        stopPrimary();
        if (host.is("primary-before-bind") || pointer) bind(event);
        if (host.is("primary-deferred")) host.device[1]->inactive = false;
        REQUIRE(!dagu_hid_ready());
        REQUIRE(dagu_hid_button_send(0) == kIOReturnNotReady);
        REQUIRE(dagu_hid_touch_send(&down) == kIOReturnNotReady);
        HxTouchFrame bad = down;
        bad.count = 0;
        REQUIRE(dagu_hid_touch_send(&bad) == kIOReturnNotReady);
        REQUIRE(host.reportCount == (pointer ? 2u : prior ? 1u : 0u));
        if (host.is("primary-lift-retry")) {
            host.nextReportFailure = 2;
            REQUIRE(dagu_hid_touch_release_all() == kIOReturnError);
            report(1, 2, 62, 3, 2, kIOReturnError);
        }
        if (host.is("primary-empty")) REQUIRE(!dagu_hid_touch_send(&up));
        REQUIRE(!dagu_hid_touch_release_all());
        REQUIRE(!dagu_hid_touch_release_all());
        REQUIRE(!dagu_hid_touch_send(&up));
        if (prior && !pointer) {
            REQUIRE(host.reportCount == (host.is("primary-lift-retry") ? 3u : 2u));
            const auto &d = report(0, 2, 62, 3, 3);
            const auto &u = report(host.reportCount-1, 2, 62, 3, 2);
            REQUIRE(!memcmp(d.bytes+2, u.bytes+2, 5));
        } else REQUIRE(host.reportCount == (pointer ? 2u : 0u));
        host.device[1]->inactive = true;
        return;
    }
    if (host.is("same-id")) {
        bind(event);
        REQUIRE(!dagu_hid_touch_send(&down));
        bind(event);
        REQUIRE(!dagu_hid_touch_send(&down));
        down.points[0].x += 600;
        REQUIRE(!dagu_hid_touch_send(&down));
        REQUIRE(!dagu_hid_touch_send(&up));
        REQUIRE(!dagu_hid_touch_send(&up));
        REQUIRE(host.reportCount == 4);
        for (unsigned i = 0; i < 4; ++i) {
            const auto &r = report(i, 2, 62, 3, i < 3 ? 3 : 2);
            REQUIRE(r.bytes[2] == 1 && r.bytes[61] == 1);
        }
        return;
    }
    if (host.is("sync") || host.is("reentrant")) {
        REQUIRE(event.propertyCount == 3 && event.integrated && event.builtIn);
        REQUIRE(!strcmp(event.uuid, host.device[2]->uuid));
        screenClick(10);
        return;
    }
    if (host.is("async")) {
        IOService other, sibling, child, wrong, zero, sleeping, dying;
        other.parent = resource;
        sibling.parent = host.device[1];
        child.parent = host.device[2];
        wrong.parent = &child;
        zero.parent = &child;
        sleeping.parent = &child;
        dying.parent = &child;
        other.id = 100;
        sibling.id = 101;
        wrong.id = 102;
        sleeping.id = 103;
        dying.id = 104;
        sleeping.inactive = true;
        for (auto *ignored : {&other, &sibling, &zero, &sleeping}) {
            signalEvent(gIOPublishNotification, ignored);
            REQUIRE(!ignored->propertyCount);
        }
        for (auto *key : {"Built-In", "DisplayIntegrated", "displayUUID"}) {
            wrong.failProperty = key;
            signalEvent(gIOPublishNotification, &wrong);
            pointerClick();
        }
        host.inactivateOnUUID = &dying;
        signalEvent(gIOPublishNotification, &dying);
        pointerClick();
        host.inactivateOnUUID = nullptr;
        event.parent = &child;
        const unsigned start = host.reportCount;
        REQUIRE(!dagu_hid_touch_send(&down));
        bind(event);
        bind(event);
        REQUIRE(!dagu_hid_touch_send(&down));
        REQUIRE(!dagu_hid_touch_send(&up));
        REQUIRE(host.reportCount == start+3);
        report(start, 1, 6, 3, 0);
        report(start+1, 1, 6, 3, 1);
        report(start+2, 1, 6, 3, 0);
        signalEvent(gIOTerminatedNotification, &sibling);
        screenClick(2);
        return;
    }
    if (host.is("stale")) {
        IOService replacement;
        replacement.parent = host.device[2];
        replacement.id = 202;
        bind(event);
        down = sample(7);
        REQUIRE(!dagu_hid_touch_send(&down));
        signalEvent(gIOTerminatedNotification, &event);
        REQUIRE(!dagu_hid_touch_send(&down));
        bind(replacement);
        signalEvent(gIOTerminatedNotification, &event);
        REQUIRE(!dagu_hid_touch_send(&down));
        REQUIRE(!dagu_hid_touch_send(&up));
        REQUIRE(host.reportCount == 1);
        report(0, 2, 62, 3, 3);
        screenClick(2);
        REQUIRE(host.reports[1].bytes[61] == 2);
        gateService = &replacement;
        host.beforeGate = staleGate;
        REQUIRE(dagu_hid_touch_send(&down) == kIOReturnNotReady);
        REQUIRE(!dagu_hid_touch_send(&down));
        REQUIRE(!dagu_hid_touch_send(&up));
        REQUIRE(host.reportCount == 3);
        pointerClick();
        return;
    }
    if (host.is("failed-press")) {
        host.nextReportFailure = 2;
        REQUIRE(dagu_hid_touch_send(&down) == kIOReturnError);
        bind(event);
        REQUIRE(!dagu_hid_touch_send(&up));
        REQUIRE(host.reportCount == 2 && dagu_hid_touch_report_errors() == 1);
        report(0, 1, 6, 3, 0);
        report(1, 1, 6, 3, 1, kIOReturnError);
        screenClick();
        return;
    }
    if (host.is("failed-lift-rematch")) {
        DaguTouchRelease release;
        IOService replacement;
        replacement.parent = host.device[2];
        replacement.id = 202;
        bind(event);
        down = sample(4);
        REQUIRE(!dagu_hid_touch_send(&down));
        release.submitted(down, true, 0);
        host.nextReportFailure = 2;
        REQUIRE(dagu_hid_touch_send(&up) == kIOReturnError);
        release.submitted(up, false, 200);
        REQUIRE(release.pending());
        bind(replacement);
        signalEvent(gIOTerminatedNotification, &event);
        release.service(208, dagu_hid_touch_release_all);
        REQUIRE(!release.armed() && host.reportCount == 2);
        report(0, 2, 62, 3, 3);
        report(1, 2, 62, 3, 2, kIOReturnError);
        screenClick();
        return;
    }
    if (host.is("retry")) {
        DaguTouchRelease release;
        REQUIRE(!dagu_hid_touch_send(&down));
        release.submitted(down, true, 0);
        host.nextReportFailure = host.reportCount+1;
        REQUIRE(dagu_hid_touch_send(&up) == kIOReturnError);
        release.submitted(up, false, 100);
        REQUIRE(release.pending());
        bind(event);
        release.service(107, dagu_hid_touch_release_all);
        REQUIRE(host.reportCount == 3);
        release.service(108, dagu_hid_touch_release_all);
        REQUIRE(!release.armed() && host.reportCount == 4);
        const auto &failed = report(2, 1, 6, 3, 0, kIOReturnError);
        const auto &retry = report(3, 1, 6, 3, 0);
        REQUIRE(!memcmp(failed.bytes, retry.bytes, 6));

        down = sample(3);
        REQUIRE(!dagu_hid_touch_send(&down));
        release.submitted(down, true, 0);
        host.nextReportFailure = host.reportCount+1;
        REQUIRE(dagu_hid_touch_send(&up) == kIOReturnError);
        release.submitted(up, false, 200);
        host.failBuffer = true;
        release.service(208, dagu_hid_touch_release_all);
        REQUIRE(release.pending() && host.reportCount == 6);
        release.service(216, dagu_hid_touch_release_all);
        REQUIRE(!release.armed() && host.reportCount == 7);
        const auto &failedScreen = report(5, 2, 62, 3, 2, kIOReturnError);
        const auto &retryScreen = report(6, 2, 62, 3, 2);
        REQUIRE(!memcmp(failedScreen.bytes, retryScreen.bytes, 62));
        REQUIRE(dagu_hid_touch_report_errors() == 3);
        REQUIRE(!dagu_hid_touch_release_all() && host.reportCount == 7);
        return;
    }
    if (host.is("keys")) {
        bind(event);
        REQUIRE(!dagu_hid_touch_send(&down));
        DaguMacButtons keys;
        keys.sample(DAGU_BTN_VOLUME_UP, dagu_hid_button_send);
        keys.sample(0, dagu_hid_button_send);
        report(1, 1, 2, 2, DAGU_BTN_VOLUME_UP);
        report(2, 1, 2, 2, 0);
        keys.sample(DAGU_BTN_VOLUME_UP | DAGU_BTN_VOLUME_DOWN, dagu_hid_button_send);
        for (unsigned i = 0; i < 16; ++i) keys.sample(0, dagu_hid_button_send);
        const auto &shortcut = report(3, 1, 9, 1, 0x0c);
        REQUIRE(shortcut.bytes[3] == 0x3e);
        host.nextReportFailure = 5;
        for (unsigned i = 0; i < 11; ++i) keys.sample(0, dagu_hid_button_send);
        report(4, 1, 9, 1, 0, kIOReturnError);
        const auto &released = report(5, 1, 9, 1, 0);
        for (unsigned i = 1; i < 9; ++i) REQUIRE(!released.bytes[i]);
        REQUIRE(dagu_hid_button_send(0x400) == kIOReturnBadArgument);
        REQUIRE(!dagu_hid_touch_send(&up) && host.reportCount == 7);
        report(6, 2, 62, 3, 2);
        return;
    }
    if (host.is("invalid")) {
        bind(event);
        HxTouchFrame duplicate = sample(2);
        duplicate.points[1].id = 1;
        REQUIRE(!dagu_hid_touch_send(&down));
        host.nextReportFailure = 2;
        REQUIRE(dagu_hid_touch_send(&duplicate) == kIOReturnError);
        REQUIRE(!dagu_hid_touch_send(&down));
        REQUIRE(!dagu_hid_touch_send(&down));
        REQUIRE(!dagu_hid_touch_send(&up));
        REQUIRE(host.reportCount == 3);
        report(1, 2, 62, 3, 2, kIOReturnError);
        report(2, 2, 62, 3, 2);
        screenClick();
        return;
    }
    if (host.is("scroll")) {
        REQUIRE(!dagu_hid_touch_send(&down));
        bind(event);
        REQUIRE(!dagu_hid_touch_release_all() && host.reportCount == 1);
        report(0, 1, 6, 3, 0);
        screenClick();
        return;
    }
    if (host.is("stop")) {
        bind(event);
        host.device[2]->stop(resource);
        REQUIRE(!host.notify[0] && !host.notify[1] && !host.matches);
        REQUIRE(host.loops == 2 && host.removals[0] == 1 && host.removals[1] == 1);
        pointerClick();
        return;
    }
    REQUIRE(host.is("zero-seed") || host.is("short-seed") || host.is("type-seed") || host.is("no-chosen"));
    REQUIRE(!strcmp(host.device[2]->uuid, "2FF8CF9B-F12E-5990-8E08-C41910E3203D"));
    bind(event);
    screenClick();
}

static void scenario()
{
    IOService provider, event;
    resource = &provider;
    host.syncEvent = &event;
    event.id = 201;
    host.beforeStart = unpublished;
    const bool failMain = !strncmp(host.scenario, "main:", 5);
    const bool failScreen = !strncmp(host.scenario, "screen:", 7);
    if (failMain || failScreen) {
        host.failure = strchr(host.scenario, ':')+1;
        host.failIndex = failMain ? 1 : 2;
    }
    host.synchronous = host.is("sync") || host.is("reentrant") || host.fail("late");
    if (host.fail("no-base")) host.console.v_baseAddr = 0;
    if (host.fail("misaligned")) host.console.v_baseAddr += 2;
    if (host.fail("rotated")) host.console.v_rotate = 1;
    if (host.fail("stride")) host.console.v_rowBytes = 6399;
    if (host.fail("geometry")) host.console.v_width = 2560;
    if (host.fail("offset")) host.console.v_offset = 4;
    if (host.fail("capacity-short")) host.console.v_length = 16383999;
    if (host.is("cap-exact")) host.console.v_length = 16384000;
    if (host.is("cap-extra")) host.console.v_length = 16388096;
    if (host.fail("capacity-padded-short") || host.is("cap-padded")) {
        host.console.v_rowBytes = 8192;
        host.console.v_length = host.is("cap-padded") ? 20971520u : 16384000u;
    }
    if (host.is("unsupported")) host.direct = 2;
    if (host.is("scroll")) host.scroll = 1;
    const bool single = host.is("default") || host.is("unsupported") || failScreen;
    if (!host.is("reentrant")) unpublished();
    if (host.is("null-then-valid")) {
        REQUIRE(!dagu_hid_input_start(nullptr));
        REQUIRE(!host.allocations);
    }
    const bool started = dagu_hid_input_start(host.fail("null") ? nullptr : &provider);
    if (host.is("null-then-valid")) {
        REQUIRE(started);
    }
    REQUIRE(started != failMain);
    REQUIRE(!host.descriptors && !host.reportCount);
    if (host.fail("null")) {
        REQUIRE(!host.allocations);
    } else if (host.fail("no-base") || host.fail("misaligned") || host.fail("rotated") ||
               host.fail("stride") || host.fail("geometry") || host.fail("offset") ||
               host.fail("capacity-short") || host.fail("capacity-padded-short")) {
        REQUIRE(host.consoleReads == 1 && !host.triggered);
    } else {
        REQUIRE(host.triggered == (failScreen || failMain ? 1u : 0u));
    }
    if (!started) {
        unpublished();
        REQUIRE(!host.device[1] && !host.loops && !host.attachments && !host.registrations[1]);
        REQUIRE(!host.notify[0] && !host.notify[1] && !host.matches);
        return;
    }
    REQUIRE(dagu_hid_ready() && dagu_hid_device() == host.device[1]);
    REQUIRE(dagu_hid_touch_send(nullptr) == kIOReturnNotReady);
    REQUIRE(dagu_hid_input_start(&provider));
    REQUIRE(host.registrations[1] == 1 && host.registrations[2] == !single);
    REQUIRE(host.attachments == (single ? 1u : 2u) && host.loops == host.attachments);
    REQUIRE(host.allocations == (single && !failScreen ? 1u : 2u));
    if (single) {
        REQUIRE(!host.device[2] && !host.notify[0] && !host.notify[1] && !host.matches);
        bool hadPair = failScreen && (host.fail("base") || host.fail("descriptor") || host.fail("late"));
        REQUIRE(host.removals[0] == (hadPair || host.fail("publish")));
        REQUIRE(host.removals[1] == hadPair);
        pointerClick();
        REQUIRE(!dagu_hid_button_send(DAGU_BTN_POWER));
        report(3, 1, 2, 2, DAGU_BTN_POWER);
        REQUIRE(!dagu_hid_button_send(0));
        report(4, 1, 2, 2, 0);
    } else {
        REQUIRE(host.notify[0] && host.notify[1] && host.matches == 1);
        REQUIRE(host.consoleReads == 1);
        event.parent = host.device[2];
        if (!host.is("null-then-valid")) behaviors(event);
    }
    REQUIRE(!host.descriptors && !host.gate && !host.beforeGate);
    // The provider retains the two devices for the boot. At the end of each
    // isolated process, model their teardown without calling back into the TU.
    for (unsigned i = 2; i; --i) {
        auto *device = host.device[i];
        if (!device) continue;
        if (!device->isInactive()) device->stop(&provider);
        device->detach(&provider);
        device->release();
        REQUIRE(!host.device[i]);
    }
    REQUIRE(!host.notify[0] && !host.notify[1] && !host.matches);
    REQUIRE(!host.attachments && !host.loops);
    REQUIRE(host.removals[0] <= 1 && host.removals[1] <= 1);
    if (!single) REQUIRE(host.removals[0] == 1 && host.removals[1] == 1);
}

int main(int argc, char **argv)
{
    REQUIRE(argc == 2);
    host.scenario = argv[1];
    scenario();
    REQUIRE(host.objects == 0);
    printf("%u\n", host.checks);
    return 0;
}
