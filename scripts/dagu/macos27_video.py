# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check the macOS 26C5035r IOSurface ABI used by dagu Video, before and after linking."""

import hashlib
import struct

from macos27_fileset import require


FAMILY = 'com.apple.iokit.IOSurface'
UUID = '1ab7a90ea4ec3ab7af813e02a8ca380f'
PREFIX = '_dagu_video_surface_'
# All entries are local to the retained IOSurface kext. Sizes stop at the
# next distinct symbol. No addresses from a previous kernel are used.
METHODS = {
    'lookup': ('__ZN13IOSurfaceRoot13lookupSurfaceEjP4task', 184),
    'lock': ('__ZN9IOSurface17deviceLockSurfaceEj', 96),
    'unlock': ('__ZN9IOSurface19deviceUnlockSurfaceEj', 136),
    'memory': ('__ZNK9IOSurface19getMemoryDescriptorEv', 12),
    'id': ('__ZNK9IOSurface12getSurfaceIDEv', 12),
    'format': ('__ZNK9IOSurface14getPixelFormatEv', 12),
    'count': ('__ZNK9IOSurface13getPlaneCountEv', 12),
    'offset': ('__ZNK9IOSurface14getPlaneOffsetEj', 204),
    'plane_size': ('__ZNK9IOSurface12getPlaneSizeEj', 204),
    'width': ('__ZNK9IOSurface13getPlaneWidthEj', 204),
    'height': ('__ZNK9IOSurface14getPlaneHeightEj', 204),
    'bpr': ('__ZNK9IOSurface19getPlaneBytesPerRowEj', 204),
    'allocation': ('__ZNK9IOSurface12getAllocSizeEv', 12),
    'alloc_offset': ('__ZNK9IOSurface14getAllocOffsetEv', 12),
    'protection': ('__ZNK9IOSurface20getProtectionOptionsEv', 60),
    'compression': ('__ZNK9IOSurface25getCompressionTypeOfPlaneEj', 192),
    'tiled': ('__ZN9IOSurface7isTiledEv', 16),
}
ROSTER = 'b641df7e5eb993fa2b256400af7f149a0cb7b9628322c8a9662317838861b5cc'


def check_object(imports, stage):
    """Check the consumer object separately from the Display provider."""
    require(stage in ('bootstrap', 'linked'), 'invalid macOS video stage')
    expected = {PREFIX + key for key in METHODS} if stage == 'linked' else set()
    actual = {name for name in imports if name.startswith(PREFIX)}
    require('_vm_kernel_slide' not in imports, 'unexpected legacy video slide')
    require(actual == expected, f'wrong {stage} video imports: {sorted(actual ^ expected)}')
    return len(actual)


def _code_segment(image):
    result = []
    for command, pos, size in image._commands(image.entries[FAMILY][1], (2, 11)):
        if command != 0x19:
            continue
        require(size >= 72, 'short IOSurface segment')
        if image.blob[pos + 8:pos + 24].rstrip(b'\0') != b'__TEXT_EXEC':
            continue
        va, vs, offset, fs, _, prot = struct.unpack_from('<4Q2I', image.blob, pos + 24)
        require(prot == 5 and vs == fs and image.offset(va, fs) == offset,
                'invalid IOSurface text mapping')
        result.append((va, va + fs))
    require(len(result) == 1, 'missing or duplicate IOSurface text mapping')
    return result[0]


def _method(image, address, size, start, end):
    require(start <= address and address + size <= end and image.executable(address),
            'IOSurface method outside executable text')
    code = bytearray(image.read(address, size))
    for offset in range(0, size, 4):
        op, = struct.unpack_from('<I', code, offset)
        # Only a direct external BL displacement can vary when XNU relinks.
        # Keep all intra-kext targets and every other instruction in the pin.
        if op >> 26 == 0x25:
            dest = address + offset + 4 * (((op & 0x3ffffff) ^ 0x2000000) - 0x2000000)
            if not start <= dest < end:
                require(image.executable(dest), 'non-executable IOSurface call')
                struct.pack_into('<I', code, offset, 0x94000000)
    return code


def verify(image):
    require(image.uuid(FAMILY) == UUID, 'unexpected IOSurface UUID')
    symbols = image.symbols(FAMILY)
    start, end = _code_segment(image)
    roster = hashlib.sha256()
    bindings = {}
    for role, (name, size) in METHODS.items():
        address = symbols.get(name)
        require(address and address not in bindings.values(), 'missing or aliased IOSurface ' + name)
        code = _method(image, address, size, start, end)
        roster.update(name.encode('ascii') + b'\0' + code)
        bindings[PREFIX + role] = address
    require(roster.hexdigest() == ROSTER, 'unrecognized IOSurface methods')
    return bindings


def check_link(image):
    kernel = image.symbols('com.apple.kernel')
    for symbol, target in verify(image).items():
        entry = kernel.get(symbol)
        require(entry and image.executable(entry), 'missing video adapter ' + symbol)
        bti, branch = struct.unpack('<II', image.read(entry, 8))
        require(bti == 0xd503245f and branch >> 26 == 5 and
                entry + 4 + 4 * (((branch & 0x3ffffff) ^ 0x2000000) - 0x2000000) == target,
                'incorrect video adapter ' + symbol)
    for name in ('_dagu_video_module_init', '_dagu_video_service_publish', '_dagu_video_enc_service_publish'):
        require(name in kernel and image.executable(kernel[name]), 'missing video service ' + name)
    print(f'PASS {len(METHODS)} IOSurface adapters and video entry points (link only)')
