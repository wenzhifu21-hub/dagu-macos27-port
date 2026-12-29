# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Offline tests. All ar/tar contents are synthetic."""
import hashlib
import io
import tarfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import a650_firmware as fw


def ar(name, data):
    header = name.ljust(16, b' ') + b' ' * 32 + str(len(data)).encode().ljust(10, b' ') + b'\x60\n'
    return header + data + b'\n' * (len(data) % 2)


def fixture(rows):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:xz') as out:
        for path, value in rows:
            m = tarfile.TarInfo(path)
            if value is None:
                m.type = tarfile.SYMTYPE
                m.linkname = 'other'
            else:
                m.size = len(value)
            out.addfile(m, io.BytesIO(value or b''))
    return b'!<arch>\n' + ar(b'debian-binary', b'2.0') + ar(b'data.tar.xz', buf.getvalue())


class A650PackageTests(unittest.TestCase):
    def setUp(self):
        self.rows = [(path, bytes([i]) * 5) for i, path in enumerate(fw.FILES)]
        self.pins = {path: (fw.FILES[path][0], len(value), hashlib.sha256(value).hexdigest())
                     for path, value in self.rows}

    def parse(self, data):
        with patch.multiple(fw, SIZE=len(data), SHA256=hashlib.sha256(data).hexdigest(), FILES=self.pins):
            return fw.payload(data)

    def test_exact_names(self):
        result = self.parse(fixture(self.rows + [('./other/a650_gmu.bin', b'other')]))
        self.assertEqual(result, {'a650_gmu.bin': bytes(5), 'a650_sqe.fw': b'\1' * 5,
                                  'a650_zap.elf': b'\2' * 5})

    def test_missing_duplicate_nonregular_changed(self):
        path = self.rows[-1][0]
        for rows in (self.rows[:-1], self.rows + self.rows[:1], self.rows[:-1] + [(path, None)],
                     self.rows[:-1] + [(path, b'bad')], self.rows[:-1] + [(path, b'wrong')]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.parse(fixture(rows))

    def test_outer_digest_and_bad_ar(self):
        data = fixture(self.rows)
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            fw.payload(data)
        with patch.multiple(fw, SIZE=len(data), SHA256=hashlib.sha256(data).hexdigest()):
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                fw.payload(data[:-1] + bytes([data[-1] ^ 1]))
        for bad in (b'bad', data[:-2], data + b'garbage', b'!<arch>\n', data + ar(b'data.tar.xz', b'2')):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                self.parse(bad)

    def test_network_error_falls_back_to_same_revision(self):
        stream = io.BytesIO(b'mock')
        stream.status = 200
        stream.geturl = lambda: fw.SOURCES[1]
        with patch.object(fw.urllib.request, 'urlopen', side_effect=[
                HTTPError(fw.SOURCES[0], 404, 'missing', {}, None), stream]) as get:
            self.assertEqual(fw.download(), b'mock')
            self.assertEqual([call.args[0] for call in get.call_args_list], list(fw.SOURCES))

    def test_transport_failure_and_downgrade(self):
        with patch.object(fw.urllib.request, 'urlopen', side_effect=TimeoutError), self.assertRaises(OSError):
            fw.download()
        stream = io.BytesIO(b'bad')
        stream.status = 200
        stream.geturl = lambda: 'http://example.invalid'
        with patch.object(fw.urllib.request, 'urlopen', return_value=stream), self.assertRaises(ValueError):
            fw.download()


if __name__ == '__main__':
    unittest.main()
