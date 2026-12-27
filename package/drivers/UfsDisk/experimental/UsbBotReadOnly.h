/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* USB Mass Storage Bulk-Only Transport 1.0, SCSI transparent subclass.
 * Four fixed CDBs for LUN 0. There is no generic CDB or data-out operation. */
#pragma once
#include "UsbRootReader.h"

namespace dagu_ufsdisk::experimental {

/* The xHCI owner supplies two selected bulk endpoint addresses. acquire and
 * release serialize whole BOT commands and check the medium's generation.
 * release always unlocks, even on mismatch. Transfer callbacks must time out,
 * use private DMA, and finish all access to caller memory before returning. */
struct UsbBotPipes {
    VOID *context;
    UINT64 generation;
    UINT8 interfaceClass, subclass, protocol, bulkIn, bulkOut;
    BOOL (*acquire)(VOID *, UINT64 generation);
    BOOL (*release)(VOID *, UINT64 generation);
    INT32 (*sendCbw)(VOID *, UINT8 endpoint, const UINT8 *bytes, UINT32 length, UINT32 *done);
    INT32 (*receive)(VOID *, UINT8 endpoint, UINT8 *bytes, UINT32 length, UINT32 *done);
};

class UsbBotReadOnly {
public:
    constexpr UsbBotReadOnly() = default;
    UsbBotReadOnly(const UsbBotReadOnly &) = delete;
    UsbBotReadOnly &operator=(const UsbBotReadOnly &) = delete;

    /* Single-threaded before publication. A new device needs a fresh instance. */
    BOOL probe(const UsbBotPipes &pipes)
    {
        if (attempted_) return FALSE;
        attempted_ = TRUE;
        if (!pipes.context || !pipes.generation || !pipes.acquire || !pipes.release ||
            !pipes.sendCbw || !pipes.receive || pipes.interfaceClass != 8 ||
            pipes.subclass != 6 || pipes.protocol != 0x50 || pipes.bulkIn < 0x81 ||
            pipes.bulkIn > 0x8f || !pipes.bulkOut || pipes.bulkOut > 15) return FALSE;
        pipes_ = pipes;
        if (!claim()) return FALSE;
        UINT8 capacity[8]{};
        const BOOL ok = ready() &&
            command(Request::Capacity, capacity) == Status::Passed;
        if (!unclaim() || !ok) return FALSE;
        const UINT32 last = big32(capacity);
        const UINT32 size = big32(capacity + 4);
        if (last == 0xffffffffU || (size != 512 && size != 4096)) return FALSE;
        sectorCount_ = last + 1;
        sectorBytes_ = size;
        __atomic_store_n(&online_, 1U, __ATOMIC_RELEASE);
        return TRUE;
    }

    UsbReadSource source()
    {
        if (!online()) return {};
        return {this, pipes_.generation, sectorBytes_, sectorCount_, read};
    }

private:
    enum class Request : UINT8 { Ready = 0x00, Sense = 0x03, Capacity = 0x25, Read = 0x28 };
    enum class Status { Passed, Failed, Invalid };

    BOOL online() const { return __atomic_load_n(&online_, __ATOMIC_ACQUIRE) != 0; }
    VOID retire() { __atomic_store_n(&online_, 0U, __ATOMIC_RELEASE); }
    BOOL claim() const { return pipes_.acquire(pipes_.context, pipes_.generation); }
    BOOL unclaim() const { return pipes_.release(pipes_.context, pipes_.generation); }

    static UINT32 big32(const UINT8 *p)
    {
        return (UINT32(p[0]) << 24) | (UINT32(p[1]) << 16) | (UINT32(p[2]) << 8) | p[3];
    }

    BOOL receive(UINT8 *out, UINT32 bytes)
    {
        UINT32 done = 0;
        return pipes_.receive(pipes_.context, pipes_.bulkIn, out, bytes, &done) == kUfsStatusOk &&
               done == bytes;
    }

    /* BOT headers are little endian. SCSI CDB fields are big endian. A short
     * phase can leave a pending CSW, so on transport errors abandon this bus
     * session. No further commands until the host performs reset recovery. */
    Status command(Request request, UINT8 *out = nullptr, UINT32 lba = 0, UINT32 count = 0)
    {
        UINT8 cbw[31]{}, csw[13]{};
        UINT8 *cdb = cbw + 15;
        UINT32 bytes = 0;
        cdb[0] = static_cast<UINT8>(request);
        switch (request) {
        case Request::Ready:
            cbw[14] = 6;
            break;
        case Request::Sense:
            cbw[14] = 6;
            cdb[4] = 18;
            bytes = 18;
            break;
        case Request::Capacity:
            cbw[14] = 10;
            bytes = 8;
            break;
        case Request::Read:
            cbw[14] = 10;
            cdb[2] = UINT8(lba >> 24);
            cdb[3] = UINT8(lba >> 16);
            cdb[4] = UINT8(lba >> 8);
            cdb[5] = UINT8(lba);
            cdb[7] = UINT8(count >> 8);
            cdb[8] = UINT8(count);
            bytes = count * sectorBytes_;
            break;
        }
        if (!++tag_) ++tag_;
        memcpy(cbw, "USBC", 4);
        ufsStoreLe32(cbw + 4, tag_);
        ufsStoreLe32(cbw + 8, bytes);
        cbw[12] = bytes ? 0x80 : 0; // no data for TEST UNIT READY, all other data IN
        UINT32 sent = 0;
        if (pipes_.sendCbw(pipes_.context, pipes_.bulkOut, cbw, sizeof(cbw), &sent) != kUfsStatusOk ||
            sent != sizeof(cbw) || (bytes && !receive(out, bytes)) || !receive(csw, sizeof(csw)) ||
            memcmp(csw, "USBS", 4) || ufsLoadLe32(csw + 4) != tag_ || ufsLoadLe32(csw + 8) != 0)
            return Status::Invalid;
        if (csw[12] == 0) return Status::Passed;
        return csw[12] == 1 ? Status::Failed : Status::Invalid;
    }

    BOOL ready()
    {
        const Status status = command(Request::Ready);
        if (status != Status::Failed) return status == Status::Passed;
        // One initial UNIT ATTENTION is common after power-up. No retry after
        // a phase error, unknown sense format or previously accepted capacity.
        UINT8 sense[18]{};
        return command(Request::Sense, sense) == Status::Passed &&
               (sense[0] & 0x7f) == 0x70 && sense[7] >= 6 && (sense[2] & 15) == 6 &&
               command(Request::Ready) == Status::Passed;
    }

    static INT32 read(VOID *ctx, UINT64 generation, UINT32 lba, UINT32 count,
                      VOID *out, UINT32 *done)
    {
        if (!done) return kUfsStatusBadArgument;
        *done = 0;
        if (!ctx || !out || !count) return kUfsStatusBadArgument;
        auto &disk = *static_cast<UsbBotReadOnly *>(ctx);
        if (!disk.online() || generation != disk.pipes_.generation) return kUfsStatusNotReady;
        if (lba >= disk.sectorCount_ || count > disk.sectorCount_ - lba ||
            count > 65536U / disk.sectorBytes_) return kUfsStatusBadArgument;
        const UINT32 bytes = count * disk.sectorBytes_;
        BOOL ok = FALSE;
        if (disk.claim()) {
            ok = disk.online() &&
                 disk.command(Request::Read, static_cast<UINT8 *>(out), lba, count) == Status::Passed;
            if (!ok) disk.retire();
            if (!disk.unclaim()) ok = FALSE;
        }
        if (!ok) {
            disk.retire();
            memset(out, 0, bytes);
            return kUfsStatusIoError;
        }
        *done = bytes;
        return kUfsStatusOk;
    }

    UsbBotPipes pipes_{};
    UINT32 tag_ = 0, sectorCount_ = 0, sectorBytes_ = 0, online_ = 0;
    BOOL attempted_ = FALSE;
};
} // namespace dagu_ufsdisk::experimental
