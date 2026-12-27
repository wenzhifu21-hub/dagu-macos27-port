// SPDX-License-Identifier: BSD-2-Clause-Patent
// Closed command vocabulary for the macOS first-boot console. No pointers into
// request bytes ever leave the parser. This file has no IOKit or MMIO dependency.
#pragma once

#include "types.h"
#include "DaguUsbWire.h"

namespace dagu_cdc {
enum class Request : UINT8 { None, Denied, Ping, Help, Features, Status, Summary };
static constexpr CHAR8 kCommands[] = "ping help usb.help features status info uptime usb usb.status stats summary";

// Match DaguTsensCore.h's valid hub temperature window without narrowing the
// signed HWMonitor value first. Even a stale reading in that window is unknown.
static constexpr UINT64 kMaxCpuAgeMs = 6500u;
static inline BOOL cpuValid(BOOL readOk, UINT64 age, INT64 milliC)
{
    return readOk && age <= kMaxCpuAgeMs && milliC >= -40000 && milliC <= 125000;
}

struct Line {
    CHAR8 text[16];
    UINT32 length;
    BOOL invalid;

    VOID reset()
    {
        length = 0;
        invalid = false;
    }

    BOOL matches(const CHAR8 *word) const
    {
        for (UINT32 i = 0; i < length; ++i) {
            if (word[i] == 0 || word[i] != text[i]) return false;
        }
        return word[length] == 0;
    }

    Request complete() const
    {
        if (invalid) return Request::Denied;
        if (!length) return Request::None;
        if (matches("ping")) return Request::Ping;
        if (matches("help") || matches("usb.help")) return Request::Help;
        if (matches("features")) return Request::Features;
        if (matches("status") || matches("info") || matches("uptime") ||
            matches("usb") || matches("usb.status")) return Request::Status;
        if (matches("stats") || matches("summary")) return Request::Summary;
        return Request::Denied;
    }

    Request feed(UINT8 c)
    {
        if (c == '\r' || c == '\n') {
            const Request result = complete();
            reset();
            return result;
        }
        // Reject the entire line until its terminator. Do not silently strip
        // controls, truncate an overlong command, or treat its tail as a new one.
        if (length == sizeof(text) || (c != '.' && (c < 'a' || c > 'z'))) invalid = true;
        if (!invalid) text[length++] = static_cast<CHAR8>(c);
        return Request::None;
    }
};

// The Apple-style template already has an IAD for CDC interfaces 0 and 1.
// Return precisely that prefix, excluding the vendor interface and endpoints.
static inline UINT32 appleConfig(UINT8 *out, UINT16 mps)
{
    constexpr UINT32 end = 75;
    static_assert(kUsbAppleConfigTpl[end] == 9 && kUsbAppleConfigTpl[end + 1] == 4 &&
                  kUsbAppleConfigTpl[end + 2] == DAGU_USB_IF_VENDOR, "vendor boundary");
    static_assert(DAGU_USB_APPLE_EP1_IN_MPS_OFF + 3 == end, "last CDC endpoint");
    for (UINT32 i = 0; i < end; ++i) out[i] = kUsbAppleConfigTpl[i];
    out[2] = end;
    out[3] = 0;
    out[4] = 2;
    out[DAGU_USB_APPLE_EP1_OUT_MPS_OFF] = out[DAGU_USB_APPLE_EP1_IN_MPS_OFF] =
        static_cast<UINT8>(mps);
    out[DAGU_USB_APPLE_EP1_OUT_MPS_OFF + 1] = out[DAGU_USB_APPLE_EP1_IN_MPS_OFF + 1] =
        static_cast<UINT8>(mps >> 8);
    return end;
}

// Only accept the two CDC interfaces and their actual endpoints. In
// particular a host must never turn a SET_LINE_CODING into an IN transfer.
static inline BOOL setupAllowed(UINT8 type, UINT8 request, UINT16 value, UINT16 index, UINT16 bytes)
{
    const BOOL endpoint = index == 1 || index == 0x81 || index == 0x82;
    if (type == 0x80 && request == 6) return bytes != 0; // GET_DESCRIPTOR checked by EP0
    if (type == 0x80 && request == 8) return !index && !value && bytes == 1;
    if (request == 0 && bytes == 2 && !value) {
        return (type == 0x80 && index == 0) || (type == 0x81 && index <= 1) ||
               (type == 0x82 && (endpoint || index == 0 || index == 0x80));
    }
    if (type == 0 && request == 5) return !bytes && !index && value <= 127;
    if (type == 0 && request == 9) return !bytes && !index && value <= 1;
    if (type == 1 && request == 11) return !bytes && !value && index <= 1;
    if (type == 2 && request == 1) return !bytes && !value && endpoint;
    if (index != 0) return false;
    if (type == 0xa1 && request == 0x21) return bytes == 7 && !value;
    if (type != 0x21) return false;
    return (request == 0x20 && bytes == 7 && !value) ||
           (request == 0x22 && !bytes && value <= 3) ||
           (request == 0x23 && !bytes);
}
} // namespace dagu_cdc
