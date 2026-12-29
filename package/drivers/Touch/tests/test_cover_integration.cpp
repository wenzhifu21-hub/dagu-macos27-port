// SPDX-License-Identifier: BSD-2-Clause-Patent
// Synthetic input only. Link the production IOHIDDevice translation unit.
#include "hid_model.h"
#include "DaguHidInput.h"
#include "cover/Nanosic803Session.h"

namespace {
using Result = N803ReadResult;
constexpr Result skip = Result::Skipped, ok = Result::Accepted;
UINT8 packet[N803_PACKET_BYTES];
UINT32 reads;
INT32 busError;
void (*duringRead)();
IOService *oldKeys, *nextKeys;
N803HidSession *inside;

void rematch()
{
    signalEvent(gIOTerminatedNotification, oldKeys);
    signalEvent(gIOPublishNotification, nextKeys);
}

void nested()
{
    REQUIRE(inside->service(nullptr, nullptr, {}, 0) == skip);
    REQUIRE(!inside->closed());
}

void sample(bool down, UINT32 pointing)
{
    memset(packet, 0, sizeof packet);
    packet[0] = 0x57;
    packet[2] = 0x4a;
    packet[3] = 5;
    packet[12] = 6;
    if (down) {
        packet[6] = 4;
        packet[13] = 0xe9;
    }
    if (pointing == N803_MOUSE) {
        packet[17] = 2;
        if (down) packet[18] = 1, packet[19] = 5;
    } else if (pointing == N803_PAD) {
        packet[17] = 0x19;
        if (down) {
            packet[19] = 7;
            packet[20] = 11;
            packet[21] = 99;
            packet[23] = 12;
            packet[37] = 1;
        }
    }
}

void feature(IOHIDDevice *pad)
{
    IOBufferMemoryDescriptor buffer;
    IOHIDCompletion completion;
    const auto type = kIOHIDReportTypeFeature;
    memset(buffer.bytes, 0x55, sizeof buffer.bytes);
    buffer.length = 1;
    REQUIRE(pad->getReport(nullptr, type, 0x19) == kIOReturnBadArgument);
    REQUIRE(pad->getReport(&buffer, type, 0x19) == kIOReturnBadArgument);
    REQUIRE(buffer.bytes[0] == 0x55);
    buffer.length = 21;
    REQUIRE(pad->getReport(&buffer, type, 0x119, 1, &completion) == 0);
    REQUIRE(buffer.length == 2 && buffer.bytes[0] == 0x19 && buffer.bytes[1] == 3);
    for (UINT32 i = 2; i < sizeof buffer.bytes; ++i) REQUIRE(buffer.bytes[i] == 0x55);
    REQUIRE(!pad->getReport(&buffer, type, 0x19));
    host.shortWrite = true;
    REQUIRE(pad->getReport(&buffer, type, 0x19) == kIOReturnError);
    host.shortWrite = false;
    buffer.length = 21;
    host.keepLength = true;
    REQUIRE(pad->getReport(&buffer, type, 0x19) == kIOReturnError);
    host.keepLength = false;
    IOMemoryDescriptor other;
    other.length = 3;
    REQUIRE(pad->getReport(&other, type, 0x19) == kIOReturnBadArgument);
    other.length = 2;
    REQUIRE(!pad->getReport(&other, type, 0x19));
    REQUIRE(other.bytes[1] == 3 && !host.baseGetReports);
    REQUIRE(pad->getReport(&buffer, type, 0x18) == kIOReturnUnsupported);
    REQUIRE(pad->getReport(&buffer, kIOHIDReportTypeInput, 0x19) == kIOReturnUnsupported);
    REQUIRE(host.device[4]->getReport(&buffer, type, 0x19) == kIOReturnUnsupported);
    REQUIRE(host.baseGetReports == 3 && reads == 0);
}
} // namespace

extern "C" INT32 qcom_i2c_write_read(QcomGeniI2cBus *bus, UINT8 address, const UINT8 *cmd,
                                     UINT32 size, UINT8 *dst, UINT32 count)
{
    REQUIRE(bus && bus->ready && address == 0x4c && size == 1 && cmd && *cmd == address);
    REQUIRE(!host.gate && dst && count == sizeof packet);
    ++reads;
    memcpy(dst, packet, count);
    if (duringRead) duringRead();
    return busError;
}

void coverScenario()
{
    IOService provider, keys, point, other, rival, screen, pen;
    keys.id = 0x100000001ULL;
    point.id = host.is("cover-same-id") ? keys.id : 0x200000001ULL;
    rival.id = 0x300000001ULL;
    oldKeys = &keys;
    nextKeys = &rival;
    host.syncEvent[4] = &keys;
    host.syncEvent[5] = &point;
    host.synchronous = !host.is("cover-unbound");
    if (host.is("cover-coexist")) {
        screen.id = 101;
        pen.id = 102;
        host.syncEvent[2] = &screen;
        host.syncEvent[3] = &pen;
        host.pen = 1;
        REQUIRE(dagu_hid_input_start(&provider));
    }
    host.nextCover = 4;
    N803HidSession session;
    inside = &session;
    QcomGeniI2cBus bus = {};
    bus.ready = 1;
    const UINT32 mode = host.is("cover-mouse") ? N803_MOUSE :
                        host.is("cover-keyboard") ? N803_OFF : N803_PAD;
    N803Link link{1001, mode, true, true};
    UINT64 now = 100;
    auto tick = [&]() { REQUIRE(session.service(&provider, &bus, link, now) == skip); };
    auto receive = [&](bool down) {
        sample(down, mode);
        return session.service(&provider, &bus, link, ++now, session.generation());
    };
    auto close = [&]() {
        now += 10;
        REQUIRE(session.service(nullptr, nullptr, {}, now) == skip);
        REQUIRE(session.closed() && !session.pending() && !host.device[4] && !host.device[5]);
        REQUIRE(!host.notify[4][0] && !host.notify[4][1] && !host.notify[5][0] && !host.notify[5][1]);
    };
    REQUIRE(session.closed() && session.generation());
    if (host.is("cover-disabled")) {
        REQUIRE(session.service(nullptr, &bus, link, now) == skip);
        REQUIRE(session.service(&provider, nullptr, link, now) == skip);
        REQUIRE(receive(true) == skip);
        bus.ready = 0;
        tick();
        bus.ready = 1;
        link.connection = 0;
        tick();
        link.connection = 1001;
        link.pointing = N803_PAD | N803_MOUSE;
        tick();
        link.pointing = N803_PAD;
        link.awake = false;
        tick();
        link.awake = true;
        link.ordinaryInputAllowed = false;
        tick();
        REQUIRE(session.closed() && !host.allocations && !reads);
        return;
    }
    const char *fail = strchr(host.scenario, ':');
    if (fail) {
        host.failIndex = !strncmp(host.scenario, "cover-keys:", 11) ? 4 : 5;
        host.failure = fail+1;
        tick();
        REQUIRE(host.triggered == 1 && !reads && !host.device[5]);
        if (host.failIndex == 4) {
            REQUIRE(session.closed() && !host.device[4]);
        } else {
            REQUIRE(host.device[4] && !session.closed());
            REQUIRE(receive(false) == ok && receive(true) == ok && host.reportCount == 2);
        }
        close();
        REQUIRE(!host.matches && !host.loops && !host.attachments);
        return;
    }
    tick();
    REQUIRE(!session.closed() && !reads && host.device[4] && !!host.device[5] == !!mode);
    REQUIRE(!keys.integrated && !point.integrated && !host.consoleReads == !host.is("cover-coexist"));
    rival.parent = host.device[4];
    for (unsigned role = 4; role <= (mode ? 5u : 4u); ++role) {
        OSString *product = host.device[role]->newProductString();
        REQUIRE(product && strstr(product->value, "Nanosic 803"));
        product->release();
    }
    if (host.is("cover-pad-feature")) feature(host.device[5]);
    if (host.is("cover-unbound")) {
        REQUIRE(receive(false) == skip && !reads);
        other.id = 44;
        other.parent = &provider;
        signalEvent(gIOPublishNotification, &other);
        REQUIRE(receive(true) == skip && !reads);
        keys.parent = host.device[4];
        point.parent = host.device[5];
        signalEvent(gIOPublishNotification, &keys);
        signalEvent(gIOPublishNotification, &point);
        REQUIRE(receive(true) == skip && !reads);
    }
    if (host.is("cover-nested")) duringRead = nested;
    REQUIRE(receive(true) == ok && !host.reportCount);
    REQUIRE(receive(false) == ok && !host.reportCount);
    if (host.is("cover-gate-rebind") || host.is("cover-buffer")) {
        if (host.is("cover-gate-rebind")) host.beforeGate = rematch;
        else host.failBuffer = true;
        REQUIRE(receive(true) == Result::Rejected && session.pending());
        REQUIRE(host.reports[0].index != 4 || host.reports[0].bytes[0] != 5);
        now += 8;
        tick();
        REQUIRE(!session.pending());
        if (host.is("cover-gate-rebind")) REQUIRE(host.reportCount == 1 && host.reports[0].index == 5);
        close();
        return;
    }
    REQUIRE(receive(true) == ok);
    const unsigned delivered = mode && !host.is("cover-same-id") ? 3 : 2;
    REQUIRE(host.reportCount == delivered);
    REQUIRE(host.reports[0].index == 4 && host.reports[0].bytes[3] == 4);
    REQUIRE(host.reports[1].index == 4 && host.reports[1].bytes[1] == 0xe9);
    if (delivered == 3) {
        REQUIRE(host.reports[2].index == 5);
        REQUIRE(host.reports[2].bytes[0] == (mode == N803_PAD ? 0x19 : 2));
    }
    const UINT64 old = session.generation();
    if (host.is("cover-rebind")) {
        rematch();
        REQUIRE(receive(true) == skip && old != session.generation());
        REQUIRE(receive(true) == ok && host.reportCount == 3);
        REQUIRE(receive(false) == ok && host.reportCount == 4);
        REQUIRE(receive(true) == ok && host.reportCount == 7);
    } else if (host.is("cover-bad-tail") || host.is("cover-loss")) {
        if (host.is("cover-loss")) busError = QCOM_I2C_ERR_BUS;
        else packet[67] = 1;
        REQUIRE(session.service(&provider, &bus, link, now, old) ==
                (busError ? Result::TransportError : Result::Rejected));
        REQUIRE(host.reportCount == 6 && old != session.generation());
        busError = 0;
        REQUIRE(receive(true) == ok && host.reportCount == 6);
    } else if (host.is("cover-suspend") || host.is("cover-disconnect") || host.is("cover-revoke")) {
        if (host.is("cover-suspend")) link.awake = false;
        else if (host.is("cover-revoke")) link.ordinaryInputAllowed = false;
        else link = {};
        host.nextReportFailure = 4;
        tick();
        REQUIRE(session.pending() == N803_KEYS && host.reportCount == 6 && !session.closed());
        REQUIRE(host.reports[5].bytes[2] == 4 && host.reports[5].bytes[3] == 11);
        now += 7;
        tick();
        REQUIRE(session.pending() && host.reportCount == 6);
        ++now;
        tick();
        REQUIRE(!session.pending() && host.reportCount == 7 && host.reports[6].bytes[3] == 0);
        if (host.is("cover-suspend")) {
            REQUIRE(!session.closed());
            link.awake = true;
            tick();
            REQUIRE(receive(true) == ok && host.reportCount == 7);
        } else REQUIRE(session.closed());
    } else if (host.is("cover-handoff") || host.is("cover-pointer-mode")) {
        if (host.is("cover-handoff")) ++link.connection;
        else link.pointing = N803_MOUSE;
        tick();
        REQUIRE(session.closed() && host.reportCount == 6);
        host.nextCover = 4;
        ++keys.id;
        ++point.id;
        tick();
        REQUIRE(!session.closed() && host.registrations[4] == 2);
        REQUIRE(session.service(&provider, &bus, link, now, old) == skip && reads == 3);
        REQUIRE(receive(true) == ok && host.reportCount == 6);
    } else if (host.is("cover-terminate")) {
        host.termFailures = 1;
        link = {};
        tick();
        REQUIRE(!session.closed() && !host.termFailures && !host.device[5]);
    } else if (host.is("cover-stop")) {
        REQUIRE(host.device[4]->terminate(kIOServiceRequired));
        tick();
        REQUIRE(session.closed() && host.reportCount == 4);
    } else {
        REQUIRE(receive(false) == ok && host.reportCount == delivered*2);
        REQUIRE(host.reports[delivered].bytes[3] == 0);
    }
    close();
    if (host.is("cover-coexist")) {
        REQUIRE(dagu_hid_ready() && dagu_hid_pen_service() == pen.id);
        for (unsigned i = 3; i; --i) {
            IOHIDDevice *service = host.device[i];
            service->stop(&provider);
            service->detach(&provider);
            service->release();
        }
    }
    REQUIRE(!host.matches && !host.loops && !host.attachments && !host.descriptors && !host.gate);
}
