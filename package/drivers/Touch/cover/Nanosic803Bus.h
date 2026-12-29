/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Single synchronous ordinary-input transaction. The owner serializes the
 * stream and its lifetime, supplies the prepared bus, and decides when the
 * connected accessory is permitted to send ordinary input. No discovery.
 * MiCode/Xiaomi_Kernel_OpenSource 2f4aa27840d3b7bb61454de676f044fa0dd942c1
 * drivers/input/keyboard/nanosic_driver/nano_i2c.c:31,157-201,376-399. */
#ifndef DAGU_NANOSIC803_BUS_H
#define DAGU_NANOSIC803_BUS_H

#include "Nanosic803Stream.h"
#include "geni/QcomGeniI2cBus.h"

struct N803InputPermit {
    UINT64 generation = 0;
    bool connected = false;
    bool ordinaryInputAllowed = false;
};

enum class N803ReadResult {
    Skipped,         // no transfer attempted
    TransportError,  // a missing bus or unsuccessful transaction
    Rejected,        // stale completion, malformed input or failed delivery
    Accepted         // includes a valid packet with no enabled input
};

class N803InputBus {
    struct Packet {
        UINT8 bytes[N803_PACKET_BYTES] = {};
        ~Packet()
        {
            volatile UINT8 *p = bytes;
            for (UINT32 i = 0; i < sizeof bytes; ++i) p[i] = 0;
        }
    };

public:
    // Queue the generation with the work. A replacement binding must never
    // receive an old report, including an all-up from an old failed read.
    template<class Send>
    static N803ReadResult read(QcomGeniI2cBus *bus, N803Stream &stream,
                               const N803InputPermit &permit, UINT64 nowMs, Send &&send)
    {
        const UINT64 captured = permit.generation;
        if (!permit.connected || !permit.ordinaryInputAllowed || !stream.accepts(captured))
            return N803ReadResult::Skipped;

        static_assert(N803_PACKET_BYTES == 68u, "verify the Nanosic 803 wire format");
        constexpr UINT8 address = 0x4c;
        Packet packet;
        INT32 rc;
        {
            // Reject a nested read before it can contend on the same engine.
            N803Stream::Busy guard(stream.reading);
            rc = qcom_i2c_write_read(bus, address, &address, 1u, packet.bytes, sizeof packet.bytes);
        }
        if (!stream.accepts(captured) || permit.generation != captured)
            return N803ReadResult::Rejected;
        if (!permit.connected || !permit.ordinaryInputAllowed) {
            (void)stream.fault(nowMs, send);
            return N803ReadResult::Rejected;
        }
        // Only the synchronous bus result is authoritative. Its lock has
        // already been released, so inspecting eng.rxDone here would race
        // with unrelated transactions on the same engine.
        if (rc != QCOM_I2C_OK) {
            (void)stream.fault(nowMs, send);
            return N803ReadResult::TransportError;
        }
        return stream.receive(captured, nowMs, packet.bytes, sizeof packet.bytes, true, send)
               ? N803ReadResult::Accepted : N803ReadResult::Rejected;
    }
};

#endif /* DAGU_NANOSIC803_BUS_H */
