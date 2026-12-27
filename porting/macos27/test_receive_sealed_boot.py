"""Exercise the local recipient using only disposable OpenSSL keys and a synthetic Android v1 boot."""
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import receive_sealed_boot as receiver
import test_windows_boot as fixture


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Streaming(io.BytesIO):
    """Force zipfile to use a streaming data descriptor as an artifact uploader would."""
    def seek(self, *args):
        raise io.UnsupportedOperation()


def archive(sealed, *, name=receiver.MEMBER, extra=False, mode=stat.S_IFREG, stream=False):
    sink = Streaming() if stream else io.BytesIO()
    with zipfile.ZipFile(sink, 'w') as output:
        info = zipfile.ZipInfo(name)
        info.create_system = 3
        info.external_attr = (mode | 0o600) << 16
        info.compress_type = zipfile.ZIP_DEFLATED if stream else zipfile.ZIP_STORED
        output.writestr(info, sealed, compresslevel=0)
        if extra:
            output.writestr('extra', b'x')
    return sink.getvalue()


def seal(plain, cert, cipher='-aes-256-gcm'):
    args = ['openssl', 'cms', '-encrypt', '-binary', '-outform', 'DER', cipher, '-recip', cert,
            '-keyopt', 'rsa_padding_mode:oaep', '-keyopt', 'rsa_oaep_md:sha256', '-keyopt', 'rsa_mgf1_md:sha256']
    return subprocess.run(args, input=plain, capture_output=True, check=True).stdout


class ReceiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.top = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.key = cls.top / 'fixture key.pem'
        cls.cert = cls.top / 'recipient.pem'
        subprocess.run(['openssl', 'req', '-new', '-newkey', 'rsa:3072', '-x509', '-nodes', '-days', '1',
                        '-subj', '/CN=disposable-dagu-fixture', '-keyout', cls.key, '-out', cls.cert],
                       check=True, capture_output=True)
        cls.plain = bytes(fixture.android(fixture.pack(fixture.FIRST, *([fixture.ZERO] * 223))))
        cls.sealed = seal(cls.plain, cls.cert)
        cls.pin = digest(cls.cert.read_bytes())

    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(dir=self.top)))
        self.source = self.work / 'sealed.zip'
        self.dest = self.work / 'boot.img'
        self.enterContext(patch.object(receiver, 'CERTIFICATE', self.cert))
        self.enterContext(patch.object(receiver, 'CERTIFICATE_SHA256', self.pin))

    def inputs(self, sealed=None, *, plain=None, stream=False):
        sealed = self.sealed if sealed is None else sealed
        zipped = archive(sealed, stream=stream)
        self.source.write_bytes(zipped)
        return dict(archive=self.source, archive_sha256=digest(zipped), sealed_sha256=digest(sealed),
                    boot_sha256=digest(self.plain if plain is None else plain), key=self.key, output=self.dest)

    def assert_unpublished(self):
        self.assertEqual(set(self.work.iterdir()), {self.source})

    def test_cli_round_trip_streaming(self):
        args = self.inputs(stream=True)
        args['boot_sha256'] = args['boot_sha256'].upper()
        argv = ['receive_sealed_boot.py']
        for k, v in args.items():
            argv.extend(('--' + k.replace('_', '-'), str(v)))
        text = io.StringIO()
        with patch.object(sys, 'argv', argv), redirect_stdout(text):
            receiver.main()
        report = json.loads(text.getvalue())
        self.assertTrue(report['gcm_verified'])
        self.assertFalse(report['hardware_tested'] or report['device_access'])
        self.assertEqual(report['boot_sha256'], digest(self.plain))
        self.assertEqual(report['boot_bytes'], len(self.plain))
        self.assertNotIn(str(self.key), text.getvalue())
        self.assertEqual(self.dest.read_bytes(), self.plain)
        self.assertEqual(set(self.work.iterdir()), {self.source, self.dest})

    def test_reject_hashes_before_wrong_operation(self):
        args = self.inputs()
        with patch.object(receiver, 'decrypt', side_effect=AssertionError):
            for field in ('archive_sha256', 'sealed_sha256', 'boot_sha256'):
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'three independent'):
                    receiver.receive(**{**args, field: 'short'})
            with patch.object(receiver, 'zip_member', side_effect=AssertionError), \
                    self.assertRaisesRegex(ValueError, 'archive SHA-256'):
                receiver.receive(**{**args, 'archive_sha256': '0'*64})
            with self.assertRaisesRegex(ValueError, 'boot.img.cms SHA-256'):
                receiver.receive(**{**args, 'sealed_sha256': '0'*64})
        with self.assertRaisesRegex(ValueError, 'plaintext boot SHA-256'):
            receiver.receive(**{**args, 'boot_sha256': '0'*64})
        self.assert_unpublished()

    def test_trace_requires_pinned_firmware_and_no_ramdisk(self):
        args = self.inputs()
        with self.assertRaises(ValueError):
            receiver.receive(**args, trace_firmware=True)
        with patch('ram_firmware.check_boot') as check, self.assertRaisesRegex(ValueError, 'firmware-only'):
            receiver.receive(**args, trace_firmware=True)
        check.assert_called_once_with(self.plain, require_trace=True)
        self.assert_unpublished()

    def test_wrong_certificate_and_key(self):
        args = self.inputs()
        with patch.object(receiver, 'CERTIFICATE_SHA256', '0'*64), \
                patch.object(receiver.subprocess, 'run', side_effect=AssertionError), \
                self.assertRaisesRegex(ValueError, 'recipient certificate SHA-256'):
            receiver.receive(**args)
        other = self.top / 'wrong-key.pem'
        subprocess.run(['openssl', 'genrsa', '-out', other, '3072'], capture_output=True, check=True)
        with self.assertRaisesRegex(ValueError, 'authentication failed'):
            receiver.receive(**{**args, 'key': other})
        self.assert_unpublished()

    def test_corrupt_tag_even_with_matching_outer_digests(self):
        tampered = self.sealed[:-1] + bytes([self.sealed[-1] ^ 1])
        with patch.object(receiver, 'publish', side_effect=AssertionError), \
                self.assertRaisesRegex(ValueError, 'authentication failed'):
            receiver.receive(**self.inputs(tampered))
        self.assert_unpublished()

    def test_reject_non_gcm_and_malformed_der(self):
        cbc = seal(self.plain, self.cert, '-aes-256-cbc')
        bad_cipher = self.sealed.replace(bytes.fromhex('60864801650304012e'), bytes.fromhex('608648016503040102'))
        for data in (self.sealed[:-1], self.sealed+b'x', cbc, bad_cipher, b'\x30\x80', b'\x30\xff'):
            with self.subTest(size=len(data)), patch.object(receiver.subprocess, 'run', side_effect=AssertionError), \
                    self.assertRaises(ValueError):
                receiver.receive(**self.inputs(data))
            self.assert_unpublished()

    def test_authenticated_non_boot_rejected(self):
        for plain in (b'too short', b'bad magic' + self.plain[9:], self.plain[:-1] + b'X'):
            with self.subTest(size=len(plain)), self.assertRaises(ValueError):
                receiver.receive(**self.inputs(seal(plain, self.cert), plain=plain))
            self.assert_unpublished()

    def test_archive_contract(self):
        self.assertEqual(receiver.zip_member(archive(self.sealed)), self.sealed)
        bad = [archive(self.sealed, name=name) for name in ('../boot.img.cms', '/boot.img.cms',
                                                           'boot.img.cms:ads', r'x\boot.img.cms')]
        bad += [archive(self.sealed, extra=True), archive(self.sealed, mode=stat.S_IFLNK),
                archive(self.sealed, mode=stat.S_IFCHR), archive(self.sealed) + b'extra', b'not a zip']
        damaged = bytearray(archive(self.sealed))
        at = damaged.index(b'PK\x01\x02')
        struct.pack_into('<I', damaged, at + 24, receiver.SEALED_LIMIT+1)
        bad.append(damaged)
        for index, data in enumerate(bad):
            with self.subTest(index=index), self.assertRaises((ValueError, zipfile.BadZipFile)):
                receiver.zip_member(data)
        with patch.object(receiver, 'BOOT_LIMIT', len(self.plain)-1), self.assertRaisesRegex(ValueError, 'size'):
            receiver.cms_size(self.sealed)

    def test_device_paths_links_and_overwrite(self):
        args = self.inputs()
        for field in ('archive', 'key', 'output'):
            for name in (r'\\.\PhysicalDrive0', r'\\server\share\boot.img', 'NUL', 'boot.img:ads'):
                with self.subTest(field=field, name=name), self.assertRaises(ValueError):
                    receiver.receive(**{**args, field: Path(name)})
        self.assert_unpublished()
        # Some Windows test accounts cannot create a hard link.
        with patch.object(receiver.boot, 'file_info', return_value=(self.key, SimpleNamespace(st_nlink=2))), \
                self.assertRaisesRegex(ValueError, 'must not be linked'):
            receiver.single_file(self.key, 65536)
        self.dest.write_bytes(b'keep')
        with self.assertRaisesRegex(ValueError, 'preserving existing'):
            receiver.receive(**args)
        # Also cover a collision between the initial check and atomic publication.
        with self.assertRaises(FileExistsError):
            receiver.publish(self.dest, self.plain, digest(self.plain))
        self.assertEqual(self.dest.read_bytes(), b'keep')
        self.assertEqual(set(self.work.iterdir()), {self.source, self.dest})


if __name__ == '__main__':
    unittest.main()
