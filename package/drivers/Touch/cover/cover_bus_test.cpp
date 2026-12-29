// SPDX-License-Identifier: BSD-2-Clause-Patent
// No physical MMIO or OS input. Link the real GENI SE, I2C and synchronous bus.
#include "Nanosic803Bus.h"
#if __STDC_HOSTED__
#include <stdio.h>
#endif

static UINT32 checks;
#define CHECK(x) do { ++checks; if (!(x)) return __LINE__; } while (0)

using Result = N803ReadResult;
constexpr auto keys = N803Port::Keyboard, pointer = N803Port::Pointer;
constexpr UINT64 keyboardId = 0x100000001ull, pointerId = 0x200000001ull;
enum class Failure { None, TxDoneEarly, TxNack, RxNack, Cancel, Abort };

// The mock only supplies peripheral registers. No test implementation of the
// bus, FIFO packing, locking, timeouts or packet processing is linked.
struct Model {
    QcomGeniI2cBus bus = {};
    UINT8 frame[72] = {0x57, 0, 0x39, 5}; // room to simulate a FIFO overrun
    UINT32 txLen = 0, rxLen = 0, irq = 0, available = 0, pos = 0;
    UINT32 wire = 68, burst = 5, invalidTail = 0;
    UINT32 accesses = 0, tx = 0, rx = 0, commands = 0, words = 0, cancels = 0, aborts = 0;
    bool initialized = false, receiving = false, bad = false;
    bool separateDone = false, explicitFour = false, delayed = false, waitOnce = false;
    bool prematureLast = false;
    Failure failure = Failure::None;
    VOID (*duringRead)(VOID *) = nullptr;
    VOID *context = nullptr;

    bool init()
    {
        const QcomGeniIo io = {this, rd, wr};
        const QcomGeniI2cBusConfig cfg = {0x38, 32, 0, nullptr}; // deliberately different default
        initialized = qcom_i2c_bus_init(&bus, &io, &cfg) == QCOM_I2C_OK;
        accesses = 0;
        return initialized;
    }

    bool idle() const
    {
        return !bad && !daguMmioLockHeld(&bus.lock) && !qcom_geni_i2c_busy(&bus.eng) &&
               !bus.eng.rxBuffer && !bus.eng.txBuffer && !available;
    }

    UINT32 nextIrq()
    {
        if (irq || !receiving) return irq;
        if (failure == Failure::Cancel || failure == Failure::Abort) return 0;
        if (failure == Failure::RxNack && pos) {
            receiving = false;
            return irq = QCOM_GENI_M_CMD_DONE_EN | (1u << 9);
        }
        if (available || pos > wire || wire > sizeof frame || !burst) {
            bad = true;
            return 0;
        }
        available = wire - pos;
        if (available > 4*burst) {
            available = 4*burst;
            return irq = QCOM_GENI_M_RX_FIFO_WATERMARK_EN;
        }
        if (separateDone && available) return irq = QCOM_GENI_M_RX_FIFO_LAST_EN;
        receiving = false;
        waitOnce = delayed && available;
        return irq = QCOM_GENI_M_CMD_DONE_EN | (available ? QCOM_GENI_M_RX_FIFO_LAST_EN : 0u);
    }

    static UINT32 rd(VOID *ctx, UINT32 reg)
    {
        auto &m = *static_cast<Model *>(ctx);
        ++m.accesses;
        if (m.initialized && !daguMmioLockHeld(&m.bus.lock)) m.bad = true;
        switch (reg) {
            case SE_GENI_FW_REVISION: return QCOM_GENI_PROTO_I2C << QCOM_GENI_FW_PROTO_SHIFT;
            case SE_GENI_SER_M_CLK_CFG: return QCOM_I2C_CLK_CFG_400K;
            case SE_I2C_SCL_COUNTERS: return QCOM_I2C_SCL_COUNTERS_400K;
            case SE_GENI_HW_PARAM_0: case SE_GENI_HW_PARAM_1: return 16u << 16;
            case SE_GENI_M_IRQ_STATUS: return m.nextIrq();
            case SE_GENI_RX_FIFO_STATUS: {
                if (m.waitOnce) { m.waitOnce = false; return 0; }
                UINT32 value = (m.available + 3u) / 4u;
                if (m.available && (m.prematureLast || m.pos + m.available == m.wire)) {
                    UINT32 valid = m.available % 4u;
                    if (!valid && m.explicitFour) valid = 4u;
                    if (m.invalidTail) valid = m.invalidTail;
                    value |= QCOM_GENI_RX_FIFO_LAST | (valid << QCOM_GENI_RX_FIFO_LAST_VALID_SHIFT);
                }
                return value;
            }
            case SE_GENI_RX_FIFOn: {
                if (!m.available) { m.bad = true; return 0; }
                ++m.words;
                UINT32 word = 0;
                for (UINT32 k = 0; k < 4 && m.available; ++k, --m.available)
                    word |= (UINT32)m.frame[m.pos++] << (8*k);
                return word;
            }
            default: return 0;
        }
    }

    static VOID wr(VOID *ctx, UINT32 reg, UINT32 value)
    {
        auto &m = *static_cast<Model *>(ctx);
        ++m.accesses;
        if (!m.initialized) return;
        if (!daguMmioLockHeld(&m.bus.lock)) m.bad = true;
        constexpr UINT32 addr = 0x4cu << QCOM_GENI_I2C_ADDRESS_SHIFT;
        constexpr UINT32 write = (1u << QCOM_GENI_M_OPCODE_SHIFT) | addr | QCOM_GENI_I2C_STOP_STRETCH;
        constexpr UINT32 read = (2u << QCOM_GENI_M_OPCODE_SHIFT) | addr;
        switch (reg) {
            case SE_GENI_M_IRQ_CLEAR: m.irq &= ~value; break;
            case SE_GENI_TX_TRANS_LEN: m.txLen = value; break;
            case SE_GENI_RX_TRANS_LEN: m.rxLen = value; break;
            case SE_GENI_M_CMD0:
                if (value == write) {
                    if (m.txLen != 1 || m.receiving || m.available) m.bad = true;
                    ++m.tx;
                    m.pos = 0;
                    m.txLen = 0;
                    m.irq = QCOM_GENI_M_TX_FIFO_WATERMARK_EN;
                    if (m.failure == Failure::TxDoneEarly) m.irq = QCOM_GENI_M_CMD_DONE_EN;
                    if (m.failure == Failure::TxNack) m.irq = QCOM_GENI_M_CMD_DONE_EN | (1u << 9);
                } else if (value == read) {
                    if (m.rxLen != 68 || m.commands != m.rx + 1 || m.receiving) m.bad = true;
                    ++m.rx;
                    m.rxLen = 0;
                    m.receiving = true;
                    if (m.duringRead) m.duringRead(m.context);
                } else m.bad = true;
                break;
            case SE_GENI_TX_FIFOn:
                if (value != 0x4c || m.commands != m.rx || m.commands >= m.tx) m.bad = true;
                ++m.commands;
                m.irq = QCOM_GENI_M_CMD_DONE_EN;
                break;
            case SE_GENI_M_CMD_CTRL_REG:
                m.receiving = false;
                if (value == QCOM_GENI_M_CMD_CANCEL) {
                    ++m.cancels;
                    if (m.failure != Failure::Abort) m.irq = QCOM_GENI_M_CMD_CANCEL_EN;
                } else if (value == QCOM_GENI_M_CMD_ABORT) {
                    ++m.aborts;
                    m.irq = QCOM_GENI_M_CMD_ABORT_EN;
                } else m.bad = true;
                break;
            case SE_GENI_TX_WATERMARK_REG: case SE_GENI_RX_WATERMARK_REG:
            case SE_GENI_RX_RFR_WATERMARK_REG: case SE_GENI_M_IRQ_EN:
                break;
            default: m.bad = true; // no clock, reset or pin setup by the adapter
        }
    }
};

struct Rig {
    Model model;
    N803Stream stream;
    N803InputPermit permit;
    UINT32 events = 0, active = 0, released = 0;
    bool bad = false, failNext = false, nested = false;

    bool begin()
    {
        if (!model.init() || !stream.bind(keys, keyboardId, N803_KEYS)) return false;
        permit = {stream.generation(), true, true};
        return read() == Result::Accepted && !events && stream.ready() == N803_KEYS;
    }

    Result read(UINT64 ms = 0)
    {
        return N803InputBus::read(&model.bus, stream, permit, ms, *this);
    }

    INT32 operator()(N803Port port, UINT64 service, const UINT8 *p, UINT32 n)
    {
        if (!p || !n || daguMmioLockHeld(&model.bus.lock) ||
            (port == keys ? service != keyboardId : service != pointerId)) {
            bad = true;
            return -1;
        }
        if (nested) {
            nested = false;
            if (read() != Result::Skipped) bad = true;
        }
        ++events;
        bool down = false;
        if (p[0] == 5 && n == 9 && port == keys) down = p[3] != 0;
        else if (p[0] == 6 && n == 3 && port == keys) down = p[1] != 0;
        else if (p[0] == 2 && n == 8 && port == pointer) down = p[1] || p[2] || p[4] || p[6];
        else if (p[0] == 0x19 && n == 21 && port == pointer) down = p[1] || (p[2] & 1u);
        else bad = true;
        if (down) ++active;
        else ++released;
        if (failNext) { failNext = false; return -1; }
        return 0;
    }

    bool press()
    {
        model.frame[6] = 4;
        return read(1) == Result::Accepted && active == 1 && events == 1 && model.idle() && !bad;
    }
};

static INT32 gates()
{
    Rig r;
    CHECK(r.model.init());
    r.permit = {r.stream.generation(), true, true};
    CHECK(r.read() == Result::Skipped); // no endpoint
    CHECK(r.stream.bind(keys, keyboardId, N803_KEYS));
    CHECK(r.read() == Result::Skipped); // queued before bind
    r.permit = {};
    CHECK(r.read() == Result::Skipped);
    r.permit = {r.stream.generation(), false, true};
    CHECK(r.read() == Result::Skipped);
    r.permit = {r.stream.generation(), true, false};
    CHECK(r.read() == Result::Skipped);
    CHECK(r.stream.suspend(0, r));
    r.permit = {r.stream.generation(), true, true};
    CHECK(r.read() == Result::Skipped); // even with current generation
    CHECK(r.stream.resume());
    CHECK(r.read() == Result::Skipped);
    CHECK(!r.model.accesses && !r.events);
    r.permit.generation = r.stream.generation();
    r.model.context = &r;
    r.model.duringRead = [](VOID *ctx) {
        auto &owner = *static_cast<Rig *>(ctx);
        if (owner.read() != Result::Skipped) owner.bad = true;
    };
    CHECK(r.read() == Result::Accepted && !r.bad);
    r.nested = true;
    CHECK(r.press() && !r.nested && r.model.tx == 2 && r.model.rx == 2);
    CHECK(r.stream.suspend(2, r) && r.released == 1);
    const UINT32 old = r.model.accesses;
    r.permit.generation = r.stream.generation();
    CHECK(r.read() == Result::Skipped && r.model.accesses == old && r.events == 2);
    return 0;
}

static INT32 exactPackets()
{
    for (UINT32 burst = 1; burst <= 16; ++burst) {
        for (UINT32 flags = 0; flags < 6; ++flags) {
            Rig r;
            Model &m = r.model;
            m.burst = burst;
            m.explicitFour = (flags & 1u) != 0;
            m.separateDone = (flags >> 1) == 1;
            m.delayed = (flags >> 1) == 2;
            CHECK(r.begin() && r.press());
            CHECK(m.tx == 2 && m.rx == 2 && m.commands == 2 && m.words == 34);
            CHECK(m.bus.eng.rxDone == 68 && m.bus.eng.done == 2 && !m.bus.eng.failed);
            m.frame[3] = m.frame[6] = 0;
            CHECK(r.read() == Result::Accepted && r.events == 1); // quiet is not an all-up
            m.frame[3] = 5;
            m.frame[6] = 7;
            m.frame[67] = 0xf0; // malformed tail after a valid press
            CHECK(r.read() == Result::Rejected && r.events == 2 && r.active == 1 && r.released == 1);
            CHECK(m.idle() && !r.bad && !r.stream.ready());
        }
    }
    return 0;
}

static INT32 truncated()
{
    // Without LAST_VALID accounting the final three lengths look like
    // 17 complete FIFO words. Each prefix is deliberately zero-padded.
    for (UINT32 length = 0; length < 68; ++length) {
        for (UINT32 burst = 1; burst <= 16; ++burst) {
            Rig r;
            Model &m = r.model;
            m.burst = burst;
            m.separateDone = (burst % 2u) != 0u;
            CHECK(r.begin() && r.press());
            m.wire = length;
            m.frame[6] = 6;
            CHECK(r.read(2) == Result::TransportError);
            CHECK(m.bus.eng.rxDone == length && m.bus.eng.error == QcomGeniI2cErrNoData);
            CHECK(m.idle() && !r.bad && r.active == 1 && r.released == 1);
            CHECK(!r.stream.ready() && !r.stream.pending());
            const UINT32 old = m.accesses;
            CHECK(r.read(3) == Result::Skipped && old == m.accesses);
            m.wire = 68;
            r.permit.generation = r.stream.generation();
            CHECK(r.read(4) == Result::Accepted && !r.stream.ready() && r.events == 2);
            m.frame[6] = 0;
            CHECK(r.read(5) == Result::Accepted && r.stream.ready() == N803_KEYS);
            m.frame[6] = 7;
            CHECK(r.read(6) == Result::Accepted && r.active == 2 && r.events == 3 && m.idle());
        }
    }
    return 0;
}

static INT32 badFifo()
{
    for (UINT32 i = 0; i < 8; ++i) {
        Rig r;
        CHECK(r.begin() && r.press());
        Model &m = r.model;
        if (i < 3) m.invalidTail = i + 5;
        else if (i == 3) m.prematureLast = true;
        else m.wire = 69 + i - 4;
        m.separateDone = (i & 1u) != 0;
        m.frame[6] = 9;
        CHECK(r.read(2) == Result::TransportError);
        CHECK(m.bus.eng.error == QcomGeniI2cErrNoData && m.idle());
        CHECK(!r.bad && r.released == 1 && r.active == 1);
    }
    return 0;
}

static INT32 failures()
{
    const Failure cases[] = {Failure::TxDoneEarly, Failure::TxNack, Failure::RxNack,
                             Failure::Cancel, Failure::Abort};
    for (const auto fault : cases) {
        Rig r;
        CHECK(r.begin() && r.press());
        Model &m = r.model;
        m.failure = fault;
        m.frame[6] = 5;
        CHECK(r.read(2) == Result::TransportError);
        CHECK(r.events == 2 && r.released == 1 && !r.bad && m.idle());
        CHECK(m.cancels == (fault == Failure::Cancel || fault == Failure::Abort ? 1u : 0u));
        CHECK(m.aborts == (fault == Failure::Abort ? 1u : 0u));
        m.failure = Failure::None;
        r.permit.generation = r.stream.generation();
        m.frame[6] = 0;
        CHECK(r.read(3) == Result::Accepted && r.stream.ready() == N803_KEYS && m.idle());
    }
    Rig r;
    CHECK(r.begin() && r.press());
    QcomGeniI2cBus empty = {};
    r.failNext = true;
    CHECK(N803InputBus::read(&empty, r.stream, r.permit, 10, r) == Result::TransportError);
    CHECK(r.stream.pending() == N803_KEYS && r.released == 1 && r.active == 1);
    const UINT32 old = r.model.accesses;
    CHECK(!r.stream.tick(17, r) && r.released == 1);
    CHECK(r.stream.tick(18, r) && r.released == 2 && r.active == 1);
    r.permit.generation = r.stream.generation();
    CHECK(N803InputBus::read(nullptr, r.stream, r.permit, 19, r) == Result::TransportError);
    CHECK(r.released == 2 && old == r.model.accesses && !r.bad);
    return 0;
}

static INT32 staleAndRevoked()
{
    const UINT32 lengths[] = {8u, 65u, 68u};
    for (const auto n : lengths) {
        Rig r;
        CHECK(r.begin() && r.press());
        r.model.wire = n;
        r.model.context = &r;
        r.model.duringRead = [](VOID *ctx) {
            auto &owner = *static_cast<Rig *>(ctx);
            if (!owner.stream.detach(keys, keyboardId) ||
                !owner.stream.bind(keys, keyboardId + 1, N803_KEYS)) owner.bad = true;
        };
        const UINT64 captured = r.permit.generation;
        CHECK(r.read(2) == Result::Rejected);
        CHECK(!r.bad && r.events == 1 && !r.released && r.model.idle());
        CHECK(r.stream.generation() == captured + 2 && !r.stream.ready());
    }
    Rig r;
    CHECK(r.begin() && r.press());
    r.model.context = &r;
    r.model.duringRead = [](VOID *ctx) { static_cast<Rig *>(ctx)->permit.ordinaryInputAllowed = false; };
    r.model.frame[6] = 7;
    CHECK(r.read(2) == Result::Rejected && r.active == 1 && r.released == 1 && !r.bad);
    const UINT32 old = r.model.accesses;
    CHECK(r.read(3) == Result::Skipped && old == r.model.accesses);
    return 0;
}

static INT32 channels()
{
    const UINT32 modes[] = {N803_MOUSE, N803_PAD};
    for (const auto mode : modes) {
        Rig r;
        Model &m = r.model;
        CHECK(m.init());
        CHECK(r.stream.bind(keys, keyboardId, N803_KEYS | N803_CONSUMER));
        CHECK(r.stream.bind(pointer, pointerId, mode));
        r.permit = {r.stream.generation(), true, true};
        m.frame[12] = 6;
        m.frame[17] = 2;
        m.frame[25] = 0x19;
        CHECK(r.read() == Result::Accepted && r.stream.ready() == (N803_KEYS | N803_CONSUMER | mode));
        m.frame[6] = 4;
        m.frame[13] = 0xe9;
        m.frame[18] = 1;
        m.frame[19] = 8;
        m.frame[27] = 7;
        m.frame[28] = 3;
        m.frame[45] = 1;
        CHECK(r.read(1) == Result::Accepted && r.active == 3 && r.events == 3);
        m.wire = 64;
        CHECK(r.read(2) == Result::TransportError && r.events == 6 && r.released == 3);
        CHECK(!r.bad && m.idle() && !r.stream.ready());
    }
    return 0;
}

int main()
{
    INT32 rc = gates();
    if (!rc) rc = exactPackets();
    if (!rc) rc = failures();
    if (!rc) rc = staleAndRevoked();
    if (!rc) rc = channels();
    if (!rc) rc = truncated();
    if (!rc) rc = badFifo();
#if __STDC_HOSTED__
    if (rc) printf("FAIL Nanosic 803 GENI input line %d after %u assertions\n", rc, checks);
    else printf("PASS Nanosic 803 GENI input, %u assertions\n", checks);
#endif
    return rc ? 1 : 0;
}
