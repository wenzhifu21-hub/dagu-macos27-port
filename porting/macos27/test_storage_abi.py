"""Run host tests, or use --candidate kernel.macho to gate a 26C5035r prelink."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import runpy
import sys
import tomllib
from types import SimpleNamespace
import unittest
import uuid as guid
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts/dagu"
sys.path.insert(0, str(SCRIPTS))
from macos27_fileset import Fileset
from storage_abi import target_flags


MACOS_UUID = "84581E99-85BE-4957-AC53-2947E887B3E4"
IPADOS_UUID = "04769D26-2CA0-4825-B443-E2E5F88300F2"
ROOT_SYMBOL = "_dagu_root_uuid"
HASH_SYMBOL = "_dagu_root_sha256"


def profile_pins():
    path = REPO.parent / "UniXNU/profiles/os/macos-27.3-26C5035r/profile.toml"
    root = tomllib.loads(path.read_text(encoding="utf-8"))["root"]
    names = ("os", "systemos", "app")
    return (b"".join(guid.UUID(root[n + "_volume_uuid"]).bytes for n in names),
            b"".join(bytes.fromhex(root[n + "_image_sha256"]) for n in names))


# Zero-based indices from the vtable address point. Check both sides of the
# four TARGET_OS_OSX additions, including the one after doAsyncReadWrite.
OVERRIDES = {
    272: ("doEjectMedia", "v"),
    281: ("reportBlockSize", "Py"),
    282: ("reportEjectability", "Pb"),
    284: ("reportMaxValidBlock", "Py"),
    285: ("reportMediaState", "PbS0_"),
    287: ("reportRemovability", "Pb"),
    288: ("reportWriteProtection", "Pb"),
    291: ("doAsyncReadWrite", "P18IOMemoryDescriptoryyP19IOStorageAttributesP19IOStorageCompletion"),
    296: ("doSynchronize", "yyj"),
}
INHERITED = {
    275: ("doLockUnlockMedia", "b"),
    283: ("reportLockability", "Pb"),
    286: ("reportPollRequirements", "PbS0_"),
    293: ("doDiscard", "yy"),
}
CLASSES = (
    ("com.apple.iokit.IOStorageFamily", "24IOUserBlockStorageDevice"),
    ("com.apple.kernel", "18UfsWholeDiskDevice"),
    ("com.apple.kernel", "14NativeRamBlock"),
)


def audit_candidate(image):
    problems = []
    kernel = image.symbols("com.apple.kernel")
    ids, pins = profile_pins()
    if ROOT_SYMBOL not in kernel or image.read(kernel[ROOT_SYMBOL], len(ids)) != ids:
        problems.append("verified UUID list does not match the 26C5035r OS volume set")
    if HASH_SYMBOL not in kernel or image.read(kernel[HASH_SYMBOL], len(pins)) != pins:
        problems.append("verified SHA-256 list does not match the 26C5035r OS volume set")
    if "_native_ufs_publish_single_boot_manifest" in kernel:
        problems.append("obsolete single-APFS manifest still active")
    if IPADOS_UUID.encode() + b"\0" in image.blob:
        problems.append("kernel still contains the iPadOS 21H461 root UUID")
    for entry, cls in CLASSES:
        symbols = image.symbols(entry)
        slots = image.slots(symbols["__ZTV" + cls], max(OVERRIDES) + 1)
        for owner, methods in ((cls, OVERRIDES), ("20IOBlockStorageDevice", INHERITED)):
            for index, (method, args) in methods.items():
                name = f"__ZN{owner}{len(method)}{method}E{args}"
                address = symbols.get(name)
                if address is None or slots[index] != address:
                    actual = slots.index(address) if address in slots else "missing"
                    problems.append(f"{cls}.{method} expected {index}, found {actual}")
    if problems:
        raise ValueError("storage profile mismatch:\n  " + "\n  ".join(problems))


class StorageBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("ufs_disk", SCRIPTS / "dagu-ufs-disk.py")
        cls.ufs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.ufs)

    def test_macos_includes_target_header_in_ufs_compile(self):
        arguments = ["clang++", "-DXNU_TARGET_OS_OSX", "-o", "old.o", "old.cpp"]
        with patch.dict(os.environ, UNIXNU_XNU_TARGET="macosx"), patch.object(Path, "write_text") as write:
            flags = target_flags(Path("obj"), arguments)
        self.assertIn("#undef TARGET_OS_OSX\n#define TARGET_OS_OSX 1\n", write.call_args.args[0])
        record = dict(file="old.cpp", arguments=arguments, _storage_flags=flags,
                      _osfmk="osfmk", _storage_abi="storage", _device=Path("device"))
        cmd = self.ufs.command_for(record, "disk.cpp", "disk.o", [])
        i = cmd.index("-include")
        self.assertEqual(cmd[i:i + 2], ["-include", str(Path("obj/macos-target.h"))])
        self.assertIn("-DXNU_TARGET_OS_OSX", cmd)

    def test_ios_uses_iphoneos_header(self):
        with patch.dict(os.environ, UNIXNU_XNU_TARGET="ios"), patch.object(Path, "mkdir"), \
                patch("subprocess.check_output", return_value="SDK\n") as sdk, patch("shutil.copyfile") as copy:
            flags = target_flags(Path("obj"), ["-DXNU_TARGET_OS_IOS"])
        sdk.assert_called_once_with(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True)
        copy.assert_called_once_with(Path("SDK/usr/include/TargetConditionals.h"),
                                     Path("obj/include-ios/TargetConditionals.h"))
        self.assertEqual(flags, ["-I", str(Path("obj/include-ios"))])

    def test_ramblock_recipe_uses_macos_header(self):
        # Exercise the actual recipe, stopping at its compiler invocation.
        recipe = SCRIPTS.parent / "build-arm-driver.py"
        target = SimpleNamespace(ARCH="arm64e", TRIPLE="arm64e-apple-ios", check_object=None)
        catalog = """[[component]]
id = "RamBlock"
kind = "driver"
legacy_name = "NativeRamBlock"
source_files = ["NativeRamBlock.cpp"]
outputs = ["build/ram-block/libRamBlock.a"]
"""
        record = dict(arguments=["clang++", "-DXNU_TARGET_OS_OSX", "old.cpp", "-o", "old.o"],
                      file="old.cpp", directory="build")
        with patch.dict(os.environ, UNIXNU_XNU_TARGET="macosx"), \
                patch.dict(sys.modules, kernel_target=target), \
                patch.object(sys, "path", [str(SCRIPTS.parent), *sys.path]), \
                patch("dagu.ramblock_cow.stage_ramblock", return_value=Path("macos-cow/NativeRamBlock.cpp")) as stage, \
                patch.object(sys, "argv", [str(recipe), "RamBlock"]), \
                patch.object(Path, "read_text", side_effect=[catalog, json.dumps(record)]), \
                patch.object(Path, "write_text"), patch.object(Path, "mkdir"), \
                patch("subprocess.run", side_effect=[SimpleNamespace(stderr=""), RuntimeError("compiler")]) as run:
            with self.assertRaisesRegex(RuntimeError, "compiler"):
                runpy.run_path(str(recipe), run_name="__main__")
        command = run.call_args.args[0]
        self.assertEqual(Path(command[command.index("-include") + 1]).name, "macos-target.h")
        stage.assert_called_once()
        self.assertIn(str(Path("macos-cow/NativeRamBlock.cpp")), command)

    def test_conflicting_target_stops(self):
        with patch.dict(os.environ, UNIXNU_XNU_TARGET="macosx"), self.assertRaisesRegex(SystemExit, "conflicts"):
            target_flags(Path("obj"), ["-DXNU_TARGET_OS_IOS=1"])

    def test_wrong_header_revision_stops(self):
        tree = Path("tree")
        headers = dict(source=str(tree / "refer/IOStorageFamily"), source_revision="previous")
        with patch.dict(os.environ, UNIXNU_IOSTORAGEFAMILY_COMMIT="selected"), \
                patch.object(Path, "is_file", return_value=True), \
                patch.object(Path, "read_text", return_value=json.dumps(headers)), \
                self.assertRaisesRegex(SystemExit, "prepared storage headers"):
            self.ufs.find_feed(tree, None)


class StorageLayoutTests(unittest.TestCase):
    def setUp(self):
        self.tables = {}
        self.names = {}
        for i, (entry, cls) in enumerate(CLASSES):
            names = self.names.setdefault(entry, {})
            names["__ZTV" + cls] = i
            self.tables[i] = [0] * 297
            for owner, methods in ((cls, OVERRIDES), ("20IOBlockStorageDevice", INHERITED)):
                for index, (method, args) in methods.items():
                    name = f"__ZN{owner}{len(method)}{method}E{args}"
                    self.tables[i][index] = names.setdefault(name, len(names) + 100)
        self.names["com.apple.kernel"][ROOT_SYMBOL] = 0
        ids, pins = profile_pins()
        self.names["com.apple.kernel"][HASH_SYMBOL] = len(ids)
        self.blob = ids + pins

    def read(self, address, count):
        return self.blob[address:address + count]

    def symbols(self, entry):
        return self.names[entry]

    def slots(self, address, count):
        return self.tables[address][:count]

    def test_matching_layout(self):
        audit_candidate(self)

    def test_stale_root_uuid_stops(self):
        self.blob += IPADOS_UUID.encode() + b"\0"
        with self.assertRaisesRegex(ValueError, "iPadOS 21H461 root UUID"):
            audit_candidate(self)
        self.names["com.apple.kernel"][ROOT_SYMBOL] = 37
        with self.assertRaisesRegex(ValueError, "does not match the 26C5035r OS volume"):
            audit_candidate(self)

    def test_each_class_is_checked(self):
        for i, (_, cls) in enumerate(CLASSES):
            with self.subTest(cls=cls):
                slots = self.tables[i]
                slots[283], slots[285] = slots[285], slots[283]
                with self.assertRaisesRegex(ValueError, rf"{cls}\.reportMediaState expected 285, found 283"):
                    audit_candidate(self)
                slots[283], slots[285] = slots[285], slots[283]

    def test_missing_inherited_method_stops(self):
        del self.names["com.apple.kernel"]["__ZN20IOBlockStorageDevice9doDiscardEyy"]
        with self.assertRaisesRegex(ValueError, "doDiscard expected 293, found missing"):
            audit_candidate(self)


class VolumeProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("apfs", SCRIPTS / "build-single-apfs-image.py")
        cls.builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.builder)

    def test_root_volume_matches_profile(self):
        board = tomllib.loads((REPO / "board.toml").read_text(encoding="utf-8"))
        lookup = (REPO / "package/drivers/UfsDisk/iokit/UfsVolumeLookup.cpp").read_text(encoding="utf-8")
        self.assertEqual(self.builder.OS_UUID, IPADOS_UUID)
        for profile, uuid, source in (
            ("macos-27.3-26C5035r", MACOS_UUID, None),
            ("ipados-17.7.11-21H461", IPADOS_UUID, "xnu/dagu-single-apfs-mount.patch"),
        ):
            with self.subTest(profile=profile):
                override = board["os_overrides"][profile].get("payload", {}).get("adt", {})
                self.assertEqual(override.get("root_match_volume_uuid", board["payload"]["adt"]["root_match_volume_uuid"]), uuid)
                if source is None:
                    self.assertEqual(profile_pins()[0][:16], guid.UUID(uuid).bytes)
                    self.assertNotIn("dagu-macos27-storage-stage3.patch",
                                     (REPO / "patches/xnu-12377/storage-series").read_text())
                    continue
                self.assertIn(f'kRootVolumeUuid = "{uuid}"', lookup)
                self.assertIn(f'rootUUID[] = "{uuid}"', (REPO / "patches" / source).read_text(encoding="utf-8"))

    def test_ipados_builder_rejects_macos_before_merge(self):
        self.builder.check_ipados_version(plistlib.dumps({"ProductBuildVersion": "21H461"}))
        for value in ({"ProductBuildVersion": "26C5035r"}, {}):
            with self.assertRaisesRegex(self.builder.BuildError, "requires iPadOS"):
                self.builder.check_ipados_version(plistlib.dumps(value))

    def test_ipados_builder_rejects_macos_environment_before_staging(self):
        with patch.dict(os.environ, UNIXNU_XNU_TARGET="macosx"), patch("tempfile.mkdtemp") as temp, \
                patch("sys.stderr"), self.assertRaises(SystemExit) as err:
            self.builder.main([])
        self.assertEqual(err.exception.code, 2)
        temp.assert_not_called()


if __name__ == "__main__":
    if "--candidate" in sys.argv:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--candidate", type=Path, required=True)
        try:
            audit_candidate(Fileset(parser.parse_args().candidate))
        except (ValueError, OSError, KeyError) as exc:
            raise SystemExit(f"Storage ABI FAIL: {exc}")
        print("Storage ABI PASS: 26C5035r root UUID and 13 slots each in IOUserBlockStorageDevice, UfsWholeDiskDevice and NativeRamBlock")
    else:
        unittest.main()
