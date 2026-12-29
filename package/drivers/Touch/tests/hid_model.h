// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only model of calls made by the macOS branch of DaguHidInput.cpp.
// No driver loading, physical IO, input injection, or real system services.
#pragma once

#include "types.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

using IOReturn = INT32;
constexpr IOReturn kIOReturnSuccess = 0, kIOReturnBadArgument = -1, kIOReturnNotReady = -2,
                   kIOReturnNoMemory = -3, kIOReturnError = -4;
using IOOptionBits = UINT32;
enum IOHIDReportType { kIOHIDReportTypeInput, kIOHIDReportTypeOutput, kIOHIDReportTypeFeature };
struct IOHIDCompletion {};
constexpr int kIODirectionNone = 11, gIODTPlane = 12, kIOServiceRequired = 1;
constexpr IOReturn kIOReturnUnsupported = -5;
constexpr int gIOTerminatedNotification = 0, gIOPublishNotification = 1;
struct IOService;
struct IOHIDDevice;
struct IONotifier;
struct IOWorkLoop;
struct OSObject;
struct PE_Video {
    UINT64 v_baseAddr = 0x80000000u, v_width = 1600, v_height = 2560, v_depth = 32,
           v_rotate = 0, v_rowBytes = 6400, v_length = 0, v_offset = 0;
};
struct Capture {
    unsigned index;
    UINTN length;
    UINT8 bytes[64];
    IOReturn outcome;
};
struct Host {
    const char *scenario = "";
    const char *failure = "";
    unsigned failIndex = 0, triggered = 0, consoleReads = 0;
    unsigned checks = 0, objects = 0, loops = 0, descriptors = 0, matches = 0;
    // Device roles are stable even if direct touch was not requested. Both
    // optional devices receive the same publish and terminate notifications.
    unsigned allocations = 0, creating = 0, attachments = 0, registrations[6] = {};
    unsigned removals[6][2] = {};
    unsigned nextCover = 0, baseGetReports = 0, termFailures = 0;
    bool shortWrite = false, keepLength = false;
    unsigned nextReportFailure = 0, reportCount = 0;
    UINT32 direct = 1, scroll = 0, pen = 0;
    bool failBuffer = false, synchronous = false;
    PE_Video console;
    IOHIDDevice *device[6] = {};
    IOService *syncEvent[6] = {}, *inactivateOnUUID = nullptr;
    IONotifier *notify[6][2] = {};
    IOWorkLoop *gate = nullptr;
    void (*beforeGate)() = nullptr;
    void (*beforeStart)() = nullptr;
    Capture reports[64] = {};
    bool is(const char *name) const { return strcmp(scenario, name) == 0; }
    bool fail(const char *at) const { return strcmp(failure, at) == 0; }
    bool inject(unsigned index, const char *at) {
        if (index != failIndex || !fail(at)) return false;
        ++triggered;
        return true;
    }
};
extern Host host;

#define REQUIRE(expr) do { ++host.checks; if (!(expr)) { \
    fprintf(stderr, "FAIL %s at %s:%u: %s\n", host.scenario, __FILE__, (unsigned)__LINE__, #expr); \
    exit(2); } } while (0)

#define OSDeclareDefaultStructors(T)
#define OSDefineMetaClassAndStructors(T, B)
#define OSTypeAlloc(T) allocateDevice<T>()
#define OSDynamicCast(T, ptr) dynamic_cast<T *>(ptr)
#define OSSafeReleaseNULL(p) do { if (p) { (p)->release(); (p) = nullptr; } } while (0)
template<class... Args> static inline void modelLog(Args...) {}
#define LOG_INFO(tag, sub, ...) modelLog(__VA_ARGS__)
#define LOG_ERROR(tag, sub, ...) modelLog(__VA_ARGS__)
#define LOG_WARN(tag, sub, ...) modelLog(__VA_ARGS__)

inline int PE_current_console(PE_Video *dst) {
    ++host.consoleReads;
    *dst = host.console;
    return host.inject(host.creating, "console") ? -1 : 0;
}
inline bool PE_parse_boot_argn(const char *key, void *dst, UINTN size) {
    REQUIRE(size == sizeof(UINT32));
    if (!strcmp(key, "dagu-touch-direct")) {
        if (host.is("default")) return false;
        *static_cast<UINT32 *>(dst) = host.direct;
    } else if (!strcmp(key, "dagu-pen-v2")) {
        if (host.is("default")) return false;
        *static_cast<UINT32 *>(dst) = host.pen;
    } else if (!strcmp(key, "dagu-touch-scroll")) {
        *static_cast<UINT32 *>(dst) = host.scroll;
    } else {
        REQUIRE(!strcmp(key, "dagu-touch-flipy"));
        return false;
    }
    return true;
}
struct OSObject {
    unsigned references = 1;
    OSObject() { ++host.objects; }
    OSObject(const OSObject &) = delete;
    virtual ~OSObject() { REQUIRE(host.objects > 0); --host.objects; }
    virtual void free() {}
    void retain() { REQUIRE(references > 0); ++references; }
    void release() {
        REQUIRE(references > 0);
        if (!--references) { free(); delete this; }
    }
};
struct OSString : OSObject {
    const char *value;
    static OSString *withCString(const char *value) {
        OSString *entry = new OSString;
        entry->value = value;
        return entry;
    }
};
struct OSData : OSObject {
    UINT8 bytes[8] = {1,0,0,0,0,0,0,0};
    UINTN getLength() const { return host.is("short-seed") ? 7 : sizeof(bytes); }
    const void *getBytesNoCopy() const { REQUIRE(!host.is("short-seed")); return bytes; }
};
struct IORegistryEntry : OSObject {
    static IORegistryEntry *fromPath(const char *path, int plane) {
        REQUIRE(!strcmp(path, "/chosen") && plane == gIODTPlane);
        return host.is("no-chosen") ? nullptr : new IORegistryEntry;
    }
    OSObject *copyProperty(const char *key) {
        REQUIRE(!strcmp(key, "unique-chip-id"));
        if (host.is("type-seed")) return OSString::withCString("invalid");
        if (host.is("zero-seed")) return nullptr;
        return new OSData;
    }
};
struct OSDictionary : OSObject {
    OSDictionary() { ++host.matches; }
    ~OSDictionary() override { REQUIRE(host.matches); --host.matches; }
};

using Handler = bool (*)(void *, void *, IOService *, IONotifier *);
struct IONotifier : OSObject {
    unsigned role;
    int kind;
    Handler callback;
    void *target;
    OSDictionary *dictionary;
    void remove() {
        REQUIRE(host.notify[role][kind] == this);
        host.notify[role][kind] = nullptr;
        ++host.removals[role][kind];
        dictionary->release();
        release();
    }
};
inline void signalEvent(int kind, IOService *service) {
    unsigned calls = 0;
    for (unsigned role = 2; role < ARRAY_SIZE(host.device); ++role) {
        auto *notification = host.notify[role][kind];
        if (!notification) continue;
        ++calls;
        REQUIRE(notification->callback(notification->target, nullptr, service, notification));
    }
    REQUIRE(calls);
}

struct IOWorkLoop : OSObject {
    IOWorkLoop() { ++host.loops; }
    ~IOWorkLoop() override { REQUIRE(host.loops && host.gate != this); --host.loops; }
    static IOWorkLoop *workLoop() {
        return host.inject(host.creating, "loop") ? nullptr : new IOWorkLoop;
    }
    using Action = IOReturn (*)(OSObject *, void *, void *, void *, void *);
    IOReturn runAction(Action fn, OSObject *owner, void *a = nullptr, void *b = nullptr,
                       void *c = nullptr, void *d = nullptr) {
        REQUIRE(!host.gate);
        if (host.beforeGate) {
            auto *callback = host.beforeGate;
            host.beforeGate = nullptr;
            callback();
        }
        host.gate = this;
        IOReturn result = fn(owner, a, b, c, d);
        host.gate = nullptr;
        return result;
    }
};
struct IOMemoryDescriptor : OSObject {
    UINTN length;
    UINT8 bytes[1024];
    IOMemoryDescriptor() { ++host.descriptors; }
    ~IOMemoryDescriptor() override { REQUIRE(host.descriptors); --host.descriptors; }
    UINTN getLength() const { return length; }
    UINTN writeBytes(UINTN offset, const void *src, UINTN count) {
        REQUIRE(src && count && offset <= length && count <= length - offset);
        if (host.shortWrite) --count;
        memcpy(bytes + offset, src, count);
        return count;
    }
};
struct IOBufferMemoryDescriptor : IOMemoryDescriptor {
    void setLength(UINTN count) {
        REQUIRE(count <= length);
        if (!host.keepLength) length = count;
    }
    static IOBufferMemoryDescriptor *withBytes(const void *src, UINTN length, int direction) {
        REQUIRE(direction == kIODirectionNone && src && length && length <= 1024);
        if (host.failBuffer) { host.failBuffer = false; return nullptr; }
        auto *result = new IOBufferMemoryDescriptor;
        result->length = length;
        memcpy(result->bytes, src, length);
        return result;
    }
};

struct IOService : IORegistryEntry {
    unsigned index = 0;
    UINT64 id = 0;
    IOService *parent = nullptr;
    bool inactive = false, attached = false, builtIn = false, integrated = false;
    bool behavior = false, dispatch = false;
    unsigned propertyCount = 0;
    const char *failProperty = "";
    char uuid[37] = {};
    bool init() { return !host.inject(index, "init"); }
    bool attach(IOService *provider) {
        REQUIRE(provider && !parent && !attached);
        if (host.inject(index, "attach")) return false;
        parent = provider;
        attached = true;
        ++host.attachments;
        return true;
    }
    void detach(IOService *provider) {
        REQUIRE(attached && parent == provider && host.attachments);
        attached = false;
        parent = nullptr;
        --host.attachments;
    }
    IOService *getProvider() const { return parent; }
    bool isInactive() const { return inactive; }
    UINT64 getRegistryEntryID() const { return id; }
    const char *getName() const { return "synthetic"; }
    bool setProperty(const char *key, bool value) {
        ++propertyCount;
        if (host.inject(index, key) || !strcmp(failProperty, key)) return false;
        if (!strcmp(key, "Built-In")) builtIn = value;
        else if (!strcmp(key, "DisplayIntegrated")) integrated = value;
        else if (!strcmp(key, "HIDDefaultBehavior")) behavior = value;
        else if (!strcmp(key, "DigitizerCollectionDispatch")) dispatch = value;
        else REQUIRE(false);
        return true;
    }
    bool setProperty(const char *key, const char *text) {
        ++propertyCount;
        REQUIRE(!strcmp(key, "displayUUID") && text && strlen(text) == 36);
        if (host.inject(index, key) || !strcmp(failProperty, key)) return false;
        memcpy(uuid, text, sizeof uuid);
        if (this == host.inactivateOnUUID) inactive = true;
        return true;
    }
    static OSDictionary *serviceMatching(const char *name) {
        REQUIRE(!strcmp(name, "IOHIDEventService"));
        return host.inject(host.creating, "matching") ? nullptr : new OSDictionary;
    }
    static IONotifier *addMatchingNotification(int kind, OSDictionary *match, Handler fn,
                                                void *target, void *ref = nullptr,
                                                INT32 priority = 0) {
        REQUIRE(kind == 0 || kind == 1);
        const unsigned role = host.creating;
        REQUIRE(role >= 2 && role < ARRAY_SIZE(host.device));
        REQUIRE(match && fn && target == host.device[role] && !ref && !host.notify[role][kind]);
        REQUIRE(kind ? (host.notify[role][0] && priority == 10000) : !host.notify[role][1]);
        if (host.inject(role, kind ? "publish" : "term")) return nullptr;
        IONotifier *n = new IONotifier;
        n->role = role;
        n->kind = kind;
        n->callback = fn;
        n->target = target;
        match->retain();
        n->dictionary = match;
        host.notify[role][kind] = n;
        return n;
    }
    virtual bool start(IOService *) { return true; }
    virtual void stop(IOService *) { inactive = true; }
    virtual bool terminate(IOOptionBits flags) {
        REQUIRE(flags == kIOServiceRequired && !host.gate && index >= 4 && attached);
        if (host.termFailures) { --host.termFailures; return false; }
        stop(parent);
        detach(parent);
        return true;
    }
    virtual IOWorkLoop *getWorkLoop() const { return nullptr; }
    void registerService() {
        REQUIRE(index && index < ARRAY_SIZE(host.device));
        ++host.registrations[index];
        REQUIRE(host.registrations[index] == 1 || index >= 4);
    }
};
struct IOHIDDevice : IOService {
    virtual IOReturn getReport(IOMemoryDescriptor *, IOHIDReportType, IOOptionBits) {
        ++host.baseGetReports;
        return kIOReturnUnsupported;
    }
    virtual IOReturn getReport(IOMemoryDescriptor *buffer, IOHIDReportType type, IOOptionBits opts,
                               UINT32, IOHIDCompletion *completion) {
        return completion ? getReport(buffer, type, opts) : kIOReturnUnsupported;
    }
    virtual OSString *newTransportString() const = 0;
    virtual OSString *newProductString() const = 0;
    virtual IOReturn newReportDescriptor(IOMemoryDescriptor **) const = 0;
    bool start(IOService *provider) override {
        REQUIRE(provider && attached && parent == provider && getWorkLoop());
        REQUIRE(behavior && builtIn == (index < 4));
        if (host.beforeStart) host.beforeStart();
        if (index >= 4) {
            REQUIRE(host.notify[index][0] && host.notify[index][1] && !integrated && !uuid[0]);
        } else if (index != 1) {
            REQUIRE(host.notify[index][0] && host.notify[index][1] && integrated && dispatch && uuid[0]);
        } else {
            REQUIRE(!host.notify[index][0] && !host.notify[index][1] && !integrated && !dispatch && !uuid[0]);
        }
        if (host.inject(index, "base")) return false;
        IOMemoryDescriptor *descriptor = nullptr;
        host.failBuffer = host.inject(index, "descriptor");
        if (newReportDescriptor(&descriptor) != 0) {
            REQUIRE(!descriptor);
            return false;
        }
        REQUIRE(descriptor && descriptor->bytes[0] == 5);
        if (index >= 4) {
            REQUIRE(descriptor->length >= 8);
            REQUIRE(descriptor->bytes[1] == (dispatch ? 13 : 1));
            REQUIRE(descriptor->bytes[3] == (index == 4 ? 6 : dispatch ? 5 : 2));
            REQUIRE(descriptor->bytes[7] == (index == 4 ? 5 : dispatch ? 0x19 : 2));
        } else if (index == 2) {
            REQUIRE(descriptor->length == 632 && descriptor->bytes[1] == 13);
        } else if (index == 3) {
            constexpr UINT8 penPrefix[] = {5, 13, 9, 4, 0xa1, 1, 0x85, 5};
            REQUIRE(descriptor->length > sizeof penPrefix);
            REQUIRE(!memcmp(descriptor->bytes, penPrefix, sizeof penPrefix));
        } else {
            REQUIRE(descriptor->length < 632 && descriptor->bytes[1] == 1);
        }
        descriptor->release();
        if (index != 1 && host.synchronous) {
            REQUIRE(host.syncEvent[index]);
            host.syncEvent[index]->parent = this;
            signalEvent(gIOPublishNotification, host.syncEvent[index]);
            if (host.inject(index, "late")) return false;
        }
        registerService(); // model the default platform action once
        return true;
    }
    void stop(IOService *provider) override {
        REQUIRE(parent == provider && attached);
        REQUIRE(!host.notify[index][0] && !host.notify[index][1]);
        IOService::stop(provider);
    }
    void free() override {
        REQUIRE(index && index < ARRAY_SIZE(host.device) && host.device[index] == this);
        REQUIRE(!attached && !getWorkLoop());
        REQUIRE(!host.notify[index][0] && !host.notify[index][1]);
        host.device[index] = nullptr;
    }
    IOReturn handleReport(IOMemoryDescriptor *buffer, int type, int flags) {
        REQUIRE(host.gate && host.gate == getWorkLoop());
        REQUIRE(buffer && buffer->length <= 64 && type == kIOHIDReportTypeInput && !flags);
        REQUIRE(!inactive && host.registrations[index] >= 1);
        if (index == 3) REQUIRE(buffer->length == 11 && buffer->bytes[0] == 5);
        else if (index == 4) REQUIRE((buffer->length == 9 && buffer->bytes[0] == 5) ||
                                     (buffer->length == 3 && buffer->bytes[0] == 6));
        else if (index == 5) REQUIRE((buffer->length == 8 && buffer->bytes[0] == 2) ||
                                     (buffer->length == 21 && buffer->bytes[0] == 0x19));
        else REQUIRE(buffer->bytes[0] != 5);
        REQUIRE(host.reportCount < ARRAY_SIZE(host.reports));
        Capture &slot = host.reports[host.reportCount++];
        slot.index = index;
        slot.length = buffer->length;
        memcpy(slot.bytes, buffer->bytes, slot.length);
        slot.outcome = host.nextReportFailure == host.reportCount ? kIOReturnError : 0;
        return slot.outcome;
    }
};
template<class Device> Device *allocateDevice() {
    unsigned index = ++host.allocations;
    if (host.nextCover) index = host.nextCover++;
    else if (index == 2 && host.direct != 1 && host.pen == 1) index = 3;
    REQUIRE(index < ARRAY_SIZE(host.device) && !host.device[index]);
    host.creating = index;
    if (host.inject(index, "alloc")) return nullptr;
    auto *object = new Device;
    host.device[index] = object;
    object->index = index;
    return object;
}
