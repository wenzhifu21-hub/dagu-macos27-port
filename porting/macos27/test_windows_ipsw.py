"""Network-free, synthetic tests of the exact HTTPS range and member-cache contract."""
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts/dagu'))
import fetch_windows_ipsw as fetch


class Response(io.BytesIO):
    def __init__(self, data, bounds, size, status=206):
        super().__init__(data)
        self.headers = {'Content-Range': bounds, 'Content-Length': str(size)}
        self.status = status

    def getheader(self, key, default=None):
        return self.headers.get(key, default)


class Server:
    def __init__(self, replies):
        self.replies, self.ranges = iter(replies), []

    def request(self, method, path, headers):
        self.ranges.append(headers['Range'])

    def getresponse(self):
        return next(self.replies)

    def close(self):
        pass


class WindowsDownloadTests(unittest.TestCase):
    def get(self, server):
        fetch.LOCAL.client = None
        with patch.object(fetch.http.client, 'HTTPSConnection', return_value=server), \
                patch.object(fetch.time, 'sleep'):
            try:
                return fetch.range_bytes(7, 6, 20)
            finally:
                fetch.LOCAL.client = None

    def test_continue_truncated(self):
        server = Server([Response(b'abc', 'bytes 7-12/20', 6), Response(b'def', 'bytes 10-12/20', 3)])
        self.assertEqual(self.get(server), b'abcdef')
        self.assertEqual(server.ranges, ['bytes=7-12', 'bytes=10-12'])

    def test_reject_changed_response(self):
        for bounds, size, status in [('bytes 7-12/20', 6, 200), ('bytes 7-12/21', 6, 206),
                                     ('bytes 7-12/20', 4, 206), ('bytes 8-13/20', 6, 206)]:
            with self.assertRaisesRegex(ValueError, 'bad Apple range'):
                self.get(Server([Response(b'abcdef', bounds, size, status)]))

    def test_bounds(self):
        for first, length, total in [(-1, 20, 30), (0, 0, 20), (5, 12, 16), (1, fetch.BLOCK + 1, 4 << 20)]:
            with self.assertRaisesRegex(ValueError, 'bounds'):
                fetch.range_bytes(first, length, total)

    def test_app_and_changed_cache(self):
        blob, name, data = io.BytesIO(), 'test.dmg', b'App fixture' * 25
        with zipfile.ZipFile(blob, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr(name, data)
        pin = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(blob) as z, patch.object(
                fetch, 'APP', (name, len(data), pin)):
            folder = Path(tmp).resolve()
            fetch.fetch_app(z, folder)
            fetch.fetch_app(z, folder)
            self.assertEqual((folder / name).read_bytes(), data)
            self.assertIn('Cryptex1,AppOS', (folder / (name + '.json')).read_text())
            (folder / name).write_bytes(bytes(len(data)))
            with self.assertRaisesRegex(ValueError, 'ZIP'):
                fetch.fetch_app(z, folder)
            self.assertEqual((folder / name).read_bytes(), bytes(len(data)))

    def test_resume_and_crc(self):
        blob = io.BytesIO()
        name = 'fixture.dmg.aea'
        payload = b'macos-dagu-26C5035r'
        with zipfile.ZipFile(blob, 'w') as archive:
            archive.writestr(name, payload)
        blob.size = len(blob.getvalue())
        requests = []

        def reader(pos, size, total):
            self.assertEqual(total, blob.size)
            requests.append(pos)
            return blob.getvalue()[pos:pos+size]

        with tempfile.TemporaryDirectory() as temp, zipfile.ZipFile(blob) as archive, \
                patch.dict(fetch.MEMBERS, OS=(name, len(payload))), patch.object(fetch, 'BLOCK', 8), \
                patch.object(fetch, 'range_bytes', reader):
            cache = Path(temp)
            scratch = cache / (name + f'.ranges-{archive.getinfo(name).CRC:08x}')
            scratch.mkdir()
            (scratch / '000000000000.chunk').write_bytes(payload[:8])
            fetch.fetch(archive, 'OS', cache, 2)
            self.assertEqual(len(requests), 2)
            self.assertEqual((cache / name).read_bytes(), payload)
            self.assertIn(hashlib.sha256(payload).hexdigest(), (cache / (name + '.json')).read_text())
            fetch.fetch(archive, 'OS', cache, 2)
            self.assertEqual(len(requests), 2)
            (cache / name).write_bytes(bytes(len(payload)))
            with self.assertRaisesRegex(ValueError, 'ZIP'):
                fetch.fetch(archive, 'OS', cache, 2)


if __name__ == '__main__':
    unittest.main()
