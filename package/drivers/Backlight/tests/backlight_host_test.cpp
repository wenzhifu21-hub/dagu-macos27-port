// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the full board driver, including the production ramp and GENI
// interface. Only the platform operations below use host memory.
#ifdef KERNEL
#error Device-free fixture only
#endif
#include "types.h"
#include <stdio.h>
#include <stdlib.h>
#include "DualKtz8866.cpp"
#if DAGU_MACOS27_BACKLIGHT
#include "DaguBacklightWork.h"
#endif

#define CHECK(e) do { if (!(e)) { fprintf(stderr, "backlight line %d: %s\n", __LINE__, #e); exit(1); } } while (0)

namespace {
struct FakePanel {
    UINT8 reg[2][32];
    UINT32 order[16];
    UINT32 attempts[2];
    UINT32 absent, unreadable, failRead, failWrite, discardWrite, interruptAt;
    UINT32 reads, writes, elapsed;
    BOOL noGcc, noVote, noHwen, latched, enabled;
    VOID (*interrupt)();

    VOID seed(UINT32 i, UINT16 code) {
        reg[i][8] = code ? 0x4f : 0x0f;
        reg[i][4] = code & 7u;
        reg[i][5] = (UINT8)(code >> 3);
    }
    UINT32 value(UINT32 i) const {
        return (reg[i][8] & 0x40u) ? ((UINT32)reg[i][5] << 3) | (reg[i][4] & 7u) : 0;
    }
} panel;
DaguMmioWindow clockWindow;
UINT32 engine[2][0x4000 / 4];

UINT32 indexFor(UINT64 base) {
    CHECK(base == 0xa8c000u || base == 0xa84000u);
    return base == 0xa8c000u ? 0 : 1;
}
VOID resetPanel(UINT16 code = 1000) {
    panel = {};
    gChip[0] = {};
    gChip[1] = {};
    gReady = false;
    gLevel = gErrors = 0;
#if DAGU_MACOS27_BACKLIGHT
    gPowered = gKnown = gWriting = false;
#endif
    panel.seed(0, code);
    panel.seed(1, code);
}
} // namespace

VOID IODelay(UINT32 us) { panel.elapsed += us; }
DaguMmioWindow *qcomGccWindow() { return panel.noGcc ? nullptr : &clockWindow; }
BOOL qcomGccVoteSet(UINT32 reg, UINT32 bits, UINT32 *readback) {
    CHECK(reg == 0x52008 && bits == 0x02bc0000);
    *readback = panel.noVote ? 0 : bits;
    return !panel.noVote;
}
BOOL qcomTlmmSetOut(UINT32 tile, UINT32 gpio, BOOL high) {
    CHECK(tile == QCOM_TLMM_WEST && gpio == 139 && high);
    panel.latched = !panel.noHwen;
    return panel.latched;
}
BOOL qcomTlmmConfig(UINT32 tile, UINT32 gpio, UINT32 fn, UINT32 pull, UINT32 drv, BOOL oe) {
    CHECK(tile == QCOM_TLMM_WEST && gpio == 139 && panel.latched);
    CHECK(!fn && pull == QCOM_TLMM_PULL_NONE && drv == QCOM_TLMM_DRV_6MA && oe);
    panel.enabled = true;
    return true;
}
BOOL daguMmioMapOnce(DaguMmioWindow *win, UINT64 base, UINT32 bytes, UINT32 flags) {
    CHECK(bytes == 0x4000 && flags == DAGU_MMIO_CACHE_INHIBIT);
    win->phys = base;
    win->bytes = bytes;
    win->va = (volatile UINT8 *)engine[indexFor(base)];
    win->state = DAGU_MMIO_STATE_READY;
    return true;
}
INT32 qcom_i2c_bus_init(QcomGeniI2cBus *bus, const QcomGeniIo *io, const QcomGeniI2cBusConfig *cfg) {
    CHECK(cfg->address == 0x11 && cfg->timeoutUs == 20000 && cfg->udelay);
    bus->eng.io = *io;
    const auto i = indexFor(static_cast<DaguMmioWindow *>(io->ctx)->phys);
    ++panel.attempts[i];
    return (panel.absent & (1u << i)) ? QCOM_I2C_ERR_PROTO : QCOM_I2C_OK;
}
INT32 qcom_i2c_read_reg8(QcomGeniI2cBus *bus, UINT8 addr, UINT8 reg, UINT8 *value) {
    CHECK(addr == 0x11 && reg < 32 && panel.enabled && panel.elapsed >= 5000);
    const auto i = indexFor(static_cast<DaguMmioWindow *>(bus->eng.io.ctx)->phys);
    ++panel.reads;
    if (panel.reads == panel.failRead || (panel.unreadable & (1u << i))) return QCOM_I2C_ERR_BUS;
    *value = panel.reg[i][reg];
    return QCOM_I2C_OK;
}
INT32 qcom_i2c_write_reg8(QcomGeniI2cBus *bus, UINT8 addr, UINT8 reg, UINT8 value) {
    CHECK(addr == 0x11 && (reg == 4 || reg == 5 || reg == 8) && panel.enabled && panel.elapsed >= 5000);
    const auto i = indexFor(static_cast<DaguMmioWindow *>(bus->eng.io.ctx)->phys);
    const auto n = ++panel.writes;
    panel.order[(n - 1) % 16] = (i << 16) | ((UINT32)reg << 8) | value;
    if (n == panel.failWrite) return QCOM_I2C_ERR_BUS;
    if (n != panel.discardWrite) panel.reg[i][reg] = value;
    if (n == panel.interruptAt && panel.interrupt) panel.interrupt();
    return QCOM_I2C_OK;
}

static VOID checkBothProfiles() {
    resetPanel();
    CHECK(dagu_bl_init() && !panel.writes && panel.enabled && panel.elapsed == 5000);
    for (UINT32 i = 0; i <= 2048; ++i) {
        const UINT32 level = i > 2047 ? 2047 : i;
        panel.writes = 0;
        CHECK(dagu_bl_set_brightness(i) && panel.writes == 6 && dagu_bl_get_brightness() == level);
        if (level) CHECK(kBlRemap[level] >= kBlRemap[level - 1]);
        for (UINT32 j = 0; j < 2; ++j) {
            const UINT32 chip = j << 16;
            CHECK(panel.value(j) == kBlRemap[level]);
            CHECK(panel.order[j * 3] == (chip | 0x800u | (level ? 0x4fu : 0x0fu)));
            CHECK(panel.order[j * 3 + 1] == (chip | 0x400u | (kBlRemap[level] & 7u)));
            CHECK(panel.order[j * 3 + 2] == (chip | 0x500u | (kBlRemap[level] >> 3)));
        }
    }
    resetPanel();
    panel.noGcc = true;
    CHECK(!dagu_bl_init() && !panel.reads && !panel.writes);
    resetPanel();
    panel.absent = 3;
    CHECK(!dagu_bl_init() && !panel.writes);
    panel.absent = 0;
    CHECK(dagu_bl_init() && panel.attempts[0] == 2 && panel.attempts[1] == 2);
}

#if DAGU_MACOS27_BACKLIGHT
namespace {
using Work = DaguBacklightWork;
volatile UINT32 lid;

VOID checkProbe() {
    UINT32 level = 0;
    for (UINT32 i = 0; i <= 2047; ++i) {
        resetPanel(kBlRemap[i]);
        CHECK(dagu_bl_init() && dagu_bl_confirmed(&level) && panel.writes == 0);
        CHECK(level <= 2047 && kBlRemap[level] == kBlRemap[i]);
        if (i) CHECK(level >= 2);
    }
    resetPanel(1009);
    CHECK(dagu_bl_init() && dagu_bl_confirmed(&level) && level == 100);
    resetPanel();
    panel.reg[0][8] = panel.reg[1][8] = 0x0f;
    CHECK(dagu_bl_init() && dagu_bl_confirmed(&level) && level == 0);
    resetPanel();
    panel.seed(1, 816);
    CHECK(dagu_bl_init() && !dagu_bl_confirmed(&level) && !panel.writes);
    resetPanel();
    panel.reg[1][8] = 0x43;
    CHECK(dagu_bl_init() && !dagu_bl_confirmed(&level) && !panel.writes);
    resetPanel();
    panel.reg[1][4] = panel.reg[1][5] = panel.reg[1][8] = 0xff;
    CHECK(!dagu_bl_init() && !dagu_bl_confirmed(&level) && !panel.writes);
    for (UINT32 n = 1; n <= 6; ++n) {
        resetPanel();
        panel.failRead = n;
        CHECK(!dagu_bl_init() && !dagu_bl_confirmed(&level) && !panel.writes);
        CHECK(dagu_bl_init() && dagu_bl_confirmed(&level) && level == 98);
    }
    resetPanel();
    panel.noVote = true;
    CHECK(!dagu_bl_init() && !panel.reads && !panel.writes);
    panel.noVote = false;
    panel.noHwen = true;
    CHECK(!dagu_bl_init() && !panel.reads && !panel.writes);
    resetPanel();
    panel.unreadable = 3;
    CHECK(!dagu_bl_init() && !dagu_bl_set_brightness(307) && !panel.writes);
    Work w;
    w.begin(&lid);
    CHECK(!w.known && w.delayMs == 20);
    CHECK(w.step(true) == Work::Unconfirmed && w.delayMs == 80);
    CHECK(w.step(true) == Work::Unconfirmed && !w.delayMs);
    CHECK(w.step(true) == Work::Idle && !panel.writes);
    panel.unreadable = 0;
    w.post(307, 0);
    CHECK(w.step(false) == Work::Written && w.known && w.applied == 307);
    resetPanel();
    panel.unreadable = 2;
    CHECK(!dagu_bl_init());
    Work recovered;
    recovered.begin(&lid);
    panel.unreadable = 0;
    CHECK(recovered.step(true) == Work::Observed && recovered.applied == 98);
    CHECK(!recovered.delayMs && !panel.writes);
}

VOID checkRecovery() {
    for (UINT32 i = 0; i < 2; ++i) {
        resetPanel();
        panel.absent = 1u << i;
        CHECK(!dagu_bl_init() && !dagu_bl_set_brightness(1023) && !panel.writes);
        CHECK(!dagu_bl_set_brightness(0) && panel.value(i) == 1000 && panel.value(1-i) == 0);
        panel.absent = 0;
        CHECK(dagu_bl_set_brightness(1023) && panel.attempts[i] > 1);
        CHECK(panel.value(0) == 1801 && panel.value(1) == 1801);
    }
    for (UINT32 k = 0; k < 3; ++k) for (UINT32 n = 1; n <= 6; ++n) {
        resetPanel(k == 2 ? 0 : 1000);
        CHECK(dagu_bl_init());
        Work w;
        w.begin(&lid);
        CHECK(w.known && w.applied == (k == 2 ? 0u : 98u));
        if (k == 0) panel.failWrite = n;
        if (k == 1) panel.failRead = panel.reads + n;
        if (k == 2) panel.discardWrite = n;
        w.post(1023, 0);
        CHECK(w.step(false) == Work::Unconfirmed && !w.known && w.delayMs == 20);
        if (k == 2) CHECK(!panel.value(0) && !panel.value(1));
        CHECK(w.step(true) == Work::Written && w.known && w.applied == 1023 && !w.delayMs);
        CHECK(panel.value(0) == 1801 && panel.value(1) == 1801);
    }
    for (UINT32 n = 1; n <= 6; ++n) {
        resetPanel();
        CHECK(dagu_bl_init());
        Work w;
        w.begin(&lid);
        panel.failWrite = n;
        w.post(0, 0);
        CHECK(!w.postRestore());
        CHECK(w.step(false) == Work::Unconfirmed && !w.known && w.delayMs == 20);
        CHECK(panel.value(n <= 3 ? 1 : 0) == 0);
        CHECK(w.step(true) == Work::Written && !w.applied && !panel.value(0) && !panel.value(1));
        CHECK(w.postRestore() && w.step(false) == Work::Written && w.applied == 98);
    }
}

VOID checkQueue() {
    resetPanel(0);
    CHECK(dagu_bl_init());
    Work w;
    w.begin(&lid);
    CHECK(w.known && !w.applied && !panel.writes);
    lid = 1;
    CHECK(w.step(false) == Work::Written && !w.postRestore());
    lid = 0;
    (void)w.step(false);
    CHECK(!panel.value(0) && !panel.value(1));
    CHECK(w.postRestore() && w.step(false) == Work::Written && w.applied == 307);
    CHECK(w.postRestore() && w.step(false) == Work::Idle);
    w.post(1023, 32);
    CHECK(w.step(false) == Work::Waiting && w.delayMs == 16);
    CHECK(w.step(true) == Work::Written && w.applied == 665);
    lid = 1;
    CHECK(w.step(false) == Work::Written && !w.applied && !w.delayMs);
    const auto writes = panel.writes;
    w.post(421, 0);
    w.post(98, 0);
    CHECK(w.step(false) == Work::Idle && w.desired == 98 && !w.applied && panel.writes == writes);
    lid = 0;
    CHECK(w.step(false) == Work::Written && w.applied == 98);
    w.post(0, 32);
    CHECK(w.step(false) == Work::Waiting);
    CHECK(w.step(true) == Work::Written && w.applied == 49);
    CHECK(w.step(true) == Work::Written && !w.applied && !w.delayMs);
    CHECK(w.step(true) == Work::Idle);
    CHECK(w.postRestore() && w.step(false) == Work::Written && w.applied == 98);
    w.post(0, 32);
    CHECK(w.step(false) == Work::Waiting);
    CHECK(w.step(true) == Work::Written && w.applied == 49);
    CHECK(w.postRestore() && w.step(false) == Work::Written && w.applied == 98);
    CHECK(w.step(true) == Work::Idle && w.applied == 98);
    w.post(0, 5000);
    CHECK(w.step(false) == Work::Waiting);
    for (UINT32 i = 0; i < 313; ++i) CHECK(w.step(true) == Work::Written);
    CHECK(!w.applied && !w.delayMs);
    CHECK(w.postRestore() && w.step(false) == Work::Written && w.applied == 98);
    panel.failWrite = panel.writes + 4;
    w.post(0, 0);
    CHECK(w.step(false) == Work::Unconfirmed && !w.known);
    CHECK(w.postRestore() && w.step(false) == Work::Written && w.applied == 98);
    CHECK(panel.value(0) == 1000 && panel.value(1) == 1000);
    w.post(1023, 0);
    panel.failWrite = panel.writes + 4;
    CHECK(w.step(false) == Work::Unconfirmed);
    w.post(0, 0);
    CHECK(w.step(true) == Work::Written && !w.applied && !w.delayMs);
    CHECK(!panel.value(0) && !panel.value(1));
}

VOID checkInterruptions() {
    for (UINT32 n = 1; n <= 6; ++n) {
        resetPanel();
        CHECK(dagu_bl_init());
        Work w;
        w.begin(&lid);
        panel.interruptAt = n;
        panel.interrupt = [] { lid = 1; };
        w.post(1023, 0);
        CHECK(w.step(false) == Work::Unconfirmed);
        CHECK(!panel.value(0) && !panel.value(1));
        CHECK(w.step(false) == Work::Written && !w.applied);
        lid = 0;
        CHECK(w.step(false) == Work::Written && w.applied == 1023);
    }
    resetPanel();
    CHECK(dagu_bl_init());
    Work w;
    w.begin(&lid);
    static Work *active;
    active = &w;
    panel.interruptAt = 2;
    panel.interrupt = [] { active->post(0, 0); };
    w.post(1023, 0);
    CHECK(w.step(false) == Work::Unconfirmed && !panel.value(0) && !panel.value(1));
    CHECK(w.step(false) == Work::Written && !w.applied && !w.delayMs);
    active = nullptr;
    resetPanel();
    CHECK(dagu_bl_init());
    panel.interruptAt = 2;
    panel.interrupt = [] { CHECK(!dagu_bl_set_brightness(98)); };
    CHECK(dagu_bl_set_brightness(1023));
    CHECK(panel.value(0) == 1801 && panel.value(1) == 1801 && panel.writes == 6);
}
} // namespace
#endif

int main() {
    checkBothProfiles();
#if DAGU_MACOS27_BACKLIGHT
    checkProbe();
    checkRecovery();
    checkQueue();
    checkInterruptions();
    puts("PASS macOS dual KTZ8866, probe/readback, retry, lid, fade, interruption");
#else
    resetPanel();
    panel.absent = 2;
    CHECK(dagu_bl_init() && dagu_bl_set_brightness(1023));
    CHECK(panel.value(0) == 1801 && panel.value(1) == 1000 && panel.writes == 3);
    puts("PASS iPadOS dual KTZ8866, legacy single-engine fallback");
#endif
    return 0;
}
