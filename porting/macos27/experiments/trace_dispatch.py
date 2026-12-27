# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Numbered trace and RAM-only DXE selection for dagu. Only stage in a disposable tree."""
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from .early_blockio import _files
from .stage_trace import PAINTER
from .trace_panel import PANEL

CORE = 'MdeModulePkg/Core/Dxe/'
DISPATCH = CORE + 'Dispatcher/Dispatcher.c'
MAIN = CORE + 'DxeMain/DxeMain.c'
BDS = 'Silicon/Silicium/SiliciumPkg/Library/BootManagerLib/BootManager.c'
PINS = {
    DISPATCH: '50a19626aa2a6ca5bbb82183e5712ea2c14270c05a973c7d805011736c92fbe4',
    MAIN: 'cd9d91719c7c5bdf0d01f4579034bc5ad31763bbc219f8a9c43a349869685471',
    BDS: '33d4d49e758f7c04a327024310143a7865648de90e8dd18149cdbcc634d5401e',
}
# UEFI PIL AUTO targets the Android ABL partition. The SPSS client uses
# spunvm. This profile has no physical partition handles for either service.
PARTITION_CLIENTS = {
    'PILDxe': '1D317734-4083-47C6-83EA-E3A42F2A6BFF',
    'SPSSDxe': '5D787B6C-6254-43F5-A7A8-CB25329CF97E',
}


def drivers():
    rows = Path(__file__).with_name('trace_drivers.txt').read_text(encoding='ascii').splitlines()
    ids = []
    for code, line in enumerate(rows, 10):
        number, guid, _ = line.split()
        if int(number) != code:
            raise ValueError('unexpected DXE code')
        ids.append(UUID(guid))
    if len(ids) != 84 or len(set(ids)) != 84:
        raise ValueError('unexpected DXE driver count or duplicate GUID')
    return ids


def verify_panel(raw):
    files = {guid: (kind, data) for guid, kind, data in _files(raw)}
    for name, guid in PARTITION_CLIENTS.items():
        if UUID(guid).bytes_le in files:
            raise ValueError('unexpected partition client ' + name)
    codes = [guid.bytes_le for guid in drivers()]
    if {guid for guid, (kind, _) in files.items() if kind == 7} != set(codes):
        raise ValueError('DXE code map differs from firmware drivers')
    cores = [bytes(data) for kind, data in files.values() if kind == 5]
    if len(cores) != 1 or cores[0].count(b''.join(codes)) != 1:
        raise ValueError('missing compiled DXE trace table')


def dispatch_helper():
    def literal(guid):
        a, b, c = guid.fields[:3]
        tail = ', '.join(f'0x{x:02X}' for x in guid.bytes[8:])
        return f'  {{ 0x{a:08X}, 0x{b:04X}, 0x{c:04X}, {{ {tail} }} }}'

    rows = ',\n'.join(literal(g) for g in drivers())
    return '''
STATIC CONST EFI_GUID mDaguTraceDrivers[] = {
''' + rows + r'''
};

STATIC
VOID
DaguTraceDispatch (CONST EFI_GUID *Driver, UINT32 Failed)
{
  UINT32 Index;

  for (Index = 0; Index < ARRAY_SIZE (mDaguTraceDrivers); ++Index) {
    if (CompareGuid (Driver, &mDaguTraceDrivers[Index])) {
      DaguTracePanel (Index + 10U, Failed);
      // A complete frame for a 30 fps camera, only after the real timer is available.
      if (gMetronome != NULL) {
        CoreStall ((Failed != 0U) ? 180000U : 40000U);
      }
      return;
    }
  }
  DaguTracePanel (8U, 1U);
}
'''


def substitute(data, edits):
    text = data.decode('utf-8').replace('\r\n', '\n')
    for old, new in edits:
        if text.count(old) != 1:
            raise ValueError('missing or ambiguous panel anchor: ' + old)
        text = text.replace(old, new)
    if b'\r\n' in data:
        text = text.replace('\n', '\r\n')
    return text.encode('utf-8')


def overlay(path, data):
    if sha256(data.replace(b'\r\n', b'\n').rstrip()).hexdigest() != PINS[path]:
        raise ValueError('unexpected diagnostic source ' + path)
    header = '#include "BootManager.h"' if path == BDS else '#include "DxeMain.h"'
    edits = [(header, header + '\n' + PANEL)]
    if path == DISPATCH:
        edits[0] = (header, edits[0][1] + dispatch_helper())
        start = '        Status = CoreStartImage (DriverEntry->ImageHandle, NULL, NULL);'
        failed = '\n        if (EFI_ERROR (Status)) {\n          DaguTraceDispatch (&DriverEntry->FileName, 1U);\n        }'
        load = '        Status = CoreLoadImage ('
        edits += [
            (load, '        DaguTraceDispatch (&DriverEntry->FileName, 0U);\n' + load),
            ('          // If it\'s an error don\'t try the StartImage',
             '          DaguTraceDispatch (&DriverEntry->FileName, 1U);\n          // If it\'s an error don\'t try the StartImage'),
            (start, start + failed),
        ]
    elif path == MAIN:
        for code, anchor in [(6, 'VectorInfoList = NULL;'), (7, 'CoreDispatcher ();'),
                             (95, 'gBds->Entry (gBds);')]:
            edits.append(('  ' + anchor, f'  DaguTracePanel ({code}U, 0U);\n  ' + anchor))
        arch = '  Status = CoreAllEfiServicesAvailable ();'
        edits.append((arch, arch + '\n  DaguTracePanel (94U, EFI_ERROR (Status) ? 1U : 0U);'))
    else:
        for code, anchor in [(96, 'EfiEventGroupSignal (&gEfiEndOfDxeEventGroupGuid);'),
                             (97, 'PostGopSetup (&GopProtocol);'),
                             (98, 'DeviceBootManagerAfterConsole ();'),
                             (99, 'gBS->Stall (10000000);')]:
            edits.append(('  ' + anchor, f'  DaguTracePanel ({code}U, {int(code == 99)}U);\n  ' + anchor))
    return substitute(data, edits)


def numbered_sec(data):
    # SEC is the first C code with a stack. Repaint after its splash clear.
    edits = [(PAINTER, PANEL + PAINTER),
             ('  PlatformInitialize ();', '  DaguTracePanel (1U, 0U);\n  PlatformInitialize ();'),
             ('  Status = InitializeMemory ();',
              '  DaguTracePanel (2U, 0U);\n  MicroSecondDelay (250000U);\n  Status = InitializeMemory ();')]
    for index in range(2, 6):
        for failed in (0, 1):
            if index == 2 and not failed:
                continue
            anchor = f'DaguTraceStage ({index}U, {failed}U);'
            paint = f'DaguTracePanel ({index}U, {failed}U);'
            # Two possible errors at stage 5 (decompression or DXE load).
            if index == 5 and failed:
                continue
            indent = '    ' if failed else '  '
            edits.append((anchor, anchor + '\n' + indent + paint))
    out = substitute(data, edits)
    old = b'DaguTraceStage (5U, 1U);'
    if out.count(old) != 2:
        raise ValueError('missing SEC error paths')
    nl = b'\r\n' if b'\r\n' in data else b'\n'
    return out.replace(old, old + nl + b'    DaguTracePanel (5U, 1U);')


def numbered_ram(data):
    # The small cells continue to distinguish entry / FDT / initrd / decoder / install.
    anchor = '  __asm__ __volatile__ ("dsb sy" ::: "memory");'
    return substitute(data, [(PAINTER, PANEL + PAINTER.replace(anchor, anchor + '''
  if (Failed != 0U) {
    DaguTracePanel (9U, 1U);
    gBS->Stall (500000U);
  }'''))])
