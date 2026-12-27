// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included inside DaguUsbCdc.cpp's private namespace, or by the host harness
// with a fake session and fixed, in-memory status providers.
#pragma once

// The only macOS CDC dispatcher. It receives an enum, never a raw command or
// path, and never falls back to the board registry. No output on port open.
static VOID daguMacReply(DaguSession &s, dagu_cdc::Request command)
{
    using dagu_cdc::Request;
    if (command == Request::None || s.reply.freeBytes() < 512u) return;
    CHAR8 line[512];
    switch (command) {
    case Request::Ping:
        s.reply.writeStr("pong\r\n");
        return;
    case Request::Help:
    case Request::Features:
        s.reply.writeStr("read-only commands: ");
        s.reply.writeStr(dagu_cdc::kCommands);
        s.reply.writeStr("\r\n");
        return;
    case Request::Status:
        snprintf(line, sizeof(line),
                 "%s uptime_ms=%llu configured=%u dtr=%u bulk_mps=%u "
                 "events=%u resets=%u configurations=%u last_ep_status=%d\r\n",
                 dagu_usb_macos_read_only_v1, static_cast<unsigned long long>(nowMs()),
                 static_cast<UINT32>(s.hw.configured), s.hw.lineState & 1u,
                 static_cast<UINT32>(s.hw.bulkMps), s.hw.usbEvents, s.hw.usbResets,
                 s.hw.usbCfgCount, s.hw.lastCmdSt);
        break;
    case Request::Summary: {
        const UINT32 ufs = dagu_ufs_macos_status_v1();
        INT64 cpu = 0;
        UINT64 age = 0;
        const BOOL valid = hw_mon_read_i64_fresh("sensor.tsens.cpu", dagu_cdc::kMaxCpuAgeMs,
                                                &cpu, &age) == HW_MON_OK;
        CHAR8 temp[16] = "unknown";
        if (dagu_cdc::cpuValid(valid, age, cpu)) {
            snprintf(temp, sizeof(temp), "%d", static_cast<INT32>(cpu));
        }
        // Hook completion is independent of driver readiness. Publishing
        // three IOMedia instances cannot establish any filesystem mount.
        snprintf(line, sizeof(line),
                 "hooks_ran hwmon=%u smmu=%u storage=%u video=%u usb=%u touch=%u buttons=%u "
                 "sensors=%u gpu_late=%u\r\nufs_classes=%u hal=%u geometry=%u layout_verified=%u "
                 "published3=%u mount=unknown cpu_mC=%s\r\n",
                 dagu_init_has_run("hwmon") ? 1u : 0u, dagu_init_has_run("apps_smmu_adopt") ? 1u : 0u,
                 dagu_init_has_run("ufs_storage") ? 1u : 0u, dagu_init_has_run("video") ? 1u : 0u,
                 dagu_init_has_run("usb_debug") ? 1u : 0u, dagu_init_has_run("touch") ? 1u : 0u,
                 dagu_init_has_run("buttons") ? 1u : 0u, dagu_init_has_run("sensors") ? 1u : 0u,
                 dagu_init_has_run("gpu_late_start") ? 1u : 0u,
                 ufs & 1u, (ufs >> 1) & 1u, (ufs >> 2) & 1u, (ufs >> 3) & 1u, (ufs >> 4) & 1u, temp);
        break;
    }
    default:
        s.reply.writeStr("denied\r\n");
        return;
    }
    s.reply.writeStr(line);
}
