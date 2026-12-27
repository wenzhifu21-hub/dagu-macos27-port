/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* package/UfsDisk/compat/UfsRamBlockStoreBridge.cpp
 *
 * [Layer E] The persistent-store interface NativeRamBlock.o expects from the storage driver.
 *
 * NativeRamBlock keeps its Data seed on the `unixnu` partition through seven `native_ufs_store_*`
 * entry points that the legacy NativeUfs.cpp used to export (mode/open/read/write/write_cached/
 * sync/gpt_check). Those references are `__attribute__((weak_import))`, but a kernel link is static:
 * an unresolved weak import is still an undefined symbol there, so
 * `-Wl,-force_load,libUfsDisk.a` fails to link the moment NativeRamBlock.o is a member and nothing
 * defines them (measured: 7 undefined symbols from NativeRamBlock::attachStore/directReadWrite).
 *
 * macOS uses the VerifiedRoot directory and a separate bounded persistence window, disabled
 * by default. The remainder of this description covers only the iPadOS configuration.
 *
 * In the single-container board the RAM disk exists for exactly one reason - the UEFI payload's
 * `gpu-addon` / `_SysHook` archive, which NativeRamBlock hands to bsd/kern/kern_exec.c - and the
 * 32 GiB Data shadow disk that used the store is gone: /private/var is a real APFS volume of the
 * same 47 GiB container, written through UfsBlockEngine. So the honest answer to "is there a
 * persistent Data store?" is no:
 *
 *   native_ufs_store_mode() returns 0, which makes NativeRamBlock::attachStore() return before it
 *   even looks at the rest of the interface. That is the same path a board without `data-persist`
 *   took, so the RAM disk still starts, still publishes `/chosen/memory-map/GpuAddon` to the kernel,
 *   and simply never claims a byte of the partition.
 *
 * The other six are required only because their addresses are taken; they refuse if a future caller
 * ever invokes them anyway. No hardware is touched here.
 */
#include "types.h"

#include "UfsDiskAbi.h"

#if DAGU_MACOS_VERIFIED_ROOT
#include "UfsPartitionTable.h"
#if defined(UFSDISK_HOST_TEST)
extern "C" int PE_parse_boot_argn(const char *, void *, int);
#else
#include <pexpert/pexpert.h>
#endif

namespace {
/* 0 closed, 1 restored read-only, 2 persistent writes, 3 opening. */
UINT32 gStore;
bool storeRange(UINT64 rel, UINT32 blocks, bool write, UINT64 &absolute)
{
    const auto *layout = dagu_ufsdisk::macVerifiedLayout();
    const UINT32 mode = __atomic_load_n(&gStore, __ATOMIC_ACQUIRE);
    if (!layout || (mode != 1 && mode != 2) || (write && (DAGU_UFS_READ_ONLY || mode != 2)) ||
        !blocks || rel >= layout->dataBlocks4k || blocks > layout->dataBlocks4k - rel) return false;
    absolute = layout->dataFirst4k + rel;
    return true;
}

int storeWrite(UINT64 rel, UINT32 blocks, const VOID *src, BOOL fua)
{
    UINT64 absolute = 0;
    return src && storeRange(rel, blocks, true, absolute) &&
        dagu_ufsdisk::halWrite4k(0, absolute, blocks, src, fua) == dagu_ufsdisk::kUfsStatusOk;
}
}

extern "C" {
unsigned native_ufs_store_mode(VOID)
{
    UINT32 mode = 0;
    if (!PE_parse_boot_argn("data-persist", &mode, sizeof(mode)) || mode > 2 ||
        (mode == 2 && DAGU_UFS_READ_ONLY)) return 0;
    return mode;
}

unsigned native_ufs_store_gpt_check(VOID)
{
    return dagu_ufsdisk::partitionTableInstance()->macGptUnchanged() ? 0U : 1U;
}

int native_ufs_store_open(UINT64 blocks, UINT64 *firstLba, const CHAR8 **why)
{
    const auto *layout = dagu_ufsdisk::macVerifiedLayout();
    const unsigned mode = native_ufs_store_mode();
    if (firstLba) *firstLba = 0;
    if (why) *why = "macOS persistence disabled, unavailable or geometry mismatch";
    if (!mode || !layout || !firstLba || blocks != layout->dataBlocks4k ||
        !dagu_ufsdisk::halIsReady() || native_ufs_store_gpt_check()) return 0;
    UINT32 closed = 0;
    if (!__atomic_compare_exchange_n(&gStore, &closed, 3U, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        return 0;
    if (mode == 2 && !dagu_ufsdisk::halRegisterDiskFence(layout->dataFirst4k, blocks)) {
        __atomic_store_n(&gStore, 0U, __ATOMIC_RELEASE);
        return 0;
    }
    *firstLba = layout->dataFirst4k;
    if (why) *why = "";
    __atomic_store_n(&gStore, mode, __ATOMIC_RELEASE);
    return 1;
}

int native_ufs_store_read(UINT64 rel, UINT32 blocks, VOID *dst)
{
    UINT64 absolute = 0;
    return dst && storeRange(rel, blocks, false, absolute) &&
        dagu_ufsdisk::halRead4k(0, absolute, blocks, dst) == dagu_ufsdisk::kUfsStatusOk;
}

struct NativeUfsStoreRun { UINT64 rel; UINT32 blocks; VOID *dst; };
int native_ufs_store_readv(const NativeUfsStoreRun *runs, UINT32 count)
{
    if (!runs || count == 0 || count > 256) return 0;
    for (UINT32 i = 0; i < count; ++i)
        if (!native_ufs_store_read(runs[i].rel, runs[i].blocks, runs[i].dst)) return 0;
    return 1;
}

int native_ufs_store_write(UINT64 rel, UINT32 blocks, const VOID *src)
{
    return storeWrite(rel, blocks, src, TRUE);
}
int native_ufs_store_write_cached(UINT64 rel, UINT32 blocks, const VOID *src)
{
    return storeWrite(rel, blocks, src, FALSE);
}
int native_ufs_store_sync(VOID)
{
    return !DAGU_UFS_READ_ONLY && __atomic_load_n(&gStore, __ATOMIC_ACQUIRE) == 2 &&
           dagu_ufsdisk::halSyncCache() == dagu_ufsdisk::kUfsStatusOk;
}
}
#else
#include "debug/DebugUtil.h"

extern "C" {

/* 0 = no persistent store: NativeRamBlock runs from the seed alone (or, with no seed, serves only
 * the GPU addon). */
unsigned native_ufs_store_mode(VOID)
{
    return 0U;
}

/* Returns 1 and the first absolute 4096-byte LBA of the window, 0 on refusal (reason in *why). */
int native_ufs_store_open(UINT64 blocks, UINT64 *firstLba, const CHAR8 **why)
{
    (void)blocks;
    if (firstLba) {
        *firstLba = 0;
    }
    if (why) {
        *why = "single-apfs container has no RAM seed store";
    }
    LOG_DEBUG(TAG_UFS, UFS_CORE, "RamBlock store: refused (single-APFS container)\n");
    return 0;
}

int native_ufs_store_read(UINT64 block, UINT32 blocks, VOID *dst)
{
    (void)block;
    (void)blocks;
    (void)dst;
    return 0;
}

int native_ufs_store_write(UINT64 block, UINT32 blocks, const VOID *src)
{
    (void)block;
    (void)blocks;
    (void)src;
    return 0;
}

/* Write without forced unit access; present so a write-back store would be possible at all. */
int native_ufs_store_write_cached(UINT64 block, UINT32 blocks, const VOID *src)
{
    (void)block;
    (void)blocks;
    (void)src;
    return 0;
}

int native_ufs_store_sync(VOID)
{
    return 0;
}

/* Non-zero when the store's own GPT disagrees with the running layout: nothing to check without a
 * store. */
unsigned native_ufs_store_gpt_check(VOID)
{
    return 0U;
}

} /* extern "C" */
#endif
