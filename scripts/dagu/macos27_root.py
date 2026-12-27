#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build a signed SHNGROOT v2 file for the dedicated dagu unixnu partition.

All inputs are regular files. No device selection, OS modifications, or flash
commands. Use --prepare on macOS, or --prepare-local on Windows with pywin32
and OpenSSL 3. Use NEW local directories outside source control. The private
workspace contains the installation's keys. Only owner-public.pem is an input
to the kernel. Use --assemble to recheck existing policies with OpenSSL on
Windows/macOS and produce a fresh file.
"""
import argparse
import hashlib
import json
import ntpath
import os
from pathlib import Path, PureWindowsPath
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid

HERE = Path(__file__).resolve().parent
UNIXNU = HERE.parents[2] / 'UniXNU'
MIB = 1 << 20
NAMES = ('OS', 'SystemOS', 'App')
ENTRY = struct.Struct('<32sQQII32s40s')
image = runpy.run_path(str(HERE / 'build-macos27-image.py'))
regular_input, require = image['regular_input'], image['require']


def anchor(public, kit):
    with regular_input(public) as stream:
        pem = stream.read(4097)
        require(len(pem) <= 4096 and pem.startswith(b'-----BEGIN PUBLIC KEY-----'),
                'expected an owner public PEM')
    return runpy.run_path(str(kit / 'tools/manifest.py'))['public_anchor'](public)


def directory(path):
    image['host_path'](path)
    require(path.is_dir(), f'not a local host directory: {path}')
    return path.resolve(strict=True)


def align(size):
    return (size + MIB - 1) & -MIB


def checked_layout(report, root):
    require(tuple(report['inputs']) == NAMES and report['inputs_verified'], 'missing original APFS disks')
    sizes = [row['bytes'] for row in report['inputs'].values()]
    cursor = MIB
    rows = []
    pages = report['data_gib'] << 18
    data_blocks = pages + (pages + 32767) // 32768 + 1
    for i, name in enumerate(NAMES + tuple(n + '.vroot' for n in NAMES)):
        size = sizes[i] if i < 3 else 544 + 32 * ((sizes[i - 3] + 4095) // 4096)
        require(0 < size and (size % 512 == 0 if i < 3 else size <= 160*MIB), 'invalid extent')
        rows.append(dict(name=name, offset=cursor, size=size))
        cursor += align(size)
    data_at = (47 << 30) - 4096 * data_blocks
    require(cursor + 4*MIB <= data_at, 'root overlaps Data or reserved space')
    require(shutil.disk_usage(root).free >= cursor + MIB, 'insufficient space for root image')
    return dict(extents=rows, image_bytes=cursor, data_offset=data_at, data_blocks=data_blocks,
                reserve_bytes=1 << 30, reference_partition_bytes=48 << 30)


def header(layout):
    data = bytearray(4096)
    struct.pack_into('<8sIIQ', data, 0, b'SHNGROOT', 2, 6, layout['image_bytes'])
    for i, part in enumerate(layout['extents']):
        ENTRY.pack_into(data, 24 + i*128, part['name'].encode(), part['offset'], part['size'],
                        512 if i < 3 else 4096, 1 if i < 3 else 3, bytes.fromhex(part['sha256']), bytes(40))
    data[-32:] = hashlib.sha256(data[:-32]).digest()
    return data


def validate_envelope(data, public, key, expected, temp):
    require(len(data) >= 544, 'truncated policy')
    size = expected['bytes']
    count = (size + 4095) // 4096
    packed = struct.pack('<8s4I2Q16s32s32s32sQ', b'VROOT01\0', 1, 160, 4096, 0, size, count,
                         uuid.UUID(expected['volume_uuid']).bytes, bytes.fromhex(expected['sha256']),
                         hashlib.sha256(memoryview(data)[544:]).digest(), hashlib.sha256(key).digest(), 1)
    require(len(data) == 544 + 32*count and packed == data[:160], 'wrong volume, key, generation or hash table')
    with tempfile.TemporaryDirectory(dir=temp) as work:
        sig = Path(work) / 'signature.bin'
        sig.write_bytes(data[160:544])
        subprocess.run(['openssl', 'dgst', '-sha256', '-verify', public, '-signature', sig],
                       input=packed, check=True, capture_output=True)


def readback(path, layout):
    digest = hashlib.sha256()
    with regular_input(path) as stream:
        require(os.fstat(stream.fileno()).st_size == layout['image_bytes'], 'wrong root image length')
        head = stream.read(4096)
        require(head == header(layout), 'root directory mismatch')
        digest.update(head)

        def padding(end):
            size = end - stream.tell()
            require(0 <= size <= MIB and stream.read(size) == bytes(size), 'nonzero or short padding')
            digest.update(bytes(size))

        for part in layout['extents']:
            padding(part['offset'])
            actual = image['transfer'](stream, part['size'], whole=digest)
            require(actual == part['sha256'], 'corrupt extent ' + part['name'])
        padding(layout['image_bytes'])
    return digest.hexdigest()


def assemble(report, raw, policies, public, output, *, expected_anchor=None):
    key = anchor(public, UNIXNU / 'kits/VerifiedRoot')
    layout = checked_layout(report, output)
    path = output / 'unixnu-root.img'
    parts = layout['extents']
    with path.open('xb') as dest:
        dest.truncate(layout['image_bytes'])
        for i, (name, row) in enumerate(report['inputs'].items()):
            obj = parts[i + 3]
            with regular_input(policies / ('verified-root-' + name) / 'manifest.bin') as stream:
                require(os.fstat(stream.fileno()).st_size == obj['size'], 'unexpected policy length')
                envelope = stream.read(obj['size'])
            validate_envelope(envelope, public, key, row, output)
            dest.seek(obj['offset'])
            dest.write(envelope)
            obj['sha256'] = hashlib.sha256(envelope).hexdigest()
            dest.seek(parts[i]['offset'])
            digest = hashlib.sha256()
            with regular_input(raw / row['filename']) as stream:
                remaining, offset = row['bytes'], 544
                while remaining:
                    chunk = stream.read(min(8*MIB, remaining))
                    require(len(chunk) == min(8*MIB, remaining), 'short source disk')
                    digest.update(chunk)
                    for pos in range(0, len(chunk), 4096):
                        require(hashlib.sha256(chunk[pos:pos+4096]).digest() == envelope[offset:offset+32],
                                'signed block digest differs from ' + name)
                        offset += 32
                    dest.write(chunk)
                    remaining -= len(chunk)
                require(not stream.read(1) and digest.hexdigest() == row['sha256'], 'source changed ' + name)
            parts[i]['sha256'] = digest.hexdigest()
        dest.seek(0)
        dest.write(header(layout))
    layout.update(sha256=readback(path, layout), owner_anchor_sha256=hashlib.sha256(key).hexdigest(),
                  hardware_tested=False, data_initialized=False, device_access=False, deployable=False)
    # Retain only the matching public key for independent host-side readback.
    with regular_input(public) as data, (output / 'owner-public.pem').open('xb') as saved:
        pem = data.read(4097)
        require(len(pem) <= 4096 and pem.startswith(b'-----BEGIN PUBLIC KEY-----'), 'bad public key')
        saved.write(pem)
    require(anchor(output / 'owner-public.pem', UNIXNU / 'kits/VerifiedRoot') == key, 'public key changed')
    if expected_anchor is not None:
        # Parse the file afresh, without the private workspace or our layout.
        verify = runpy.run_path(str(HERE.parents[1] / 'porting/macos27/verify_root.py'))['verify']
        checked = verify(path, output / 'owner-public.pem', expected_anchor)
        require(all(checked[k] == layout[k] for k in ('sha256', 'image_bytes', 'extents')),
                'independent root readback differs')
        layout.update(public_readback_verified=True, verification_provider='OpenSSL 3 and Python',
                      macos_c_verifier_run=False)
    with (output / 'root-report.json').open('x', encoding='utf8') as stream:
        json.dump(layout, stream, indent=2)
    return layout


def windows_private(path, *, create=False):
    """Create atomically with a protected DACL, or check an inherited private file."""
    import ntsecuritycon
    import win32api
    import win32con
    import win32file
    import win32security as security
    import pywintypes

    try:
        token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        user = security.GetTokenInformation(token, security.TokenUser)[0]
        inherit = win32con.OBJECT_INHERIT_ACE | win32con.CONTAINER_INHERIT_ACE
        if create:
            acl = security.ACL()
            acl.AddAccessAllowedAceEx(security.ACL_REVISION, inherit, ntsecuritycon.FILE_ALL_ACCESS, user)
            attr = security.SECURITY_ATTRIBUTES()
            sd = attr.SECURITY_DESCRIPTOR
            sd.SetSecurityDescriptorOwner(user, False)
            sd.SetSecurityDescriptorDacl(True, acl, False)
            sd.SetSecurityDescriptorControl(security.SE_DACL_PROTECTED, security.SE_DACL_PROTECTED)
            win32file.CreateDirectory(str(path), attr)
        image['host_path'](path)
        sd = security.GetFileSecurity(str(path), security.OWNER_SECURITY_INFORMATION |
                                     security.DACL_SECURITY_INFORMATION)
        acl = sd.GetSecurityDescriptorDacl()
        require(sd.GetSecurityDescriptorOwner() == user and acl is not None and acl.GetAceCount() == 1,
                'expected a private owner-only Windows ACL')
        (kind, flags), rights, sid = acl.GetAce(0)
        require(kind == win32con.ACCESS_ALLOWED_ACE_TYPE and sid == user and
                rights == ntsecuritycon.FILE_ALL_ACCESS and not flags & win32con.INHERIT_ONLY_ACE,
                'unexpected Windows access rule')
        if create:
            require(flags & inherit == inherit and sd.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED,
                    'private directory must protect and propagate its ACL')
    except pywintypes.error as exc:
        raise OSError(f'cannot establish private Windows permissions on {path}: {exc}') from exc


def new_local(path):
    """Constrain the new leaf before asking Windows about its existence."""
    parent = directory(path.parent)
    # Python 3.15 removed Path.is_reserved. posixpath has no isreserved,
    # but the resulting directory must be usable on Windows on either host.
    reserved = getattr(ntpath, 'isreserved', lambda name: PureWindowsPath(name).is_reserved())
    require(path.name not in ('', '.', '..') and ':' not in path.name and not reserved(path.name),
            'invalid local directory name')
    dest = parent / path.name
    require(not os.path.lexists(dest), f'preserving existing directory: {dest}')
    return dest


class SigningInput:
    """VerifiedRoot.make checks EOF before invoking OpenSSL. Fail there on a changed disk."""

    def __init__(self, stream, row):
        self.stream, self.row = stream, row
        self.digest = hashlib.sha256()
        self.count = 0

    def read(self, size):
        chunk = self.stream.read(size)
        if chunk:
            self.count += len(chunk)
            self.digest.update(chunk)
        else:
            require(self.count == self.row['bytes'] and self.digest.hexdigest() == self.row['sha256'],
                    'disk changed before signing')
        return chunk


def prepare_local(raw, workspace, output):
    """Windows owner workflow. Reuse the pinned profile, official signer and public-only reader."""
    require(os.name == 'nt', '--prepare-local requires Windows, pywin32 and OpenSSL 3')
    workspace, output = new_local(workspace), new_local(output)
    require(workspace != output, 'workspace and output must differ')
    version = subprocess.check_output(['openssl', 'version'], text=True)
    require(version.startswith('OpenSSL 3.'), 'require OpenSSL 3 on PATH')
    manifest = runpy.run_path(str(UNIXNU / 'kits/VerifiedRoot/tools/manifest.py'))
    report = image['plan']()
    image['check_inputs'](report, raw)
    layout = checked_layout(report, output.parent)
    needed = 2 * sum(p['size'] for p in layout['extents'][3:]) + 8*MIB
    if workspace.drive.lower() == output.drive.lower():
        needed += layout['image_bytes']
    require(shutil.disk_usage(workspace.parent).free >= needed, 'insufficient space for owner policies')
    windows_private(workspace, create=True)
    windows_private(output, create=True)
    policies = workspace / 'build'
    keys = policies / 'verified-root-host/keys'
    keys.parent.mkdir(parents=True)
    windows_private(keys, create=True)
    private, public = keys / 'owner.pem', keys / 'owner-public.pem'
    with private.open('xb') as stream:
        windows_private(private)
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:3072'],
                       stdout=stream, stderr=subprocess.PIPE, check=True)
    with public.open('xb') as stream:
        subprocess.run(['openssl', 'pkey', '-in', private, '-pubout'], stdout=stream, check=True)
    key_hash = hashlib.sha256(anchor(public, UNIXNU / 'kits/VerifiedRoot')).hexdigest()
    for name, row in report['inputs'].items():
        work = policies / ('verified-root-' + name)
        work.mkdir()
        with regular_input(raw / row['filename']) as stream:
            record = manifest['make'](SigningInput(stream, row), row['bytes'], private, public,
                                      row['volume_uuid'], 1, work)
        require(record['image_sha256'] == row['sha256'] and record['trusted_key_sha256'] == key_hash
                and record['volume_uuid'] == row['volume_uuid'] and record['signature_verified_by_openssl'],
                f'unexpected VerifiedRoot record for {name}')
    return assemble(report, raw, policies, public, output, expected_anchor=key_hash)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--prepare', action='store_true', help='make new policies with the official macOS tool')
    mode.add_argument('--prepare-local', action='store_true', help='create new private Windows owner policies')
    mode.add_argument('--assemble', action='store_true', help='reuse an existing private workspace')
    p.add_argument('--images', type=Path, required=True)
    p.add_argument('--workspace', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True, help='new directory for a host-only root image')
    args = p.parse_args(argv)
    raw = directory(args.images)
    if args.prepare_local:
        print(json.dumps(prepare_local(raw, args.workspace, args.output), indent=2))
        return
    report = image['plan']()
    image['check_inputs'](report, raw)
    if args.prepare:
        require(sys.platform == 'darwin', 'owner policy preparation requires the macOS host verifier')
        directory(args.workspace.parent)
        args.workspace.mkdir(mode=0o700, exist_ok=False)
        work = directory(args.workspace)
        command = [sys.executable, UNIXNU / 'scripts/make-root-policies.py', '--tree', work,
                   '--output', work / 'headers']
        for name, row in report['inputs'].items():
            command.extend(['--window', f"{name}={raw / row['filename']}:{row['volume_uuid']}"])
        subprocess.run(command, check=True)
    policies = directory(args.workspace) / 'build'
    public = policies / 'verified-root-host/keys/owner-public.pem'
    directory(args.output.parent)
    args.output.mkdir(mode=0o700, exist_ok=False)
    print(json.dumps(assemble(report, raw, policies, public, directory(args.output)), indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, ImportError, subprocess.CalledProcessError, image['disk'].BuildError) as exc:
        raise SystemExit(f'root preparation failed: {exc}')
