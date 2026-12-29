// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the actual publisher with synthetic fuel data and an in-memory registry.
#include <stdio.h>
#include "types.h"
#include "fuel/DaguFuelGaugeCore.h"
#include "fuel/DaguFuelDisplay.h"
#define DAGU_POWER_SOURCE_HOST_TEST 1
#include "../source/DaguPowerSource.cpp"

static UINT32 checks;
#define CHECK(expr) do { ++checks; if (!(expr)) { \
    fprintf(stderr, "power source line %d: %s\n", __LINE__, #expr); return 1; \
} } while (0)

static DaguRawGauge half(UINT16 pct)
{
    return {true, 2981, 3920, 0, 100, 60, (UINT16)(pct * 45u), 4500, 5000, 8, pct, 65, 22};
}

// Model powerd's settled, uninterrupted no-increase-on-battery rule for two snapshots.
// Raw external power is tested by boolean object identity in BatteryTimeRemaining.m.
static INT32 stablePercent(Snapshot &prior, Snapshot &now)
{
    const INT32 a = prior.number("CurrentCapacity"), b = now.number("CurrentCapacity");
    if (prior.get("AppleRawExternalConnected") != kOSBooleanTrue &&
        now.get("AppleRawExternalConnected") != kOSBooleanTrue && b > a) return a;
    return b;
}

int main()
{
    DaguPmicSample pmic{};
    pmic.valid = pmic.usbinPresent = pmic.isCharging = true;
    dagu_power_source_publish(nullptr, &pmic);
    CHECK(gSource && !gSource->registrations && !gSource->flushes);
    CHECK(dagu_power_source_start() && dagu_power_source_match_status() == 0);
    auto &source = *gSource;
    Snapshot &visible = source.visible;
    DaguFuelSample sample{};
    auto a = half(50), b = half(50);

#if DAGU_MACOS27_BATTERY_DISPLAY
    for (UINT8 mask = 0; mask < 3; ++mask) {
        dagu_fg_combine(mask & 1u ? &a : nullptr, mask & 2u ? &b : nullptr, &sample);
        dagu_power_source_publish(&sample, &pmic);
        CHECK(!source.registrations && !source.flushes);
    }
    source.failNextFlush = true;
    dagu_fg_combine(&a, &b, &sample);
    dagu_power_source_publish(&sample, &pmic);
    CHECK(source.flushes == 1 && !source.registrations && !visible.count);
    CHECK(dagu_power_source_match_status() == 0);
#endif
    dagu_fg_combine(&a, &b, &sample);
    dagu_power_source_publish(&sample, &pmic);
    CHECK(source.registrations == 1 && dagu_power_source_match_status() == 1);
    CHECK(IOService::getPMRootDomain()->notifications == 1);
    CHECK(visible.number("CurrentCapacity") == 50 && visible.number("MaxCapacity") == 100);
    CHECK(visible.number("AppleRawCurrentCapacity") == 4500);
    CHECK(visible.number("AppleRawMaxCapacity") == 9000);
    CHECK(visible.number("NominalChargeCapacity") == 9000);
    CHECK(visible.number("DesignCapacity") == 10000);
    CHECK(visible.number("InstantAmperage") == -200);
    CHECK(visible.number("Temperature") == 2500);
    CHECK(visible.number("TimeRemaining") == 22);
    CHECK(visible.get("IsCharging") == kOSBooleanTrue);
    CHECK(visible.get("ExternalConnected") == kOSBooleanTrue);
#if DAGU_MACOS27_BATTERY_DISPLAY
    CHECK(source.first.get("BatteryInstalled") == kOSBooleanTrue);
    CHECK(source.first.number("CurrentCapacity") == 50 && source.first.number("MaxCapacity") == 100);
    CHECK(source.first.get("AppleRawExternalConnected") == kOSBooleanTrue);
    CHECK(source.first.get("FullyCharged") == kOSBooleanFalse);
    CHECK(source.first.get("CapacityEstimated") == kOSBooleanFalse);
    CHECK(visible.number("Amperage") == -120);
#else
    CHECK(source.first.count == 0);
    CHECK(visible.number("AppleRawExternalConnected") == 1 && visible.number("FullyCharged") == 0);
    CHECK(visible.get("CapacityEstimated") == nullptr);
    CHECK(visible.number("Amperage") == -200);
#endif
    Snapshot prior = visible;
    a = b = half(51);
    dagu_fg_combine(&a, &b, &sample);
    dagu_power_source_publish(&sample, &pmic);
    CHECK(visible.number("CurrentCapacity") == 51);
    CHECK(stablePercent(prior, visible) == (DAGU_MACOS27_BATTERY_DISPLAY ? 51 : 50));
    CHECK(IOService::getPMRootDomain()->notifications == 1);

    // A dropout must not turn either half into a whole pack or stop adapter reporting.
    pmic.isCharging = pmic.usbinPresent = false;
    a = half(4);
    b = half(98);
    for (UINT8 mask = 1; mask <= 2; ++mask) {
        dagu_fg_combine(mask == 1u ? &a : nullptr, mask == 2u ? &b : nullptr, &sample);
        CHECK(sample.valid && sample.gaugesOnline == mask && sample.fccMah == 4500);
        dagu_power_source_publish(&sample, &pmic);
        CHECK(visible.get("ExternalConnected") == kOSBooleanFalse);
        CHECK(IOService::getPMRootDomain()->notifications == 2);
#if DAGU_MACOS27_BATTERY_DISPLAY
        CHECK(visible.get("CapacityEstimated") == kOSBooleanTrue);
        CHECK(visible.get("AppleRawExternalConnected") == kOSBooleanFalse);
        CHECK(visible.get("AtCriticalLevel") == kOSBooleanFalse);
        CHECK(visible.number("CurrentCapacity") == 51 && visible.number("TimeRemaining") == 0xffff);
        CHECK(visible.number("AppleRawCurrentCapacity") == 4590 && visible.number("AppleRawMaxCapacity") == 9000);
        CHECK(visible.number("NominalChargeCapacity") == 9000 && visible.number("DesignCapacity") == 10000);
        CHECK(visible.number("Amperage") == -120 && visible.number("InstantAmperage") == -200);
#else
        CHECK(visible.number("CurrentCapacity") == sample.rsocPct);
        CHECK(visible.number("AppleRawMaxCapacity") == 4500 && visible.number("DesignCapacity") == 5000);
        CHECK(visible.number("Amperage") == -100);
#endif
    }
    for (UINT32 i = 0; i != 120; ++i) dagu_power_source_publish(nullptr, nullptr);
    CHECK(visible.number("CurrentCapacity") == (DAGU_MACOS27_BATTERY_DISPLAY ? 51 : 98));
    CHECK(visible.number("TimeRemaining") == 0xffff && source.registrations == 1);
    a = b = half(4);
    a.currInstRaw = b.currInstRaw = (UINT16)(INT16)-105;
    a.currAvgRaw = b.currAvgRaw = (UINT16)(INT16)-75;
    dagu_fg_combine(&a, &b, &sample);
    dagu_power_source_publish(&sample, &pmic);
    CHECK(visible.number("CurrentCapacity") == 4 && visible.number("AppleRawCurrentCapacity") == 360);
    CHECK(visible.number("TimeRemaining") == 65 && visible.get("AtCriticalLevel") == kOSBooleanTrue);
    CHECK(visible.number("InstantAmperage") == 210);
    CHECK(visible.number("Amperage") == (DAGU_MACOS27_BATTERY_DISPLAY ? 150 : 210));
    CHECK(visible.number("AppleRawMaxCapacity") == 9000);
    pmic.isFull = pmic.usbinPresent = true;
    a = b = half(99);
    dagu_fg_combine(&a, &b, &sample);
    dagu_power_source_publish(&sample, &pmic);
    CHECK(IOService::getPMRootDomain()->notifications == 3 && source.registrations == 1);
#if DAGU_MACOS27_BATTERY_DISPLAY
    CHECK(visible.get("CapacityEstimated") == kOSBooleanFalse);
    CHECK(visible.get("FullyCharged") == kOSBooleanTrue);
    CHECK(visible.get("AppleRawExternalConnected") == kOSBooleanTrue);
    pmic.isFull = false;
    a = half(50);
    b = half(51);
    a.dcMah = b.dcMah = 0;
    DaguFuelSample display{};
    auto publish = [&] {
        dagu_fg_combine(&a, &b, &sample);
        daguFuelForDisplay(a, b, sample, display);
        dagu_power_source_publish(display.valid ? &display : nullptr, &pmic);
    };
    publish();
    CHECK(sample.designMah == 9000 && sample.rsocPct == 50);
    CHECK(visible.number("DesignCapacity") == 10000 && visible.number("CurrentCapacity") == 51);
    a.dcMah = b.dcMah = 4500;
    publish();
    CHECK(display.valid && visible.number("DesignCapacity") == 9000);
    b.dcMah = 0xffff;
    publish();
    CHECK(visible.number("DesignCapacity") == 9500);
    a.dcMah = 5000;
    b.dcMah = 5000;
    a.fccMah = 3000;
    b.fccMah = 4000;
    a.rsoc = 0;
    b.rsoc = 100;
    a.rmMah = 0;
    b.rmMah = 4000;
    publish();
    CHECK(display.rsocPct == 58 && sample.rsocPct == 57);
    CHECK(visible.number("DesignCapacity") == 10000 && visible.number("CurrentCapacity") == 58);
    a.rsoc = 0xffff;
    publish();
    CHECK(!display.valid && sample.valid && visible.get("CapacityEstimated") == kOSBooleanTrue);
    a.rsoc = 0;
    a.fccMah = 0;
    publish();
    CHECK(!display.valid && visible.number("CurrentCapacity") == 58);
    a.fccMah = 0xffff;
    publish();
    CHECK(!display.valid && sample.valid);
    a.fccMah = 3000;
    a.rmMah = 0xffff;
    publish();
    CHECK(!display.valid && sample.valid);
    a = b = half(64);
    publish();
    CHECK(display.valid && visible.number("CurrentCapacity") == 64);
    CHECK(visible.get("CapacityEstimated") == kOSBooleanFalse);
    for (UINT32 first = 0; first <= 100; ++first) {
        for (UINT32 second = 0; second <= 100; ++second) {
            a = half((UINT16)first);
            b = half((UINT16)second);
            dagu_fg_combine(&a, &b, &sample);
            daguFuelForDisplay(a, b, sample, display);
            CHECK(display.valid && display.rsocPct == (first + second + 1u) / 2u);
            CHECK(display.tempDeciC == sample.tempDeciC && display.fccMah == sample.fccMah &&
                  display.currentMa == sample.currentMa && sample.rsocPct == (first + second) / 2u);
        }
    }
#else
    CHECK(visible.number("FullyCharged") == 1 && visible.number("AppleRawExternalConnected") == 1);
#endif
    source.stop(IOService::getPMRootDomain());
    printf("dagu power source %s: %u checks passed\n",
           DAGU_MACOS27_BATTERY_DISPLAY ? "macOS" : "iPadOS", (unsigned)checks);
    return 0;
}
