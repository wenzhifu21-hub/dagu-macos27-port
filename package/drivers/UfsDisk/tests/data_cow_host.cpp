// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only IOKit stand-ins. Any physical I/O from a volatile disk fails the test.
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>

using IOReturn = int;
using IOOptionBits = unsigned;
using UInt32 = uint32_t;
using UInt64 = uint64_t;
using vm_offset_t = uintptr_t;
using vm_size_t = size_t;
using thread_call_param_t = void *;
using thread_call_t = void *;
enum { kIOReturnSuccess, kIOReturnNotReady, kIOReturnUnsupported, kIOReturnNoMemory,
       kIOReturnIOError, kIOReturnBadArgument, kIODirectionIn, kIODirectionOut,
       kSecondScale, THREAD_UNINT };
struct IOLock { bool held; };
struct IORWLock {};
struct IOStorageAttributes {};
struct IOStorageCompletion {
    void *target, *parameter;
    void (*action)(void *, void *, IOReturn, uint64_t);
};
struct IOService { uint8_t *data; uint64_t bytes; };
struct IOBlockStorageDevice { void free() {} void stop(IOService *) {} void registerService() {} };
#define OSDeclareDefaultStructors(name)
#define OSDefineMetaClassAndStructors(name, base)
#define IOLog(...) ((void)0)
static IOLock hostGate;
static unsigned requested, offered, storeAccess, storeWrites;
static size_t live, failAt, allocations;
static bool fault;
static void *IOMallocZero(size_t n) {
    if (++allocations == failAt) return nullptr;
    auto *p = static_cast<size_t *>(calloc(1, n + sizeof(size_t)));
    assert(p);
    *p = n;
    live += n;
    return p + 1;
}
static void IOFree(void *p, size_t n) {
    auto *base = static_cast<size_t *>(p) - 1;
    assert(*base == n && n <= live);
    live -= n;
    free(base);
}
static void IOLockLock(IOLock *p) { assert(p && !p->held); p->held = true; }
static void IOLockUnlock(IOLock *p) { assert(p && p->held); p->held = false; }
static void IOLockFree(IOLock *p) { assert(p && !p->held); }
static void IOLockSleep(IOLock *, void *, int) { abort(); }
static void IOLockWakeup(IOLock *, void *, bool) {}
static void IORWLockFree(IORWLock *) { abort(); }
static void IORWLockWrite(IORWLock *) { abort(); }
static void IORWLockRead(IORWLock *) { abort(); }
static void IORWLockUnlock(IORWLock *) { abort(); }
static void clock_interval_to_deadline(uint32_t, int, uint64_t *) { abort(); }
static void thread_call_enter_delayed(void *, uint64_t) { abort(); }
static void thread_call_cancel_wait(void *) { abort(); }
static void thread_call_free(void *) { abort(); }
static void *thread_call_allocate(void (*)(void *, void *), void *) { abort(); }
static uint64_t mach_absolute_time() { static uint64_t tick; return ++tick; }
static int PE_parse_boot_argn(const char *name, void *p, int size) {
    assert(size == 4);
    if (strcmp(name, "data-persist")) return 0;
    memcpy(p, &requested, 4);
    return 1;
}
struct IOMemoryDescriptor {
    uint8_t *data;
    uint64_t length;
    int direction;
    int getDirection() const { return direction; }
    uint64_t getLength() const { return length; }
    uint64_t readBytes(uint64_t off, void *p, uint64_t n) {
        assert(off + n <= length);
        if (fault && off) --n;
        memcpy(p, data + off, n);
        return n;
    }
    uint64_t writeBytes(uint64_t off, const void *p, uint64_t n) {
        assert(off + n <= length);
        memcpy(data + off, p, n);
        return n;
    }
};
#include "cow_staged.inc"

extern "C" {
unsigned native_ufs_store_mode() { return offered; }
int native_ufs_store_open(uint64_t, uint64_t *, const char **) { ++storeAccess; return 0; }
int native_ufs_store_read(uint64_t, uint32_t, void *) { ++storeAccess; return 0; }
int native_ufs_store_readv(const NativeUfsStoreRun *, uint32_t) { ++storeAccess; return 0; }
unsigned native_ufs_store_gpt_check() { ++storeAccess; return 0; }
int native_ufs_store_write(uint64_t, uint32_t, const void *) { ++storeWrites; return 0; }
int native_ufs_store_write_cached(uint64_t, uint32_t, const void *) { ++storeWrites; return 0; }
int native_ufs_store_sync() { ++storeWrites; return 0; }
}

static constexpr uint64_t page = 4096;
static uint8_t packed[64 + 2 * page], buffer[dagu_data::kTransfer];
static uint8_t expected[2 * page];
static uint64_t completed;
static int status, calls;
static void complete(void *, void *, int result, uint64_t actual) {
    assert(!hostGate.held);
    completed = actual;
    status = result;
    ++calls;
}
static void transfer(NativeRamBlock &disk, bool write, uint64_t off, uint64_t bytes, int expect = 0) {
    assert(bytes <= sizeof(buffer));
    calls = 0;
    IOStorageCompletion cb = {nullptr, nullptr, complete};
    IOMemoryDescriptor desc = {buffer, bytes, write ? kIODirectionOut : kIODirectionIn};
    const int result = disk.doAsyncReadWrite(&desc, off / 512, bytes / 512, nullptr, &cb);
    if (expect == kIOReturnBadArgument || expect == kIOReturnNotReady) {
        assert(result == expect && !calls);
    } else {
        assert(result == kIOReturnSuccess && calls == 1 && status == expect);
        assert(completed == (expect ? 0 : bytes));
    }
    assert(!hostGate.held && storeWrites == 0);
}
static void put(uint64_t off, uint64_t value) { memcpy(packed + off, &value, 8); }

int main() {
    using namespace dagu_data;
    static_assert(kLimit == (512ULL << 20), "resident limit");
    assert(selectRoute(false, kLogical, 0, 0) == Route::Refuse);
    assert(selectRoute(true, kLogical + page, 0, 0) == Route::Refuse);
    assert(selectRoute(true, kLogical, 2, 2) == Route::Persistent);
    memcpy(packed, "DBRDISK1", 8);
    put(8, 1 | (page << 32)); put(16, kLogical); put(24, 2);
    put(32, 0); put(40, page); put(48, kLogical - page); put(56, page);
    memset(packed + 64, 0xa5, page);
    memset(packed + 64 + page, 0x5a, page);
    IOService provider = {packed, sizeof(packed)};
    NativeRamBlock disk;
    assert(disk.start(&provider));
    disk.attachStore();
    uint64_t base, size;
    uint8_t digest[32];
    assert(disk.seedInfo(&base, &size, digest) && !base && size == kLogical);
    bool readOnly = true;
    assert(!disk.reportWriteProtection(&readOnly) && !readOnly);
    transfer(disk, false, 0, sizeof(expected));
    memset(expected, 0xa5, page);
    assert(!memcmp(buffer, expected, sizeof(expected)));
    const auto startup = live;
    // Pending array, directory, row, first and second page. Every failure
    // must preserve both the disk bytes and its original allocation count.
    for (size_t i = 1; i <= 5; ++i) {
        failAt = allocations + i;
        memset(buffer, 0x11, 1024);
        transfer(disk, true, page - 512, 1024, kIOReturnNoMemory);
        failAt = 0;
        assert(live == startup);
        transfer(disk, false, 0, sizeof(expected));
        assert(!memcmp(buffer, expected, sizeof(expected)));
    }
    memset(buffer, 0x3c, 1024);
    transfer(disk, true, page - 512, 1024);
    memset(expected + page - 512, 0x3c, 1024);
    transfer(disk, false, 0, sizeof(expected));
    assert(!memcmp(buffer, expected, sizeof(expected)));
    const size_t resident = live;
    fault = true;
    memset(buffer, 0x5b, 1024);
    transfer(disk, true, page - 512, 1024, kIOReturnIOError);
    fault = false;
    transfer(disk, false, 0, sizeof(expected));
    assert(live == resident && !memcmp(buffer, expected, sizeof(expected)));
    memset(buffer, 0x66, 512);
    transfer(disk, true, kLogical - 512, 512);
    transfer(disk, false, kLogical - page, page);
    for (size_t i = 0; i < page; ++i) assert(buffer[i] == (i < page - 512 ? 0x5a : 0x66));
    transfer(disk, true, kLogical - 512, 1024, kIOReturnBadArgument);
    transfer(disk, false, kLogical, 512, kIOReturnBadArgument);
    transfer(disk, false, 0, 0, kIOReturnBadArgument);
    // Largest IOKit request, starts partway through a page and touches three rows.
    const uint64_t span = kTransfer * 3 - 512;
    for (size_t i = 0; i < sizeof(buffer); ++i) buffer[i] = uint8_t(i * 7);
    transfer(disk, true, span, sizeof(buffer));
    memset(buffer, 0, sizeof(buffer));
    transfer(disk, false, span, sizeof(buffer));
    for (size_t i = 0; i < sizeof(buffer); ++i) assert(buffer[i] == uint8_t(i * 7));
    assert(disk.doSynchronizeCache() == kIOReturnSuccess);
    assert(!storeAccess && !storeWrites);
    disk.stop(&provider);
    transfer(disk, true, 0, 512, kIOReturnNotReady);
    disk.free();
    assert(!live);
    // Reboot: the original base is not modified by the last session.
    NativeRamBlock next;
    assert(next.start(&provider));
    next.attachStore();
    transfer(next, false, 0, page);
    assert(!memcmp(buffer, packed + 64, page));
    next.free();
    assert(!live && !storeAccess && !storeWrites);

    // Small injected budget exercises the same cap accounting without wiring 512 MiB.
    Cow cow;
    SeedDisk seed = {};
    seed.bytes = kLogical;
    IOMemoryDescriptor d = {buffer, sizeof(buffer), kIODirectionOut};
    DaguCowOps ops = {&d};
    bool oom;
    constexpr unsigned limit = 65536 + 2 * page;
    assert(!cow.io(seed, true, 0, 512, ops, oom, limit - 1) && oom && !live);
    assert(cow.io(seed, true, 0, 512, ops, oom, limit) == 512 && !oom);
    assert(live == limit && cow.resident() == limit);
    assert(!cow.io(seed, true, 0, 8192, ops, oom, limit) && oom);
    assert(cow.io(seed, true, 0, 4096, ops, oom, limit) == 4096 && !oom);
    assert(!cow.io(seed, true, UINT64_MAX - 511, 512, ops, oom) && !oom);
    assert(!cow.io(seed, true, 512, kTransfer + 512, ops, oom) && !oom);
    assert(!cow.io(seed, true, 1, 512, ops, oom) && !oom);
    assert(!cow.io(seed, false, 0, 513, ops, oom) && !oom);
    cow.clear(ops); cow.clear(ops);
    assert(!live && !cow.resident());

    // Reject the upstream mode-1 null sparse.pages path and a refused mode 2.
    for (unsigned mode = 1; mode <= 3; ++mode) {
        requested = mode;
        offered = mode == 1 ? mode : 0;
        NativeRamBlock bad;
        assert(!bad.start(&provider));
        bad.free();
    }
    assert(!live && !storeAccess && !storeWrites);
    // Explicit persistent request, but missing store: never mount a blank Data fallback.
    requested = offered = 2;
    NativeRamBlock missing;
    assert(missing.start(&provider));
    missing.attachStore();
    assert(!missing.seedInfo(&base, &size, digest));
    transfer(missing, true, 0, 512, kIOReturnNotReady);
    missing.free();
    assert(!live && storeAccess == 2 && !storeWrites);
    puts("PASS dagu NativeRamBlock COW, 16 GiB seed, 512 MiB budget, 0 physical writes");
}
