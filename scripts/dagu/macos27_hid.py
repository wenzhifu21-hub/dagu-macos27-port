# SPDX-License-Identifier: BSD-2-Clause-Patent
"""IOHIDFamily 26C5035r ABI for the dagu Touch and Sensors archives.

The IOHIDDevice layout follows UniXNU-pipa-macos27's build-gop-legacy-display.
Verify the candidate's own IOHIDFamily and XNU separately. Never reuse 21H461
addresses or assume the AppleEmbeddedHIDEventService class for an event driver.
"""

import hashlib
import struct

from macos27_fileset import require


FAMILY = 'com.apple.iokit.IOHIDFamily'
FAMILY_UUID = '80a0d112be3237aca58e70e2e290c596'
# Normalized by method name and diversity, independent of the rebuilt XNU
# addresses. Source: dagu Stage A, run 51934368692, IOHIDFamily 26C5035r.
ROSTER_SHA256 = '4c9624752d167ca5ca1496727ec1adc3998c988c91d49a3409b355d17189a904'
HID_SLOTS = 334
SERVICE_SLOTS = 272
DESCRIPTOR = 284
INSTANCE_BYTES = 0xd0
VTABLE = '__ZTV11IOHIDDevice'
METACLASS = '__ZN11IOHIDDevice10gMetaClassE'
CTOR = '__ZN11IOHIDDeviceC2EPK11OSMetaClass'
DTOR = '__ZN11IOHIDDeviceD2Ev'
ALS_CREATE = '__ZN10IOHIDEvent23ambientLightSensorEventEyjjjjjj'
ALS_DISPATCH = '__ZN16IOHIDEventDriver13dispatchEventEP10IOHIDEventj'
FIXED = {
    0: '__ZN11IOHIDDeviceD1Ev',
    1: '__ZN11IOHIDDeviceD0Ev',
    7: '__ZNK11IOHIDDevice12getMetaClassEv',
    12: '__ZN11IOHIDDevice8DispatchE5IORPC',
    22: '__ZN11IOHIDDevice4freeEv',
    77: '__ZN11IOHIDDevice4initEP12OSDictionary',
    79: '__ZN11IOHIDDevice11setPropertyEPK8OSSymbolP8OSObject',
    132: '__ZN11IOHIDDevice13willTerminateEP9IOServicej',
    133: '__ZN11IOHIDDevice12didTerminateEP9IOServicejPb',
    137: '__ZN11IOHIDDevice15configureReportEP19IOReportChannelListjPvS2_',
    138: '__ZN11IOHIDDevice12updateReportEP19IOReportChannelListjPvS2_',
    190: '__ZN11IOHIDDevice5startEP9IOService',
    191: '__ZN11IOHIDDevice4stopEP9IOService',
    195: '__ZN11IOHIDDevice10handleOpenEP9IOServicejPv',
    196: '__ZN11IOHIDDevice11handleCloseEP9IOServicej',
    197: '__ZNK11IOHIDDevice12handleIsOpenEPK9IOService',
    205: '__ZN11IOHIDDevice18matchPropertyTableEP12OSDictionaryPi',
    236: '__ZN11IOHIDDevice7messageEjP9IOServicePv',
    244: '__ZN11IOHIDDevice13newUserClientEP4taskPvjP12OSDictionaryPP12IOUserClient',
    275: '__ZNK11IOHIDDevice18newTransportStringEv',
    277: '__ZNK11IOHIDDevice16newProductStringEv',
    285: '__ZN11IOHIDDevice12handleReportEP18IOMemoryDescriptor15IOHIDReportTypej',
    286: '__ZN11IOHIDDevice9getReportEP18IOMemoryDescriptor15IOHIDReportTypej',
    297: '__ZN11IOHIDDevice9getReportEP18IOMemoryDescriptor15IOHIDReportTypejjP15IOHIDCompletion',
}


def _symbol(symbols, name):
    address = symbols.get(name)
    require(address, f'missing {name}')
    return address


def _diversities(image, table):
    words = struct.unpack(f'<{HID_SLOTS}Q', image.read(table + 16, HID_SLOTS * 8))
    for index, word in enumerate(words):
        require(word >> 63 and (word >> 48 & 7) == 1, f'wrong arm64e pointer at slot {index}')
    return [(word >> 32) & 0xffff for word in words]


def _check_roster(hid, slots, diversities):
    # Inherited names are checked separately against the source kernel.
    by_address = {va: name for name, va in hid.items()
                  if name.startswith(('__ZN11IOHIDDevice', '__ZNK11IOHIDDevice'))}
    names = [by_address.get(va, '') for va in slots]
    names[DESCRIPTOR] = '___cxa_pure_virtual'
    roster = '\n'.join(f'{n}:{d:04x}' for n, d in zip(names, diversities))
    require(hashlib.sha256(roster.encode()).hexdigest() == ROSTER_SHA256,
             'IOHIDDevice method roster or arm64e diversities changed')


def verify(image):
    """Verify a symbolized, prelinked fileset before generating any bindings."""
    require(image.uuid(FAMILY) == FAMILY_UUID, 'wrong IOHIDFamily UUID')
    hid = image.symbols(FAMILY)
    kernel = image.symbols('com.apple.kernel')
    vt = _symbol(hid, VTABLE)
    slots = image.slots(vt, HID_SLOTS)
    end = vt + 16 + HID_SLOTS * 8
    require(not image.word(end) and _symbol(hid, '__ZTVN11IOHIDDevice9MetaClassE') == end + 8,
             'missing end of 334-slot IOHIDDevice')
    pure = _symbol(kernel, '___cxa_pure_virtual')
    abstract = [i for i, address in enumerate(slots) if address == pure]
    require(abstract == [DESCRIPTOR], f'unexpected abstract slots {abstract}')
    for index, name in FIXED.items():
        require(slots[index] == _symbol(hid, name), f'slot {index} must be {name}')
    diversities = _diversities(image, vt)
    _check_roster(hid, slots, diversities)
    # The retained kext and source kernel differ at a historical reserved
    # OSMetaClassBase slot. Both identities must be present and exact.
    service = image.slots(_symbol(kernel, '__ZTV9IOService'), SERVICE_SLOTS)
    reserved = '__ZN15OSMetaClassBase25_RESERVEDOSMetaClassBase3Ev'
    require(service[16] == _symbol(kernel, reserved), 'IOService reserved slot 16 changed')
    for index, address in enumerate(service):
        if index in FIXED:
            continue
        if index == 16:
            address = _symbol(kernel, '__ZN15OSMetaClassBase8DispatchE5IORPC')
        require(slots[index] == address, f'IOService mismatch at slot {index}')
    # The constructor passes sizeof(IOHIDDevice) in w3 to OSMetaClass.
    meta_ctor = _symbol(hid, '__ZN11IOHIDDevice9MetaClassC1Ev')
    require(image.read(meta_ctor + 32, 4) == struct.pack('<I', 0x52800003 | (INSTANCE_BYTES << 5)),
             'IOHIDDevice MetaClass size is not 0xd0')
    for name in (CTOR, DTOR, ALS_CREATE, ALS_DISPATCH):
        require(image.executable(_symbol(hid, name)), f'{name} is outside executable text')
    meta = _symbol(hid, METACLASS)
    require(not image.executable(meta) and image.word(meta) == 0, 'invalid gMetaClass storage')
    # 26C5035r provides the integer-lux factory and a concrete event-driver
    # dispatch entry. The iPadOS dispatcher is absent, and slot 198 is terminate.
    dispatch = image.slots(_symbol(hid, '__ZTV16IOHIDEventDriver'), 359)
    require(dispatch[302] == hid[ALS_DISPATCH], 'IOHIDEventDriver dispatchEvent slot changed')
    # This overload is only an independent reference to the event factory.
    # Never call it with a non-AppleEmbeddedHIDEventService receiver.
    caller = _symbol(hid, '__ZN28AppleEmbeddedHIDEventService31dispatchAmbientLightSensorEventEyjjjjjj')
    pc = caller + 52
    bl, = struct.unpack('<I', image.read(pc, 4))
    require(bl >> 26 == 0x25 and pc + 4 * (((bl & 0x3ffffff) ^ 0x2000000) - 0x2000000) == hid[ALS_CREATE],
             'integer-lux ALS factory call changed')
    # Keep the subset of names the probe may inherit, without retaining the
    # entire kernel symbol table in the build report.
    addresses = set(slots) | {service[16]}
    known = {name: address for table in (kernel, hid) for name, address in table.items()
             if address in addresses and name.startswith('__ZN')}
    return dict(vtable=vt, slots=slots, abstract=abstract, instance_bytes=INSTANCE_BYTES,
                als_create=hid[ALS_CREATE], als_dispatch=hid[ALS_DISPATCH],
                diversities=diversities, known=known,
                fixed={name: hid[name] for name in (CTOR, DTOR, METACLASS, VTABLE)})


# Keep the mangled parameter lists even for methods the dagu drivers never
# invoke. arm64e encodes a diversity for each original virtual method.
_HEADER = """// SPDX-License-Identifier: BSD-2-Clause-Patent
// Generated for dagu, macOS 27.3 build 26C5035r. Verified by macos27_hid.py.
#pragma once
#define DAGU_MACOS27_HID 1
#include <IOKit/IOService.h>
#include <IOKit/IOMemoryDescriptor.h>
class IOHIDElementPrivate;
class IOHIDEventQueue;
class IOHIDCompletion;
class IOBufferMemoryDescriptor;
class OSAction;
enum IOHIDReportType { kIOHIDReportTypeInput, kIOHIDReportTypeOutput, kIOHIDReportTypeFeature };
class IOHIDDevice : public IOService {
    OSDeclareAbstractStructors(IOHIDDevice)
    unsigned char hidPrivate[0xd0 - sizeof(IOService)];
public:
    using IOService::setProperty;
    using IOService::matchPropertyTable;
    using IOService::newUserClient;
    kern_return_t Dispatch(const IORPC rpc) override;
    void free() override;
    bool init(OSDictionary *properties = nullptr) override;
    bool setProperty(const OSSymbol *, OSObject *) override;
    bool willTerminate(IOService *, IOOptionBits) override;
    bool didTerminate(IOService *, IOOptionBits, bool *) override;
    IOReturn configureReport(IOReportChannelList *, IOReportConfigureAction, void *, void *) override;
    IOReturn updateReport(IOReportChannelList *, IOReportUpdateAction, void *, void *) override;
    bool start(IOService *) override;
    void stop(IOService *) override;
    bool handleOpen(IOService *, IOOptionBits, void *) override;
    void handleClose(IOService *, IOOptionBits) override;
    bool handleIsOpen(const IOService *) const override;
    bool matchPropertyTable(OSDictionary *, SInt32 *) override;
    IOReturn message(UInt32, IOService *, void *) override;
    IOReturn newUserClient(task_t, void *, UInt32, OSDictionary *, IOUserClient **) override;
private:
    virtual bool handleStart(IOService *);
    virtual void handleStop(IOService *);
    virtual void publishProperties(IOService *);
public:
    virtual OSString *newTransportString() const;
    virtual OSString *newManufacturerString() const;
    virtual OSString *newProductString() const;
private:
    virtual OSNumber *newVendorIDNumber() const;
    virtual OSNumber *newProductIDNumber() const;
    virtual OSNumber *newVersionNumber() const;
    virtual OSNumber *newSerialNumber() const;
    virtual OSNumber *newPrimaryUsageNumber() const;
    virtual OSNumber *newPrimaryUsagePageNumber() const;
public:
    virtual IOReturn newReportDescriptor(IOMemoryDescriptor **) const = 0;
    virtual IOReturn handleReport(IOMemoryDescriptor *, IOHIDReportType, IOOptionBits);
protected:
    virtual IOReturn getReport(IOMemoryDescriptor *, IOHIDReportType, IOOptionBits);
private:
    virtual IOReturn setReport(IOMemoryDescriptor *, IOHIDReportType, IOOptionBits);
    virtual IOMemoryDescriptor *getMemoryWithCurrentElementValues() const;
    virtual IOReturn registerElement(IOHIDElementPrivate *, UInt32 *);
    virtual IOReturn startEventDelivery(IOHIDEventQueue *, UInt32, IOOptionBits);
    virtual IOReturn stopEventDelivery(IOHIDEventQueue *, UInt32);
    virtual IOReturn checkEventDelivery(IOHIDEventQueue *, UInt32, bool *);
    virtual IOReturn updateElementValues(UInt32 *, UInt32);
    virtual IOReturn postElementValues(UInt32 *, UInt32);
    virtual OSString *newSerialNumberString() const;
    virtual OSNumber *newLocationIDNumber() const;
protected:
    virtual IOReturn getReport(IOMemoryDescriptor *, IOHIDReportType, IOOptionBits, UInt32, IOHIDCompletion *);
private:
    virtual IOReturn setReport(IOMemoryDescriptor *, IOHIDReportType, IOOptionBits, UInt32, IOHIDCompletion *);
    virtual OSNumber *newVendorIDSourceNumber() const;
    virtual OSNumber *newCountryCodeNumber() const;
    virtual IOReturn handleReportWithTime(UInt64, IOMemoryDescriptor *, IOHIDReportType, IOOptionBits);
    virtual OSNumber *newReportIntervalNumber() const;
    virtual IOReturn handleReportWithTimeAsync(UInt64, IOMemoryDescriptor *, IOHIDReportType, IOOptionBits,
                                               UInt32, IOHIDCompletion *);
    virtual OSArray *newDeviceUsagePairs();
    virtual void createInterface(UInt32);
    virtual void destroyInterface(UInt32);
    virtual bool conformsTo(UInt32, UInt32);
    virtual void completeReport(OSAction *, IOReturn, UInt32);
    virtual IOReturn updateElementValues(UInt32 *, UInt32, UInt32, UInt32, IOHIDCompletion *,
                                         IOBufferMemoryDescriptor *);
    virtual IOReturn postElementValues(UInt32 *, UInt32, UInt32, UInt32, IOHIDCompletion *);
"""


def write_hid_header(out):
    path = out / 'IOKit/hid/IOHIDDevice.h'
    path.parent.mkdir(parents=True, exist_ok=True)
    reserved = ''.join(f'    virtual void _RESERVEDIOHIDDevice{i}();\n' for i in range(18, 41))
    path.write_text(_HEADER + reserved + '};\n'
                    'static_assert(sizeof(IOHIDDevice) == 0xd0, "26C5035r IOHIDDevice size");\n',
                    encoding='utf-8')
    return path


def hid_bindings(audit, obj):
    """Validate the XNU-compiled DaguHidProbe before exporting the shared ABI."""
    probe = '12DaguHidProbe'
    symbols = obj.symbols()
    require('__ZTV' + probe in symbols, 'DaguHidProbe vtable missing')
    table = symbols['__ZTV' + probe]
    compiled = obj.vtable_names(table, HID_SLOTS)
    require(len(compiled) == HID_SLOTS, 'incomplete DaguHidProbe vtable')
    own = {0: '__ZN12DaguHidProbeD1Ev', 1: '__ZN12DaguHidProbeD0Ev',
           7: '__ZNK12DaguHidProbe12getMetaClassEv',
           DESCRIPTOR: '__ZNK12DaguHidProbe19newReportDescriptorEPP18IOMemoryDescriptor'}
    bindings = dict(audit['fixed'])
    diversities = _diversities(obj, table)
    for index, name in enumerate(compiled):
        require(diversities[index] == audit['diversities'][index],
                 f'arm64e vtable diversity mismatch at slot {index} ({name})')
        if index in own:
            require(name == own[index], f'unexpected probe override {name} at slot {index}')
            continue
        if index == 16:
            require(name == '__ZN15OSMetaClassBase25_RESERVEDOSMetaClassBase3Ev',
                     'compiled reserved slot 16 changed')
            continue
        address = audit['slots'][index]
        require(audit['known'].get(name) == address, f'method mismatch at slot {index}: {name}')
        if '11IOHIDDevice' in name:
            bindings[name] = address
    imports = {name for name, kind, _ in obj.table() if not (kind & 0x0e) and '11IOHIDDevice' in name}
    require(not imports.difference(bindings), f'unbound HID imports {sorted(imports.difference(bindings))}')
    bindings['_dagu_iokit_create_als_event'] = audit['als_create']
    bindings['_dagu_iokit_dispatch_hid_event'] = audit['als_dispatch']
    return bindings
