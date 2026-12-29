/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* macOS HID endpoints, driven only by the serialized accessory owner.
 * No connection detection, policy decisions, timers or raw input entry. */
#ifndef DAGU_NANOSIC803_SESSION_H
#define DAGU_NANOSIC803_SESSION_H

#include <IOKit/IOService.h>
#include "Nanosic803Bus.h"

class DaguHidInput;

struct N803Link {
    UINT64 connection = 0;   // fresh nonzero token per attachment, zero on disconnect
    UINT32 pointing = N803_OFF;
    bool ordinaryInputAllowed = false;
    bool awake = false;
};

class N803HidSession {
    struct End {
        DaguHidInput *device = nullptr;
        UINT64 service = 0;
    };
    End keyboard, pointer;
    N803Stream stream;
    UINT64 connection = 0;
    UINT32 pointing = N803_OFF;
    bool busy = false, closing = false;

    void reconcile(End &end, N803Port port, bool bind);
    bool retire(End &end, N803Port port);
    INT32 send(N803Port port, UINT64 service, const UINT8 *bytes, UINT32 length);

public:
    N803HidSession() = default;
    N803HidSession(const N803HidSession &) = delete;
    N803HidSession &operator=(const N803HidSession &) = delete;

    // Use from one non-interrupt worker outside the bus and HID gates.
    // Pass queued=0 to process lifecycle changes and retry releases alone.
    // On disconnect keep calling with an empty link until closed() is true.
    // The owner must not destroy the session or reuse a connection while open.
    N803ReadResult service(IOService *provider, QcomGeniI2cBus *bus, const N803Link &link,
                           UINT64 nowMs, UINT64 queued = 0);
    UINT64 generation() const { return stream.generation(); }
    UINT32 pending() const { return stream.pending(); }
    bool closed() const { return !connection && !keyboard.device && !pointer.device; }
};

#endif /* DAGU_NANOSIC803_SESSION_H */
