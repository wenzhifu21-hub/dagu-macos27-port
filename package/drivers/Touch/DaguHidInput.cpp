// SPDX-License-Identifier: BSD-2-Clause-Patent
// The dagu touch screen's owned HID device (Xiaomi Pad 5 Pro 12.4, SM8250-AC).
// On macOS 27.3 the first contact drives an absolute mouse, with optional two-finger wheel input.
// Only iPadOS uses the ten-finger report and SpringBoard edge handling below.
// Started by DaguTouchProbe.cpp after `dagu-touch=1`; frames arrive from DaguTouchRuntime.cpp through
// dagu_hid_touch_send(). Layout follows the reference touch stack (SM8250_UniXNU-tb371fc ShengHidInput/
// NativeHidInput.cpp). The generated IOHIDDevice declaration follows the selected kernel ABI.
/* A kernel TU: IOKit/XNU headers first (they define BOOL/boolean_t and their own width types), then the
 * project headers, which reuse those names. */
#include <IOKit/IOService.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOWorkLoop.h>
/* Generated for the selected kernel (21H461 or 26C5035r). */
#include <IOKit/hid/IOHIDDevice.h>
#include <libkern/c++/OSArray.h>
#include <libkern/c++/OSIterator.h>
#include <libkern/c++/OSString.h>
#include <string.h>
#include "types.h"
#include "debug/DebugUtil.h"
#include "DaguTouchBoard.h"
#include "Hx83121.h"
#include "DaguHidInput.h"
#include "DaguHidReport.h"
#if defined(DAGU_MACOS27_HID)
#include <pexpert/pexpert.h>
#include "DaguMacPointer.h"
#include "DaguMacButtons.h"
#endif
#include "DaguButtonsCore.h"
#include "Display/DaguHidStage.h"

namespace {

#if defined(DAGU_MACOS27_HID)
constexpr UINT32 kFingers = 1u;
#else
constexpr UINT32 kFingers = DAGU_TOUCH_HID_FINGERS;
constexpr UINT32 kReportBytes = DAGU_TOUCH_HID_REPORT_BYTES;
constexpr auto packReport = dagu_hid_touch_pack;
#endif
constexpr UINT32 kReportId = DAGU_TOUCH_HID_REPORT_ID;
/* Report 2: the Consumer collection's four one-bit buttons (Menu, Power, Volume+, Volume-). */
constexpr UINT32 kConsumerReportId = 2u;

/* Report 3: a ten-finger Touch Screen collection. Each finger carries Tip Switch, Touch Valid, Contact
 * Identifier, X and Y; the report ends with Contact Count. Touch Valid (0x47) is the finger confidence:
 * IOHIDEventDriver turns a finger transducer whose value is 0 into a hand (palm), which multi-finger and
 * system edge gestures ignore, so every finger, down or lifting, sends 1. Coordinates arrive normalised to
 * 0..32767 by dagu_hid_touch_send(). */
#define DAGU_FINGER_DESC \
    0x09, 0x22, 0xa1, 0x02,                                                             \
    0x09, 0x42, 0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x01, 0x81, 0x02,              \
    0x09, 0x47, 0x81, 0x02,                                                             \
    0x75, 0x06, 0x95, 0x01, 0x81, 0x03,                                                 \
    0x09, 0x51, 0x75, 0x08, 0x95, 0x01, 0x15, 0x00, 0x26, 0xff, 0x00, 0x81, 0x02,       \
    0x05, 0x01, 0x09, 0x30, 0x15, 0x00, 0x26, 0xff, 0x7f, 0x75, 0x10, 0x95, 0x01,       \
        0x81, 0x02,                                                                     \
    0x09, 0x31, 0x81, 0x02,                                                             \
    0x05, 0x0d,                                                                         \
    0xc0

/* Combined descriptor (matching NativeHidInput.cpp on iPadOS 17.7.11-21H461):
 *   1. Keyboard (0x01/0x06, Report 1) + Consumer (Report 2) FIRST — required so the in-kernel
 *      com.apple.iokit.IOHIDEventDriver ("HID Keyboard Driver" personality) matches IOHIDInterface
 *      directly, instead of falling through to the DriverKit AppleUserHIDDrivers dext (which times
 *      out waiting for its user server on this board).
 *   2. Digitizer / Touch Screen (0x0D/0x04, Report 3) SECOND — usageGuard then publishes
 *      Built-In/DisplayIntegrated + PrimaryUsagePage=0x0D/PrimaryUsage=4 on the matched
 *      IOHIDEventDriver so backboardd routes Report 3 finger frames as built-in touch. */
const UINT8 kTouchDescriptor[] = {
    /* Keyboard + Consumer collection (Report ID 1 & 2) */
    0x05, 0x01, 0x09, 0x06, 0xa1, 0x01, 0x85, 0x01,
    0x05, 0x07, 0x19, 0xe0, 0x29, 0xe7, 0x15, 0x00, 0x25, 0x01,
    0x75, 0x01, 0x95, 0x08, 0x81, 0x02,
    0x75, 0x08, 0x95, 0x01, 0x81, 0x03,
    0x19, 0x00, 0x29, 0x65, 0x15, 0x00, 0x25, 0x65,
    0x75, 0x08, 0x95, 0x06, 0x81, 0x00,
#if defined(DAGU_MACOS27_HID)
    0xc0, 0x05, 0x0c, 0x09, 0x01, 0xa1, 0x01,  // separate consumer collection
#endif
    0x85, 0x02, 0x05, 0x0c, 0x09, 0x40, 0x09, 0x30, 0x09, 0xe9, 0x09, 0xea, 0x15, 0x00, 0x25, 0x01,
    0x75, 0x01, 0x95, 0x04, 0x81, 0x02,
    0x75, 0x04, 0x95, 0x01, 0x81, 0x03, 0xc0,
#if defined(DAGU_MACOS27_HID)
    /* Report 3: Generic Desktop Mouse, one button and two absolute 16-bit axes. */
    0x05, 0x01, 0x09, 0x02, 0xa1, 0x01, 0x09, 0x01, 0xa1, 0x00, 0x85, 0x03,
    0x05, 0x09, 0x09, 0x01, 0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x01, 0x81, 0x02,
    0x75, 0x07, 0x95, 0x01, 0x81, 0x03,
    0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x15, 0x00, 0x26, 0xff, 0x7f, 0x35, 0x00,
    0x46, 0xff, 0x7f, 0x75, 0x10, 0x95, 0x02, 0x81, 0x02,
    /* Report 4: signed relative wheel, emitted only with dagu-touch-scroll=1. */
    0x85, 0x04, 0x09, 0x38, 0x15, 0x81, 0x25, 0x7f, 0x35, 0x00, 0x45, 0x00,
    0x75, 0x08, 0x95, 0x01, 0x81, 0x06, 0xc0, 0xc0
#else
    /* Digitizer / Touch Screen collection (Report ID 3, 10 fingers) */
    0x05, 0x0d, 0x09, 0x04, 0xa1, 0x01, 0x85, 0x03,
    DAGU_FINGER_DESC, DAGU_FINGER_DESC, DAGU_FINGER_DESC, DAGU_FINGER_DESC, DAGU_FINGER_DESC,
    DAGU_FINGER_DESC, DAGU_FINGER_DESC, DAGU_FINGER_DESC, DAGU_FINGER_DESC, DAGU_FINGER_DESC,
    0x09, 0x54, 0x75, 0x08, 0x95, 0x01, 0x15, 0x00, 0x26, 0xff, 0x00, 0x81, 0x02, // Contact Count
    0xc0
#endif
};

/* Last COMMITTED report state (zero init: id 0 = no finger). A failed submit leaves it untouched so the next
 * frame regenerates the same tip-ups instead of silently losing them. Slots are indexed by report slot; the
 * contact identifiers themselves (1..10) only travel as byte values, and 0 is reserved for empty slots. */
#if !defined(DAGU_MACOS27_HID)
DaguHidTouchState gTouchState;
#endif
volatile UINT32 gReports;
volatile UINT32 gReportErrors;
volatile UINT32 gTipUps;

#if !defined(DAGU_MACOS27_HID)
/* Edge contacts (FromEdgeTip = 0x800, matching j716f/tb371fc on 21H461 IOHIDFamily-2031.120.4):
 * SpringBoard's bottom/edge gesture recognizers (unlock, Home, App Switcher) require contacts
 * starting within ~48 panel pixels of any screen edge to carry kIOHIDDigitizerEventFromEdgeTip
 * (0x800) for their entire lifetime (including lift). Stock IOHIDEventDriver never sets this bit;
 * wrap its dispatchEvent (IOHIDEventService vtable slot 198) in a per-instance vtable copy.
 *
 * TOUCH ONLY -- do not reuse, move or generalise this namespace. `gInstallStarted` below is a single
 * global latch: the first IOHIDEventDriver found wins, so calling install() from any other owned device
 * (M1 P0-4's three DaguSensorHid instances are keyboard-first too, and look identical from here) would
 * latch onto that device's driver and silently leave the digitizer without edge gestures. The motion
 * stack therefore carries its own copy of this technique in package/Sensors/hub/DaguSensorHid.cpp
 * (per-driver, three slots, no shared latch). Touch keeps this one; motion never touches it. */
namespace edge {

constexpr UINT32 kSlots = 224u;
constexpr UINT32 kDispatch = 198u;
constexpr UINT32 kGetType = 18u;
constexpr UINT32 kGetInteger = 23u;
constexpr UINT32 kSetInteger = 24u;
constexpr UINT32 kGetFixed = 25u;
constexpr UINT32 kContacts = 256u;
constexpr UINT32 kDigitizer = 11u;
constexpr UINT32 kFieldX = 0xB0000u;
constexpr UINT32 kFieldY = 0xB0001u;
constexpr UINT32 kFieldIndex = 0xB0005u;
constexpr UINT32 kFieldMask = 0xB0007u;
constexpr UINT32 kFieldTouch = 0xB0009u;
constexpr UINT32 kMaskTouch = 2u;
constexpr UINT32 kFromEdgeTip = 0x800u;

/* 48 panel px on X (1600) and 64 panel px on Y (2560) in IOHIDEvent's 0..65536 IOFixed space. */
constexpr INT32 kEdgeX = (INT32)((48ULL * 65536ULL) / DAGU_TOUCH_PANEL_W);
constexpr INT32 kEdgeY = (INT32)((64ULL * 65536ULL) / DAGU_TOUCH_PANEL_H);
constexpr UINT32 kEdgeLogLimit = 12u;

UINTN gOriginalDispatch = 0;
volatile BOOL gInstallStarted = false;
BOOL gFromEdge[kContacts] = {};
volatile UINT32 gStats[4] = {};   // [0] installed, [1] contacts begun, [2] edge contacts, [3] skipped

template <typename R, typename... A>
R call(VOID *object, UINT32 slot, A... args)
{
    return reinterpret_cast<R (*)(VOID *, A...)>((*reinterpret_cast<UINTN **>(object))[slot])(object, args...);
}

BOOL mark(VOID *child)
{
    if (call<UINT32, IOOptionBits>(child, kGetType, 0) != kDigitizer) return false;
    const UINT32 index = (UINT32)call<INT32, UINT32, IOOptionBits>(child, kGetInteger, kFieldIndex, 0);
    if (index >= kContacts) {
        gStats[3] = gStats[3] + 1u;
        return false;
    }
    const UINT32 mask = (UINT32)call<INT32, UINT32, IOOptionBits>(child, kGetInteger, kFieldMask, 0);
    const BOOL touch = call<INT32, UINT32, IOOptionBits>(child, kGetInteger, kFieldTouch, 0) != 0;
    if ((mask & kMaskTouch) != 0u && touch) {
        const INT32 x = call<INT32, UINT32, IOOptionBits>(child, kGetFixed, kFieldX, 0);
        const INT32 y = call<INT32, UINT32, IOOptionBits>(child, kGetFixed, kFieldY, 0);
        gFromEdge[index] = (x < kEdgeX || x > 65536 - kEdgeX || y < kEdgeY || y > 65536 - kEdgeY);
        const UINT32 begun = gStats[1] + 1u;
        gStats[1] = begun;
        if (gFromEdge[index]) gStats[2] = gStats[2] + 1u;
        if (begun <= kEdgeLogLimit) {
            LOG_DEBUG(TAG_TOUCH, TOUCH_HID,
                      "edge begin #%u idx=%u mask=0x%x x=%d y=%d edge=%d (edged=%u skip=%u)\n", begun,
                      index, mask, x, y, gFromEdge[index] ? 1 : 0, gStats[2], gStats[3]);
        }
    }
    const BOOL edged = gFromEdge[index];
    if (edged) {
        call<VOID, UINT32, INT32, IOOptionBits>(child, kSetInteger, kFieldMask, (INT32)(mask | kFromEdgeTip), 0);
    }
    if (!touch && (mask & kMaskTouch) != 0u) gFromEdge[index] = false;
    return edged;
}

VOID dispatch(IOService *self, OSObject *event, IOOptionBits options)
{
    if (event != nullptr && call<UINT32, IOOptionBits>(event, kGetType, 0) == kDigitizer) {
        /* IOHIDEvent::_children sits at +24 in IOHIDFamily-2031.120.4. */
        OSArray *children = *reinterpret_cast<OSArray **>(reinterpret_cast<UINT8 *>(event) + 24);
        if (children != nullptr && OSDynamicCast(OSArray, children) != nullptr && children->getCount() > 0u) {
            BOOL any = false;
            for (UINT32 i = 0; i < children->getCount(); ++i) {
                OSObject *child = children->getObject(i);
                if (child != nullptr && child->metaCast("IOHIDEvent") != nullptr) {
                    if (mark(child)) any = true;
                } else {
                    gStats[3] = gStats[3] + 1u;
                }
            }
            if (any) {
                const UINT32 mask = (UINT32)call<INT32, UINT32, IOOptionBits>(event, kGetInteger, kFieldMask, 0);
                call<VOID, UINT32, INT32, IOOptionBits>(event, kSetInteger, kFieldMask, (INT32)(mask | kFromEdgeTip),
                                                        0);
            }
        } else if (children == nullptr) {
            (void)mark(event);
        }
    }
    reinterpret_cast<VOID (*)(IOService *, OSObject *, IOOptionBits)>(gOriginalDispatch)(self, event, options);
}

VOID install(IORegistryEntry *driver)
{
    if (driver == nullptr) return;
    const OSMetaClass *meta = driver->getMetaClass();
    const CHAR8 *name = meta != nullptr ? meta->getClassName() : nullptr;
    if (name == nullptr || strcmp(name, "IOHIDEventDriver") != 0) return;
    if (__atomic_exchange_n(&gInstallStarted, true, __ATOMIC_ACQ_REL)) return;

    UINTN *table = *reinterpret_cast<UINTN **>(driver);
    UINTN *copy = static_cast<UINTN *>(IOMalloc(kSlots * sizeof(UINTN)));
    if (copy == nullptr) {
        __atomic_store_n(&gInstallStarted, false, __ATOMIC_RELEASE);
        return;
    }
    memcpy(copy, table, kSlots * sizeof(UINTN));
    gOriginalDispatch = copy[kDispatch];
    copy[kDispatch] = reinterpret_cast<UINTN>(&dispatch);
    __asm__ volatile("dmb ish" ::: "memory");
    *reinterpret_cast<UINTN **>(driver) = copy;
    gStats[0] = 1u;
    LOG_DEBUG(TAG_TOUCH, TOUCH_HID, "edge wrapper installed on %s (slot=%u edge=%d/%d)\n", name, kDispatch,
              kEdgeX, kEdgeY);
}

}  // namespace edge
#endif

}  // namespace

/* The digitizer service and its entry points. Declared before the class because the global functions call
 * back into it (the class names them as friends). */
extern "C" INT32 dagu_hid_touch_send(const HxTouchFrame *frame);
extern "C" INT32 dagu_hid_touch_release_all(void);
extern "C" UINT32 dagu_hid_touch_report_errors(void);
extern "C" INT32 dagu_hid_button_send(UINT32 mask);
extern "C" BOOL dagu_hid_ready(void);
extern "C" IOService *dagu_hid_device(void);

class DaguHidInput : public IOHIDDevice {
    OSDeclareDefaultStructors(DaguHidInput)

private:
    IOWorkLoop *inputLoop = nullptr;
#if defined(DAGU_MACOS27_HID)
    DaguMacPointerState pointer = {};
    // Apple's 26C5035r absolute mouse maps Y=0 to the bottom on pipa. Verify on dagu.
    bool flipY = true;
    bool twoFingerScroll = false;
#else
    bool eventDriverSeen = false;
#endif

    IOReturn submitReport(IOMemoryDescriptor *report)
    {
        return handleReport(report, kIOHIDReportTypeInput, 0);
    }

    static IOReturn touchAction(OSObject *owner, VOID *arg0, VOID *, VOID *, VOID *)
    {
        DaguHidInput *self = OSDynamicCast(DaguHidInput, owner);
        const HxTouchFrame *frame = static_cast<const HxTouchFrame *>(arg0);
        if (self == nullptr || frame == nullptr) return kIOReturnBadArgument;
        return (IOReturn)self->touchSendLocked(frame);
    }

    INT32 touchSend(const HxTouchFrame *frame)
    {
        if (inputLoop == nullptr) return kIOReturnNotReady;
        return (INT32)inputLoop->runAction(&DaguHidInput::touchAction, this,
                                           const_cast<HxTouchFrame *>(frame));
    }

    /* Runs on inputLoop's gate (matching NativeHidInput.cpp). The report is built and submitted first; the
     * committed state only moves when submitReport() succeeded. On failure the old state survives, so the
     * next frame (or dagu_hid_touch_release_all) regenerates the very same tip-ups. */
#if defined(DAGU_MACOS27_HID)
    INT32 touchSendLocked(const HxTouchFrame *frame, bool cancel = false)
    {
        if (!frame) return kIOReturnBadArgument;
        if (!readyForReports()) return kIOReturnNotReady;
        for (UINT32 pass = 0; pass < 2u; ++pass) {
            DaguMacPointerStep step;
            dagu_mac_pointer_step(pointer, *frame, flipY, twoFingerScroll, cancel, step);
            if (step.length) {
                IOBufferMemoryDescriptor *buffer = IOBufferMemoryDescriptor::withBytes(
                    step.bytes, step.length, kIODirectionNone);
                const IOReturn result = buffer ? submitReport(buffer) : kIOReturnNoMemory;
                OSSafeReleaseNULL(buffer);
                if (result != kIOReturnSuccess) {
                    gReportErrors = gReportErrors + 1u;
                    return (INT32)result;
                }
                if (pointer.mouse.count && !pointer.pending && !step.next.mouse.count)
                    gTipUps = gTipUps + 1u;
                gReports = gReports + 1u;
            }
            pointer = step.next;
            if (!step.again) return kIOReturnSuccess;
        }
        return kIOReturnError;
    }
#else
    INT32 touchSendLocked(const HxTouchFrame *frame)
    {
        if (frame == nullptr) return kIOReturnBadArgument;
        /* Reports written before the event driver matched never reach backboardd; skip them instead of
         * queueing a stale finger set behind the driver. */
        if (!readyForReports()) return kIOReturnNotReady;

        UINT8 report[kReportBytes] = {0};
        DaguHidTouchState next;
        UINT32 tipUps = 0;
        const UINT32 slot = packReport(&gTouchState, frame, report, sizeof report, &next, &tipUps);
        if (slot == 0u) {                       // nothing to say and nothing to lift
            gTouchState = next;
            return kIOReturnSuccess;
        }
        IOBufferMemoryDescriptor *buffer =
            IOBufferMemoryDescriptor::withBytes(report, sizeof report, kIODirectionNone);
        const IOReturn result = buffer ? submitReport(buffer) : kIOReturnNoMemory;
        OSSafeReleaseNULL(buffer);
        if (result == kIOReturnSuccess) {
            gTouchState = next;
            gTipUps = gTipUps + tipUps;
            gReports = gReports + 1u;
        } else {
            gReportErrors = gReportErrors + 1u;
        }
        return (INT32)result;
    }
#endif

    /* Runs on inputLoop's gate. Lift every finger the event driver last saw down with one explicit all-up
     * report (each at its last reported position), then clear the committed state. A failure keeps the state
     * so the caller may retry, which is what stops a read fault from leaving a finger stuck down. */
    INT32 releaseLocked()
    {
        HxTouchFrame empty = {};                // count 0, every slot down 0
#if defined(DAGU_MACOS27_HID)
        return touchSendLocked(&empty, true);
#else
        return touchSendLocked(&empty);
#endif
    }

    static IOReturn releaseAction(OSObject *owner, VOID *, VOID *, VOID *, VOID *)
    {
        DaguHidInput *self = OSDynamicCast(DaguHidInput, owner);
        if (self == nullptr) return kIOReturnBadArgument;
        return (IOReturn)self->releaseLocked();
    }

    INT32 releaseAll()
    {
        if (inputLoop == nullptr) return kIOReturnNotReady;
        return (INT32)inputLoop->runAction(&DaguHidInput::releaseAction, this);
    }

    /* Keep the full command through both sides of the work-loop gate. The macOS-only shortcut
     * commands live outside the ordinary Consumer bits, which are masked only when packing Report 2. */
    static IOReturn buttonAction(OSObject *owner, VOID *arg0, VOID *, VOID *, VOID *)
    {
        DaguHidInput *self = OSDynamicCast(DaguHidInput, owner);
        if (self == nullptr) return kIOReturnBadArgument;
        return (IOReturn)self->buttonSendLocked((UINT32)(UINTPTR)arg0);
    }

    INT32 buttonSend(UINT32 mask)
    {
        if (inputLoop == nullptr) return kIOReturnNotReady;
        return (INT32)inputLoop->runAction(&DaguHidInput::buttonAction, this,
                                           reinterpret_cast<VOID *>((UINTPTR)mask));
    }

    /* Runs on inputLoop's gate, like touchSendLocked(). A report with no event driver behind it would sit in the
     * interface and could be delivered later, when the keys mean something else, so it is dropped instead. */
    INT32 buttonSendLocked(UINT32 mask)
    {
        if (!readyForReports()) return kIOReturnNotReady;
        UINT8 report[2] = { (UINT8)kConsumerReportId, (UINT8)(mask & DAGU_BTN_MASK) };
        const UINT8 *bytes = report;
        UINT32 length = sizeof report;
#if defined(DAGU_MACOS27_HID)
        UINT8 keyboard[9];
        if (dagu_mac_shortcut_report(mask, keyboard)) {
            bytes = keyboard;
            length = sizeof keyboard;
        } else if (mask & ~DAGU_BTN_MASK) {
            return kIOReturnBadArgument;
        }
#endif
        IOBufferMemoryDescriptor *buffer =
            IOBufferMemoryDescriptor::withBytes(bytes, length, kIODirectionNone);
        const IOReturn result = buffer ? submitReport(buffer) : kIOReturnNoMemory;
        OSSafeReleaseNULL(buffer);
        return (INT32)result;
    }

    bool readyForReports()
    {
#if defined(DAGU_MACOS27_HID)
        // macOS can match a DriverKit consumer, with no IOHIDEventDriver child.
        // gDevice is published only after IOHIDDevice::start has succeeded.
        return inputLoop != nullptr && !isInactive();
#else
        if (!eventDriverSeen) {
            if (IORegistryEntry *driver = dagu_hid_find_event_driver(this, 4u)) {
                edge::install(driver);
                eventDriverSeen = true;
            }
        }
        return eventDriverSeen;
#endif
    }

    friend INT32 dagu_hid_touch_send(const HxTouchFrame *frame);
    friend INT32 dagu_hid_touch_release_all(void);
    friend UINT32 dagu_hid_touch_report_errors(void);
    friend INT32 dagu_hid_button_send(UINT32 mask);
    friend BOOL dagu_hid_ready(void);
    friend IOService *dagu_hid_device(void);

public:
    IOWorkLoop *getWorkLoop() const override
    {
        return inputLoop;
    }

    OSString *newTransportString() const override
    {
        return OSString::withCString("Virtual");
    }

    OSString *newProductString() const override
    {
        return OSString::withCString("dagu touch screen");
    }

    IOReturn newReportDescriptor(IOMemoryDescriptor **out) const override
    {
        if (out == nullptr) return kIOReturnBadArgument;
        *out = IOBufferMemoryDescriptor::withBytes(kTouchDescriptor, sizeof kTouchDescriptor,
                                                   kIODirectionNone);
        return *out ? kIOReturnSuccess : kIOReturnNoMemory;
    }

    bool start(IOService *provider) override
    {
        inputLoop = IOWorkLoop::workLoop();
        if (inputLoop == nullptr) return false;
        /* Ask for the generic HID event personality on this owned device (a matching property, not a client
         * entitlement), and mark it a built-in display-integrated digitizer. */
        if (!setProperty("HIDDefaultBehavior", true)) return false;
        setProperty("Built-In", true);
#if defined(DAGU_MACOS27_HID)
        UINT32 arg = 0;
        if (PE_parse_boot_argn("dagu-touch-flipy", &arg, sizeof arg)) flipY = arg != 0;
        twoFingerScroll = PE_parse_boot_argn("dagu-touch-scroll", &arg, sizeof arg) && arg == 1;
        LOG_INFO(TAG_TOUCH, TOUCH_HID, "absolute pointer flipY=%u two-finger wheel=%u\n",
                 (UINT32)flipY, (UINT32)twoFingerScroll);
#else
        setProperty("DisplayIntegrated", true);
        /* IOHIDEventDriver (setDigitizerProperties) reads DigitizerCollectionDispatch up the service plane and
         * then sends each report's fingers as one digitizer collection with a child per finger. Without it a
         * touch screen gets one event per finger and backboardd takes each as the whole touch set, so no two
         * fingers are ever down together for UIKit (no pinch, no system gestures). */
        setProperty("DigitizerCollectionDispatch", true);
#endif
        // 26C5035r IOHIDDevice::start registers us unless RegisterService is explicitly false.
        // Leave that property unset and avoid a duplicate registration/matching pass.
        if (!IOHIDDevice::start(provider)) return false;
        LOG_DEBUG(TAG_TOUCH, TOUCH_HID, "digitizer service started (report %u, %u fingers)\n", kReportId,
                  kFingers);
        return true;
    }

    VOID stop(IOService *provider) override
    {
        OSSafeReleaseNULL(inputLoop);
        IOHIDDevice::stop(provider);
    }

    VOID free() override
    {
        OSSafeReleaseNULL(inputLoop);
        IOHIDDevice::free();
    }
};

OSDefineMetaClassAndStructors(DaguHidInput, IOHIDDevice)

namespace {
volatile bool gStarted;
DaguHidInput *gDevice;

// The SPI thread starts before IOHIDResource matching. Pair every reader with
// the publication of the fully initialized, boot-lifetime device below.
DaguHidInput *publishedDevice()
{
    return __atomic_load_n(&gDevice, __ATOMIC_ACQUIRE);
}
}  // namespace

extern "C" INT32 dagu_hid_touch_send(const HxTouchFrame *frame)
{
    DaguHidInput *device = publishedDevice();
    if (frame == nullptr || device == nullptr) return kIOReturnNotReady;
    return device->touchSend(frame);
}

/* Lift every finger last reported down, regardless of whether a new frame arrived. Called by the runtime when
 * the SPI path faults or resets, so a lost release packet cannot leave a finger stuck down in backboardd. */
extern "C" INT32 dagu_hid_touch_release_all(void)
{
    DaguHidInput *device = publishedDevice();
    if (device == nullptr) return kIOReturnNotReady;
    return device->releaseAll();
}

extern "C" UINT32 dagu_hid_touch_report_errors(void)
{
    return gReportErrors;
}

extern "C" BOOL dagu_hid_ready(void)
{
    DaguHidInput *device = publishedDevice();
    return device != nullptr ? (BOOL)device->readyForReports() : false;
}

extern "C" IOService *dagu_hid_device(void)
{
    return publishedDevice();
}

/* Physical keys use the Consumer collection. On macOS only, DaguMacButtons may instead select the fixed
 * Accessibility Shortcuts keyboard report or its release. */
extern "C" INT32 dagu_hid_button_send(UINT32 mask)
{
    DaguHidInput *device = publishedDevice();
    if (device == nullptr) return kIOReturnNotReady;
    return device->buttonSend(mask);
}

extern "C" BOOL dagu_hid_input_start(IOService *provider)
{
    if (__atomic_exchange_n(&gStarted, true, __ATOMIC_ACQ_REL)) return publishedDevice() != nullptr;
    if (provider == nullptr) {
        LOG_ERROR(TAG_TOUCH, TOUCH_HID, "no provider; digitizer not created\n");
        return false;
    }

    /* The digitizer is a child of the caller's provider, exactly where IOHIDEventDriver looks for a device it
     * can drive. */
    DaguHidInput *device = OSTypeAlloc(DaguHidInput);
    BOOL valid = device != nullptr && device->init();
    BOOL attached = valid && device->attach(provider);
    BOOL started = attached && device->start(provider);
    if (!started) {
        LOG_ERROR(TAG_TOUCH, TOUCH_HID, "digitizer start failed (init=%u attach=%u)\n", (UINT32)valid,
                  (UINT32)attached);
        if (attached) device->detach(provider);
        OSSafeReleaseNULL(device);
        return false;
    }
    /* The device lives for the boot: it stays attached, so the probe's provider reference is not needed; the
     * class' own free() releases the work loop with it. */
    __atomic_store_n(&gDevice, device, __ATOMIC_RELEASE);
    LOG_INFO(TAG_TOUCH, TOUCH_HID, "digitizer published on %s (report %u, %u fingers)\n",
             provider->getName(), kReportId, kFingers);
    return true;
}
