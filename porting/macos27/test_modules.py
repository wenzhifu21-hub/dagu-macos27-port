"""Host tests for board module selection and Stage A/B archive checks, without Xcode."""
from __future__ import annotations

from contextlib import redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


DEVICE = Path(__file__).resolve().parents[2]
MACOS = Path("configs/dagu_macos_defconfig")
PROFILE = "macos-27.3-26C5035r"
spec = spec_from_file_location("check_modules", DEVICE / "scripts/dagu/check-modules.py")
check = module_from_spec(spec)
spec.loader.exec_module(check)


class ModuleTests(unittest.TestCase):
    def setUp(self):
        self.log = StringIO()
        self.enterContext(redirect_stdout(self.log))
        self.board, path = check.select_profile(DEVICE, MACOS)
        self.config = check.read_config(path)
        self.modules = check.check_dagu_mk(DEVICE, self.board)
        self.plan = check.archive_plan(self.board, self.config, self.modules)
        self.tree = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "tree"
        self.out = self.tree / "build/dagu"
        self.out.mkdir(parents=True)
        self.args = ["--device", str(DEVICE), "--defconfig", str(MACOS), "--archives-dir", str(self.out)]

    def test_selected_overrides_and_outputs(self):
        self.assertEqual(self.board["board"]["os_profile"], PROFILE)
        self.assertEqual(self.board["kernel"]["embedded_components"]["VerifiedRoot"], "dagu/dagu-root.py")
        self.assertIn("vr_verify_block", self.plan["UfsDisk"].exports)
        self.assertNotIn("native_verified_block_manifest_sha384", self.plan["MacProviders"].exports)
        self.assertNotIn("component:VirtioMmioBlock", self.board["kernel"]["archives"])
        self.assertEqual(len(self.plan), 20)
        self.assertIn("dagu_cpu_dvfs_format_status", self.plan["Performance"].exports)
        self.assertIn("sheng_sched_has_active_gpu_render", self.plan["Adreno650"].exports)
        self.assertNotIn("sheng_sched_has_active_gpu_render", self.plan["MacProviders"].exports)
        self.assertIn("dagu_hid_button_send", self.plan["Touch"].exports)
        self.assertNotIn("dagu_hid_button_send", self.plan["MacProviders"].exports)
        for name, info in self.plan.items():
            expected = ("{tree}/build/native-legacy-display/libNativeLegacyDisplay.late.a"
                        if name == "Display" else f"{{tree}}/build/dagu/lib{name}.a")
            self.assertEqual(info.archive, expected)
            self.assertTrue(info.exports, name)

    def test_default_ipados_keeps_verified_root(self):
        board, path = check.select_profile(DEVICE, None)
        self.assertEqual(path.name, "dagu_defconfig")
        self.assertIn("VerifiedRoot", board["kernel"]["embedded_components"])
        plan = check.archive_plan(board, check.read_config(path), check.check_dagu_mk(DEVICE, board))
        self.assertEqual(set(plan), set(self.plan) - {"MacProviders"})
        self.assertNotIn("sheng_sched_has_active_gpu_render", plan["Adreno650"].exports)

    def test_auto_detection_never_uses_another_profile(self):
        args = SimpleNamespace(tree=None, archives_dir=None)
        root = self.tree / "out/dagu"
        (root / "other/variant/tree/build/dagu").mkdir(parents=True)
        (root / PROFILE / "dagu/tree/build/dagu").mkdir(parents=True)
        wanted = root / PROFILE / "dagu_macos/tree"
        wanted.mkdir(parents=True)
        self.assertIsNone(check.find_tree(self.tree, PROFILE, MACOS, args))
        (wanted / "build/dagu").mkdir(parents=True)
        self.assertEqual(check.find_tree(self.tree, PROFILE, MACOS, args), wanted)

    def test_explicit_paths_never_skip_checks(self):
        self.assertEqual(check.main(self.args), 1)
        self.assertIn("20/20 missing or empty", self.log.getvalue())
        self.assertEqual(check.main(self.args[:-2] + ["--tree", str(self.tree)]), 1)
        self.assertEqual(check.main(self.args[:-1] + [str(self.tree)]), 1)
        self.assertIn("must be an existing", self.log.getvalue())

    def test_candidate_omits_only_three_modules(self):
        excluded = {"Display", "Touch", "Sensors"}
        self.config[check.DISPLAY_KEY] = "n"
        with self.assertRaisesRegex(check.Failure, "GopFramebuffer"):
            check.archive_plan(self.board, self.config, self.modules)
        self.board["components"]["include"].remove("GopFramebuffer")
        kernel = self.board["kernel"]
        kernel["archives"].remove(kernel["embedded_components"].pop("GopFramebuffer"))
        with self.assertRaisesRegex(check.Failure, "make targets"):
            check.archive_plan(self.board, self.config, self.modules)
        kernel["archives"].remove("dagu/dagu-make.py all")
        kernel["archives"].append("dagu/dagu-make.py patches " + " ".join(sorted(set(self.plan) - excluded)))
        ld = check.ARCHIVES_KEY
        with self.assertRaisesRegex(check.Failure, "libTouch"):
            check.archive_plan(self.board, self.config, self.modules)
        self.config[ld] = " ".join(word for word in self.config[ld].split()
                                   if not word.endswith(("/libTouch.a", "/libSensors.a")))
        candidate = check.archive_plan(self.board, self.config, self.modules)
        self.assertEqual(set(candidate), set(self.plan) - excluded)
        self.assertIn("dagu_touch_probe", candidate["MacProviders"].exports)
        self.assertIn("sheng_sched_has_active_gpu_render", candidate["Adreno650"].exports)

    def test_bad_link_plans(self):
        ld = self.config[check.ARCHIVES_KEY]
        for key, value in [
            (check.ARCHIVES_KEY, ld.replace("libTouch.a", "libOther.a")),
            (check.ARCHIVES_KEY, ld.replace("libMacProviders.a", "libSwPac.a")),
            (check.ARCHIVES_KEY, ld + " " + ld.split()[0]),
            (check.ARCHIVES_KEY, ld + " -Wl,-force_load,{tree}/build/dagu/libUfsDisk.a"),
            (check.ARCHIVES_KEY, ld.replace("-Wl,-force_load,", "")),
            (check.UFS_KEY, "{tree}/build/dagu/libNativeUfs.a"),
            (check.SWPAC_KEY, "y"),
            (check.DISPLAY_KEY, ""),
        ]:
            with self.subTest(key=key, value=value), self.assertRaises(check.Failure):
                check.archive_plan(self.board, {**self.config, key: value}, self.modules)

    def test_retired_archive_and_missing_bridge(self):
        for case in ("retired", "missing", "empty"):
            with self.subTest(case=case), self.assertRaises(check.Failure):
                modules = dict(self.modules)
                item = modules.pop("MacProviders")
                if case == "retired":
                    modules["SwPac"] = item
                if case == "empty":
                    modules["MacProviders"] = check.Module(item.archive, ())
                check.archive_plan(self.board, self.config, modules)

    def fixture_archives(self):
        """Exercise the actual macho_gate parsers, replacing only the xcrun subprocess."""
        self.names = {}
        self.weak = set()
        for info in self.plan.values():
            archive = Path(info.archive.replace("{tree}", str(self.tree)))
            archive.parent.mkdir(exist_ok=True)
            archive.write_bytes(b"fixture")
            self.names[archive.name] = {"_" + name for name in info.exports}

        def listing(tool, mode, path):
            if (tool, mode) == ("ar", "t"):
                output = "__.SYMDEF SORTED\nsample.o\n"
            elif (tool, mode) == ("nm", "-g"):
                output = "".join(f"00000000 T {symbol}\n" for symbol in self.names[Path(path).name])
            elif (tool, mode) == ("nm", "-m"):
                output = "".join(f"00000000 (__TEXT,__text) weak external {s}\n" for s in self.weak)
            else:
                self.fail(f"unexpected Xcode command {tool} {mode}")
            return CompletedProcess([tool, mode, path], 0, stdout=output, stderr="")

        return self.enterContext(patch.object(check.load_gate(DEVICE), "_tool", side_effect=listing))

    def test_complete_then_stale_provider_archive(self):
        self.fixture_archives()
        self.assertEqual(check.main(self.args), 0, self.log.getvalue())
        self.assertIn("20 nonempty board archives", self.log.getvalue())
        self.names["libMacProviders.a"].add("_dagu_touch_probe")
        with self.assertRaisesRegex(check.Failure, "duplicate strong definition"):
            check.check_archives(DEVICE, self.tree, self.plan)

    def test_reject_stale_code_and_weak_bridge(self):
        self.fixture_archives()
        self.names["libBoard.a"].add("_dagu_swpac_probe_and_init")
        with self.assertRaisesRegex(check.Failure, "retired compatibility"):
            check.check_archives(DEVICE, self.tree, self.plan)
        self.names["libBoard.a"].remove("_dagu_swpac_probe_and_init")
        self.weak.add("_native_external_display_active")
        with self.assertRaisesRegex(check.Failure, "missing strong provider"):
            check.check_archives(DEVICE, self.tree, self.plan)

    def test_missing_or_weak_provider(self):
        self.fixture_archives()
        self.weak.add("_dagu_hid_button_send")
        with self.assertRaisesRegex(check.Failure, "missing strong provider"):
            check.check_archives(DEVICE, self.tree, self.plan)
        self.names["libTouch.a"].remove("_dagu_hid_button_send")
        with self.assertRaisesRegex(check.Failure, "missing 1 required symbol"):
            check.check_archives(DEVICE, self.tree, self.plan)

    def test_missing_display_and_empty_ufs(self):
        calls = self.fixture_archives()
        (self.out.parent / "native-legacy-display/libNativeLegacyDisplay.late.a").unlink()
        (self.out / "libUfsDisk.a").write_bytes(b"")
        with self.assertRaises(check.Failure) as result:
            check.check_archives(DEVICE, self.tree, self.plan)
        self.assertIn("libNativeLegacyDisplay.late.a", str(result.exception))
        self.assertIn("libUfsDisk.a", str(result.exception))
        calls.assert_not_called()

    def test_no_members_or_failed_tool(self):
        calls = self.fixture_archives()
        calls.side_effect = None
        calls.return_value = CompletedProcess([], 0, stdout="__.SYMDEF SORTED\n")
        with self.assertRaisesRegex(check.Failure, "no archive members"):
            check.check_archives(DEVICE, self.tree, self.plan)
        calls.return_value = CompletedProcess([], 1, stdout="", stderr="bad archive")
        with self.assertRaisesRegex(check.Failure, "bad archive"):
            check.check_archives(DEVICE, self.tree, self.plan)


if __name__ == "__main__":
    unittest.main()
