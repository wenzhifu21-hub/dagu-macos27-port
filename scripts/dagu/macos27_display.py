"""macOS 27.3 display ABI. Keep the reviewed declarations and audit the actual dagu fileset.

Copyright (c) 2026, UniXNU contributors. SPDX-License-Identifier: BSD-2-Clause-Patent
Header layout and fixture from UniXNU/UniXNU-sheng, scripts/build-gop-legacy-display-27.py
and legacy-display-26C5035r.json. See porting/macos27/LICENSE-UniXNU.
"""
import json
import struct
from pathlib import Path

from macos27_fileset import require

FIXTURE = Path(__file__).with_name('legacy-display-26C5035r.json')
ABI = json.loads(FIXTURE.read_text(encoding='utf-8'))
GRAPHICS = 'com.apple.iokit.IOMobileGraphicsFamily'
SURFACE = 'com.apple.iokit.IOSurface'
AV = 'com.apple.iokit.IOAVFamily'
UUIDS = {
    GRAPHICS: 'da9a6e36fb5239a1a395691666149e16',
    SURFACE: '1ab7a90ea4ec3ab7af813e02a8ca380f',
    AV: '78db89c244ea339e803f956e826ef010',
    'com.apple.iokit.IOHIDFamily': '80a0d112be3237aca58e70e2e290c596',
}
LEGACY = '25IOMobileFramebufferLegacy'
VTABLE = '__ZTV' + LEGACY
META = '__ZN' + LEGACY + '10gMetaClassE'
SLOTS = 483
BASE = 272
PURE = [318, 320, 361, 362, 428, 429, 462, 463, 470]
# For four inherited pure methods the concrete class in the sheng fixture and
# the abstract table have distinct ABI metadata. Check each against its own source.
ABSTRACT_DIVERSITY = {318: 0xd5cf, 320: 0x7dc3, 361: 0xf329, 362: 0xcd03}
LEGACY_BASE = {0, 1, 7, 22, 77, 100, 135, 189, 190, 191, 215, 245, 259}


def _branch(image, pc, opcode):
    insn, = struct.unpack('<I', image.read(pc, 4))
    require(insn >> 26 == opcode, f'wrong branch at {pc:#x}')
    return pc + 4 * (((insn & 0x3ffffff) ^ 0x2000000) - 0x2000000)


def verify(image):
    for entry, expected in UUIDS.items():
        require(image.uuid(entry) == expected, f'{entry}: wrong 26C5035r UUID')
    mg = image.symbols(GRAPHICS)
    kernel = image.symbols('com.apple.kernel')
    vt = mg[VTABLE]
    slide = vt + 16 - int(ABI['vtable'], 16)
    require(ABI['build'] == '26C5035r' and slide == int(ABI['collection_slide'], 16)
            and len(ABI['slots']) == SLOTS and ABI['base_slots'] == BASE, 'bad display fixture or slide')
    require(mg['__ZTVN25IOMobileFramebufferLegacy9MetaClassE'] == vt + 16 + (SLOTS+1)*8
            and image.word(vt + 16 + SLOTS*8) == 0, 'wrong Legacy table extent/padding')
    slots = image.slots(vt, SLOTS)
    service = image.slots(kernel['__ZTV9IOService'], BASE)
    abstract = [i for i, address in enumerate(slots) if address == kernel['___cxa_pure_virtual']]
    require(abstract == PURE, f'unexpected Legacy pure slots {abstract}')
    start, end = [int(x, 16) for x in ABI['family_text']]
    for i, (address, diversity) in enumerate(ABI['slots']):
        expected = int(address, 16)
        if start <= expected < end:
            require(i >= BASE or i in LEGACY_BASE, f'unexpected family override {i}')
            target = expected + slide
        elif address == ABI['pure_target']:
            target = kernel['___cxa_pure_virtual']
        else:
            require(i < BASE and i not in LEGACY_BASE, f'unexpected inherited slot {i}')
            # The rebuilt XNU has different addresses. Slot 16 has the external IORPC spelling.
            target = kernel['__ZN15OSMetaClassBase8DispatchE5IORPC'] if i == 16 else service[i]
        require(slots[i] == target, f'Legacy slot {i}: target mismatch')
        raw = image.word(vt + 16 + 8*i)
        require(raw >> 48 & 7 == 1 and raw >> 32 & 0xffff == ABSTRACT_DIVERSITY.get(i, int(diversity, 16)),
                f'Legacy slot {i}: ABI metadata mismatch')

    ctor = mg['__ZN25IOMobileFramebufferLegacyC2EPK11OSMetaClass']
    dtor = mg['__ZN25IOMobileFramebufferLegacyD2Ev']
    require(_branch(image, ctor+16, 0x25) == mg['__ZN26IOMobileFramebufferServiceC2EPK11OSMetaClass']
            and _branch(image, dtor+4, 0x05) == mg['__ZN26IOMobileFramebufferServiceD2Ev'],
            'Legacy C2/D2 superclass mismatch')
    meta = mg['__ZN25IOMobileFramebufferLegacy9MetaClassC1Ev']
    require(image.read(meta+32, 4) == struct.pack('<I', 0x52800003 | (int(ABI['instance_size'], 16) << 5)),
            'Legacy instance size changed')
    bindings = {}
    for name, original in ABI['bindings'].items():
        va = int(original, 16) + slide
        entry = SURFACE if '_surface_' in name else AV if '_ioav_' in name else GRAPHICS
        symbols = image.symbols(entry)
        require(va in symbols.values() and (not name.startswith('__Z') or symbols.get(name) == va),
                f'{name}: fixture address missing in {entry}')
        require(image.executable(va) == (name not in (META, VTABLE)), f'{name}: bad mapping')
        bindings[name] = va
    for addr, code in ABI['checks']:
        require(image.read(int(addr, 16)+slide, len(code)//2) == bytes.fromhex(code),
                f'IOSurface getter changed at {addr}')
    allocation = image.symbols(SURFACE)['__ZNK9IOSurface12getAllocSizeEv']
    require(image.read(allocation, 12) == bytes.fromhex('5f2403d5004840f9c0035fd6'),
            'IOSurface allocation getter changed')
    bindings['_native_legacy_surface_allocation'] = allocation
    # Explicit super calls are undefined imports even when the subclass
    # overrides the corresponding vtable entry (and no relocation names it).
    for index, suffix in {
        22: '4freeEv', 100: '13setPropertiesEP8OSObject',
        190: '5startEP9IOService', 191: '4stopEP9IOService',
        245: '13newUserClientEP4taskPvjPP12IOUserClient', 259: '13setPowerStateEmP9IOService',
    }.items():
        name = '__ZN' + LEGACY + suffix
        require(mg[name] == slots[index], f'unexpected base method {name}')
        bindings[name] = slots[index]
    refresh = '__ZNK25IOMobileFramebufferLegacy27get_timing_attributes_gatedEPN5IOMFB23RefreshTimingAttributesEb'
    clear = '__ZN25IOMobileFramebufferLegacy25clear_up_swap_queue_gatedEv'
    require(mg[clear] == slots[471], 'wrong swap queue cleanup method')
    bindings[clear] = slots[471]
    require(mg[refresh] == slots[423], 'wrong refresh super method')
    name, suffix = ABI['names']['getRefreshAttributes']
    bindings[f'__ZN{LEGACY}{len(name)}{name}{suffix}'] = slots[423]
    return dict(vtable=vt, slots=slots, abstract=abstract, bindings=bindings, service=service,
                kernel=kernel, instance_bytes=int(ABI['instance_size'], 16))


def roster_header():
    """Use the same method declarations as the reviewed 26C5035r subclass."""
    abi = ABI
    D, R, N = abi['display'], abi['request'], abi['notify']
    by_slot = {slot: name for name, slot in abi['methods'].items()}
    renames = [f'#define {base} {name}\n' for base, (name, _) in abi['names'].items() if name != base]
    require(len(abi['names']) == SLOTS - BASE, 'incomplete display declarations')
    header = f'''// SPDX-License-Identifier: BSD-2-Clause-Patent
// dagu macOS 27.3 (26C5035r), layout from UniXNU-sheng.
#pragma once
#include <IOKit/IOService.h>
#include <libkern/libkern.h>
extern "C" OSObject *native_legacy_default_surface_create(OSObject *,uint32_t,uint32_t);
struct OriginalLegacySwapRequest;
struct OriginalLegacyStateRequest {{uint32_t skipRequested,requested,skipPowered,powered;uint8_t changed;uint8_t pad[11];}};
static constexpr unsigned kLegacyVsyncClients={D['vsync_clients']};
static constexpr unsigned kRequestRect0={R['rect0']},kRequestRect1={R['rect1']},kRequestMasks={R['masks']},kRequestOptions={R['options']},kRequestDims={R['dims']},kRequestSurfaces={R['surfaces']},kRequestNext={R['next']};
#define NATIVE_LEGACY_LEAVES(LEAF)
#define NATIVE_LEGACY_DEFAULT_SURFACE 1
#define NATIVE_LEGACY_CLEAR_SWAP_QUEUE 1
#define NATIVE_LEGACY_MACOS 1
#define NATIVE_LEGACY_PROTECTION_BITS 1
static constexpr unsigned kLegacyCurrentSwap={D['current']};
static constexpr unsigned kRequestDropReasons={R['drop_reasons']},kRequestSwapInfoA={R['swap_info_a']},kRequestSwapInfoB={R['swap_info_b']};
static constexpr unsigned kLegacySwapInfoTime={D['swap_info_time']},kLegacySwapInfoHeld={D['swap_info_held']};
static constexpr unsigned kNotifyAsyncReference={N['async_reference']},kNotifyMask={N['mask']},kNotifyLastTime={N['last_time']};
static constexpr unsigned kLegacyDefaultSurface={D['default_surface']};
{''.join(renames)}class IOMobileFramebufferLegacy : public IOService {{
 OSDeclareAbstractStructors(IOMobileFramebufferLegacy)
 unsigned char originalPrivate[{abi['instance_size']}-sizeof(IOService)];
public:
 bool installDefaultSurface(uint32_t width,uint32_t height) {{
  auto self=reinterpret_cast<unsigned char *>(this);
  OSObject *root=nullptr,*surface=nullptr;
  memcpy(&surface,self+kLegacyDefaultSurface,sizeof(surface));
  if(surface)return true;
  memcpy(&root,self+{D['surface_root']},sizeof(root));
  if(!root)return false;
  surface=native_legacy_default_surface_create(root,width,height);
  if(!surface)return false;
  // Transfer the factory reference to the family; its stop path releases this field.
  memcpy(self+kLegacyDefaultSurface,&surface,sizeof(surface));
  return true;
 }}
 void installBootDimensions(uint32_t width,uint32_t height) {{
  memcpy(reinterpret_cast<unsigned char *>(this)+{D['width']},&width,4);memcpy(reinterpret_cast<unsigned char *>(this)+{D['height']},&height,4);
 }}
 const OriginalLegacySwapRequest *pendingSwapRequest() const {{
  const OriginalLegacySwapRequest *request=nullptr;
  memcpy(&request,reinterpret_cast<const unsigned char *>(this)+{D['head']},sizeof(request));return request;
 }}
 const OriginalLegacySwapRequest *queuedAfter(const OriginalLegacySwapRequest *request) const {{
  if(!request)return nullptr;
  const OriginalLegacySwapRequest *next=nullptr;
  memcpy(&next,reinterpret_cast<const unsigned char *>(request)+kRequestNext,sizeof(next));return next;
 }}
 // Tail queue: head {D['head']}, tail pointer {D['tail']}, each request's next {R['next']} and previous-link {R['prev']}; the head moves
 // to the current-swap slot {D['current']} for the original completion body.
 bool activateOnlyPendingSwap(const OriginalLegacySwapRequest *request) {{
  auto self=reinterpret_cast<unsigned char *>(this);
  auto bytes=reinterpret_cast<const unsigned char *>(request);
  const void *current=nullptr,*head=nullptr,*tail=nullptr,*next=nullptr,*previous=nullptr;
  memcpy(&current,self+{D['current']},8);memcpy(&head,self+{D['head']},8);memcpy(&tail,self+{D['tail']},8);
  if(!request || current || head!=request)return false;
  memcpy(&next,bytes+{R['next']},8);memcpy(&previous,bytes+{R['prev']},8);
  if(previous!=self+{D['head']})return false;
  if(next) {{
   const void *link=self+{D['head']};
   memcpy(const_cast<unsigned char *>(reinterpret_cast<const unsigned char *>(next))+{R['prev']},&link,8);
  }} else if(tail!=bytes+{R['next']})return false;
  memcpy(self+{D['current']},&request,8);
  if(next) {{memcpy(self+{D['head']},&next,8);}}
  else {{const void *empty=nullptr,*emptyTail=self+{D['head']};memcpy(self+{D['head']},&empty,8);memcpy(self+{D['tail']},&emptyTail,8);}}
  return true;
 }}
 void free() override;
 bool init(OSDictionary *properties=nullptr) override;
 IOReturn setProperties(OSObject *) override;
 void systemWillShutdown(IOOptionBits) override;
 IOService *probe(IOService *,SInt32 *) override;
 bool start(IOService *) override;
 void stop(IOService *) override;
 IOWorkLoop *getWorkLoop() const override;
 IOReturn newUserClient(task_t,void *,UInt32,IOUserClient **) override;
 IOReturn setPowerState(unsigned long,IOService *) override;
'''
    for i in range(BASE, SLOTS):
        if i in by_slot:
            proto = abi['prototypes'][by_slot[i]]
            header += f' virtual {proto};\n'
        else:
            require(i not in PURE, f'unqualified pure slot {i}')
            header += f' virtual __attribute__((deprecated("unclassified ABI"))) void opaque{i}();\n'
    return header + '};\nstatic_assert(sizeof(IOMobileFramebufferLegacy)==0x23a0, "Legacy size");\n'


def build_bindings(audit, obj):
    vt = obj.symbols()['__ZTV19NativeLegacyDisplay']
    compiled = obj.vtable_names(vt, SLOTS)
    bindings = dict(audit['bindings'])
    owned = set()
    for i, name in enumerate(compiled):
        word = obj.word(vt + 16 + i*8)
        require(word >> 63 and word >> 48 & 7 == 1 and word >> 32 & 0xffff == int(ABI['slots'][i][1], 16),
                f'compiled Legacy slot {i} ({name}) has wrong arm64e ABI')
        if name.startswith(('__ZN19NativeLegacyDisplay', '__ZNK19NativeLegacyDisplay')):
            owned.add(i)
        elif LEGACY in name:
            target = audit['slots'][i]
            require((i >= BASE or i in LEGACY_BASE) and i not in PURE and bindings.setdefault(name, target) == target,
                    f'invalid original Legacy binding {name} at {i}')
        else:
            require(i < BASE and i not in LEGACY_BASE and audit['kernel'].get(name) == audit['service'][i],
                    f'invalid inherited Legacy slot {i}: {name}')
    expected = {0, 1, 7, 22, 100, 188, 190, 191, 245, 259}
    expected.update(i for i in ABI['methods'].values() if i not in (365, 416, 420, 479))
    require(owned == expected, f'wrong NativeLegacyDisplay overrides: {sorted(owned ^ expected)}')
    missing = {n for n, kind, _ in obj.table() if kind == 1 and LEGACY in n} - bindings.keys()
    require(not missing, f'unbound Legacy methods: {sorted(missing)}')
    return bindings


def assembly(bindings):
    """Separate function adapters from absolute data symbols as required by XnuPrelink."""
    text, addresses = ['.text', '.p2align 2'], []
    for name, address in sorted(bindings.items()):
        symbol = name
        if not (name.startswith('__ZTV') or name.endswith('10gMetaClassE')):
            symbol += '.original'
            text += [f'.globl {name}', name + ':', ' bti c', f' b {symbol}']
        addresses += [f'.globl {symbol}', f'.set {symbol}, {address:#x}']
    return '\n'.join(text)+'\n', '\n'.join(addresses)+'\n'
