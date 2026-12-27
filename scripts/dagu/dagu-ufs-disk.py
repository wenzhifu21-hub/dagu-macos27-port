#!/usr/bin/env python3
"""Build UfsDisk-dagu: single APFS (iPadOS) or verified windows (macOS) (libUfsDisk.a).

One archive holds every layer of package/drivers/UfsDisk (hal, engine, iokit, compat) plus the
foreign objects it cannot work without, including macOS VerifiedRoot objects when selected:

  IOBlockStorageDevice.o   the profile's pinned IOStorageFamily source, compiled here so our
                           IOBlockStorageDevice subclass has the selected OS's vtable slots and every
                           default implementation in the archive. Its registration macro is rewritten
                           to name the runtime class "UniXNUBlockStorageDevice" and to take the
                           superclass from native_source_storage_parent(), because IOStorageFamily is
                           already in the prelinked kernel and a second metaclass named
                           IOBlockStorageDevice made OSMetaClass panic.
  BootLog.o                the tail log writer (package/core/Common/bootlog), so the log window and the
                           driver that opens it ship in the same kext.
  NativeRamBlock.o         still needed for the UEFI payload's gpu-addon and _SysHook plumbing even
                           on iPadOS. macOS also needs the packed Data seed. Modified as a copy: the original object under
                           build/ram-block stays byte-identical, so running this script and
                           dagu-ufs-native.py in either order is idempotent and they do not fight.

Two ABI details are forced by the board and are the reason this cannot use the generic
dagu-cc.py module rule:

1. The pinned storage headers gate doLockUnlockMedia, reportLockability,
   reportPollRequirements and doDiscard on TARGET_OS_OSX. The macOS kernel
   still uses an iOS target triple. Select the same storage layout here and
   in the RamBlock recipe. In 26C5035r the stock reportMediaState and
   doAsyncReadWrite slots are 285 and 291. The iOS layout puts them at
   283 and 288 in that kernel. See porting/macos27/test_storage_abi.py.

2. The class initializers must not run from __DATA,__mod_init_func. They construct metaclasses that
   need IOStorageFamily's classes, which do not exist that early. They are removed from the object
   files here and called explicitly from iokit/UfsBootstrap.cpp inside the preModLoad/postModLoad
   bracket (__GLOBAL__sub_I_IOBlockStorageDevice.cpp, __GLOBAL__sub_I_UfsWholeDiskDevice.cpp,
   and the weak __GLOBAL__sub_I_NativeRamBlock.cpp).

Usage (from the build tree, as the module rule does):
    python3 scripts/dagu/dagu-ufs-disk.py [--directory OBJDIR] [--checkout CHECKOUT]

Set DAGU_UFS_READ_ONLY=1 for a macOS diagnostic build. This affects only
the dagu UFS driver. Use a separate build tree and verify the linked marker.
"""
import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

from storage_abi import target_flags

# Every layer of package/drivers/UfsDisk that must contribute objects. The four-layer split is the module's
# architecture (see package/drivers/UfsDisk/ARCHITECTURE.md); a missing layer means the archive cannot link.
LAYERS = ("hal", "engine", "iokit", "compat")

# C ABI symbols the kernel, Audio, Display, BootLog and USB console require from libUfsDisk.a.
# Checked after the archive is written, so a partially populated tree cannot silently produce an
# archive that fails at kernel link time with a wall of undefined symbols.
REQUIRED_SYMBOLS = (
    "native_source_storage_start",
    "native_source_storage_parent",
    "native_ufs_source_create",
    "native_ufs_part_find",
    "native_ufs_part_read",
    "native_ufs_log_open",
    "native_ufs_log_write",
    "native_ufs_log_read",
    "native_ufs_log_sync",
    "native_ufs_log_panic",
    "native_ufs_export_blocks",
    "native_ufs_export_write",
    "native_ufs_dpu_live",
    "native_ufs_dpu_map",
    "native_ufs_single_disk_root_authorized",
    "native_ufs_volume_device",
    "native_ufs_block_authenticates",
    "native_ufs_stats_text",
    "native_ufs_progress_text",
    "native_ufs_dme_get",
    "native_ufs_slot_stats",
)


def read_only_mode(arguments):
    requested = os.environ.get("DAGU_UFS_READ_ONLY", "0")
    if requested not in ("0", "1"):
        raise SystemExit("UfsDisk: DAGU_UFS_READ_ONLY must be exactly 0 or 1")
    if any("DAGU_UFS_READ_ONLY" in arg for arg in arguments):
        raise SystemExit("UfsDisk: set DAGU_UFS_READ_ONLY via the environment only")
    if requested == "1" and os.environ.get("UNIXNU_XNU_TARGET") != "macosx":
        raise SystemExit("UfsDisk: diagnostic mode requires UNIXNU_XNU_TARGET=macosx")
    return requested == "1"


def check_mode_marker(defined, read_only):
    expected = "dagu_ufs_read_only_marker" if read_only else "dagu_ufs_writable_marker"
    if defined.intersection({"dagu_ufs_read_only_marker", "dagu_ufs_writable_marker"}) != {expected}:
        raise SystemExit(f"UfsDisk: archive must contain only the selected mode marker {expected}")


def find_feed(tree, checkout):
    """Use the source selected and checked by UniXNU's prepare-storage-headers.py."""
    feed = (tree / "refer/IOStorageFamily").resolve()
    if not (feed / "IOBlockStorageDevice.cpp").is_file():
        raise SystemExit(f"UfsDisk: IOStorageFamily missing from {tree}/refer")
    if checkout is not None and not feed.is_relative_to((checkout / "out/feeds").resolve()):
        raise SystemExit(f"UfsDisk: {feed} is outside the requested checkout")
    report = json.loads((tree / "build/storage-abi/headers.json").read_text())
    revision = os.environ.get("UNIXNU_IOSTORAGEFAMILY_COMMIT")
    if Path(report["source"]).resolve() != feed or (revision and report["source_revision"] != revision):
        raise SystemExit("UfsDisk: prepared storage headers do not match the selected IOStorageFamily")
    return feed


def compile_record(tree):
    record_path = (tree / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit"
                          "/DEVELOPMENT/IOPlatformExpert.cpo.json")
    if not record_path.is_file():
        raise SystemExit(f"UfsDisk: kernel compile record missing: {record_path}")
    # The .cpo.json of a build tree is a comma-terminated array element, not a document.
    return json.loads(record_path.read_text().strip().rstrip(","))


def command_for(record, source, destination, extra):
    """Reuse the kernel's own clang invocation, swapping the source and the output path.

    Warning flags from the record are dropped and re-chosen below, exactly like
    dagu-ufs-native.py: the tree's -Weverything set is tuned for Apple's own sources, not for ours.
    """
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
    command += ["-Wall", "-Wextra", "-Werror",
                "-Wno-unused-parameter", "-Wno-c99-designator",
                "-Wno-reorder-init-list", "-Wno-deprecated-declarations",
                # Apple headers mix anonymous option enums on purpose
                # (kIODirectionInOut | kIOMemoryPhysicallyContiguous) and the kernel build silences
                # that conversion in its own flag list; the record's -W flags are dropped above.
                "-Wno-deprecated-anon-enum-enum-conversion",
                "-Wno-anon-enum-enum-conversion",
                "-fno-sanitize=signed-integer-overflow",
                # osfmk for vm/pmap interfaces used by the DMA pool on the kernel side.
                "-I", str(record["_osfmk"]),
                *record["_storage_flags"],
                "-I", str(record["_storage_abi"]),
                # package/core/Common carries types.h and DebugUtil/DebugUtil.h.
                "-I", str(record["_device"] / "package/core/Common"),
                # package/ plus every layer root: "core/Common/...", "_Qcom/..." (now package/soc/Qcom)
                # and the bare module spellings all resolve.
                "-I", str(record["_device"] / "package"),
                "-I", str(record["_device"] / "package/core"),
                "-I", str(record["_device"] / "package/soc"),
                "-I", str(record["_device"] / "package/drivers"),
                "-I", str(record["_device"] / "package/drivers/UfsDisk/include"),
                "-I", str(record["_device"] / "package/drivers/UfsDisk"),
                # Each layer is its own include root, so an upper layer may name a lower layer's
                # header directly (compat/UfsDpuScanoutBridge.cpp -> "UfsController.h") without the
                # layers growing relative ../ paths.
                "-I", str(record["_device"] / "package/drivers/UfsDisk/hal"),
                "-I", str(record["_device"] / "package/drivers/UfsDisk/engine"),
                "-I", str(record["_device"] / "package/drivers/UfsDisk/iokit"),
                "-I", str(record["_device"] / "package/drivers/UfsDisk/compat"),
                "-mgeneral-regs-only"]
    return command + extra


def run(command, cwd, log_path, what):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
    log_path.write_text((result.stdout or "") + (result.stderr or ""))
    if result.returncode:
        tail = ((result.stdout or "") + (result.stderr or ""))[-4000:]
        raise SystemExit(f"{what} failed:\n{tail}")


def rewrite_block_storage_device(feed, destination):
    """Rename the runtime metaclass and inject the live superclass lookup (see the docstring)."""
    original = (feed / "IOBlockStorageDevice.cpp").read_text()
    macro = "OSDefineMetaClassAndAbstractStructors(IOBlockStorageDevice,IOService)"
    if original.count(macro) != 1:
        raise SystemExit("UfsDisk: pinned IOBlockStorageDevice registration macro changed")
    replacement = (
        "extern \"C\" const OSMetaClass *native_source_storage_parent(void);" + chr(10) +
        "OSDefineMetaClassWithInit(IOBlockStorageDevice, IOService, )" + chr(10) +
        "IOBlockStorageDevice::MetaClass::MetaClass()" + chr(10) +
        "    : OSMetaClass(\"UniXNUBlockStorageDevice\", native_source_storage_parent(), "
        "sizeof(IOBlockStorageDevice)) {}" + chr(10) +
        "OSDefineAbstractStructors(IOBlockStorageDevice, IOService)" + chr(10) +
        "OSDefineOperatorMethods(IOBlockStorageDevice)" + chr(10)
    )
    destination.write_text(original.replace(macro, replacement))


def objcopy():
    tool = shutil.which("llvm-objcopy") or "/opt/local/bin/llvm-objcopy"
    if not Path(tool).is_file():
        raise SystemExit("UfsDisk: llvm-objcopy not found (needed to strip __mod_init_func)")
    return tool


def define_symbol(objcopytool, path, symbol):
    subprocess.run([objcopytool, f"--globalize-symbol={symbol}", str(path)], check=True)


def mod_init_bytes(objdump, path):
    """Size of __DATA,__mod_init_func in an object, 0 when the section is absent."""
    result = subprocess.run([objdump, "--macho", "--section-headers", str(path)],
                            capture_output=True, text=True)
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[1] == "__mod_init_func":
            return int(parts[2], 16)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tree", type=Path, help="build tree (default: the current directory)")
    parser.add_argument("--directory", type=Path, help="object staging directory")
    parser.add_argument("--checkout", type=Path, help="UniXNU checkout that produced out/feeds")
    parser.add_argument("--archive", type=Path, help="output archive (default build/dagu/libUfsDisk.a)")
    parser.add_argument("--allow-incomplete", action="store_true",
                        help="Wave-1 escape hatch: write the archive even when required C ABI "
                             "symbols are missing (a partial package/drivers/UfsDisk tree)")
    args = parser.parse_args()

    tree = (args.tree or Path.cwd()).resolve()
    if not (tree / "build/xnu").is_dir():
        raise SystemExit("run from the build tree (needs build/xnu)")

    device = Path(os.environ["UNIXNU_DEVICE"]).resolve() if os.environ.get("UNIXNU_DEVICE") else None
    if device is None or not (device / "package/drivers/UfsDisk").is_dir():
        raise SystemExit(f"UfsDisk: package/drivers/UfsDisk missing under UNIXNU_DEVICE={device}")

    feed = find_feed(tree, args.checkout)

    record = compile_record(tree)
    read_only = read_only_mode(record["arguments"])
    if read_only and args.allow_incomplete:
        raise SystemExit("UfsDisk: diagnostic mode forbids incomplete archives")
    out = (args.directory or tree / "build/dagu/obj/UfsDisk" / ("ro" if read_only else "rw")).resolve()
    archive = (args.archive or tree / "build/dagu/libUfsDisk.a").resolve()
    out.mkdir(parents=True, exist_ok=True)
    archive.parent.mkdir(parents=True, exist_ok=True)

    record["_osfmk"] = tree / ".cache/xnu-work/osfmk"
    record["_storage_flags"] = target_flags(out, record["arguments"])
    record["_storage_flags"].append(f"-DDAGU_UFS_READ_ONLY={int(read_only)}")
    verified = os.environ.get("UNIXNU_XNU_TARGET") == "macosx"
    if not verified and any(arg in ("-DXNU_TARGET_OS_OSX", "-DXNU_TARGET_OS_OSX=1")
                            for arg in record["arguments"]):
        raise SystemExit("macOS UFS requires UNIXNU_XNU_TARGET=macosx and VerifiedRoot")
    root = tree / "build/dagu/obj/VerifiedRoot"
    if verified:
        if os.environ.get("UNIXNU_DATA_GIB", "").strip() not in ("", "16"):
            raise SystemExit("dagu UFS and the Data seed must both use 16 GiB")
        record["_storage_flags"] += ["-DDAGU_MACOS_VERIFIED_ROOT=1", "-DDAGU_MACOS_DATA_GIB=16",
                                     "-I", str(tree / "kits/VerifiedRoot/include"), "-I", str(root)]
    record["_storage_abi"] = tree / "build/storage-abi/include"
    record["_device"] = device
    record["_tree"] = tree

    def build(source, extra=()):
        obj = out / (source.stem + ".o")
        log = out / (source.stem + "-compile.log")
        run(command_for(record, source, obj, list(extra)), record["directory"], log,
            f"UfsDisk: {source.name}")
        return obj

    module = device / "package/drivers/UfsDisk"
    sources = []
    missing = []
    for layer in LAYERS:
        directory = module / layer
        found = sorted(p for p in directory.glob("*.cpp")) if directory.is_dir() else []
        if not found:
            missing.append(layer)
        sources += found

    # Show independent diagnostics together. Never archive a partially built driver.
    objects, failures = [], []
    for source in sources:
        try:
            objects.append(build(source))
        except SystemExit as error:
            failures.append(str(error))
    if failures:
        raise SystemExit("\n".join(failures))
    if verified:
        objects += [root / name for name in ("verified_root.o", "xnu_crypto.o", "root_anchor.o")]

    # The pinned IOStorageFamily source, with the metaclass rewritten.
    base_source = out / "IOBlockStorageDevice.cpp"
    rewrite_block_storage_device(feed, base_source)
    objects.append(build(base_source))

    # The tail log writer rides along so the UFS driver and the log window are one kext.
    objects.append(build(device / "package/core/Common/bootlog/BootLog.cpp"))

    objcopytool = objcopy()
    objdump = shutil.which("llvm-objdump") or "/opt/local/bin/llvm-objdump"

    # Strip the class initializers that must not run at load time, and globalize the ones
    # UfsBootstrap.cpp calls by name (they are emitted with internal linkage).
    for source, symbol in ((base_source, "__GLOBAL__sub_I_IOBlockStorageDevice.cpp"),
                           (module / "iokit/UfsWholeDiskDevice.cpp",
                            "__GLOBAL__sub_I_UfsWholeDiskDevice.cpp")):
        obj = out / (source.stem + ".o")
        subprocess.run([objcopytool, "--remove-section=__DATA,__mod_init_func", str(obj)], check=True)
        define_symbol(objcopytool, obj, symbol)

    # Every other object must stay free of static initializers: the kernel does not run
    # __mod_init_func for a force-loaded archive, so a constructor there would silently never run.
    for obj in objects:
        remaining = mod_init_bytes(objdump, obj)
        if remaining:
            print(f"UfsDisk: WARNING {obj.name}: {remaining} bytes of __mod_init_func remain; "
                  f"its static initializers will not run at boot")

    # NativeRamBlock: always a private copy, so the object under build/ram-block stays pristine.
    include_ram = os.environ.get("XNU_NATIVE_RAM_BLOCK", "1") != "0"
    ram_source = tree / "build/ram-block/NativeRamBlock.o"
    if include_ram and ram_source.is_file():
        ram_object = out / "NativeRamBlock.o"
        shutil.copyfile(ram_source, ram_object)
        subprocess.run([objcopytool, "--remove-section=__DATA,__mod_init_func", str(ram_object)],
                       check=True)
        define_symbol(objcopytool, ram_object, "__GLOBAL__sub_I_NativeRamBlock.cpp")
        objects.append(ram_object)
    else:
        print("UfsDisk: WARNING NativeRamBlock.o not found; gpu-addon/_SysHook will be unavailable")

    archive.unlink(missing_ok=True)
    # ZERO_AR_DATE: deterministic archive, so two runs over unchanged sources compare by sha256
    # instead of differing on each member's mtime (the XNU build sets it for the same reason).
    subprocess.run(["xcrun", "ar", "rcs", str(archive)] + [str(obj) for obj in objects], check=True,
                   env={**os.environ, "ZERO_AR_DATE": "1"})

    # Self-check 1: an archive missing a layer links only by failing later, in the kernel build, with
    # an unreadable undefined-symbol wall. Self-check 2: two members defining the same strong symbol
    # is a duplicate-symbol link failure, and weaker (W/V) definitions are the normal C++ case.
    nm = shutil.which("llvm-nm") or "/opt/local/bin/llvm-nm"
    defined = set()
    strong_owner = {}
    duplicates = []
    member = "?"
    for line in subprocess.run([nm, "--defined-only", str(archive)],
                               capture_output=True, text=True, check=True).stdout.splitlines():
        if line.endswith(":") and "(" in line:
            member = line.rstrip(":")
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        kind, symbol = parts[-2], parts[-1].lstrip("_")
        defined.add(symbol)
        if kind in ("T", "D", "B", "S", "C", "G"):
            if symbol in strong_owner:
                duplicates.append(f"{symbol} ({strong_owner[symbol]} + {member})")
            else:
                strong_owner[symbol] = member
    check_mode_marker(defined, read_only)
    needed = REQUIRED_SYMBOLS
    if verified:
        needed += ("dagu_data_cow_limit_bytes", "native_ram_block_volume_seed",
                   "native_verified_block_manifest_sha384", "native_verified_block_root_authorized",
                   "native_verified_block_volume_device", "vr_open", "vr_verify_block", "vr_xnu_crypto",
                   "verified_root_key", "native_ufs_store_open", "native_ufs_store_read", "native_ufs_store_readv",
                   "native_ufs_store_write")
    absent = [symbol for symbol in needed if symbol not in defined]

    if missing:
        print("UfsDisk: WARNING empty layer(s): " + ", ".join(missing))
    if duplicates:
        print("UfsDisk: duplicate strong symbols: " + ", ".join(sorted(set(duplicates))[:20]))
        if not args.allow_incomplete:
            raise SystemExit("UfsDisk: duplicate strong symbols; the kernel link would fail")
    if absent:
        print("UfsDisk: missing C ABI symbols: " + ", ".join(absent))
        if not args.allow_incomplete:
            raise SystemExit("UfsDisk: archive incomplete; fix the layers above or pass "
                             "--allow-incomplete for a partial tree")

    print(f"UfsDisk: {archive} ({len(objects)} objects, DAGU_UFS_READ_ONLY={int(read_only)})")


if __name__ == "__main__":
    main()
