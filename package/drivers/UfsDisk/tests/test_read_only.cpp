/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Real engine, HAL block layer and log bridge, with RAM in place of the controller. */
#include "UfsBlockEngine.h"
#include "UfsController.h"
#include "UfsWriteFence.h"
#include <stdio.h>
#include <string.h>

#if !defined(UFSDISK_HOST_TEST) || !DAGU_UFS_READ_ONLY
#error This suite requires host diagnostics
#endif

using namespace dagu_ufsdisk;
static unsigned checks, commands, reads, inputCopies;
static UINT8 page[4096];
static UINT8 result[4096];
#define CHECK(x) do { ++checks; if (!(x)) { printf("failed line %d: %s\n", __LINE__, #x); return 1; } } while (0)

namespace dagu_ufsdisk::hal {
BOOL controllerBringUp(const CHAR8 **) { return TRUE; }
BOOL controllerReady() { return TRUE; }
BOOL controllerPanicMode() { return FALSE; }
VOID controllerEnterPanicMode() { ++commands; }
UINT64 dmaAddress(const VOID *) { return 0; }
INT32 dmeGet(UINT32, UINT32, UINT32 *) { return kUfsStatusError; }
VOID slotPoolStats(UINT32 *, UINT32 *, UINT64 *) {}
VOID formatTransportText(CHAR8 *out, UINTN) { *out = 0; }
unsigned buildPrds(const VOID *, UINT64, PrdEntry *) { return 0; }
VOID noteCommandPath(BOOL) {}
BOOL slotTake(CommandSlot *slot) { slot->data = page; return TRUE; }
VOID slotGive(const CommandSlot &) {}
BOOL scsiRetryable(INT32, UINT32, UINT32) { return FALSE; }
INT32 scsiCommandAnySlot(UINT8, const UINT8 *, UINT32, UINT32, UINT32, UINT32, UINT32 *,
                         const PrdEntry *, unsigned, const VOID *)
{
    ++commands;
    return kUfsStatusError;
}
INT32 scsiCommand(const CommandSlot &slot, UINT8 lun, const UINT8 *cdb, UINT32 length,
                  UINT32 direction, UINT32 bytes, UINT32, UINT32 *status,
                  const PrdEntry *, unsigned, const VOID *)
{
    ++commands;
    if (!diagnosticScsiAllowed(lun, cdb, length, direction) || cdb[0] != kScsiRead10 ||
        bytes != sizeof(page)) return kUfsStatusError;
    ++reads;
    *status = 0;
    memset(slot.data, 0x5a, bytes);
    return kUfsStatusOk;
}
} // namespace dagu_ufsdisk::hal

static INT32 readPage(VOID *, UINT64 lba, UINT32 count, VOID *buffer)
{
    return halRead4k(0, lba, count, buffer);
}
static INT32 writePage(VOID *, UINT64, UINT32, const VOID *, BOOL) { ++commands; return 0; }
static INT32 flush(VOID *) { ++commands; return 0; }
static UINT64 fromCaller(VOID *, UINT64, VOID *, UINT64 length) { ++inputCopies; return length; }
static UINT64 toCaller(VOID *, UINT64 offset, const VOID *src, UINT64 length)
{
    if (offset >= sizeof(result) || length > sizeof(result) - offset) return 0;
    memcpy(result + offset, src, length);
    return length;
}

int main()
{
    WriteFence fence;
    CHECK(!fence.openDisk(40, 128));
    CHECK(!fence.openLog(168, 64));
    CHECK(!fence.hasAnyOpenWindow());
    CHECK(!fence.allows(0, 40, 1));
    CHECK(!halRegisterDiskFence(40, 128));
    CHECK(!halRegisterLogFence(168, 64));
    CHECK(!halWriteAllowed(0, 40, 1));
    CHECK(!halWriteAllowed(0, 168, 1));
    CHECK(halWrite4k(0, 40, 1, page, TRUE) == kUfsStatusReadOnly);
    CHECK(halWrite4k(0, 168, 1, page, FALSE) == kUfsStatusReadOnly);
    CHECK(halSyncCache() == kUfsStatusReadOnly);

    UINT64 first = 9, count = 9;
    const CHAR8 *why = nullptr;
    CHECK(!native_ufs_log_open(&first, &count, &why));
    CHECK(first == 0 && count == 0 && why && *why);
    CHECK(!native_ufs_log_open(nullptr, nullptr, nullptr));
    CHECK(!native_ufs_log_write(0, 1, page));
    CHECK(!native_ufs_log_read(0, 1, page));
    CHECK(!native_ufs_log_sync());
    CHECK(!native_ufs_log_panic());
    CHECK(!native_ufs_export_blocks());
    CHECK(!native_ufs_export_write(0, 1, page));

    UINT8 cdb[10] = {};
    CHECK(diagnosticScsiAllowed(0, cdb, 6, kUfsDirNone));
    cdb[0] = kScsiStartStopUnit;
    cdb[4] = kScsiStartStopActive;
    CHECK(diagnosticScsiAllowed(kUfsWellKnownUfsDevice, cdb, 6, kUfsDirNone));
    CHECK(!diagnosticScsiAllowed(0, cdb, 6, kUfsDirNone));
    cdb[4] = 0;
    for (unsigned opcode = 0; opcode < 256; ++opcode) {
        cdb[0] = static_cast<UINT8>(opcode);
        CHECK(!diagnosticScsiAllowed(0, cdb, 10, kUfsDirToDevice));
        CHECK(!diagnosticScsiAllowed(0, cdb, 10, kUfsDirNone));
        CHECK(bool(diagnosticScsiAllowed(0, cdb, 10, kUfsDirFromDevice)) == (opcode == kScsiRead10));
    }

    UfsBlockEngine engine;
    const UfsPhysBackendOps backend{nullptr, readPage, writePage, flush};
    const UfsUserBufferOps buffer{nullptr, fromCaller, toCaller};
    CHECK(engine.init(40, 128, &backend));
    UINT64 done = 0;
    for (UINT64 sector = 0; sector < 8; ++sector) {
        for (UINT64 n = 0; n <= 32; ++n) {
            done = 99;
            CHECK(engine.write(sector, n, n & 1, buffer, &done) == kUfsStatusReadOnly);
            CHECK(done == 0);
        }
    }
    CHECK(engine.syncCache() == kUfsStatusReadOnly);
    CHECK(commands == 0 && inputCopies == 0);
    CHECK(engine.read(0, 8, buffer, &done) == kUfsStatusOk);
    CHECK(done == 4096 && result[0] == 0x5a && result[4095] == 0x5a);
    CHECK(engine.read(3, 1, buffer, &done) == kUfsStatusOk && done == 512);
    CHECK(commands == 2 && reads == 2);
    BlockEngineStats stats{};
    engine.getStats(&stats);
    CHECK(!stats.writeOps && !stats.writeBytes && !stats.syncOps);
    engine.shutdown();
    printf("diagnostic UFS: %u checks, %u reads, zero writes\n", checks, reads);
    return 0;
}
