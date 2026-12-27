"""Check host profile selection and optionally inspect locally built SysHook/runtime artifacts.

Run without arguments for fixture tests. After building on macOS, pass
--archive PATH/TO/libSysHook.a and --runtime-dir PATH/TO/runtime.
This checks packaging only. Signature verification still belongs to UniXNU/XNU.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import plistlib
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


DEVICE = Path(__file__).resolve().parents[2]
MAC = "macos-27.3-26C5035r"
IPAD = "ipados-17.7.11-21H461"
sys.path.insert(0, str(DEVICE / 'scripts/dagu'))
import macos27_runtime as runtime_builder

SHIM = "bootshim/apfs_boot_util"
MAKE = shutil.which("gmake") or shutil.which("make")
spec = importlib.util.spec_from_file_location("compose_hooks", DEVICE / "scripts/dagu/compose-hooks.py")
hooks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hooks)


def check_archive(data):
    """Supplement the module builder's Mach-O export/import and initializer checks."""
    if not data.startswith(b"!<arch>\n"):
        raise ValueError("not an ar archive")
    for required in (MAC.encode(), b"SysHookProfileMacos.o", b"SysHookMount.o", b"SysHookConsole.o"):
        if required not in data:
            raise ValueError(f"missing macOS archive marker {required!r}")
    for old in (IPAD.encode(), b"SysHookProfileIpados17.o", b"DaguTrustCache.o",
                b"NativeAdrenoMetal", b"_sysctl_register_oid", b"_trust_cache_mut_rt"):
        if old in data:
            raise ValueError(f"unexpected iPadOS archive marker {old!r}")


def check_runtime(directory, metal=False):
    """The upstream runtime still records the boot shim under the gpu_addon key."""
    inputs = json.loads((directory / "inputs.json").read_text(encoding="utf-8"))["inputs"]
    addon = inputs.get("gpu_addon")
    if not addon:
        raise ValueError("missing macOS boot shim addon in runtime/inputs.json")
    path = Path(addon["path"])
    if not path.is_absolute():
        path = directory / path
    if path.resolve().parent != directory.resolve() or not path.is_file():
        raise ValueError("expected an addon file generated inside the runtime directory")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != addon["sha256"]:
        raise ValueError("runtime addon SHA-256 mismatch")
    runtime_builder.check_addon(data, metal=metal)


class ProfileTests(unittest.TestCase):
    def test_board_runtime(self):
        mac = hooks.board_config()["os_overrides"][MAC]
        self.assertNotIn("hooks", mac)
        payload = mac["payload"]
        args = payload["kernel_args"]
        self.assertIn("apfs-boot-shim=1", args)
        for key, value in (("vm_compressor", "2"), ("materialize-library-apple", "0")):
            self.assertEqual([arg for arg in args if arg.partition("=")[0] == key], [key+"="+value])
        self.assertFalse({arg.partition("=")[0] for arg in args} & {"data-persist", "data-reset"})
        self.assertFalse(set(args) & {"syshook=1", "gpu-addon=1", "wifi-addon=1", "audio-addon=1"})
        runtime = payload["runtime"]
        self.assertEqual((runtime["target"], runtime["build"]), ("macos27", "26C5035r"))
        self.assertEqual(runtime["tool"], "device:scripts/dagu/macos27_runtime.py")
        self.assertIs(runtime["gpu_addon"], False)
        self.assertIs(runtime["boot_shims"], True)
        self.assertEqual(set(runtime["trust_components"]),
                         {"StaticTrustCache", "Cryptex1,SystemTrustCache", "Cryptex1,AppTrustCache"})

    def test_ipados_declarations(self):
        board = hooks.board_config()
        cfg = board["os_overrides"][IPAD]["hooks"]
        root = DEVICE / cfg["profile_dir"]
        doc = hooks.load_profile(root, IPAD)
        units = hooks.load_units(doc, cfg, root)
        self.assertCountEqual([unit["id"] for unit in units], cfg["enabled"])
        self.assertIn("gpu-metal", cfg["enabled"])

    def test_compose_rejects_macos_before_build_or_output(self):
        for env, args in [
            ({}, ["--profile", MAC]),
            ({"UNIXNU_XNU_TARGET": "macosx"}, []),
            ({"UNIXNU_XNU_TARGET": "macosx"}, ["--profile", IPAD, "--self-test"]),
            ({"UNIXNU_OS_PROFILE": f"/profiles/os/{MAC}/profile.toml"}, ["--check"]),
            ({"UNIXNU_OS_PROFILE": MAC}, []),
        ]:
            with self.subTest(env=env, args=args), patch.dict(os.environ, env, clear=True), \
                    patch.object(hooks, "compose", side_effect=AssertionError("entered compose")), \
                    patch.object(hooks, "self_test", side_effect=AssertionError("entered self-test")), \
                    self.assertRaisesRegex(SystemExit, "macOS uses the UniXNU boot runtime"):
                hooks.main(args)
        with patch.dict(os.environ, {"UNIXNU_XNU_TARGET": "ios"}, clear=True):
            hooks.reject_macos_target(IPAD)
            with self.assertRaisesRegex(SystemExit, "macOS uses the UniXNU boot runtime"):
                hooks.compose(MAC)

    def test_adreno_properties_are_profile_controlled(self):
        services = DEVICE / "package/drivers/Adreno650/services"
        for file, calls in [("AGXAccelerator.cpp", 1), ("A650Publish.cpp", 2)]:
            source = (services / file).read_text(encoding="utf-8")
            self.assertEqual(source.count("dagu_syshook_publish_gpu_properties("), calls)
            self.assertNotIn('"NativeAdrenoMetal', source)
            self.assertNotIn('setProperty("MetalPlugin', source)

    def test_profile_recipe(self):
        source = (DEVICE / "package/core/SysHook/build.mk").read_text(encoding="utf-8")
        mac, ipad = source.split("ifeq ($(UNIXNU_XNU_TARGET),macosx)", 1)[1].split("\nelse\n", 1)
        self.assertIn("profiles/SysHookProfileMacos.cpp", mac)
        self.assertNotIn("DaguTrustCache.cpp", mac)
        self.assertNotIn("SysHookProfileIpados17.cpp", mac)
        self.assertIn("profiles/SysHookProfileIpados17.cpp", ipad)
        self.assertIn("core/DaguTrustCache.cpp", ipad)
        self.assertIn("libSysHook.a: dagu-refresh-syshook", source)

    @unittest.skipUnless(MAKE, "GNU make unavailable")
    def test_gnu_make_source_selection(self):
        probe = ("BUILD_MODULE :=\nOUT_DIR := out\ninclude package/core/SysHook/build.mk\n"
                 "$(info selected: $(SRCS) $(STRINGS))\nprobe: ;\n")
        for profile, target in ((MAC, "macosx"), (IPAD, "ios"), (MAC, ""), (IPAD, "macosx")):
            result = subprocess.run([MAKE, "-s", "-f", "-", "probe", f"UNIXNU_XNU_TARGET={target}",
                                     f"UNIXNU_OS_PROFILE=/os/{profile}/profile.toml", "TREE=out/tree"],
                                    cwd=DEVICE, input=probe, text=True, capture_output=True)
            if not target or (target == "macosx" and profile == IPAD):
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("UNIXNU_XNU_TARGET=macosx", result.stderr)
                continue
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(profile, result.stdout)
            self.assertEqual("SysHookProfileMacos.cpp" in result.stdout, profile == MAC)
            self.assertEqual("SysHookProfileIpados17.cpp" in result.stdout, profile == IPAD)
            self.assertEqual("DaguTrustCache.cpp" in result.stdout, profile == IPAD)


class ArtifactTests(unittest.TestCase):
    def fixture(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        trust = [folder / f"module{i}" for i in range(3)]
        for i, path in enumerate(trust):
            path.write_bytes(struct.pack("<I16sI", 2, bytes([i])*16, 0))
        seed = folder / "unused.dbr"
        seed.write_bytes(b"Data fixture, no disk")
        return dict(target="macos27", build="26C5035r", page_size=4096, boot_shims=True,
                    gpu_addon_enabled=False, trust_components=list(runtime_builder.TRUST),
                    trust_modules=list(map(str, trust)), data_ramdisk=str(seed), output=str(folder),
                    tree=str(DEVICE.parent / "UniXNU"))

    def test_reject_overrides(self):
        request = self.fixture()
        runtime_builder.validate(request)
        for change in (dict(boot_shims=False), dict(page_size=16384), dict(skip_setup=True),
                       dict(gpu_addon="injected"), dict(trust_cache="external"), dict(trust_modules=[]),
                       dict(trust_components=list(reversed(runtime_builder.TRUST)))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                runtime_builder.validate(dict(request, **change))

    @unittest.skipUnless(sys.platform == "darwin", "requires Xcode and codesign")
    def test_xcode_helpers(self):
        request = self.fixture()
        with patch.dict(os.environ, {'DAGU_METAL_TREE': ''}):
            runtime_builder.build(request)
        out = Path(request["output"])
        report = json.loads((out / "generated.json").read_text())
        self.assertEqual(report["data_ramdisk"], request["data_ramdisk"])
        self.assertTrue(Path(report["trust_cache"]).is_file())
        runtime_builder.check_addon(Path(report["gpu_addon"]).read_bytes())

    @unittest.skipUnless(sys.platform == 'darwin' and os.environ.get('DAGU_METAL_TREE'),
                         'requires a freshly built A650 bundle')
    def test_xcode_desktop(self):
        request = self.fixture()
        runtime_builder.build(request)
        out = Path(request['output'])
        report = json.loads((out / 'generated.json').read_text())
        self.assertEqual(4, runtime_builder.check_addon(Path(report['gpu_addon']).read_bytes(), metal=True))

    def test_desktop_requires_exact_signed_inputs(self):
        def executable(kind):
            return struct.pack("<8I", 0xfeedfacf, 0x100000c, 0x80000002, kind, 0, 0, 0, 0)
        profile = runtime_builder
        prefix = profile.PLUGIN
        contents = {name: (0o755, executable(2)) for name in profile.EXECUTABLES}
        contents.update({
            profile.PUBLISH: (0o644, b'1\n'),
            prefix + 'Info.plist': (0o644, plistlib.dumps(dict(
                CFBundleIdentifier='org.blu-sharky.NativeAdrenoMetal',
                CFBundleExecutable='NativeAdrenoMetal', NSPrincipalClass='NativeAdrenoMetalDevice'))),
            prefix + 'Resources/gpu-build.json': (0o644, json.dumps(
                dict(component=profile.METAL, target='macos27')).encode()),
            prefix + '_CodeSignature/CodeResources': (0o644, b'fixture'),
            prefix + 'MacOS/NativeAdrenoMetal': (0o755, executable(8)),
            prefix + 'MacOS/libvulkan_freedreno.dylib': (0o755, executable(6)),
        })

        def encode(items):
            return hooks.write_addon([dict(name=n, mode=m, body=b) for n, (m, b) in items.items()])

        self.assertEqual(profile.check_addon(encode(contents), metal=True), 4)
        with self.assertRaises(ValueError):
            profile.check_addon(encode(contents))
        for key, value in [('Library/LaunchDaemons/extra.plist', (0o644, b'injected')),
                           (prefix+'MacOS/NativeAdrenoMetal', (0o755, executable(2))),
                           (prefix+'Resources/gpu-build.json', (0o644, b'{}')),
                           (profile.PUBLISH, (0o644, b'0\n'))]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                profile.check_addon(encode({**contents, key: value}), metal=True)

    def test_mixed_archive_rejected(self):
        markers = b"!<arch>\nSysHookProfileMacos.o SysHookMount.o SysHookConsole.o " + MAC.encode()
        check_archive(markers)
        for marker in (b"SysHookProfileIpados17.o", b"DaguTrustCache.o", b"NativeAdrenoMetal"):
            with self.subTest(marker=marker), self.assertRaisesRegex(ValueError, "iPadOS"):
                check_archive(markers + marker)

    def test_runtime_isolation(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        addon = directory / "boot-shims.bin"
        manifest = directory / "inputs.json"
        header = struct.pack("<8I", 0xfeedfacf, 0x100000c, 0x80000002, 2, 0, 0, 0, 0)
        shim = dict(name=SHIM, mode=0o755, body=header)
        absent = dict(shim, name='bin/unixnu-absentd')
        service = dict(name="Library/LaunchDaemons/bridge.plist", mode=0o644, body=b"fixture")

        def stage(*entries):
            data = hooks.write_addon(entries)
            addon.write_bytes(data)
            manifest.write_text(json.dumps({"inputs": {"gpu_addon": {
                "path": str(addon), "sha256": hashlib.sha256(data).hexdigest()
            }}}), encoding="utf-8")

        manifest.write_text('{"inputs": {}}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "boot shim"):
            check_runtime(directory)
        stage(shim, absent)
        check_runtime(directory)
        addon.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            check_runtime(directory)
        for entries in ([service], [shim], [shim, absent, service], [dict(shim, mode=0o644), absent],
                        [dict(shim, body=b"bad" * 32), absent],
                        [shim, dict(service, name="hooks.manifest")],
                        [shim, dict(service, name="xpc/launchd.plist")]):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                stage(*entries)
                check_runtime(directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--runtime-dir", type=Path)
    parser.add_argument("--metal", action="store_true")
    args, rest = parser.parse_known_args()
    if args.archive is not None:
        check_archive(args.archive.read_bytes())
        print(f"PASS macOS SysHook profile markers in {args.archive}")
    if args.runtime_dir is not None:
        check_runtime(args.runtime_dir, args.metal)
        print(f"PASS macOS APFS boot shim in {args.runtime_dir}")
    unittest.main(argv=[__file__, *rest])
