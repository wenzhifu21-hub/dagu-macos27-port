"""Host-only trust bundle fixtures. No IPSW, signing keys or Apple tools required."""
import hashlib
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts/dagu'))
from macos27_trust import validate_bundle, verify_code_pages, verify_owner_files


def page_fixture(limit=5001):
    slots = (limit + 4095) // 4096
    cd = bytearray(96 + 32 * slots)
    struct.pack_into('>9I4B', cd, 0, 0xfade0c02, len(cd), 0x20400, 2, 96, 88, 0, slots, limit, 32, 2, 0, 12)
    cd[88:92] = b'test'
    body = bytearray(limit)
    struct.pack_into('<8I', body, 0, 0xfeedfacf, 0x0100000c, 2, 2, 1, 16, 0, 0)
    struct.pack_into('<4I', body, 32, 0x1d, 16, limit, len(cd) + 20)
    for page in range(slots):
        cd[96 + 32*page:128 + 32*page] = hashlib.sha256(body[page*4096:(page+1)*4096]).digest()
    return (body + struct.pack('>5I', 0xfade0cc0, 20+len(cd), 1, 0, 20) + cd,
            hashlib.sha256(cd).hexdigest()[:40])


class CodePageTests(unittest.TestCase):
    def test_page_alignment_and_owner_identity(self):
        for size in (4096, 4097, 5001, 8192):
            body, owner = page_fixture(size)
            self.assertEqual(verify_code_pages(body), owner)
            files = [('helper', 0o755, body), ('metadata', 0o644, b'no signature')]
            verify_owner_files(files, (owner,))
            with self.assertRaisesRegex(ValueError, 'owner trust'):
                verify_owner_files(files, ('01' * 20,))

    def test_reject_corrupt_pages_even_with_matching_cdhash(self):
        original, owner = page_fixture()
        for at in (100, 4095, 4096, 5000):
            body = original.copy()
            body[at] ^= 1
            with self.assertRaisesRegex(ValueError, 'page .* mismatch'):
                verify_owner_files([('tool', 0o755, body)], (owner,))

    def test_reject_malformed_signature(self):
        body, _ = page_fixture()
        for size in (0, 31, 47, 5001, len(body) - 1):
            with self.assertRaises(ValueError):
                verify_code_pages(body[:size])
        for at in (0, 16, 20, 32, 36, 40, 44, 5001, 5009, 5017, 5021, 5025, 5037, 5053, 5057, 5060):
            bad = body.copy()
            bad[at] ^= 0xff
            with self.subTest(at=at), self.assertRaises(ValueError):
                verify_code_pages(bad)


def fixture(counts=(2, 2, 2, 2)):
    blob = bytearray(20)
    struct.pack_into('<I', blob, 0, 4)
    for module, count in enumerate(counts):
        struct.pack_into('<I', blob, 4 + module * 4, len(blob))
        blob += struct.pack('<I16sI', 2, bytes([module]) * 16, count)
        for i in range(count):
            # Neighbours differ in the last byte of the CDHash. Apple modules
            # may carry other supported hash types and nonzero attributes.
            attrs = (2, 0, 0, 0) if module == 3 else (i % 4 + 1, 1, 7, 0)
            blob += i.to_bytes(20, 'big') + bytes(attrs)
    return blob


def changed(blob, at, value):
    result = bytearray(blob)
    struct.pack_into('<I', result, at, value)
    return result


class TrustTests(unittest.TestCase):
    def setUp(self):
        self.blob = fixture()
        self.starts = struct.unpack_from('<4I', self.blob, 4)

    def test_default_helpers(self):
        original = bytes(self.blob)
        for data in (original, self.blob, memoryview(original)):
            self.assertEqual(validate_bundle(data), ('00' * 20, '00' * 19 + '01'))
        self.assertEqual(self.blob, original)

    def test_optional_owner_entries_and_apple_types(self):
        blob = fixture((4, 0, 1, 5))
        self.assertEqual(validate_bundle(blob, expected_owner_count=5),
                         tuple(f'{i:040x}' for i in range(5)))
        with self.assertRaisesRegex(ValueError, 'owner CDHashes'):
            validate_bundle(blob)

    def test_owner_count_and_attributes(self):
        for count in (None, 0, -1, True, 2.0, 1, 3):
            with self.subTest(count=count), self.assertRaises(ValueError):
                validate_bundle(self.blob, count)
        with self.assertRaises(ValueError):
            validate_bundle(fixture((2, 2, 2, 0)))
        for offset in range(-4, 0):
            blob = self.blob.copy()
            blob[offset] = 1
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, 'attributes'):
                validate_bundle(blob)

    def test_truncation_and_trailing_data(self):
        for size in range(len(self.blob)):
            with self.subTest(size=size), self.assertRaises(ValueError):
                validate_bundle(self.blob[:size])
        for blob in (self.blob + bytes(4), bytes(16 * 1024**2 + 1), None, 'not bytes'):
            with self.assertRaises(ValueError):
                validate_bundle(blob)

    def test_table(self):
        for count in (0, 3, 5, 129, 0xffffffff):
            with self.assertRaises(ValueError):
                validate_bundle(changed(self.blob, 0, count))
        for index, start in enumerate(self.starts):
            for value in (0, 16, start + 1, start + 4, self.starts[0] + 8, len(self.blob), 0xffffffff):
                with self.subTest(index=index, value=value), self.assertRaises(ValueError):
                    validate_bundle(changed(self.blob, 4 + 4 * index, value))

    def test_module_headers(self):
        for start in self.starts:
            for offset, value in ((0, 1), (0, 3), (20, 0), (20, 3), (20, 0xffffffff)):
                with self.subTest(start=start, offset=offset, value=value), self.assertRaises(ValueError):
                    validate_bundle(changed(self.blob, start + offset, value))

    def test_each_module_rejects_invalid_hash_types(self):
        for start in self.starts:
            for entry in (0, 1):
                for kind in (0, 5, 255):
                    blob = self.blob.copy()
                    blob[start + 24 + entry * 24 + 20] = kind
                    with self.subTest(start=start, entry=entry, kind=kind), self.assertRaisesRegex(ValueError, 'hash type'):
                        validate_bundle(blob)

    def test_duplicate_and_descending_hashes_in_every_module(self):
        for start in self.starts:
            for value in (1, 2):
                blob = self.blob.copy()
                blob[start + 24 + 19] = value
                with self.subTest(start=start, value=value), self.assertRaisesRegex(ValueError, 'strictly increasing'):
                    validate_bundle(blob)


if __name__ == '__main__':
    unittest.main()
