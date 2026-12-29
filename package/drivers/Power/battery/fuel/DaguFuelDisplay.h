// SPDX-License-Identifier: BSD-2-Clause-Patent
// Build a private copy for IOPMPowerSource while both raw values are still
// available. The frozen hub sample and the temperature policy use the original.
#ifndef DAGU_FUEL_DISPLAY_H
#define DAGU_FUEL_DISPLAY_H
#include "types.h"
#include "DaguFuelGaugeCore.h"

static inline UINT32 daguDisplayDesignMah(UINT16 dc)
{
    // MiCode/kernel_devicetree dagu-sm8250.dtsi assigns 5,000,000 uAh per gauge.
    // The 4,500 mAh FCC weight in dual_fuel_gauge_class_dagu.c serves another purpose.
    return dc == 0u || dc == DAGU_FG_UNKNOWN ? 5000u : (UINT32)dc;
}

static inline VOID daguFuelForDisplay(const DaguRawGauge &master, const DaguRawGauge &slave,
                                       const DaguFuelSample &combined, DaguFuelSample &display)
{
    const UINT32 design = daguDisplayDesignMah(master.dcMah) + daguDisplayDesignMah(slave.dcMah);
    const UINT32 fcc = (UINT32)master.fccMah + slave.fccMah;
    const UINT32 remaining = (UINT32)master.rmMah + slave.rmMah;
    if (!combined.valid || combined.gaugesOnline != 3u || !master.ok || !slave.ok ||
        master.rsoc > 100u || slave.rsoc > 100u || !master.fccMah || !slave.fccMah ||
        fcc >= DAGU_FG_UNKNOWN || remaining >= DAGU_FG_UNKNOWN || design >= DAGU_FG_UNKNOWN) {
        dagu_fuel_sample_zero(&display);
        return;
    }
    display = combined;
    display.designMah = (UINT16)design;
    // Match the two integer rounding steps in Xiaomi's normal SOC display path.
    const UINT32 a = (UINT32)master.fccMah * 100u / fcc;
    display.rsocPct = (UINT8)((a * master.rsoc + (100u - a) * slave.rsoc + 50u) / 100u);
}
#endif
