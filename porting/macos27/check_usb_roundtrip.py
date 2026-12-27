#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Run the production Python and C++ USB root endpoints over local binary pipes.

Default data is synthetic. For an already authenticated root, supply --root-dir
and --root-sha256 from the trusted pair check. This tests transport, not device
hardware or signature validity. No serial port is enumerated or opened.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

import serve_usb_root as server

require = server.require
PAGE = 4096
END = 17603493888 // PAGE
PACKAGE = Path(__file__).resolve().parents[2] / 'package'
USB = PACKAGE / 'drivers/Usb'


def compile_peer(tmp, zig):
    source = USB / 'tests/usb_root_roundtrip.cpp'
    args = ['-std=c++20', '-Wall', '-Wextra', '-Werror', '-O1', '-fno-exceptions', '-fno-rtti',
            '-I', PACKAGE / 'core/Common', '-I', USB, source]
    if os.name != 'nt':
        exe = tmp / 'peer'
        subprocess.run([os.environ.get('CXX', 'c++'), *args, '-o', exe], check=True, cwd=tmp)
        return exe
    from run_windows_drivers import windows_sdk
    zig = shutil.which(zig)
    require(zig, 'set ZIG or --zig to zig.exe')
    headers, libs = windows_sdk()
    env = dict(os.environ, TEMP=str(tmp), TMP=str(tmp), LIB=os.pathsep.join(map(str, libs)),
               ZIG_LOCAL_CACHE_DIR=str(tmp / 'local'), ZIG_GLOBAL_CACHE_DIR=str(tmp / 'global'))
    flags = ['-target', 'x86_64-pc-windows-msvc', '-nostdinc']
    for path in (Path(zig).resolve().parent / 'lib/include', *headers):
        flags += ['-isystem', path]
    subprocess.run([zig, 'clang', *flags, *args, '-c', '-o', 'peer.obj'], cwd=tmp, env=env, check=True)
    subprocess.run([zig, 'lld-link', '/NOLOGO', '/SUBSYSTEM:CONSOLE', 'peer.obj', '/OUT:peer.exe',
                    'libcmt.lib', 'libvcruntime.lib', 'libucrt.lib', 'kernel32.lib'], cwd=tmp, env=env, check=True)
    return tmp / 'peer.exe'


class Synthetic:
    """A sparse read model covering the exact production geometry, with distinct binary pages."""
    def seek(self, offset):
        require(offset % PAGE == 0, 'unaligned page offset')
        self.page = offset // PAGE
        return offset

    def read(self, size):
        require(size % PAGE == 0 and 0 <= self.page < self.page + size//PAGE <= END, 'bad test range')
        first = self.page
        self.page += size//PAGE
        return b''.join(struct.pack('<Q', i) + (bytes(range(256))*16)[8:] for i in range(first, self.page))


def root_samples(image, full_policies=False):
    """Read the six bounded extents from the pinned SHNGROOT directory itself."""
    samples, manifests, policies = [], {}, []
    for name, (first, pages) in server.root_extents(image).items():
        last = first + pages - 1
        samples.extend([(first, 1), (first-1, 2), (last, min(2, END-last)),
                        (first + pages//2, min(32, pages - pages//2))])
        if name.endswith('.vroot'):
            manifests[first] = name
            if full_policies:
                # Mirror UfsMacVerified::preparePolicy and its 128 KiB pool.
                require(pages <= 32768 and len(policies) + (pages+31)//32 <= 1100, 'policy plan too large')
                policies.extend((first+i, min(32, pages-i)) for i in range(0, pages, 32))
    return samples, manifests, policies


class Pipe:
    """Split incoming requests. Compare only data returned through the C++ take() path."""
    def __init__(self, peer, expected, manifests):
        self.peer = peer
        self.expected = expected
        self.manifests = manifests
        self.headers = {}
        self.digest = hashlib.sha256()
        self.index = 0
        self.started = False

    def reset_input_buffer(self):
        pass

    def reset_output_buffer(self):
        pass

    def read(self, size):
        return self.peer.stdout.read(min(size, 7))

    def write(self, data):
        if not self.started:
            require(data == b'DAGUHI01', 'bad handshake')
            self.started = True
        else:
            require(self.index < len(self.expected), 'unexpected request')
            first, count, original = self.expected[self.index]
            header = struct.pack('<8sIIQ', b'DAGURD01', self.index + 1, count, first)
            require(data[:24] == header and len(data) == 24 + len(original), 'wrong request order or size')
        require(self.peer.stdin.write(data) == len(data), 'short pipe write')
        self.peer.stdin.flush()
        if len(data) > 8:
            returned = self.peer.stdout.read(len(original))
            require(returned == original, f'page data mismatch at request {self.index+1}')
            self.digest.update(returned)
            if first in self.manifests and count == 1:
                require(returned[:8] == b'VROOT01\0', 'missing VerifiedRoot header')
                self.headers[self.manifests[first]] = hashlib.sha256(returned[:544]).hexdigest()
            self.index += 1
        return len(data)


def check(exe, image, samples, manifests, policies):
    plan = [(0, 1), *policies, (END-32, 32), (1, 32), (END-1, 1), (2**20+7, 7), (0, 1), *samples]
    expected, digest = [], hashlib.sha256()
    for first, count in plan:
        image.seek(first*PAGE)
        original = image.read(count*PAGE)
        require(len(original) == count*PAGE, 'short reference read')
        expected.append((first, count, original))
        digest.update(original)
    args = [str(value) for pair in plan for value in pair]
    with subprocess.Popen([exe, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as peer:
        channel = Pipe(peer, expected, manifests)
        result = server.exchange(channel, image)
        require(peer.wait(timeout=10) == 0, 'C++ USB root peer rejected the stream')
    require(result['requests'] == channel.index == len(plan) and
            result['data_bytes'] == sum(count*PAGE for _, count in plan), 'incomplete page plan')
    require(channel.digest.digest() == digest.digest() and len(channel.headers) == len(manifests),
            'incomplete readback')
    result.update(roundtrip_sha256=channel.digest.hexdigest(), manifest_header_sha256=channel.headers,
                  policy_requests=len(policies), policy_pages=sum(n for _, n in policies),
                  byte_comparison=True, serial_opened=False, hardware_tested=False)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--root-dir', type=Path, help='directory of an already paired unixnu-root.img')
    parser.add_argument('--root-sha256', help='independent SHA-256 from the prior verified pair')
    parser.add_argument('--full-policies', action='store_true', help='also transfer all three signed block tables')
    parser.add_argument('--zig', default=os.environ.get('ZIG', 'zig'), help='Windows Zig 0.15.2 executable')
    args = parser.parse_args()
    if (args.root_dir is None) != (args.root_sha256 is None):
        parser.error('supply both --root-dir and --root-sha256 or neither')
    if args.full_policies and args.root_dir is None:
        parser.error('--full-policies requires a paired root file')
    try:
        with ExitStack() as stack:
            image, samples, manifests, policies, actual = Synthetic(), [], {}, [], None
            if args.root_dir is not None:
                require(re.fullmatch('[a-fA-F0-9]{64}', args.root_sha256), 'invalid root SHA-256')
                _, image, size = server.hold(stack, args.root_dir / 'unixnu-root.img', END*PAGE)
                require(size == END*PAGE and not image.writable(), 'expected read-only 26C5035r root')
                actual = hashlib.file_digest(image, 'sha256').hexdigest()
                require(actual == args.root_sha256.lower(), 'root SHA-256 mismatch')
                samples, manifests, policies = root_samples(image, args.full_policies)
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='dagu-roundtrip-')))
            result = check(compile_peer(tmp, args.zig), image, samples, manifests, policies)
            result.update(root_sha256=actual, synthetic=actual is None, extents_checked=len(samples)//4)
    except (OSError, ValueError, struct.error, subprocess.SubprocessError) as error:
        parser.exit(1, f'FAIL: {error}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
