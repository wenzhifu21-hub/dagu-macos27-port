"""Check UFS policy selection without a build tree or attached devices."""
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[4] / "scripts/dagu"
spec = importlib.util.spec_from_file_location("dagu_ufs_builder", SCRIPTS / "dagu-ufs-disk.py")
builder = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", [str(SCRIPTS)] + sys.path):
    spec.loader.exec_module(builder)


class PolicyTests(unittest.TestCase):
    def test_standard_build_stays_writable(self):
        for target in ("ios", "macosx"):
            with patch.dict(os.environ, {"UNIXNU_XNU_TARGET": target}, clear=True):
                self.assertFalse(builder.read_only_mode([]))
                os.environ["DAGU_UFS_READ_ONLY"] = "0"
                self.assertFalse(builder.read_only_mode([]))

    def test_diagnostic_mode_macos_only(self):
        with patch.dict(os.environ, {"DAGU_UFS_READ_ONLY": "1"}, clear=True):
            with self.assertRaises(SystemExit):
                builder.read_only_mode([])
            os.environ["UNIXNU_XNU_TARGET"] = "ios"
            with self.assertRaises(SystemExit):
                builder.read_only_mode([])
            os.environ["UNIXNU_XNU_TARGET"] = "macosx"
            self.assertTrue(builder.read_only_mode([]))

    def test_invalid_values_and_conflicting_compile_record(self):
        with patch.dict(os.environ, {"UNIXNU_XNU_TARGET": "macosx"}, clear=True):
            for value in ("", " 1", "-1", "yes", "true", "2"):
                os.environ["DAGU_UFS_READ_ONLY"] = value
                with self.assertRaises(SystemExit):
                    builder.read_only_mode([])
            os.environ["DAGU_UFS_READ_ONLY"] = "1"
            with self.assertRaises(SystemExit):
                builder.read_only_mode(["-DDAGU_UFS_READ_ONLY=0"])

    def test_archive_marker_must_be_unambiguous(self):
        ro = {"dagu_ufs_read_only_marker"}
        rw = {"dagu_ufs_writable_marker"}
        for selected, expected, other in ((True, ro, rw), (False, rw, ro)):
            builder.check_mode_marker(expected | {"native_source_storage_start"}, selected)
            for bad in (set(), other, expected | other):
                with self.assertRaises(SystemExit):
                    builder.check_mode_marker(bad, selected)


if __name__ == "__main__":
    unittest.main()
