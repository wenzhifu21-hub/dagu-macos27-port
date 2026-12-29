/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host-only stand-ins for the subset used by the real DaguPowerSource.cpp.
 * The staged dictionary is deliberately separate from IORegistry. Matching takes
 * its own snapshot so a later update cannot mask an empty first publication. */
#ifndef DAGU_TEST_POWER_SOURCE_STUB_H
#define DAGU_TEST_POWER_SOURCE_STUB_H
#if !defined(DAGU_POWER_SOURCE_HOST_TEST) || defined(KERNEL)
#error "This header is for the standalone host test only"
#endif

#include "types.h"

constexpr BOOL TRUE = true, FALSE = false;
#define OSDeclareDefaultStructors(name)
#define OSDefineMetaClassAndStructors(name, parent)
#define OSSafeReleaseNULL(key) ((key) = nullptr)
#define LOG_ERROR(...) ((void)0)
#define LOG_DEBUG(...) ((void)0)
#define LOG_INFO(...) ((void)0)
#define LOG_VERBOSE(...) ((void)0)
#define DEBUGUTIL_SUB_BIT(sub) 1u
enum LevelIdx { LVL_V, LVL_COUNT };
enum { MASK_I = 1, MASK_W = 2, MASK_E = 4, MASK_ALL = 7, TAG_CORE = 0 };
namespace DebugUtil {
inline VOID SetMask(UINT32, LevelIdx, UINT64) {}
inline UINT64 GetMask(UINT32, LevelIdx) { return 0; }
inline VOID ApplyBootArgs(UINT32, UINT32) {}
}

constexpr UINT32 kIOServiceSynchronous = 1;
#define kIOPMPSBatteryInstalledKey "BatteryInstalled"
#define kIOPMPSCurrentCapacityKey "CurrentCapacity"
#define kIOPMPSMaxCapacityKey "MaxCapacity"
#define kIOPMPSCapacityEstimatedKey "CapacityEstimated"

struct OSObject {
    enum Kind { Missing, Number, Boolean, Symbol };
    Kind kind;
    INT32 value;
    VOID release() const {}
};
inline OSObject yes{OSObject::Boolean, 1}, no{OSObject::Boolean, 0};
inline OSObject *const kOSBooleanTrue = &yes;
inline OSObject *const kOSBooleanFalse = &no;

struct OSSymbol : OSObject {
    const CHAR8 *text;
    static const OSSymbol *withCString(const CHAR8 *text) {
        static OSSymbol pool[32] = {};
        static UINT32 count = 0;
        if (count == 32) return nullptr;
        pool[count] = {{Symbol, 0}, text};
        return &pool[count++];
    }
};
struct OSNumber : OSObject {
    static OSNumber *withNumber(UINT64 value, UINT32 bits) {
        static OSNumber tmp;
        if (bits != 32) return nullptr;
        tmp.kind = Number;
        tmp.value = (INT32)(UINT32)value;
        return &tmp; // setPSProperty copies the value immediately
    }
};

struct Snapshot {
    struct Entry {
        const CHAR8 *key;
        OSObject value;
    } slots[32]{};
    UINT32 count = 0;

    static BOOL same(const CHAR8 *a, const CHAR8 *b) {
        while (*a && *a == *b) { ++a; ++b; }
        return *a == *b;
    }
    VOID put(const CHAR8 *key, OSObject value) {
        for (UINT32 i = 0; i < count; ++i) {
            if (same(slots[i].key, key)) { slots[i].value = value; return; }
        }
        if (count == 32) __builtin_trap();
        slots[count++] = {key, value};
    }
    OSObject *get(const CHAR8 *key) {
        for (UINT32 i = 0; i < count; ++i) {
            if (!same(slots[i].key, key)) continue;
            OSObject *value = &slots[i].value;
            if (value->kind == OSObject::Boolean) return value->value ? kOSBooleanTrue : kOSBooleanFalse;
            return value;
        }
        return nullptr;
    }
    INT32 number(const CHAR8 *key) {
        OSObject *obj = get(key);
        if (!obj || obj->kind != OSObject::Number) __builtin_trap();
        return obj->value;
    }
};

struct OSDictionary : OSObject {};
struct OSMetaClass {
    static const OSSymbol *getMetaClassWithName(const OSSymbol *name) { return name; }
};
struct IOPMrootDomain;
struct IOService : OSObject {
    static inline IOService *registered = nullptr;
    static IOPMrootDomain *getPMRootDomain();
    static OSDictionary *serviceMatching(const CHAR8 *name) {
        static OSDictionary match{};
        return Snapshot::same(name, "IOPMPowerSource") ? &match : nullptr;
    }
    static IOService *copyMatchingService(OSDictionary *) { return registered; }
    VOID setName(const CHAR8 *) {}
    VOID retain() {}
    BOOL init() { return true; }
    BOOL attach(IOService *) { return true; }
    VOID detach(IOService *) {}
    virtual bool start(IOService *) { return true; }
    virtual void stop(IOService *) {}
};
struct IOPMrootDomain : IOService {
    UINT32 notifications = 0;
    VOID receivePowerNotification(UINT32) { ++notifications; }
};
inline IOPMrootDomain *IOService::getPMRootDomain() {
    static IOPMrootDomain domain{};
    return &domain;
}
struct IOPMPowerSource : IOService {
    Snapshot pending, visible, first;
    UINT32 registrations = 0, flushes = 0;
    BOOL failNextFlush = false;

    VOID registerService(UINT32 options) {
        if (options != kIOServiceSynchronous) __builtin_trap();
        if (++registrations == 1) first = visible;
        registered = this;
    }
    VOID updateStatus() {
        ++flushes;
        if (!failNextFlush) visible = pending;
        failNextFlush = false;
    }
    OSObject *getProperty(const CHAR8 *key) { return visible.get(key); }
    VOID setPSProperty(const OSSymbol *key, OSObject *obj) { pending.put(key->text, *obj); }
    VOID setBatteryInstalled(bool b) { pending.put("BatteryInstalled", {Boolean, b}); }
    VOID setExternalConnected(bool b) { pending.put("ExternalConnected", {Boolean, b}); }
    VOID setExternalChargeCapable(bool) {}
    VOID setIsCharging(bool b) { pending.put("IsCharging", {Boolean, b}); }
    VOID setAtWarnLevel(bool b) { pending.put("AtWarnLevel", {Boolean, b}); }
    VOID setAtCriticalLevel(bool b) { pending.put("AtCriticalLevel", {Boolean, b}); }
    VOID setCurrentCapacity(UINT32 n) { pending.put("CurrentCapacity", {Number, (INT32)n}); }
    VOID setMaxCapacity(UINT32 n) { pending.put("MaxCapacity", {Number, (INT32)n}); }
    VOID setAmperage(INT32 n) { pending.put("Amperage", {Number, n}); }
    VOID setTimeRemaining(INT32 n) { pending.put("TimeRemaining", {Number, n}); }
    VOID setVoltage(UINT32 n) { pending.put("Voltage", {Number, (INT32)n}); }
    VOID setCycleCount(UINT32 n) { pending.put("CycleCount", {Number, (INT32)n}); }
};
#endif
