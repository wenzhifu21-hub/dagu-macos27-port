#!/usr/bin/env python3
"""Build the M5 Wi-Fi archive for dagu (package/drivers/Wifi) into build/dagu/libWifi.a.

Four phases (A, B, C-1, C-2), seven headers, four translation units:

    DaguWifiBoard.h    the board numbers only (no MMIO, no IOKit, no state): the PCIe0 windows, the
                       ten GCC branches, the GDSC word, the TLMM pins and their ctl words, the
                       99-step qcom,phy-sequence, the iATU region layout, the QCA6390 identity, and
                       (Phase B) the apps-SMMU register map, stream 0x1c01, BAR0, MSI, MHI/BHI.
    DaguWifiCore.h     the Phase A decision half: decoders (Synopsys LTSSM, link speed/width,
                       vendor/device), the iATU region builder, the records and their formatters.
    DaguWifiPhaseA.cpp the Phase A sequence: PERST#/WLAN_EN -> GPLL0 + pcie_0_gdsc + ten branches +
                       two reset pulses -> PARF -> 99-step QMP PHY -> DBI bus numbers -> PERST#
                       release and LTSSM L0 -> iATU region 0 -> config dwords 0/2/11 (0x110117CB).
    DaguWifiPhaseB.h   the Phase B decision half: BDF->SID CRC8 slot, SMMU capability decode and
                       private-bank selection, SMR/S2CR encoding, stage-1 identity page-table math,
                       BAR0 sizing, MHI/BHI first-read judgement, the result formatter.
    DaguWifiPhaseB.cpp the Phase B sequence: gate on Phase A's record -> SMMU read + private bank
                       -> BDF->SID -> identity tables -> CB image + route -> BAR0 + MEM_SPACE ->
                       MHI/BHI read -> MSI sink, with the design's rollback order on every failure.
                       Its arena allocator walks a rung ladder: 1 x 8 MiB then 16 x 512 KiB for the
                       v1 request (every earlier boot), 1 x 64 -> 2 x 32 -> 4 x 16 -> 8 x 8 -> 16 x 4
                       -> 128 x 512 KiB and then the same ladder against 32 MiB for the v2 request
                       Phase C-2 asks for, with the v1 rungs as the tail.
    DaguWifiPhaseC.h   the Phase C-1 decision half: the arena plan, the BHIe vector table, the MHI
                       context layout, the transfer-state judgement and the formatters.
    DaguWifiPhaseC.cpp the Phase C-1 sequence: gate -> plan -> map -> chip power-up -> BUS_MASTER ->
                       BHI SBL -> MHI contexts + M0 -> BHIe (amss20.bin) -> EE == 2 (AMSS).
    DaguWifiPhaseC2.h  the Phase C-2 decision half: the arena v2 layout, the Q6 heap, the MHI TREs,
                       QRTR v1/v2 framing, every QMI WLFW encoder/decoder, the record and its line.
    DaguWifiPhaseC2.cpp the Phase C-2 sequence: gate on C-1's ee == 2 -> START_CHAN 20/21 -> 32 DL
                       buffers -> QRTR HELLO -> IND_REGISTER -> HOST_CAP -> REQUEST_MEM/RESPOND_MEM
                       -> CAP -> regdb + BDF download -> m3.bin -> FW_INIT_DONE -> WLAN_MODE.

Since `v88` the archive also carries the *network stack runtime*: DaguWifiStack.cpp hands a
link-up, CB72-ready chip to the ath11k/mac80211/cfg80211 library, and DaguWifiNet.cpp publishes en0
with the Apple80211 ioctl surface. Neither needs a new header from us beyond the three below:

    DaguWifiStack.h      stages/errors, boot args, the DMA budget, the console grammar, the record
    DaguWifiDma.h        the heap ath11k allocates from (header-only: no TU of its own)
    DaguWifiNet.h        the 40-byte request, capabilities, named scan, 0x8e8-byte record, policy
    DaguWifiAbi.h        the library boundary (real headers when present, the mirror otherwise)
    DaguWifiAbiMirror.h  the transcription that keeps the TU compiling on a tree without the library

The library itself -- `libDaguAth11kWifi.a`, built by the ath11k builder from
`package/drivers/Wifi/ath11k/` and the upstream Ath12kWifi workspace -- is *merged* into this archive when it
is present (`libtool -static`), because board.toml can only name one archive and both halves have to
be force-loaded together. macOS kernel prelink requires definitions even for weak imports.
Without ath11k the macOS archive retains A/B/C/C2 hardware diagnostics only, omits both
network translation units and declines network commands. With ath11k, macOS uses BSD ifnet
without registering the iPadOS compatibility classes. iPadOS keeps its weak-import path.

Nine entry points, all plain C linkage so the archive links without C++ mangling:

    dagu_wifi_phase_a_init()      boot init; reads `dagu-wifi` and powers nothing unless it is 1
    dagu_wifi_handle_command()    the `wifi.*` console family (help/status/probe/phaseb)
    dagu_wifi_phase_a_status()    the last Phase A record, for board glue that does not parse log text
    dagu_wifi_phase_b_execute()   `wifi.phaseb` -- manual only, once per boot, never at boot
    dagu_wifi_phase_b_status()    the last Phase B record, folded into `wifi.status`
    dagu_wifi_phase_c_execute()   `wifi.phasec` -- Phase C-1, manual only, once per boot
    dagu_wifi_phase_c_status()    the last Phase C-1 record, folded into `wifi.status`
    dagu_wifi_phase_c2_execute()  `wifi.phasec2` -- Phase C-2, manual only, once per boot
    dagu_wifi_phase_c2_status()   the last Phase C-2 record, folded into `wifi.status`

Staging rule: this object carries neither a __DATA,__mod_init_func entry nor a
__GLOBAL__sub_I_* symbol. The archive is force-loaded into the kernel, and a C++ static initializer
there would run before anything has set up the memory it touches (its file-scope state is plain
.bss PODs by construction). The gates at the bottom fail the build rather than the boot.

The archive is also required to keep its logging routed through package/core/Common/debug (v2) and
not to fall back to a bare console call: `_kprintf` / `_IOLog` must never appear as *imports* of
these objects. That is the machine-checkable half of the AGENTS.md coding rule, and it is the
cheapest guard against a DebugUtil refactor silently reintroducing kprintf.

Nothing in the kernel refers to the entry points except two weak imports -- dagu_wifi_phase_a_init()
from package/drivers/Display/DaguDisplayGlue.cpp next to dagu_buttons_probe()/dagu_sensors_probe(), and
dagu_wifi_handle_command() from package/drivers/Usb/DaguUsbCdc.cpp -- so without -force_load its members
are never pulled in. The Phase B entry points are reached only through the Phase A console handler,
which lives in the other object of this same archive. That is the hook the board expresses as CONFIG_XNU_EXTRA_LD_ARCHIVES:

    CONFIG_XNU_EXTRA_LD_ARCHIVES += -Wl,-force_load,<tree>/build/dagu-wifi/libDaguWifi.a

(and the script itself is listed under [board].archives in board.toml). Archive scripts run with the
build tree as cwd, which has no package/ directory, so the checkout is found through UNIXNU_DEVICE --
the variable the build exports for exactly this -- as dagu-charging.py and dagu-sensors.py do. The
compile flags, defines and include paths come from one XNU compile record, so the object is compiled
exactly as the kernel would compile it.
"""
import argparse
import json
import os
import runpy
import struct
import subprocess
import tempfile
from pathlib import Path

CXX_RECORD = "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json"
FLAGS = ["-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter",
         "-Wno-reorder-init-list", "-Wno-c99-designator", "-Wno-reserved-identifier",
         "-Wno-pre-c11-compat", "-Wno-missing-designated-field-initializers",
         "-Wno-suggest-override", "-Wno-unnecessary-virtual-specifier",
         "-Wno-suggest-destructor-override", "-Wno-ms-bitfield-padding",
         "-fno-exceptions", "-fno-rtti"]

ARCHIVE_NAME = "libWifi.a"
OUTPUT_DIR = "build/dagu/obj/Wifi"

# (package/drivers/Wifi file) -- compiled in place, staged never. Four translation units: Phase A owns the
# link bring-up, Phase B the app-SMMU/BAR0/MHI step, Phase C the firmware handover and Phase C-2 the
# QMI conversation the running firmware answers. None of them has an OSMetaClass, a thread or a kext,
# so there is nothing to split further and nothing to order.
PROBE_SOURCES = ["DaguWifiPhaseA.cpp", "DaguWifiPhaseB.cpp", "DaguWifiPhaseC.cpp",
                 "DaguWifiPhaseC2.cpp"]
RUNTIME_SOURCES = ["DaguWifiStack.cpp", "DaguWifiNet.cpp"]
IPADOS_SHELLS = ("IO80211Controller", "IO80211Interface", "IONetworkInterface",
                 "IONetworkStack", "IONetworkStackUserClient")

# The board/core/phase headers are part of the contract even though the compile does not emit them:
# a stale header next to a fresh .cpp is the one failure mode an object-only gate cannot see.
HEADERS = ["DaguWifiBoard.h", "DaguWifiCore.h", "DaguWifiPhaseA.h", "DaguWifiPhaseB.h",
           "DaguWifiPhaseC.h", "DaguWifiPhaseC2.h", "DaguWifiFirmware.h",
           "DaguWifiStack.h", "DaguWifiDma.h", "DaguWifiNet.h",
           "DaguWifiAbi.h", "DaguWifiAbiMirror.h"]

# What the kernel and the console refer to by name. Missing any of these means the archive is
# force-loaded and still dead, which the link would not report (the imports are weak).
PROBE_REQUIRED = [
            "_dagu_wifi_phase_a_init", "_dagu_wifi_handle_command", "_dagu_wifi_phase_a_status",
            "_dagu_wifi_phase_b_execute", "_dagu_wifi_phase_b_status",
            "_dagu_wifi_phase_c_execute", "_dagu_wifi_phase_c_status",
            "_dagu_wifi_phase_c2_execute", "_dagu_wifi_phase_c2_status",
            "_dagu_wifi_phase_a_run_once"]
RUNTIME_REQUIRED = [
            "_dagu_wifi_stack_start", "_dagu_wifi_stack_start_async", "_dagu_wifi_stack_stop",
            "_dagu_wifi_stack_handle_command", "_dagu_wifi_stack_publish_identity",
            "_dagu_wifi_stack_scan_now", "_dagu_wifi_stack_status", "_dagu_wifi_stack_status_lines",
            "_dagu_wifi_stack_abi_linked",
            "_dagu_wifi_net_start", "_dagu_wifi_net_stop", "_dagu_wifi_net_publish_identity",
            "_dagu_wifi_net_handle_command", "_dagu_wifi_net_status_lines"]

# ---- the ath11k library -----------------------------------------------------------------------
# Written by the ath11k builder (a sibling script) into the same output directory. Its three ABI
# headers are byte-identical copies of the ones the library is compiled against, so this package
# includes *those* rather than keeping a second copy that can drift; DaguWifiAbi.h falls back to
# DaguWifiAbiMirror.h only when the directory is absent (a checkout that never built the library).
ATH11K_INCLUDE_DIR = "include"
ATH11K_ARCHIVE = "libDaguAth11kWifi.a"
ATH11K_PROBE_HEADERS = ["nw_abi.h", "nw_control.h", "nw_control_endpoint.h"]
MACOS_TRIPLE = "arm64e-apple-ios27.0"

# ---- firmware blob ------------------------------------------------------------------------------
# The four QCA6390 images, pinned by length *and* digest. They live in package/drivers/Wifi/firmware/ (which
# is in .gitignore) and are registered in proprietary-files.txt; the generated assembler file refers
# to them by absolute path, so no vendor byte ever enters a tracked file.
#
#   (symbol, file, bytes, sha256, presence bit)   -- DaguWifiFirmware.h carries the same bits.
FIRMWARE = [
    ("amss",  "amss20.bin",  4352144,
     "dd8d8355b368af77fefd25f7b8d5b66476a042427f98365242973f438577262e", 0x1),
    ("m3",    "m3.bin",       266684,
     "936a00c4eb759caa321af63946cb2541bafee19f9066ca1af5dbf94e164ba61b", 0x2),
    ("bdf",   "bd_l81a.elf",   57868,
     "fc3100d41d81cf7ffc0cfe8cf80e3a4db2666fa433c75ab51c15df30da69896f", 0x4),
    ("regdb", "regdb.bin",     19348,
     "501b25c39f9a5962fc21eb40cee47ab607fa7034cc5349a85a148738b316c102", 0x8),
]
BLOB_FILE = "DaguWifiFirmwareBlob.S"
# Symbols the generated object must define, and the section it must put them in. `.incbin` data lands
# in __DATA_CONST,__const ("S" in nm's section-relative world), never in a writable or init section.
BLOB_SYMBOLS = [f"_dagu_wifi_fw_{name}" for name, _, _, _, _ in FIRMWARE]
BLOB_SYMBOLS += [f"_dagu_wifi_fw_{name}_size" for name, _, _, _, _ in FIRMWARE]
BLOB_SYMBOLS += ["_dagu_wifi_fw_present"]
# AGENTS.md 3.1: new modules log through package/core/Common/debug only. These two must stay
# *imports of another archive* -- i.e. absent from this object's undefined list entirely.
FORBIDDEN_IMPORTS = ["_kprintf", "_IOLog"]

# The tag/sub the TU logs under (package/core/Common/debug/DebugTags.def). Checked as text so a
# missing registration fails here, with the file name, instead of as a 200-line template error.
DEBUG_TAGS = "debug/DebugTags.def"
REQUIRED_TAG = "MODULE_TAG(TAG_WIFI,"

MOD_INIT_SECTION = "__mod_init_func"


def digest_of(path):
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate_blob(wifi_dir, out_dir):
    """Write build/dagu-wifi/DaguWifiFirmwareBlob.S and return (path, present mask, total bytes).

    Every present image is pinned twice -- length and SHA-256 -- because a truncated extraction is the
    one failure mode that still assembles. A missing image is not an error: the .S gets a 16-byte stub
    and size 0, so a clean tree links and `wifi.phasec` reports "firmware not compiled in" rather than
    the kernel build dying on a machine with no vendor partition.
    """
    lines = [
        "/* Generated by scripts/dagu/dagu-wifi.py -- do not edit. */",
        "/* The four QCA6390 images as __DATA_CONST,__const blobs: one assembler pass, no C++ parser, */",
        "/* no __DATA,__mod_init_func, and no vendor byte in a tracked file (the .incbin paths are */",
        "/* absolute and the sources are gitignored). */",
        # One section for all four blobs and their size words: read-only, never __text.
        "        .section __DATA_CONST,__const",
    ]
    present = 0
    total = 0
    for name, filename, size, sha256, bit in FIRMWARE:
        path = wifi_dir / "firmware" / filename
        if path.is_file():
            actual = path.stat().st_size
            if actual != size:
                raise SystemExit(f"{path}: {actual} bytes, expected {size} "
                                 "(proprietary-files.txt pins this file)")
            got = digest_of(path)
            if got != sha256:
                raise SystemExit(f"{path}: sha256 {got}, expected {sha256} "
                                 "(a different vendor build; update the pin deliberately)")
            present |= bit
            total += size
            lines += [
                "        .globl _dagu_wifi_fw_%s" % name,
                "        .p2align 12",
                "_dagu_wifi_fw_%s:" % name,
                '        .incbin "%s"' % str(path.resolve()),
            ]
            size_value = size
        else:
            lines += [
                "        .globl _dagu_wifi_fw_%s" % name,
                "        .p2align 12",
                "_dagu_wifi_fw_%s:" % name,
                "        .space 16",
            ]
            size_value = 0
        lines += [
            "        .globl _dagu_wifi_fw_%s_size" % name,
            "        .p2align 2",
            "_dagu_wifi_fw_%s_size:" % name,
            "        .long %d" % size_value,
        ]
    lines += [
        "/* DAGU_WIFI_FW_PRESENT_*: bit0 amss, bit1 m3, bit2 bdf, bit3 regdb */",
        "        .globl _dagu_wifi_fw_present",
        "        .p2align 2",
        "_dagu_wifi_fw_present:",
        "        .long 0x%X" % present,
    ]
    out_dir.mkdir(parents=True, exist_ok=True)
    generated = out_dir / BLOB_FILE
    generated.write_text("\n".join(lines) + "\n")
    return generated, present, total


def toolchain_flags(record):
    """The target/sysroot half of an XNU compile record, for an invocation that is not C++.

    The assembler must not inherit `-std=c++11`, `-Wall` or the `-D` soup: clang treats an unused
    `-std=` as a warning and this repository builds with -Werror, so the blob pass takes only the
    flags that describe *what* to build for.

    `--target=` is the one that matters most and the one this used to miss: XNU passes the platform
    as `--target=arm64-apple-ios17.0.0`, so a pass that only recognised `-target=` fell back to
    `arm64-apple-darwin`, the blob object came out with platform 1 (macOS) and ld refused it with
    "building for iOS, but linking in object file built for macOS". Keep every spelling and fall
    back to the iOS triple. Both dagu iPadOS and macOS builds use an iOS kernel target.
    """
    macos = os.environ.get("UNIXNU_XNU_TARGET") == "macosx"
    arch = os.environ.get("UNIXNU_XNU_ARCH", "arm64")
    ios = os.environ.get("UNIXNU_IOS_VERSION") or os.environ.get("IOS_VERSION") or "17.0"
    fallback = ["-target", MACOS_TRIPLE if macos else f"{arch}-apple-ios{ios}"]
    values = record["arguments"] if record else []
    kept = []
    has_target = False
    index = 0
    while index < len(values):
        value = values[index]
        if value in ("-target", "--target") or value.startswith(("-target=", "--target=")):
            has_target = True
        if value in ("-target", "--target", "-isysroot", "--sysroot", "-march", "-arch",
                     "-miphoneos-version-min"):
            if index + 1 < len(values):
                kept += [value, values[index + 1]]
            index += 2
            continue
        if value.startswith(("-target=", "--target=", "-isysroot=", "--sysroot=",
                             "-miphoneos-version-min=")):
            kept.append(value)
        index += 1
    # Apple ClangAs uses -mkernel / -fapple-kext to select the arm64e kernel ABI.
    # A data-only .S still contributes a Mach-O header to ranlib and libtool.
    if not macos:
        return kept or fallback
    return (kept if has_target else fallback + kept) + ["-mkernel"]


def assemble_blob(source, destination, record):
    """Assemble the generated .S. One `clang -c`, which is the whole reason this is assembler."""
    compiler = "clang"
    if record is not None and record["arguments"]:
        compiler = record["arguments"][0]
    command = [compiler] + toolchain_flags(record) + ["-c", str(source), "-o", str(destination)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise SystemExit("assembling " + source.name + " failed:\n"
                         + (result.stdout or "")[-2000:] + (result.stderr or "")[-2000:])
    return command


def command_for(record, source, destination, extra):
    """Reuse one XNU compile record: same flags, defines and include paths as the kernel build."""
    values = record["arguments"]
    command, index = [], 0
    while index < len(values):
        value = values[index]
        if value == record["file"]:
            command.append(str(source))
        elif value == "-o":
            command += ["-o", str(destination)]
            index += 1
        elif value in ("-MF", "-MJ"):
            index += 1
        elif value == "-Xclang" and values[index + 1].startswith("-W"):
            index += 1
        elif not value.startswith("-W") and value not in ("-MD", "-MP"):
            command.append(value)
        index += 1
    return command + list(extra)


def section_sizes(obj):
    """Map every section name otool reports for the object to its size in bytes.

    The section table is the only reliable statement about __DATA,__mod_init_func: nm does not print
    section names for an object, so a stray initializer slot would be invisible to a symbol-only check.
    """
    result = subprocess.run(["xcrun", "otool", "-l", str(obj)], check=True, capture_output=True, text=True)
    sizes, current = {}, None
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[0] == "sectname":
            current = fields[1]
            sizes.setdefault(current, 0)
        elif len(fields) == 2 and fields[0] == "size" and current is not None:
            sizes[current] = int(fields[1], 16)
            current = None
    return sizes


def symbols(target, global_only=True):
    command = ["xcrun", "nm"] + (["-g"] if global_only else []) + [str(target)]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def undefined_symbols(target):
    """The undefined references of one object (`nm -u`)."""
    return subprocess.run(["xcrun", "nm", "-u", str(target)], capture_output=True, text=True).stdout


def symbol_type(listing, name):
    """The nm type letter of `name`, preferring a definition ('') when the symbol is absent.

    A *defined* entry point is also referenced from the other object of this archive (the console
    handler in DaguWifiPhaseA.cpp calls Phase B's execute), so an archive-wide listing contains the
    same name as both `U` and `T`. The question this gate asks is "is it defined here as text", so
    any `T` wins over an undefined reference of the same name.
    """
    seen = ""
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[-1] == name:
            if fields[-2] == "T":
                return "T"
            seen = fields[-2]
    return seen


def defines_initializer(listing):
    """True when the object *defines* a __GLOBAL__sub_I_* symbol (an undefined reference does not count)."""
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) >= 2 and "__GLOBAL__sub_I" in fields[-1] and fields[-2] != "U":
            return True
    return False


def check_blob_gates(obj, symbols_expected):
    """The staging gates for the generated blob object: read-only section, no constructor."""
    entries = section_sizes(obj).get(MOD_INIT_SECTION, 0)
    if entries:
        raise SystemExit(f"{obj.name}: unexpected __DATA,{MOD_INIT_SECTION} ({entries} bytes)")
    if defines_initializer(symbols(obj, global_only=False)):
        raise SystemExit(f"{obj.name}: unexpected static initializer (__GLOBAL__sub_I_*)")
    listing = symbols(obj, global_only=False)
    missing = [name for name in symbols_expected if name not in listing]
    if missing:
        raise SystemExit(f"{obj.name} missing blob symbols: " + ", ".join(missing))


def resolve_abi(wifi_out, device_build=None):
    """Where the library's ABI headers and archive are, and what to tell the operator about them.

    Absence selects the profile's fallback. A partial installation must not silently
    select a different ABI or build mode.

    `device_build` is the sibling builder's own output directory (`<repo>/build/dagu-wifi`).
    `build-dagu-ath11k-wifi.py` is repo-rooted on purpose -- its BUILD is `REPO / 'build/dagu-wifi'`
    -- while this script runs with the *tree* as cwd, so its first choice is `tree/build/dagu-wifi`.
    Without the fallback the archive is present but invisible, the merge is skipped silently, and the
    link dies later with "_nw_wifi_* referenced from ..." instead of saying the library was not
    found. Try the tree copy first, then the builder's own directory.
    """
    candidates = [wifi_out]
    if device_build is not None and device_build.resolve() != wifi_out.resolve():
        candidates.append(device_build)
    for candidate in candidates:
        include_dir = candidate / ATH11K_INCLUDE_DIR
        archive = candidate / ATH11K_ARCHIVE
        missing_headers = [n for n in ATH11K_PROBE_HEADERS if not (include_dir / n).is_file()]
        if not missing_headers and archive.is_file():
            return include_dir, archive, []
        if archive.is_file() or len(missing_headers) != len(ATH11K_PROBE_HEADERS):
            missing = missing_headers + ([] if archive.is_file() else [archive.name])
            return None, None, [f"{candidate}: incomplete ath11k build, missing {', '.join(missing)}"]
    return None, None, []


def build_plan(macos, library):
    if macos and library is None:
        return PROBE_SOURCES, PROBE_REQUIRED, ["-DDAGU_WIFI_PROBE_ONLY=1"]
    options = ["-DDAGU_WIFI_MACOS_IFNET_ONLY=1"] if macos else []
    return PROBE_SOURCES + RUNTIME_SOURCES, PROBE_REQUIRED + RUNTIME_REQUIRED, options


def check_network_symbols(listing, probe_only):
    """Check macOS definitions and all network references, including weak imports."""
    definitions = {}
    # Mach-O adds one underscore to the C++ ABI. Match members, vtables and RTTI.
    shell_prefixes = tuple(f"__Z{tag}{len(cls)}{cls}" for cls in IPADOS_SHELLS
                           for tag in ("N", "NK", "TV", "TI", "TS"))
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) < 2:
            continue
        kind, name = fields[-2:]
        if kind != "U" and name.startswith(shell_prefixes):
            raise SystemExit(f"{ARCHIVE_NAME}: macOS cannot define iPadOS networking class {name}")
        if probe_only and name.startswith(("_nw_wifi_", "_dagu_wifi_stack_", "_dagu_wifi_net_")):
            raise SystemExit(f"{ARCHIVE_NAME}: probe-only build contains {name}")
        if name.startswith("_nw_wifi_"):
            types = definitions.setdefault(name, [])
            if kind != "U":
                types.append(kind)
    if not probe_only:
        for name in ("_nw_wifi_start", "_nw_wifi_stats"):
            definitions.setdefault(name, [])
        for name, types in definitions.items():
            expected = {"B", "D", "S"} if name in ("_nw_wifi_stats", "_nw_wifi_where") else {"T"}
            if len(types) != 1 or types[0] not in expected:
                raise SystemExit(f"{ARCHIVE_NAME}: {name} has invalid definitions {types}")


def object_members(listing, library):
    # Apple cctools ar -t includes the BSD symbol index. LLVM ar hides it.
    indexes = {"__.SYMDEF", "__.SYMDEF SORTED", "__.SYMDEF_64", "__.SYMDEF_64 SORTED"}
    members = listing.splitlines()
    if members and members[0] in indexes:
        members.pop(0)
    if not members or len(set(members)) != len(members) or any(
            not n.endswith(".o") or Path(n).name != n or "\\" in n or ":" in n for n in members):
        raise SystemExit(f"{library}: expected unique object basenames, got {members!r}")
    return members


def kernel_object_gate(record, check_object):
    """Match the actual XNU C++ object's entire subtype, including arm64e ABI bits."""
    reference = Path(record["directory"]) / "IOPlatformExpert.cpo"
    data = reference.read_bytes()
    check_object(data, reference.name)
    expected = struct.unpack_from("<I", data, 8)[0]

    def check(data, name):
        check_object(data, name)
        actual = struct.unpack_from("<I", data, 8)[0]
        if actual != expected:
            raise SystemExit(f"{name}: arm64e CPU subtype {actual:#010x}, "
                             f"expected {expected:#010x} from {reference.name}")

    print(f"DaguWifi: checking all objects against {reference.name} CPU subtype {expected:#010x}")
    return check


def check_library_target(library, check_object, ar=("xcrun", "ar")):
    """Validate every member, including ones with no public nw_wifi_* symbols."""
    library = library.resolve()
    with library.open("rb") as stream:
        if stream.read(8) != b"!<arch>\n":
            raise SystemExit(f"{library}: expected a single-architecture archive")
    members = object_members(subprocess.check_output([*ar, "-t", library], text=True), library)
    with tempfile.TemporaryDirectory() as scratch:
        subprocess.run([*ar, "-x", library], cwd=scratch, check=True)
        for name in members:
            check_object((Path(scratch) / name).read_bytes(), f"{library.name}({name})")


def print_config(wifi, sources, include_dir, archive, probe_only):
    """The `--check-config` report: what will be compiled, included and linked, and with what."""
    print(f"DaguWifi sources ({len(sources)}): " + ", ".join(sources))
    print(f"DaguWifi headers ({len(HEADERS)}): " + ", ".join(HEADERS))
    if probe_only:
        print("DaguWifi: probe only (no ath11k). Networking and en0 unavailable.")
    elif archive is not None:
        if os.environ.get("UNIXNU_XNU_TARGET") == "macosx":
            print("DaguWifi: BSD ifnet only. Native macOS Wi-Fi service integration is unverified.")
        print(f"ABI headers: {include_dir}")
        print(f"link plan: xcrun libtool -static -o {ARCHIVE_NAME} <ours>.a {archive}")
    else:
        print(f"link plan: xcrun ar rcs {ARCHIVE_NAME} <objects> (iPadOS weak imports, abi=0)")
    print(f"firmware: {wifi / 'firmware'} (4 images, pinned by size and sha256)")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--checkout", type=Path,
                        help="device repository root (default: $UNIXNU_DEVICE)")
    parser.add_argument("--directory", type=Path, help=f"output directory (default: {OUTPUT_DIR})")
    parser.add_argument("--check-config", action="store_true",
                        help="validate the source/header list, the ABI include directory and the "
                             "library archive, print the link plan and exit (needs no kernel tree)")
    parser.add_argument("--blob-only", action="store_true",
                        help="generate + assemble + gate DaguWifiFirmwareBlob.S only; needs no "
                             "kernel build tree, so the .incbin path can be checked on its own")
    args = parser.parse_args()

    tree = Path.cwd()
    if not (args.blob_only or args.check_config) and not (tree / "build/xnu").is_dir():
        raise SystemExit("run from the build tree (needs build/xnu); --check-config and --blob-only "
                         "do not need it")

    device = args.checkout or (Path(os.environ["UNIXNU_DEVICE"]).resolve()
                               if os.environ.get("UNIXNU_DEVICE") else None)
    if device is None:
        raise SystemExit("UNIXNU_DEVICE is not set; cannot locate package/drivers/Wifi")
    wifi = device / "package/drivers/Wifi"
    common = device / "package/core/Common"
    macos = os.environ.get("UNIXNU_XNU_TARGET") == "macosx"
    if not args.blob_only or args.check_config:
        include_dir, library, problems = resolve_abi(tree / "build/dagu-wifi", device / "build/dagu-wifi")
        if problems:
            raise SystemExit("; ".join(problems))
        sources, required, options = build_plan(macos, library)
        probe_only = macos and library is None
        for name in sources + HEADERS:
            if not (wifi / name).is_file():
                raise SystemExit(f"wifi source missing: {wifi / name}")
        if not (common / "types.h").is_file():
            raise SystemExit(f"{common / 'types.h'} missing: package/core/Common owns the project types")
        print_config(wifi, sources, include_dir, library, probe_only)

    if args.check_config:
        return

    if args.blob_only:
        # Self-contained check of the two things that can go wrong without a kernel tree: the digests
        # and the assembler. The target is the kernel's (arm64) so a section or alignment directive
        # that clang only accepts for another triple fails here rather than in the real build.
        out = (args.directory or tree / OUTPUT_DIR).resolve()
        generated, present, total = generate_blob(wifi, out)
        obj = out / (Path(BLOB_FILE).stem + ".o")
        command = assemble_blob(generated, obj, None)
        check_blob_gates(obj, BLOB_SYMBOLS)
        print(f"DaguWifi blob: {generated.name} -> {obj.name} ({total} bytes of firmware, "
              f"present=0x{present:X}) via {' '.join(command)}")
        return

    for shared in ("package/soc/Qcom/smmu/QcomAppsSmmu.h",
                   "package/soc/Qcom/smmu/IoSmmuPgtable.h"):
        if not (device / shared).is_file():
            raise SystemExit(f"{shared} missing: Apps SMMU and LPAE helpers live in package/soc/Qcom/smmu")
    tags = common / DEBUG_TAGS
    if not tags.is_file():
        raise SystemExit(f"{tags} missing: the archive logs through DebugUtil v2")
    if REQUIRED_TAG not in tags.read_text():
        raise SystemExit(f"{tags} has no {REQUIRED_TAG.rstrip(',')} row; register the WIFI tag there "
                         "before building, or every LOG_* in DaguWifiPhaseA.cpp fails to compile")

    record_path = tree / CXX_RECORD
    if not record_path.is_file():
        raise SystemExit(f"compile record missing: {record_path} (build the kernel once)")
    record = json.loads(record_path.read_text().strip().rstrip(","))

    out = (args.directory or tree / OUTPUT_DIR).resolve()
    archive_dir = args.directory.resolve() if args.directory else (tree / "build/dagu").resolve()
    archive_dir.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    if macos:
        target = runpy.run_path(str(tree / "scripts/kernel_target.py"))
        if target["TRIPLE"] != MACOS_TRIPLE:
            raise SystemExit(f"dagu macOS Wi-Fi needs {MACOS_TRIPLE}, got {target['TRIPLE']}")
        check_target = kernel_object_gate(record, target["check_object"])
        if library:
            check_library_target(library, check_target)
    # types.h resolves as "types.h" from package/core/Common, the logger as "debug/DebugUtil.h"; the
    # module's own headers come from package/drivers/Wifi. package/ itself is on the path so Wi-Fi includes
    # the shared Apps SMMU controller ("_Qcom/smmu/QcomAppsSmmu.h", linked once in libDaguQcom.a)
    # and the board glue includes "Wifi/DaguWifiPhaseA.h" (DaguDisplayGlue.cpp / DaguUsbCdc.cpp).
    includes = []
    if include_dir is not None:
        # The library's own ABI headers, so this archive sees exactly what the library was compiled
        # against (DaguWifiAbi.h prefers them over its mirror whenever they are on the path).
        includes += ["-I", str(include_dir)]
    # package/ is a two-level tree: the layer roots keep "core/Common/..." as well as the bare
    # "Common/...", "Qcom/..." and "Wifi/..." spellings resolving.
    for path in (device / "package", device / "package/core", device / "package/soc",
                 device / "package/drivers", common, wifi):
        includes += ["-I", str(path)]

    # The firmware blob first: it is an assembler pass, it has no dependencies on the C++ objects,
    # and generating it before the compiles means a bad digest fails in the first second.
    generated, present, total = generate_blob(wifi, out)
    blob_obj = out / (Path(BLOB_FILE).stem + ".o")
    assemble_blob(generated, blob_obj, record)

    objects = []
    for name in sources:
        obj = out / (Path(name).stem + ".o")
        result = subprocess.run(
            [str(part) for part in command_for(record, wifi / name, obj, FLAGS + options + includes)],
            cwd=record["directory"], capture_output=True, text=True)
        (out / (Path(name).stem + "-compile.log")).write_text(
            (result.stdout or "") + (result.stderr or ""))
        if result.returncode:
            raise SystemExit(f"{name} compile failed:\n" + (result.stdout or "")[-4000:]
                             + (result.stderr or "")[-4000:])
        objects.append(obj)
    objects.append(blob_obj)

    # ---- gates -----------------------------------------------------------------------------------
    # ---- gates -----------------------------------------------------------------------------------
    # Only iPadOS 17 needs the compatibility metaclasses. macOS already owns them.
    CONSTRUCTOR_TUS = set() if macos else {"DaguWifiNet"}
    for obj in objects:
        if macos:
            check_target(obj.read_bytes(), obj.name)
        entries = section_sizes(obj).get(MOD_INIT_SECTION, 0)
        if entries and obj.stem not in CONSTRUCTOR_TUS:
            raise SystemExit(f"{obj.name}: unexpected __DATA,{MOD_INIT_SECTION} ({entries} bytes); "
                             "the archive is force-loaded, so a static constructor would run at "
                             "early boot in memory nothing has set up yet")
        if defines_initializer(symbols(obj, global_only=False)) and obj.stem not in CONSTRUCTOR_TUS:
            raise SystemExit(f"{obj.name}: unexpected static initializer (__GLOBAL__sub_I_*)")
        imports = undefined_symbols(obj).split()
        for forbidden in FORBIDDEN_IMPORTS:
            if forbidden in imports:
                raise SystemExit(f"{obj.name} imports {forbidden}; Wi-Fi logging must go through "
                                 "package/core/Common/DebugUtil (AGENTS.md 3.1), never a bare console call")

    archive = archive_dir / ARCHIVE_NAME
    archive.unlink(missing_ok=True)
    # Build our own archive first, then fold the library in with libtool (which extracts members and
    # writes one flat archive). board.toml can only name one archive, and both halves must be
    # force-loaded together or the runtime's weak imports stay null and `wifi.stack` says `abi=0`.
    subprocess.run(["xcrun", "ar", "rcs", str(archive)] + [str(obj) for obj in objects], check=True)
    if library is not None:
        merged = archive_dir / (ARCHIVE_NAME + ".merged")
        merged.unlink(missing_ok=True)
        subprocess.run(["xcrun", "libtool", "-static", "-o", str(merged), str(archive), str(library)],
                       check=True)
        merged.replace(archive)
        print(f"DaguWifi: merged {library.name} ({library.stat().st_size} bytes) into {archive.name}")

    listing = symbols(archive)
    if macos:
        check_network_symbols(listing, probe_only)
    # Both hooks are weak imports from the board glue. A copy defined here would shadow the other
    # archive's, so each must be defined *once*, in this archive, as text.
    for name in required:
        if symbol_type(listing, name) != "T":
            raise SystemExit(f"{ARCHIVE_NAME}: {name} is '{symbol_type(listing, name) or 'absent'}' "
                             "not 'T' -- the entry points must be plain extern \"C\" functions")

    # The blob's own symbols: a missing one means the image is there but unreachable from C, which the
    # weak-import link would not report either.
    blob_listing = symbols(archive)
    for name in BLOB_SYMBOLS:
        if name not in blob_listing:
            raise SystemExit(f"{ARCHIVE_NAME} missing firmware symbol: {name}")

    print(f"DaguWifi: {archive} ({len(objects)} object(s); force-load it, every entry point is "
          "reached through a weak import)")
    # The size report the design doc asks for (§5.2): the archive is not a payload member, so this is
    # what the kernel image and therefore boot.img grow by, not what payload.img has to hold.
    print(f"DaguWifi firmware: {total} bytes in __DATA_CONST,__const "
          f"(present=0x{present:X}); kernel.macho grows by ~{total / (1024 * 1024):.1f} MiB")


if __name__ == "__main__":
    main()
