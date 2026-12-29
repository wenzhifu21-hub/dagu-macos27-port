// SPDX-License-Identifier: BSD-2-Clause-Patent
// Link against DaguHidInput.cpp as a separate, unmodified translation unit.
#include "hid_model.h"
#include "DaguHidInput.h"
#include "DaguMacButtons.h"
#include "DaguTouchRelease.h"
#include "DaguMacPen.h"
#include <initializer_list>

Host host;
void coverScenario();
static IOService *gateService = nullptr;
static IOService *resource = nullptr;
static constexpr UINT8 penDown[11] = {5, 3, 1, 1, 0, 1, 0, 1, 0, 0, 0};
static constexpr UINT8 penUp[11] = {5, 0, 1, 1, 0, 1, 0, 0, 0, 0, 0};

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
    REQUIRE(!dagu_hid_pen_service());
    REQUIRE(dagu_hid_pen_send(301, penDown, sizeof penDown) != 0);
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
        REQUIRE(!host.notify[2][0] && !host.notify[2][1] && !host.matches);
        REQUIRE(host.loops == 2 && host.removals[2][0] == 1 && host.removals[2][1] == 1);
        pointerClick();
        return;
    }
    REQUIRE(host.is("zero-seed") || host.is("short-seed") || host.is("type-seed") || host.is("no-chosen"));
    REQUIRE(!strcmp(host.device[2]->uuid, "2FF8CF9B-F12E-5990-8E08-C41910E3203D"));
    bind(event);
    screenClick();
}

static void bindPen(IOService &stylus)
{
    const unsigned before = stylus.propertyCount;
    signalEvent(gIOPublishNotification, &stylus);
    REQUIRE(stylus.propertyCount == before + 3 && stylus.integrated && stylus.builtIn);
    REQUIRE(!strcmp(stylus.uuid, host.device[3]->uuid));
    REQUIRE(dagu_hid_pen_service() == stylus.id);
}

static void penReport(UINT64 service, const UINT8 (&bytes)[11], IOReturn result = 0)
{
    const unsigned start = host.reportCount;
    REQUIRE(dagu_hid_pen_send(service, bytes, sizeof bytes) == result);
    REQUIRE(host.reportCount == start + 1);
    const auto &actual = report(start, 3, sizeof bytes, 5, bytes[1], result);
    REQUIRE(!memcmp(actual.bytes, bytes, sizeof bytes));
}

static void penBehaviors(IOService &event, IOService &stylus)
{
    IOService replacement;
    replacement.parent = host.device[3];
    replacement.id = stylus.id + (1ull << 32);
    const bool screen = host.device[2] != nullptr;
    if (screen) REQUIRE(!strcmp(host.device[2]->uuid, host.device[3]->uuid));
    if (host.synchronous) {
        REQUIRE(stylus.propertyCount == 3 && dagu_hid_pen_service() == stylus.id);
        if (screen) REQUIRE(event.propertyCount == 3);
    } else {
        REQUIRE(!dagu_hid_pen_service());
        REQUIRE(dagu_hid_pen_send(stylus.id, penDown, sizeof penDown) != 0);
        if (screen) {
            bind(event);
            REQUIRE(event.propertyCount == 3 && !dagu_hid_pen_service());
        }
        if (host.is("pen-ownership")) {
            IOService peer, child, wrong, dying;
            peer.parent = host.device[1];
            peer.id = 401;
            signalEvent(gIOPublishNotification, &peer);
            REQUIRE(!peer.propertyCount && !dagu_hid_pen_service());
            child.parent = host.device[3];
            wrong.parent = &child;
            wrong.id = 402;
            for (auto *key : {"Built-In", "DisplayIntegrated", "displayUUID"}) {
                wrong.failProperty = key;
                signalEvent(gIOPublishNotification, &wrong);
                REQUIRE(!dagu_hid_pen_service());
            }
            dying.id = 403;
            dying.parent = &child;
            host.inactivateOnUUID = &dying;
            signalEvent(gIOPublishNotification, &dying);
            host.inactivateOnUUID = nullptr;
            REQUIRE(!dagu_hid_pen_service());
            stylus.parent = &child;
            bindPen(stylus);
            signalEvent(gIOTerminatedNotification, &peer);
            bind(event);
            REQUIRE(dagu_hid_pen_service() == stylus.id);
            penReport(stylus.id, penDown);
            screenClick(2);
            penReport(stylus.id, penUp);
            return;
        }
        bindPen(stylus);
    }
    REQUIRE(!host.reportCount);
    REQUIRE(dagu_hid_pen_send(0, penDown, sizeof penDown) != 0);
    REQUIRE(dagu_hid_pen_send(event.id, penDown, sizeof penDown) != 0);
    REQUIRE(!host.reportCount);
    if (host.is("pen-invalid")) {
        REQUIRE(dagu_hid_pen_send(stylus.id, nullptr, 11) == kIOReturnBadArgument);
        UINT8 invalid[12] = {};
        memcpy(invalid, penDown, sizeof penDown);
        for (UINT32 length : {0u, 1u, 10u, 12u})
            REQUIRE(dagu_hid_pen_send(stylus.id, invalid, length) == kIOReturnBadArgument);
        struct Change { UINT8 field, value; };
        constexpr Change changes[] = {{0,3}, {1,1}, {1,2}, {1,0x13}, {2,0}, {2,2},
                                      {4,128}, {6,128}, {8,16}, {9,61}, {10,195}};
        for (auto change : changes) {
            memcpy(invalid, penDown, sizeof penDown);
            invalid[change.field] = change.value;
            REQUIRE(dagu_hid_pen_send(stylus.id, invalid, 11) == kIOReturnBadArgument);
        }
        for (unsigned i = 7; i < 11; ++i) {
            memcpy(invalid, penUp, sizeof penUp);
            invalid[i] = 1;
            REQUIRE(dagu_hid_pen_send(stylus.id, invalid, 11) == kIOReturnBadArgument);
        }
        REQUIRE(!host.reportCount);
        UINT8 pressed[] = {5,3,1,255,127,255,127,255,15,196,60};
        for (unsigned flags : {3u, 7u, 11u, 15u}) {
            pressed[1] = (UINT8)flags;
            penReport(stylus.id, pressed);
        }
        penReport(stylus.id, penUp);
        return;
    }
    if (host.is("pen-rebind") || host.is("pen-gate-rebind")) {
        penReport(stylus.id, penDown);
        if (host.is("pen-gate-rebind")) {
            gateService = &stylus;
            host.beforeGate = staleGate;
            REQUIRE(dagu_hid_pen_send(stylus.id, penUp, sizeof penUp) != 0);
            REQUIRE(!host.beforeGate && !dagu_hid_pen_service());
        }
        bindPen(replacement);
        signalEvent(gIOTerminatedNotification, &stylus);
        REQUIRE(dagu_hid_pen_service() == replacement.id);
        REQUIRE(dagu_hid_pen_send(stylus.id, penUp, sizeof penUp) != 0);
        REQUIRE(host.reportCount == 1);
        penReport(replacement.id, penDown);
        penReport(replacement.id, penUp);
        signalEvent(gIOTerminatedNotification, &replacement);
        REQUIRE(!dagu_hid_pen_service());
        screenClick();
        return;
    }
    if (host.is("pen-gate-press")) {
        host.beforeGate = stopPrimary;
        REQUIRE(dagu_hid_pen_send(stylus.id, penDown, sizeof penDown) == kIOReturnNotReady);
        REQUIRE(!host.beforeGate && !dagu_hid_pen_service() && !host.reportCount);
        return;
    }
    if (host.is("pen-stream") || host.is("pen-stop-with-retry") || host.is("pen-stop-detached")) {
        DaguPenStream stream;
        HxPenSample contact = {HX_PEN_CONTACT, 100, 200, 155, -3, 1, 2};
        HxPenSample hover = contact;
        hover.state = HX_PEN_HOVER;
        auto samplePen = [&](UINT64 now, const HxPenSample &pen) {
            stream.sample(now, dagu_hid_pen_service(), pen, dagu_hid_pen_send);
        };
        samplePen(100, contact);
        samplePen(101, contact);
        REQUIRE(host.reportCount == 1);
        report(0, 3, 11, 5, 11);
        if (!host.is("pen-stream")) {
            auto service = [&](UINT64 now) {
                stream.serviceLifts(now, dagu_hid_pen_service(), dagu_hid_pen_attached, dagu_hid_pen_send);
            };
            REQUIRE(dagu_hid_pen_attached(stylus.id));
            REQUIRE(!dagu_hid_pen_attached(replacement.id));
            if (host.is("pen-stop-detached")) {
                host.device[3]->stop(resource);
                REQUIRE(!dagu_hid_pen_attached(stylus.id));
                service(102);
                REQUIRE(host.reportCount == 1 && !stream.active() && !stream.pending());
                return;
            }
            stopPrimary();
            REQUIRE(!dagu_hid_pen_service() && dagu_hid_pen_attached(stylus.id));
            host.nextReportFailure = 2;
            service(102);
            REQUIRE(host.reportCount == 2 && stream.pending());
            service(109);
            REQUIRE(host.reportCount == 2 && stream.pending());
            service(110);
            REQUIRE(host.reportCount == 3 && !stream.active() && !stream.pending());
            report(1, 3, 11, 5, 0, kIOReturnError);
            report(2, 3, 11, 5, 0);
            service(118);
            REQUIRE(host.reportCount == 3);
            return;
        }
        host.nextReportFailure = 2;
        samplePen(110, hover);
        REQUIRE(stream.pending());
        report(1, 3, 11, 5, 0, kIOReturnError);
        bindPen(replacement);
        stream.tick(118, dagu_hid_pen_service(), dagu_hid_pen_send);
        REQUIRE(!stream.active() && !stream.pending() && host.reportCount == 2);
        samplePen(120, contact);
        REQUIRE(host.reportCount == 3);
        bindPen(stylus);
        samplePen(125, contact);
        REQUIRE(host.reportCount == 3);
        samplePen(130, hover);
        samplePen(140, contact);
        samplePen(150, hover);
        REQUIRE(host.reportCount == 5);
        report(3, 3, 11, 5, 11);
        report(4, 3, 11, 5, 0);
        return;
    }
    penReport(stylus.id, penDown);
    if (host.is("pen-retry")) {
        host.failBuffer = true;
        REQUIRE(dagu_hid_pen_send(stylus.id, penUp, sizeof penUp) == kIOReturnNoMemory);
        REQUIRE(!host.failBuffer && host.reportCount == 1 && !host.descriptors);
        host.nextReportFailure = 2;
        penReport(stylus.id, penUp, kIOReturnError);
        penReport(stylus.id, penUp);
        return;
    }
    if (host.is("pen-gate-lift") || host.is("pen-primary-stop")) {
        if (host.is("pen-gate-lift")) host.beforeGate = stopPrimary;
        else stopPrimary();
        penReport(stylus.id, penUp);
        REQUIRE(!dagu_hid_pen_service());
        REQUIRE(dagu_hid_pen_send(stylus.id, penDown, sizeof penDown) == kIOReturnNotReady);
        REQUIRE(host.reportCount == 2);
        return;
    }
    if (host.is("pen-device-stop")) {
        host.device[3]->stop(resource);
        REQUIRE(!dagu_hid_pen_service() && host.matches == 1);
        REQUIRE(dagu_hid_pen_send(stylus.id, penUp, sizeof penUp) != 0);
        REQUIRE(host.reportCount == 1);
        screenClick(3);
        return;
    }
    if (host.is("pen-screen-stop")) {
        host.device[2]->stop(resource);
        REQUIRE(dagu_hid_pen_service() == stylus.id && host.matches == 1);
    }
    REQUIRE(!dagu_hid_button_send(DAGU_BTN_VOLUME_DOWN));
    REQUIRE(!dagu_hid_button_send(0));
    report(1, 1, 2, 2, DAGU_BTN_VOLUME_DOWN);
    report(2, 1, 2, 2, 0);
    if (screen && !host.is("pen-screen-stop")) screenClick(2);
    else pointerClick();
    REQUIRE(dagu_hid_pen_service() == stylus.id);
    penReport(stylus.id, penUp);
}

static void scenario()
{
    IOService provider, event, stylus;
    resource = &provider;
    host.syncEvent[2] = &event;
    host.syncEvent[3] = &stylus;
    event.id = 201;
    stylus.id = 0x100000000ull + event.id; // same low bits, distinct registry entry
    host.beforeStart = unpublished;
    const bool failMain = !strncmp(host.scenario, "main:", 5);
    const bool dual = !strncmp(host.scenario, "dual-", 5);
    const char *scope = host.scenario + (dual ? 5 : 0);
    const bool failScreen = !strncmp(scope, "screen:", 7);
    const bool failPen = !strncmp(scope, "pen:", 4);
    if (dual || failPen || !strncmp(host.scenario, "pen-", 4)) host.pen = 1;
    if ((failPen && !dual) || host.is("pen-only")) host.direct = 0;
    if (failMain || failScreen || failPen) {
        host.failure = strchr(host.scenario, ':')+1;
        host.failIndex = failMain ? 1 : failScreen ? 2 : 3;
    }
    host.synchronous = host.is("sync") || host.is("pen-sync") || host.is("reentrant") || host.fail("late");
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
    if (host.is("unsupported")) host.direct = host.pen = 2;
    if (host.is("scroll")) host.scroll = 1;
    const bool direct = !host.is("default") && host.direct == 1;
    const bool screen = direct && !failScreen;
    const bool pen = host.pen == 1 && !failPen;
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
        REQUIRE(host.triggered == (failScreen || failMain || failPen ? 1u : 0u));
    }
    if (!started) {
        unpublished();
        REQUIRE(!host.device[1] && !host.loops && !host.attachments && !host.registrations[1]);
        REQUIRE(!host.notify[2][0] && !host.notify[2][1] && !host.matches);
        return;
    }
    REQUIRE(dagu_hid_ready() && dagu_hid_device() == host.device[1]);
    REQUIRE(dagu_hid_touch_send(nullptr) == kIOReturnNotReady);
    REQUIRE(dagu_hid_input_start(&provider));
    REQUIRE(host.registrations[1] == 1);
    REQUIRE(host.attachments == 1u + screen + pen && host.loops == host.attachments);
    REQUIRE(host.allocations == 1u + direct + (host.pen == 1));
    REQUIRE(host.matches == 0u + screen + pen);
    for (unsigned role : {2u, 3u}) {
        const bool active = role == 2 ? screen : pen;
        REQUIRE(host.registrations[role] == active);
        REQUIRE((host.device[role] != nullptr) == active);
        REQUIRE((host.notify[role][0] != nullptr) == active);
        REQUIRE((host.notify[role][1] != nullptr) == active);
        const bool failed = role == host.failIndex;
        const bool hadPair = failed && (host.fail("base") || host.fail("descriptor") || host.fail("late"));
        REQUIRE(host.removals[role][0] == (hadPair || (failed && host.fail("publish"))));
        REQUIRE(host.removals[role][1] == hadPair);
    }
    if (!pen) {
        REQUIRE(!dagu_hid_pen_service());
        REQUIRE(dagu_hid_pen_send(stylus.id, penDown, sizeof penDown) != 0);
        REQUIRE(!host.reportCount);
    }
    if (screen) event.parent = host.device[2];
    if (pen) {
        stylus.parent = host.device[3];
        penBehaviors(event, stylus);
    } else if (!screen) {
        pointerClick();
        REQUIRE(!dagu_hid_button_send(DAGU_BTN_POWER));
        report(3, 1, 2, 2, DAGU_BTN_POWER);
        REQUIRE(!dagu_hid_button_send(0));
        report(4, 1, 2, 2, 0);
    } else {
        if (failPen) {
            bind(event);
            screenClick(2);
        } else {
            REQUIRE(host.consoleReads == 1);
            if (!host.is("null-then-valid")) behaviors(event);
        }
    }
    REQUIRE(!host.descriptors && !host.gate && !host.beforeGate);
    // The provider retains the devices for the boot. At the end of each
    // isolated process, model their teardown without calling back into the TU.
    for (unsigned i = 3; i; --i) {
        auto *device = host.device[i];
        if (!device) continue;
        if (!device->isInactive()) device->stop(&provider);
        device->detach(&provider);
        device->release();
        REQUIRE(!host.device[i]);
    }
    REQUIRE(!host.matches && !host.attachments && !host.loops);
    for (unsigned role : {2u, 3u}) {
        REQUIRE(!host.notify[role][0] && !host.notify[role][1]);
        REQUIRE(host.removals[role][0] <= 1 && host.removals[role][1] <= 1);
        if (host.registrations[role])
            REQUIRE(host.removals[role][0] == 1 && host.removals[role][1] == 1);
    }
}

int main(int argc, char **argv)
{
    REQUIRE(argc == 2);
    host.scenario = argv[1];
    if (!strncmp(argv[1], "cover-", 6)) coverScenario();
    else scenario();
    REQUIRE(host.objects == 0);
    printf("%u\n", host.checks);
    return 0;
}
