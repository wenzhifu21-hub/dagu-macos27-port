// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <stdio.h>
#include <initializer_list>
#include "DaguUsbRoot.h"

using namespace dagu_cdc;
static RootWire wire;
static UINT8 transfer[requestBytes + maxPages*4096], target[maxPages*4096];
static unsigned checks;
#define CHECK(expr) do { ++checks; if (!(expr)) { printf("FAIL %d: %s\n", __LINE__, #expr); return 1; } } while (0)

static void fresh()
{
    memset(&wire, 0, sizeof(wire));
    wire.feed(reinterpret_cast<const UINT8 *>("DAGUH"), 5);
    wire.feed(reinterpret_cast<const UINT8 *>("I01"), 3);
}

struct FakeController {
    UINT32 dctl = DWC3_DCTL_RUN_STOP | 0x10F00000u;
    UINT32 dsts = 0, writes = 0, badAccess = 0;
    UINT32 rd(UINT32 offset) {
        if (offset == DWC3_DCTL) return dctl;
        if (offset == DWC3_DSTS) return dsts;
        ++badAccess;
        return 0;
    }
    void wr(UINT32 offset, UINT32 value) {
        if (offset != DWC3_DCTL) ++badAccess;
        ++writes;
        dctl = value;
    }
};

struct FakePhy {
    mutable UINT32 offsets[3] = {}, values[3] = {}, count = 0;
    void pwr(UINT32 offset, UINT32 value) const {
        if (count < 3) {
            offsets[count] = offset;
            values[count] = value;
        }
        ++count;
    }
};

int main()
{
    FakePhy phy;
    tuneHsPhy(phy);
    CHECK(phy.count == 3);
    CHECK(phy.offsets[0] == 0x6c && phy.values[0] == 0x67);
    CHECK(phy.offsets[1] == 0x70 && phy.values[1] == 0xcf);
    CHECK(phy.offsets[2] == 0x74 && phy.values[2] == 0x73);
    CHECK(reuseHsPhy(true, 0) && !reuseHsPhy(false, 0));
    CHECK(!reuseHsPhy(true, 1) && !reuseHsPhy(false, 1));
    FakeController hw;
    UINT32 elapsed = 0;
    hw.dctl = DWC3_DCTL_CSFTRST;
    CHECK(!waitForCoreReset(hw, [&](UINT32 us) { elapsed += us; }));
    CHECK(elapsed == 500000u && hw.writes == 0u);
    elapsed = 0;
    CHECK(waitForCoreReset(hw, [&](UINT32 us) {
        elapsed += us;
        if (elapsed >= 15u) hw.dctl &= ~DWC3_DCTL_CSFTRST;
    }));
    CHECK(elapsed == 15u && !hw.badAccess);
    hw = {};
    elapsed = 0;
    CHECK(disconnectRoot(hw, [&](UINT32 us) {
        elapsed += us;
        if (elapsed >= 150u && !(hw.dctl & DWC3_DCTL_RUN_STOP))
            hw.dsts = DWC3_DSTS_DEVCTRLHLT;
    }));
    CHECK(elapsed == 150u && hw.dctl == 0x10F00000u && hw.writes == 1u && !hw.badAccess);
    hw = {};
    elapsed = 0;
    CHECK(!disconnectRoot(hw, [&](UINT32 us) { elapsed += us; }));
    CHECK(elapsed == 5000u && hw.dctl == 0x10F00000u && hw.writes == 1u && !hw.badAccess);

    // The mount path can cancel before enumeration, between successful
    // reads, or while an OUT completion is pending. Never reconnect.
    for (auto phase : {RootWire::Waiting, RootWire::Idle, RootWire::Pending,
                       RootWire::Receiving, RootWire::Done, RootWire::Failed}) {
        wire.phase = phase;
        wire.abort();
        wire.resetBus();
        wire.feed(reinterpret_cast<const UINT8 *>("DAGUHI01"), 8);
        CHECK(wire.state() == RootWire::Failed && !wire.begin(0, 1));
    }
    memset(&wire, 0, sizeof(wire));
    const UINT64 end = rootBytes / 4096;
    CHECK(validCompletion(2, bulkBytes-8, 0, bulkBytes));
    CHECK(validCompletion(0, 0, 0, 0));
    CHECK(!validCompletion(1, 0, 0, 0));
    CHECK(!validCompletion(0, 1, 0, 0));
    CHECK(!validCompletion(0, 0, 1, bulkBytes));
    CHECK(!validCompletion(0, bulkBytes + 1, 0, bulkBytes));
    CHECK(!validCompletion(0, 1u<<28, 0, bulkBytes));
    CHECK(!wire.begin(0,1));
    wire.resetBus();
    wire.feed(reinterpret_cast<const UINT8 *>("command\r"), 8);
    CHECK(wire.state() == RootWire::Failed);
    fresh();
    CHECK(!wire.begin(0,0) && !wire.begin(0,33) && !wire.begin(end,1));
    CHECK(!wire.begin(end-1,2) && !wire.begin(~UINT64(0),32));
    UINT32 sequence = 0;
    for (UINT32 n : {1u, 2u, 7u, 8u, 31u, 32u}) {
        for (UINT32 chunk : {1u, 23u, 24u, 64u, 511u, 512u, 8192u, 32768u}) {
            UINT64 first = sequence ? end - n : 0;
            CHECK(wire.begin(first,n));
            CHECK(!wire.begin(0,1));
            CHECK(wire.advance(RootWire::Pending, RootWire::Receiving));
            CHECK(!wire.take(target,n));
            CHECK(!memcmp(wire.request, "DAGURD01", 8));
            ++sequence;
            CHECK(!memcmp(wire.request+8, &sequence, 4));
            CHECK(!memcmp(wire.request+12, &n, 4));
            CHECK(!memcmp(wire.request+16, &first, 8));
            memcpy(transfer,wire.request,requestBytes);
            for (UINT32 i = 0; i < n*4096; ++i) transfer[requestBytes+i] = UINT8(i+sequence);
            const UINT32 size = requestBytes + n*4096;
            for (UINT32 i = 0; i < size; i += chunk) {
                wire.feed(transfer + i, size-i < chunk ? size-i : chunk);
            }
            CHECK(wire.state() == RootWire::Done);
            CHECK(!wire.take(nullptr,n) && !wire.take(target,n+1));
            CHECK(wire.take(target,n) && wire.state() == RootWire::Idle);
            CHECK(!memcmp(transfer+requestBytes, target, n*4096));
        }
    }
    for (unsigned failure = 0; failure < 8; ++failure) {
        fresh();
        CHECK(wire.begin(0,1));
        CHECK(wire.advance(RootWire::Pending, RootWire::Receiving));
        memcpy(transfer,wire.request,requestBytes);
        wire.feed(transfer, 11);
        CHECK(!wire.take(target,1));
        if (failure < 3) {
            transfer[11 + failure*5] ^= 1;
            wire.feed(transfer+11,13);
        } else if (failure == 3) wire.resetBus();
        else if (failure == 4) wire.abort();
        else if (failure == 5) wire.feed(transfer+11, 4096+14);
        else if (failure == 6) wire.feed(nullptr, 1);
        else wire.feed(transfer+11, bulkBytes+1);
        wire.feed(transfer+11, 4096+13);
        CHECK(wire.state() == RootWire::Failed);
        CHECK(!wire.take(target,1) && !wire.begin(0,1));
    }
    fresh();
    wire.sequence = 0xffffffff;
    CHECK(!wire.begin(0,1));
    printf("PASS USB root: %u checks\n", checks);
    return 0;
}
