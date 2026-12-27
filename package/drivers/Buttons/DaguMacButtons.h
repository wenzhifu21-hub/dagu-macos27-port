/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* macOS only. Drive this once per good PMIC sample with the debounced mask.
 * The existing 10 ms polling thread provides the timebase. No sleeps on the HID work loop.
 * As on pipa, the volume chord opens Accessibility Shortcuts, where the user can select
 * Accessibility Keyboard. Nothing is sent at boot or on a synthetic bus-fault release. */
#ifndef DAGU_MAC_BUTTONS_H
#define DAGU_MAC_BUTTONS_H
#include "DaguButtonsCore.h"

// Internal commands on dagu_hid_button_send. They are outside the Consumer mask
// and select only the fixed shortcut and its release, never arbitrary HID keys.
constexpr uint32_t DAGU_A11Y_DOWN = 0x100u;
constexpr uint32_t DAGU_A11Y_UP = 0x200u;

static inline bool dagu_mac_shortcut_report(uint32_t command, uint8_t (&report)[9])
{
    if (command != DAGU_A11Y_DOWN && command != DAGU_A11Y_UP) return false;
    for (uint8_t &byte : report) byte = 0;
    report[0] = 1;  // boot keyboard report ID
    if (command == DAGU_A11Y_DOWN) {
        report[1] = 0x0c;  // left Option + left Command
        report[3] = 0x3e;  // F5
    }
    return true;
}

class DaguMacButtons {
    using Send = int32_t (*)(uint32_t);
    static constexpr uint32_t volume = DAGU_BTN_VOLUME_UP | DAGU_BTN_VOLUME_DOWN;
    static constexpr uint32_t chordTicks = (150u + DAGU_BUTTONS_POLL_MS - 1u) / DAGU_BUTTONS_POLL_MS;
    static constexpr uint32_t pressTicks = (100u + DAGU_BUTTONS_POLL_MS - 1u) / DAGU_BUTTONS_POLL_MS;
    enum Phase { Normal, WaitSecond, Both, WaitMenu, Shortcut, Power };
    Phase phase = Normal;
    uint32_t ticks = 0, previous = 0, requested = 0, delivered = 0;

    // Retry a failed release. Do not replay an old press when HID comes online.
    bool consumer(uint32_t mask, Send send)
    {
        if (requested == mask && delivered != mask) mask = 0;
        else requested = mask;
        if (delivered != mask && send(mask) != 0) return false;
        delivered = mask;
        return true;
    }

public:
    void sample(uint32_t mask, Send send)
    {
        mask &= volume | DAGU_BTN_POWER;
        const uint32_t last = previous;
        previous = mask;

        if (phase == Shortcut) {
            if (!mask && ++ticks < pressTicks) return;
            ticks = pressTicks;
            if (send(DAGU_A11Y_UP) != 0) return;
            phase = Normal;
        }
        if (phase == WaitMenu) {
            // A new key cancels an unissued shortcut, especially the power key.
            phase = Normal;
            if (!mask) {
                if (++ticks < chordTicks) phase = WaitMenu;
                else if (send(DAGU_A11Y_DOWN) == 0) {
                    phase = Shortcut;
                    ticks = 0;
                }
                return;
            }
        }
        if ((mask & DAGU_BTN_POWER) || phase == Power) {
            // Never reinterpret power combinations as a chord when power lifts first.
            phase = mask ? Power : Normal;
            consumer(mask, send);
            return;
        }
        if (mask == volume || phase == Both) {
            phase = Both;
            if (!consumer(0, send) || mask) return;
            phase = WaitMenu;
            ticks = 0;
            return;
        }
        if (phase == WaitSecond) {
            if (mask == last && ++ticks < chordTicks) return;
            phase = Normal;
            consumer(last, send);  // a quick tap gets both its press and release
            if (mask == last) return;
        }
        if (mask && !last) {
            phase = WaitSecond;
            ticks = 0;
            return;
        }
        consumer(mask, send);
    }

    // A dead observer bus is not a real lift. Suppress queued taps and chords.
    bool cancel(Send send)
    {
        if (phase == Shortcut && send(DAGU_A11Y_UP) != 0) return false;
        phase = Normal;
        previous = 0;
        return consumer(0, send);
    }
};
#endif /* DAGU_MAC_BUTTONS_H */
