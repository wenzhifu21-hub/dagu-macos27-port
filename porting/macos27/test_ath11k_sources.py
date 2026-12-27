"""Offline regressions for the opt-in QCA6390 source preflight."""
import hashlib
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


DEVICE = Path(__file__).resolve().parents[2]
prep = runpy.run_path(str(DEVICE / "scripts/dagu/prepare-ath11k-workspace.py"))


class SourcePreflightTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)

    def test_manifest_excludes_new_awdl_dependencies(self):
        local = prep["entries"]((prep["ADAPTER"] / "sources-ath11k.txt").read_text(encoding="utf-8"))
        upstream = [name.replace("_ath11k.c", ".c") for name in local if not name.startswith("ath11k:")]
        upstream.append("ath12k:core.c")
        prep["check_manifest"](upstream, local)
        with self.assertRaisesRegex(SystemExit, "nw_awdl_bridge"):
            prep["check_manifest"](upstream + ["src/nw_awdl_bridge.c"], local)
        with self.assertRaisesRegex(SystemExit, "110 distinct"):
            prep["check_manifest"](upstream, local[:-1] + [local[0]])

    def test_modified_lock_refused(self):
        lock = self.work / "source-lock.json"
        lock.write_bytes(b"{}")
        digest = hashlib.sha256(b"{}").hexdigest()
        self.assertEqual(prep["checked_bytes"](lock, digest), b"{}")
        with self.assertRaisesRegex(SystemExit, "SHA-256 mismatch"):
            prep["checked_bytes"](lock, prep["LOCK"])

    def test_offline_means_no_download_or_overlay(self):
        missing = self.work / "missing"
        with patch("subprocess.check_output") as git, patch("subprocess.run") as execute:
            with self.assertRaisesRegex(SystemExit, "missing checkout"):
                prep["prepare"](missing, False)
            git.assert_not_called()
            execute.assert_not_called()
        self.assertFalse(missing.exists())

    def test_wrong_version_and_modified_checkout_are_preserved(self):
        (self.work / ".git").mkdir()
        with patch("subprocess.check_output", return_value="wrong") as git:
            with self.assertRaisesRegex(SystemExit, "expected 61c3fac"):
                prep["prepare"](self.work, True)
            self.assertEqual(git.call_count, 1)
            self.assertEqual(git.call_args.kwargs["env"]["GIT_ALLOW_PROTOCOL"], "")
        with patch("subprocess.check_output",
                   side_effect=[prep["REVISION"], prep["UPSTREAM"], "src/nw_mainline.c"]):
            with self.assertRaisesRegex(SystemExit, "modified"):
                prep["prepare"](self.work, False)
        with self.assertRaisesRegex(SystemExit, "ambiguous anchor"):
            prep["check_anchors"](lambda _: "#include <linux/bitmap.h>\n" * 2)


if __name__ == "__main__":
    unittest.main()
