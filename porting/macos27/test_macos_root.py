"""Exercise actual owner signing, round-trip all six extents and reject damaged inputs."""
import hashlib
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

import test_macos_image as fixtures

sys.path.insert(0, str(fixtures.SCRIPT.parent))
import macos27_root as root
from verify_root import verify


class RootTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.top = Path(cls.temp.name).resolve()
        cls.public = cls.top / 'owner-public.pem'
        secret = cls.top / 'owner.pem'
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:3072',
                        '-out', secret], check=True, capture_output=True)
        subprocess.run(['openssl', 'pkey', '-in', secret, '-pubout', '-out', cls.public], check=True)
        factory = fixtures.ImageFixtureTests()
        factory.root = cls.top
        cls.report, _ = factory.three_disks()
        root.image['check_inputs'](cls.report, cls.top)
        make = runpy.run_path(str(root.UNIXNU / 'kits/VerifiedRoot/tools/manifest.py'))['make']
        for name, row in cls.report['inputs'].items():
            with (cls.top / row['filename']).open('rb') as data:
                make(data, row['bytes'], secret, cls.public, row['volume_uuid'], 1, cls.top / ('verified-root-' + name))

    def test_end_to_end(self):
        work = self.top / 'root'
        work.mkdir()
        layout = root.assemble(self.report, self.top, self.top, self.public, work)
        self.assertEqual(layout['data_blocks'], 4194433)
        path = work / 'unixnu-root.img'
        data = path.read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), layout['sha256'])
        self.assertEqual(data[:16], b'SHNGROOT\2\0\0\0\6\0\0\0')
        for i, name in enumerate(root.NAMES):
            part = layout['extents'][i]
            self.assertEqual(data[part['offset']:part['offset']+part['size']], (self.top / (name + '.raw.dmg')).read_bytes())
        with self.assertRaises(FileExistsError):
            root.assemble(self.report, self.top, self.top, self.public, work)
        for at in [8, 4096] + [p['offset'] for p in layout['extents']]:
            with path.open('r+b') as stream:
                stream.seek(at)
                stream.write(bytes([data[at] ^ 1]))
            with self.assertRaises(ValueError):
                root.readback(path, layout)
            path.write_bytes(data)

    def test_no_private_workspace_needed(self):
        work = self.top / 'public-check'
        work.mkdir()
        layout = root.assemble(self.report, self.top, self.top, self.public, work)
        path = work / 'unixnu-root.img'
        def verify_fixture(anchor=layout['owner_anchor_sha256']):
            return verify(path, work / 'owner-public.pem', anchor, self.report)
        self.assertEqual(verify_fixture()['sha256'], layout['sha256'])
        with self.assertRaisesRegex(ValueError, 'owner key'):
            verify_fixture('00'*32)
        blob = bytearray(path.read_bytes())
        with path.open('r+b') as f:
            f.seek(layout['extents'][0]['offset']+8193)
            f.write(b'X')
        with self.assertRaisesRegex(ValueError, 'invalid signed block'):
            verify_fixture()
        # Repair both untrusted directory hashes after damaging the RSA signature.
        policy = layout['extents'][3]
        at = policy['offset']
        blob[at+166] ^= 1
        policy['sha256'] = hashlib.sha256(blob[at:at+policy['size']]).hexdigest()
        blob[:4096] = root.header(layout)
        path.write_bytes(blob)
        with self.assertRaises(subprocess.CalledProcessError):
            verify_fixture()

    def test_public_headers(self):
        extract = runpy.run_path(str(root.HERE / 'dagu-root.py'))['signed_headers']
        directory = self.top / 'headers'
        profile = {'root': {}}
        records = []
        for name, row in self.report['inputs'].items():
            profile['root'][name.lower() + '_volume_uuid'] = row['volume_uuid']
            profile['root'][name.lower() + '_image_sha256'] = row['sha256']
            header = (self.top / ('verified-root-' + name) / 'manifest.bin').read_bytes()[:544]
            (directory / name).mkdir(parents=True)
            (directory / name / 'manifest.header.bin').write_bytes(header)
            records.append(header)
        key = root.anchor(self.public, root.UNIXNU / 'kits/VerifiedRoot')
        self.assertEqual(extract(profile, key, directory), b''.join(records))
        with self.assertRaisesRegex(ValueError, 'wrong signed'):
            extract(profile, key[::-1], directory)
        for bad in (records[0], records[2][1:], records[2] + b'X', records[2][:160] + bytes(384)):
            (directory / 'App/manifest.header.bin').write_bytes(bad)
            with self.assertRaises(ValueError):
                extract(profile, key, directory)

    def test_policy_integrity(self):
        env = (self.top / 'verified-root-OS/manifest.bin').read_bytes()
        key = root.anchor(self.public, root.UNIXNU / 'kits/VerifiedRoot')
        for at in [40, 56, 120, 159, 161, 543, 544]:
            changed = bytearray(env)
            changed[at] ^= 1
            with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                root.validate_envelope(changed, self.public, key, self.report['inputs']['OS'], self.top)

    def test_overlap(self):
        with self.assertRaisesRegex(ValueError, 'overlaps'):
            root.checked_layout(dict(self.report, data_gib=47), self.top)


if __name__ == '__main__':
    unittest.main()
