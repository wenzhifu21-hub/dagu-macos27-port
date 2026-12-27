// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include "SeedDisk.h"

// NativeRamBlock's gate serializes all access. No persistent-store interface
// is passed here. The immutable seed (including its identity) survives writes.
namespace dagu_data {
constexpr uint64_t kLogical = 16ULL << 30;
constexpr uint64_t kLimit = 512ULL << 20;
constexpr uint64_t kTransfer = 4ULL << 20;

enum class Route { Refuse, Volatile, Persistent };

inline Route selectRoute(bool packed, uint64_t bytes, uint32_t requested, unsigned storeMode)
{
    if (!packed || bytes != kLogical) return Route::Refuse;
    if (requested == 0 && storeMode == 0) return Route::Volatile;
    // Mode 1 restores to sparse.pages, absent on large seeds. An unavailable
    // persistent store must never silently produce a fresh volatile system.
    if (requested == 2 && storeMode == 2) return Route::Persistent;
    return Route::Refuse;
}

// One 64 KiB directory, one 4 KiB pointer table per dirty 2 MiB region.
// All three levels are charged against the budget. Allocations are zeroed.
// A write stages at most one request, publishes only after every copy succeeds
// and can replace a page even when all of the resident budget is in use.
class Cow {
    static constexpr uint64_t kPage = 4096, kEntries = 512;
    static constexpr uint64_t kRows = kLogical / (kPage * kEntries);
    static constexpr uint64_t kMaxRows = kTransfer / (kPage * kEntries) + 1;
    static_assert(sizeof(uint8_t *) == 8, "64-bit block device");
    struct Row { uint8_t *page[kEntries]; };
    static_assert(sizeof(Row) == kPage, "COW table size");
    Row **rows = nullptr;
    uint64_t used = 0;

    uint8_t *lookup(uint64_t page) const
    {
        Row *row = rows ? rows[page / kEntries] : nullptr;
        return row ? row->page[page % kEntries] : nullptr;
    }

    const uint8_t *resolve(const SeedDisk &seed, uint64_t page) const
    {
        static const uint8_t zero[kPage] = {};
        const uint8_t *p = lookup(page);
        if (!p) p = seed.find(page);
        return p ? p : zero;
    }

public:
    uint64_t resident() const { return used; }

    // Ops supplies allocate(bytes), release(ptr, bytes), read and copy. The
    // last two match IOMemoryDescriptor::readBytes and writeBytes respectively.
    template<class Ops>
    uint64_t io(const SeedDisk &seed, bool write, uint64_t offset, uint64_t length,
                Ops &ops, bool &noMemory, uint64_t limit = kLimit)
    {
        noMemory = false;
        if (seed.bytes != kLogical || !length || length > kTransfer ||
            (offset & 511) || (length & 511) || offset > seed.bytes ||
            length > seed.bytes - offset || limit > kLimit) return 0;
        if (!write) {
            uint64_t done = 0;
            while (done < length) {
                const uint64_t at = offset + done, skip = at % kPage;
                const uint64_t n = length - done < kPage - skip ? length - done : kPage - skip;
                const uint64_t got = ops.copy(done, resolve(seed, at / kPage) + skip, n);
                if (got > n) break;
                done += got;
                if (got != n) break;
            }
            return done;
        }
        const uint64_t first = offset / kPage, last = (offset + length - 1) / kPage;
        const uint64_t start = first / kEntries, count = last / kEntries - start + 1;
        const size_t directory = kRows * sizeof(Row *);
        const size_t staging = (last - first + 1) * sizeof(uint8_t *);
        uint64_t need = rows ? 0 : directory;
        for (uint64_t i = 0; i < count; ++i)
            if (!rows || !rows[start + i]) need += sizeof(Row);
        for (uint64_t page = first; page <= last; ++page)
            if (!lookup(page)) need += kPage;
        if (used > limit || need > limit - used) { noMemory = true; return 0; }

        auto **pending = static_cast<uint8_t **>(ops.allocate(staging));
        if (!pending) { noMemory = true; return 0; }
        Row **dest = rows ? rows : static_cast<Row **>(ops.allocate(directory));
        Row *newRows[kMaxRows] = {};
        bool ok = dest != nullptr;
        for (uint64_t i = 0; ok && i < count; ++i) {
            if (!dest[start + i]) {
                newRows[i] = static_cast<Row *>(ops.allocate(sizeof(Row)));
                ok = newRows[i] != nullptr;
            }
        }
        noMemory = !ok;
        uint64_t done = 0;
        for (uint64_t page = first; ok && page <= last; ++page) {
            uint8_t *p = static_cast<uint8_t *>(ops.allocate(kPage));
            if (!p) { noMemory = true; ok = false; break; }
            pending[page - first] = p;
            const uint64_t skip = (offset + done) % kPage;
            const uint64_t n = length - done < kPage - skip ? length - done : kPage - skip;
            if (n != kPage) memcpy(p, resolve(seed, page), kPage);
            ok = ops.read(done, p + skip, n) == n;
            done += n;
        }
        if (ok) {
            rows = dest;
            for (uint64_t i = 0; i < count; ++i)
                if (newRows[i]) rows[start + i] = newRows[i];
            for (uint64_t page = first; page <= last; ++page) {
                uint8_t *&slot = rows[page / kEntries]->page[page % kEntries];
                if (slot) ops.release(slot, kPage);
                slot = pending[page - first];
            }
            used += need;
        } else {
            for (uint64_t page = first; page <= last; ++page)
                if (pending[page - first]) ops.release(pending[page - first], kPage);
            for (uint64_t i = 0; i < count; ++i)
                if (newRows[i]) ops.release(newRows[i], sizeof(Row));
            if (!rows && dest) ops.release(dest, directory);
        }
        ops.release(pending, staging);
        return ok ? length : 0;
    }

    template<class Ops> void clear(Ops &ops)
    {
        if (!rows) return;
        for (uint64_t i = 0; i < kRows; ++i) {
            Row *row = rows[i];
            if (!row) continue;
            for (auto *p : row->page) if (p) ops.release(p, kPage);
            ops.release(row, sizeof(Row));
        }
        ops.release(rows, kRows * sizeof(Row *));
        rows = nullptr;
        used = 0;
    }
};
} // namespace dagu_data
