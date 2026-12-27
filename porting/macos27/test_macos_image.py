"""Host-only GPT and Data staging tests. No mount or privileged tool is run."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import plistlib
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch
import uuid
import zlib


SCRIPT = Path(__file__).resolve().parents[2] / "scripts/dagu/build-macos27-image.py"
SPEC = importlib.util.spec_from_file_location("macos_image", SCRIPT)
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)
VOLUME = uuid.UUID("84581E99-85BE-4957-AC53-2947E887B3E4")


def block(magic, identity=None):
    body = bytearray(4096)
    body[32:36] = magic
    if magic == b"NXSB":
        struct.pack_into("<IQ", body, 36, 4096, 2)
        body[72:88] = (identity or uuid.UUID(int=42)).bytes
    else:
        body[240:256] = (identity or VOLUME).bytes
    values = struct.unpack_from("<1022I", body, 8)
    first = 0xffffffff - sum((1023 - i) * value for i, value in enumerate(values)) % 0xffffffff
    second = 0xffffffff - (sum(values) + first) % 0xffffffff
    struct.pack_into("<II", body, 0, first, second)
    return body


class OuterLayoutTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "gpt_head.bin"

    def backup(self, parts):
        table = bytearray(8192)
        for i, (label, first, last) in enumerate(parts):
            struct.pack_into("<16s16sQQQ72s", table, i * 128, uuid.UUID(int=1).bytes_le,
                             uuid.UUID(int=2 + i).bytes_le, first, last, 0, label.encode("utf-16-le"))
        hdr = bytearray(4096)
        struct.pack_into("<8s4I4Q16sQ3I", hdr, 0, b"EFI PART", 65536, 92, 0, 0,
                         1, 20000005, 6, 20000000, uuid.UUID(int=10).bytes_le,
                         2, 64, 128, zlib.crc32(table))
        struct.pack_into("<I", hdr, 16, zlib.crc32(hdr[:92]))
        return bytes(4096) + hdr + table

    def test_occupied_and_dedicated_spaces(self):
        parts = [("super", 6, 99), ("userdata", 100, 20000000)]
        self.path.write_bytes(self.backup(parts))
        result = builder.audit_outer_gpt(self.path)
        self.assertEqual(result["unixnu_bytes"], 0)
        self.assertEqual(result["largest_gap_bytes"], 0)
        self.assertFalse(result["contiguous_gap_fits_reference"])
        self.assertFalse(result["secondary_gpt_verified"])
        parts[1] = ("userdata", 100, 20000000 - 12582912)
        self.path.write_bytes(self.backup(parts))
        self.assertTrue(builder.audit_outer_gpt(self.path)["contiguous_gap_fits_reference"])
        parts.append(("unixnu", 20000001 - 12582912, 20000000))
        self.path.write_bytes(self.backup(parts))
        self.assertEqual(builder.audit_outer_gpt(self.path)["unixnu_bytes"], 48 * 1024**3)

    def test_overlap_and_duplicate(self):
        for parts in [[("super", 6, 99), ("userdata", 97, 120)],
                      [("super", 6, 99), ("userdata", 100, 120), ("userdata", 121, 123)]]:
            self.path.write_bytes(self.backup(parts))
            with self.assertRaises(ValueError):
                builder.audit_outer_gpt(self.path)

    def test_corrupt_header_entries_and_truncation(self):
        data = self.backup([("super", 6, 99), ("userdata", 100, 20000000)])
        for pos in (4096 + 16, 8192 + 56):
            self.path.write_bytes(data[:pos] + bytes([data[pos] ^ 1]) + data[pos+1:])
            with self.assertRaisesRegex(builder.disk.BuildError, "CRC32"):
                builder.audit_outer_gpt(self.path)
        self.path.write_bytes(data[:-1])
        with self.assertRaisesRegex(builder.disk.BuildError, "truncated"):
            builder.audit_outer_gpt(self.path)


class ImagePlanTests(unittest.TestCase):
    def test_dry_run_has_no_devices_or_output(self):
        output = io.StringIO()
        with patch("subprocess.Popen", side_effect=AssertionError("external tool")), \
                patch("tempfile.mkdtemp", side_effect=AssertionError("created staging")), \
                contextlib.redirect_stdout(output):
            builder.main(["--dry-run"])
        plan = json.loads(output.getvalue())
        self.assertFalse(plan["deployable"] or plan["inputs_verified"] or plan["data_staged"]
                         or plan["system_staged"])
        self.assertEqual(plan["inputs"]["OS"]["volume_uuid"], str(VOLUME).upper())
        self.assertEqual(set(plan["inputs"]), {"OS", "SystemOS", "App"})
        self.assertEqual(plan["dagu_inner_gpt"]["part_first_lba"], 40)
        self.assertEqual(plan["mount"], "/System/Volumes/Data")

    def test_non_macos_staging_refused_before_work(self):
        with patch("sys.platform", "win32"), patch("tempfile.mkdtemp") as temp, \
                self.assertRaisesRegex(ValueError, "macOS and root"):
            builder.main(["--stage-data", "--images", "."])
        temp.assert_not_called()

    def test_device_namespaces_and_special_files_rejected_before_open(self):
        paths = [r"\\.\PhysicalDrive0", r"\\?\GLOBALROOT\Device\Volume", r"C:\NUL"] if os.name == "nt" else [
            "/dev/disk0", "/proc/self/fd/2", "/sys/block"]
        with patch("builtins.open", side_effect=AssertionError("opened a special file")):
            for name in paths:
                with self.subTest(name), self.assertRaises(ValueError):
                    builder.check_raw(Path(name), {})
            for kind in (stat.S_IFBLK, stat.S_IFCHR, stat.S_IFIFO, stat.S_IFSOCK):
                with patch.object(builder, "host_path") as info, self.assertRaisesRegex(ValueError, "regular"):
                    info.return_value.st_mode = kind
                    builder.check_raw(Path("simulated"), {})

    def test_foreign_virtual_disk_is_not_detached(self):
        with patch.object(builder, "plist", return_value={"images": [
                {"image-path": "/other.cdr", "system-entities": [{"dev-entry": "/dev/disk7"}]}]}), \
                patch("subprocess.run") as commands:
            with self.assertRaisesRegex(ValueError, "ownership"):
                builder.check_owner(Path("/ours.cdr"), "/dev/disk7")
            with self.assertRaisesRegex(ValueError, "identifier"):
                builder.check_owner(Path("/ours.cdr"), "/dev/disk7s1")
            commands.assert_not_called()


class ImageFixtureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="dagu-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.raw = self.root / "fixture.raw.dmg"
        self.data = block(b"NXSB") + block(b"APSB")
        self.raw.write_bytes(self.data)
        self.row = {"volume_uuid": str(VOLUME), "sha256": hashlib.sha256(self.data).hexdigest()}

    def test_raw_and_gpt_volume(self):
        out = io.BytesIO()
        self.assertEqual(builder.check_raw(self.raw, self.row, copy_to=out)["bytes"], len(self.data))
        self.assertEqual(out.getvalue(), self.data)
        disk = builder.disk
        entries = disk.gpt_entries(34, 49)
        gpt = disk.protective_mbr(83) + disk.gpt_header(1, 82, 34, 49, 2, zlib.crc32(entries))
        contents = gpt + entries + self.data + bytes(33 * 512)
        self.raw.write_bytes(contents)
        self.row["sha256"] = hashlib.sha256(contents).hexdigest()
        self.assertEqual(builder.check_raw(self.raw, self.row)["bytes"], len(contents))

    def three_disks(self):
        report = builder.plan()
        payloads = []
        disk = builder.disk
        for index, row in enumerate(report["inputs"].values()):
            payload = block(b"NXSB", uuid.UUID(int=index+1)) + block(b"APSB", uuid.UUID(row["volume_uuid"]))
            payloads.append(payload)
            raw = payload
            if index == 0:
                # The source GPT may start at 512-byte LBA 34. Preserve only the APFS container.
                entries = disk.gpt_entries(34, 49)
                raw = (disk.protective_mbr(83) + disk.gpt_header(1, 82, 34, 49, 2, zlib.crc32(entries))
                       + entries + payload + bytes(33 * 512))
            (self.root / row["filename"]).write_bytes(raw)
            row["sha256"] = hashlib.sha256(raw).hexdigest()
        return report, payloads

    def stage_gpt(self):
        report, payloads = self.three_disks()
        output = io.StringIO()
        with patch.object(builder, "plan", return_value=report), patch("tempfile.gettempdir", return_value=self.root), \
                patch("subprocess.Popen", side_effect=AssertionError("no subprocess expected")), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            builder.main(["--stage-system", "--images", str(self.root)])
        self.assertEqual(json.loads(output.getvalue()), report)
        image = Path(report["system_image"])
        self.assertEqual(json.loads((image.parent / "inspection.json").read_text()), report)
        return image, report, payloads

    def test_compact_gpt_preserves_apfs_and_both_gpt_crcs(self):
        image, report, payloads = self.stage_gpt()
        layout = report["system_layout"]
        self.assertFalse(report["deployable"] or layout["data_included"])
        self.assertTrue(report["inputs_verified"] and report["system_staged"] and layout["readback_verified"])
        raw = image.read_bytes()
        self.assertEqual(layout["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(raw[40*512:-40*512], b"".join(payloads))
        self.assertEqual(raw[1024:34*512], raw[-33*512:-512])
        self.assertEqual(raw[512+56:512+72], raw[-512+56:-512+72])
        self.assertEqual([p["name"] for p in layout["partitions"]], ["OS", "SystemOS", "App"])
        self.assertEqual([p["first_lba"] for p in layout["partitions"]], [40, 56, 72])
        for current, backup in ((1, len(raw)//512-1), (len(raw)//512-1, 1)):
            header = bytearray(raw[current*512:current*512+92])
            self.assertEqual(struct.unpack_from("<QQ", header, 24), (current, backup))
            crc, = struct.unpack_from("<I", header, 16)
            header[16:20] = bytes(4)
            self.assertEqual(zlib.crc32(header), crc)
            self.assertEqual(struct.unpack_from("<I", header, 88)[0], zlib.crc32(raw[1024:34*512]))

    def test_corruption_rejected_during_readback(self):
        image, report, _ = self.stage_gpt()
        original = image.read_bytes()
        for location in (512 + 16, 1024, 34 * 512, 40 * 512, 56 * 512, 72 * 512, -513, -1):
            damaged = bytearray(original)
            damaged[location] ^= 1
            image.write_bytes(damaged)
            with self.subTest(location), self.assertRaises((ValueError, builder.disk.BuildError)):
                builder.verify_system(image, report["system_layout"])

    def test_does_not_overwrite_existing_image(self):
        report, _ = self.three_disks()
        existing = self.root / "multi-apfs.gpt-test"
        existing.write_bytes(b"original")
        with patch("tempfile.mkdtemp", return_value=self.root), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(FileExistsError):
            builder.stage_system(report, self.root, None)
        self.assertEqual(existing.read_bytes(), b"original")

    def test_bad_input_refused_before_creating_output(self):
        report, _ = self.three_disks()
        report["inputs"]["App"]["sha256"] = "0" * 64
        with patch("tempfile.mkdtemp", side_effect=AssertionError("created staging")), \
                self.assertRaisesRegex(ValueError, "SHA-256"):
            builder.stage_system(report, self.root, None)

    def test_duplicate_ids_and_mismatched_data_refused(self):
        report, _ = self.three_disks()
        builder.check_inputs(report, self.root)
        prior = dict(report, data_staged=True, data_uuid=str(uuid.uuid4()), data_sha256="0"*64)
        (self.root / "staging.json").write_text(json.dumps(prior))
        (self.root / "Data.cdr").write_bytes(self.data)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            builder.staged_data(self.root, report)
        sources = {name: (None, row) for name, row in report["inputs"].items()}
        sources["Data"] = (None, report["inputs"]["OS"])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            builder.system_layout(sources)

    def test_wrong_hash_uuid_and_corrupt_superblock(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            builder.check_raw(self.raw, dict(self.row, sha256="0" * 64))
        with self.assertRaisesRegex(ValueError, "volume UUID"):
            builder.check_raw(self.raw, dict(self.row, volume_uuid=str(uuid.UUID(int=42))))
        self.data[-1] ^= 1
        self.raw.write_bytes(self.data)
        with self.assertRaisesRegex(ValueError, "valid APFS superblocks"):
            builder.check_raw(self.raw, dict(self.row, sha256=hashlib.sha256(self.data).hexdigest()))

    def test_data_template_and_private_firmlink(self):
        for folder in ("sbin", "usr/share", "System/Library/CoreServices", "private",
                       "System/Volumes/Data", builder.TEMPLATE + "/private/var"):
            (self.root / folder).mkdir(parents=True)
        (self.root / "sbin/launchd").touch()
        version = self.root / "System/Library/CoreServices/SystemVersion.plist"
        version.write_bytes(plistlib.dumps({"ProductBuildVersion": "26C5035r"}))
        links = self.root / "usr/share/firmlinks"
        links.write_bytes(b"/private\tprivate\n")
        builder.check_system(self.root)
        links.write_bytes(b"/private\t/private\n")
        with self.assertRaisesRegex(ValueError, "firmlink"):
            builder.check_system(self.root)

    def test_persisted_contents(self):
        source, target = self.root / "template", self.root / "Data"
        for folder in (source, target):
            (folder / "private").mkdir(parents=True)
            (folder / "private/config").write_bytes(b"original")
        self.assertEqual(builder.check_copy(source, target), 2)
        (target / "private/config").write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "content differs"):
            builder.check_copy(source, target)

    def test_writable_source_rejected(self):
        with patch("subprocess.Popen", side_effect=AssertionError("attempted attach")), \
                self.assertRaisesRegex(ValueError, "fresh Data"):
            with builder.mounted(self.raw, self.root / "mnt", readonly=False):
                self.fail("mounted a source writable")

    def test_attachment_ownership_failure_prevents_detach(self):
        attached = {"system-entities": [{"dev-entry": "/dev/disk8"}]}
        with patch.object(builder, "plist", side_effect=[attached, {"images": []}, {"images": []}]), \
                patch("subprocess.run") as commands, self.assertRaisesRegex(ValueError, "ownership"):
            with builder.mounted(self.raw, self.root / "mnt", readonly=True):
                self.fail("used unowned device")
        commands.assert_not_called()


if __name__ == "__main__":
    unittest.main()
