"""Windows-only owner signing with disposable synthetic APFS images, no installation keys."""
from contextlib import redirect_stdout
from copy import deepcopy
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_macos_image as fixtures

sys.path.insert(0, str(fixtures.SCRIPT.parent))
import macos27_root as root
from verify_root import verify


@unittest.skipUnless(os.name == 'nt', 'requires Windows ACLs')
class LocalRootTests(unittest.TestCase):
    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.raw = self.top / 'fixtures'
        self.raw.mkdir()
        self.work = self.top / 'owner test'
        self.out = self.top / 'public test'
        fixture = fixtures.ImageFixtureTests()
        fixture.root = self.raw
        self.plan, _ = fixture.three_disks()
        self.args = ['--prepare-local', '--images', str(self.raw), '--workspace', str(self.work),
                     '--output', str(self.out)]

    def test_signed_round_trip_and_reuse(self):
        # Both readers must fetch fresh pins. Only in this test do they describe fixtures.
        text = StringIO()
        with patch.dict(root.image, plan=lambda: deepcopy(self.plan)), redirect_stdout(text):
            root.main(self.args)
        result = json.loads(text.getvalue())
        self.assertTrue(result['public_readback_verified'])
        self.assertFalse(result['macos_c_verifier_run'] or result['device_access'] or result['deployable'])
        self.assertEqual(result, json.loads((self.out / 'root-report.json').read_text()))
        self.assertEqual({path.name for path in self.out.iterdir()},
                         {'unixnu-root.img', 'root-report.json', 'owner-public.pem'})
        secret = self.work / 'build/verified-root-host/keys/owner.pem'
        for path in (self.work, secret.parent, secret, self.out):
            root.windows_private(path)
        owner = self.out / 'owner-public.pem'
        anchor = result['owner_anchor_sha256']
        path = self.out / 'unixnu-root.img'
        self.assertEqual(verify(path, owner, anchor, self.plan)['sha256'], result['sha256'])
        second = self.top / 'assembled'
        with patch.dict(root.image, plan=lambda: deepcopy(self.plan)), redirect_stdout(StringIO()):
            root.main(['--assemble', *self.args[1:-1], str(second)])
        self.assertEqual(hashlib.sha256((second / path.name).read_bytes()).hexdigest(), result['sha256'])
        with path.open('r+b') as stream:
            stream.seek(result['extents'][0]['offset'] + 100)
            stream.write(b'X')
        with self.assertRaisesRegex(ValueError, 'invalid signed block'):
            verify(path, owner, anchor, self.plan)

    def test_reject_before_key_creation(self):
        app = self.raw / 'App.raw.dmg'
        app.write_bytes(app.read_bytes() + bytes(512))
        with patch.dict(root.image, plan=lambda: deepcopy(self.plan)), \
                patch.object(root, 'windows_private') as acl, self.assertRaisesRegex(ValueError, 'SHA-256'):
            root.main(self.args)
        acl.assert_not_called()
        self.assertFalse(self.work.exists() or self.out.exists())

    def test_untrusted_inputs_never_replace_pins(self):
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            root.main(self.args)
        self.assertFalse(self.work.exists() or self.out.exists())

    def test_existing_alias_and_reserved_paths(self):
        self.work.mkdir()
        for work, output in [(self.work, self.out), (self.out, self.work), (self.out, self.out),
                             (self.top / 'NUL', self.out), (self.out, self.top / 'test:stream')]:
            with self.subTest(work=work, output=output), self.assertRaises(ValueError):
                root.prepare_local(self.raw, work, output)
        self.assertFalse(self.out.exists())
        self.assertEqual(list(self.work.iterdir()), [])
        with patch.object(Path, 'is_dir', side_effect=AssertionError('probed special directory')):
            for name in (r'\\.\PhysicalDrive0', r'\\?\GLOBALROOT\Device\Volume', r'C:\NUL'):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    root.directory(Path(name))

    def test_private_acl_rejected_if_extra_rules_present(self):
        import win32security
        root.windows_private(self.work, create=True)
        acl = win32security.GetFileSecurity(str(self.work), win32security.OWNER_SECURITY_INFORMATION)
        with patch.object(win32security, 'GetFileSecurity') as get_acl:
            get_acl.return_value.GetSecurityDescriptorOwner.return_value = acl.GetSecurityDescriptorOwner()
            get_acl.return_value.GetSecurityDescriptorDacl.return_value.GetAceCount.return_value = 2
            with self.assertRaisesRegex(ValueError, 'owner-only'):
                root.windows_private(self.work)

    def test_change_at_signing_boundary(self):
        # Simulate a same-size replacement after the initial three full checks.
        real = root.image['check_inputs']

        def check_then_change(report, raw):
            real(report, raw)
            with (raw / 'OS.raw.dmg').open('r+b') as stream:
                stream.seek(100)
                stream.write(b'X')

        with patch.dict(root.image, plan=lambda: deepcopy(self.plan), check_inputs=check_then_change), \
                self.assertRaisesRegex(ValueError, 'disk changed before signing'):
            root.main(self.args)
        self.assertFalse((self.work / 'build/verified-root-OS/signature.bin').exists())
        self.assertFalse((self.out / 'root-report.json').exists())

    def test_reject_incompatible_openssl(self):
        with patch('subprocess.check_output', return_value='OpenSSL 1.1.1'), \
                self.assertRaisesRegex(ValueError, 'OpenSSL 3'):
            root.main(self.args)
        self.assertFalse(self.work.exists() or self.out.exists())


if __name__ == '__main__':
    unittest.main()
