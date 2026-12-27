// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the exact command parser, reply formatter, ring and descriptor
// builder used by macOS. No IOKit, USB device, or hardware access.
#define DAGU_MACOS_USB_CDC 1
#include <initializer_list>
#include <stdio.h>
#include <string.h>
#include "DaguUsbReadOnly.h"
#include "hwmonitor/HWMonitor.h"
#include "init/DaguInitTable.h"

static UINT32 checks, failures;
#define CHECK(expr) do { ++checks; if (!(expr)) { \
    printf("FAIL %d: %s\n", __LINE__, #expr); ++failures; } } while (0)

static UINT32 ufsBits, reads;
static INT32 monitorResult;
static INT64 cpuMc;
static UINT64 cpuAge;

extern "C" BOOL dagu_init_has_run(const CHAR8 *name)
{
    return strcmp(name, "hwmon") == 0 || strcmp(name, "sensors") == 0;
}

extern "C" INT32 hw_mon_read_i64_fresh(const CHAR8 *name, UINT64 limit, INT64 *out, UINT64 *age)
{
    CHECK(strcmp(name, "sensor.tsens.cpu") == 0 && limit == 6500u);
    ++reads;
    *out = cpuMc;
    *age = cpuAge;
    return monitorResult;
}

namespace {
#include "DaguUsbCommands.h"
struct DaguSession {
    struct {
        UINT8 configured;
        UINT16 lineState, bulkMps;
        UINT32 usbEvents, usbResets, usbCfgCount;
        INT32 lastCmdSt;
    } hw;
    DaguUsbReplyRing reply;
};
static const CHAR8 dagu_usb_macos_read_only_v1[] = "DAGU_USB_MACOS_READ_ONLY_V1";
static UINT64 nowMs() { return 12345678901ULL; }
static UINT32 dagu_ufs_macos_status_v1() { return ufsBits; }
#include "DaguUsbReadOnlyReply.h"

using dagu_cdc::Request;

static VOID testConsole()
{
    UINT8 ring[512] = {};
    DaguSession session = {{1, 3, 512, 9, 3, 2, -1}, {ring, sizeof(ring), 0, 0, 0}};
    dagu_cdc::Line input = {};
    CHAR8 reply[513] = {};
    auto feed = [&](const CHAR8 *bytes) {
        while (*bytes) daguMacReply(session, input.feed(static_cast<UINT8>(*bytes++)));
    };
    auto pop = [&]() -> const CHAR8 * {
        const UINT32 n = session.reply.pop(reinterpret_cast<UINT8 *>(reply), sizeof(reply) - 1);
        reply[n] = 0;
        return reply;
    };
    auto query = [&](const CHAR8 *bytes) -> const CHAR8 * {
        feed(bytes);
        feed("\r\n");
        return pop();
    };

    CHECK(daguStrEq(query(""), ""));
    feed("pi");
    CHECK(session.reply.used == 0u);
    CHECK(daguStrEq(query("ng"), "pong\r\n"));
    feed("pi");
    input.reset();
    CHECK(daguStrEq(query("ng"), "denied\r\n"));
    for (const CHAR8 *name : {"help", "usb.help", "features"}) {
        CHECK(daguStrEq(query(name),
              "read-only commands: ping help usb.help features status info uptime usb usb.status stats summary\r\n"));
    }
    for (const CHAR8 *name : {"status", "info", "uptime", "usb", "usb.status"}) {
        CHECK(daguStrEq(query(name), "DAGU_USB_MACOS_READ_ONLY_V1 uptime_ms=12345678901 "
            "configured=1 dtr=1 bulk_mps=512 events=9 resets=3 configurations=2 last_ep_status=-1\r\n"));
    }
    for (const CHAR8 *name : {"log", "log.on", "replay", "screen.snapshot", "screen.on",
         "stats.on", "hwmon.write", "reboot", "reboot bootloader", "poweroff", "rtc.set",
         "usb.teardown", "usb.reinit", "usb.selftest", "usb.echo", "usb.muxhost",
         "usb.mem", "usb.procs", "usb.fd", "usb.kill", "usb.cat /", "usb.hostmarker",
         "trace.dump", "battery.status", "charging", "cpu", "show", "prefix.status",
         "status ", " ping", "ping\t", "PIng", "ping.summary", "help;reboot", "stats 1"}) {
        CHECK(daguStrEq(query(name), "denied\r\n"));
    }
    for (UINT32 byte = 0; byte <= 255; ++byte) {
        if (byte == '\r' || byte == '\n') continue;
        feed("pi");
        daguMacReply(session, input.feed(static_cast<UINT8>(byte)));
        CHECK(daguStrEq(query("ng"), "denied\r\n"));
    }
    for (UINT32 i = 0; i < 65536; ++i) feed("a");
    CHECK(daguStrEq(query("ping"), "denied\r\n"));
    CHECK(daguStrEq(query("ping"), "pong\r\n"));
    daguMacReply(session, static_cast<Request>(255));
    CHECK(daguStrEq(pop(), "denied\r\n"));
    CHECK(reads == 0u);
    ufsBits = 0x15u;
    cpuMc = 41800;
    cpuAge = 6500u;
    CHECK(daguStrEq(query("summary"), "hooks_ran hwmon=1 smmu=0 storage=0 video=0 usb=0 "
          "touch=0 buttons=0 sensors=1 gpu_late=0\r\nufs_classes=1 hal=0 geometry=1 "
          "layout_verified=0 published3=1 mount=unknown cpu_mC=41800\r\n"));
    ufsBits = ~0u;
    cpuAge = 6501;
    CHECK(strstr(query("stats"), "ufs_classes=1 hal=1 geometry=1 layout_verified=1 "
          "published3=1 mount=unknown cpu_mC=unknown\r\n") != nullptr);
    cpuAge = 0;
    for (INT64 v : {INT64_MIN, -INT64_C(40001), INT64_C(125001), INT64_MAX}) {
        cpuMc = v;
        CHECK(strstr(query("summary"), "cpu_mC=unknown\r\n") != nullptr);
    }
    cpuMc = -40000;
    CHECK(strstr(query("summary"), "cpu_mC=-40000\r\n") != nullptr);
    cpuMc = 125000;
    CHECK(strstr(query("summary"), "cpu_mC=125000\r\n") != nullptr);
    monitorResult = HW_MON_ENOENT;
    CHECK(strstr(query("summary"), "cpu_mC=unknown\r\n") != nullptr);
    const UINT32 before = reads;
    feed("ping\nsummary\n");
    CHECK(reads == before && daguStrEq(pop(), "pong\r\n")); // no overflow, partial reply or sensor read
}

static VOID testControl()
{
    using dagu_cdc::setupAllowed;
    CHECK(setupAllowed(0x80, 6, 0x0200, 0, 255));
    CHECK(setupAllowed(0, 5, 127, 0, 0));
    CHECK(!setupAllowed(0, 5, 128, 0, 0));
    CHECK(setupAllowed(0, 9, 1, 0, 0));
    CHECK(setupAllowed(0, 9, 0, 0, 0));
    CHECK(!setupAllowed(0, 9, 2, 0, 0));
    CHECK(setupAllowed(0x21, 0x20, 0, 0, 7));
    CHECK(setupAllowed(0xa1, 0x21, 0, 0, 7));
    CHECK(setupAllowed(0x21, 0x22, 3, 0, 0));
    CHECK(!setupAllowed(0xa1, 0x20, 0, 0, 7));
    CHECK(!setupAllowed(0x21, 0x20, 0, 0, 6));
    CHECK(!setupAllowed(0x21, 0x22, 0, 2, 0));
    CHECK(!setupAllowed(1, 11, 0, 2, 0));
    CHECK(!setupAllowed(0x82, 0, 0, 0x83, 2));
    CHECK(!setupAllowed(2, 1, 0, 3, 0));
    for (UINT32 request = 0; request < 256; ++request) {
        CHECK(!setupAllowed(0x40, request, 0, 0, 0));
        CHECK(!setupAllowed(0xc0, request, 0, 0, 7));
    }
    for (UINT16 mps : {64, 512}) {
        UINT8 bytes[98];
        memset(bytes, 0xaa, sizeof(bytes));
        const UINT32 length = dagu_cdc::appleConfig(bytes, mps);
        CHECK(length == 75 && bytes[2] == 75 && !bytes[3] && bytes[4] == 2);
        CHECK(bytes[9] == 8 && bytes[10] == 11 && bytes[11] == 0 && bytes[12] == 2);
        CHECK(bytes[75] == 0xaa);
        UINT32 interfaces = 0, endpoints = 0;
        for (UINT32 i = 0; i < length; i += bytes[i]) {
            if (bytes[i] < 2 || i + bytes[i] > length) { CHECK(false); break; }
            if (bytes[i + 1] == 4) {
                CHECK(bytes[i + 2] == interfaces && bytes[i + 5] != 0xff);
                ++interfaces;
            } else if (bytes[i + 1] == 5) {
                const UINT8 address = bytes[i + 2];
                if (address == 0x82) endpoints |= 1;
                else {
                    CHECK(address == 1 || address == 0x81);
                    CHECK((bytes[i + 4] | (bytes[i + 5] << 8)) == mps);
                    endpoints |= address == 1 ? 2 : 4;
                }
            }
        }
        CHECK(interfaces == 2 && endpoints == 7);
    }
}
} // namespace

int main()
{
    testConsole();
    testControl();
    printf("readonly_cdc_test: %u checks, %u failures\n", checks, failures);
    return failures ? 1 : 0;
}
