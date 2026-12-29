#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Read the three pinned A650 files from an authenticated Debian package.

With no --out this checks the package and writes nothing. Only CI prepares
the ignored firmware directory. No package scripts are executed.
"""
import argparse
import hashlib
import http.client
import io
from pathlib import Path
import tarfile
import urllib.error
import urllib.request


PACKAGE = 'firmware-qcom-soc_20261019-1_all.deb'
SIZE = 29310268
SHA256 = 'e881998487a4dbec6b51385198e3ebbcbee0ec6a0e17a3f5278127f7925ecbe3'
SOURCES = (
    'https://snapshot.debian.org/file/41db244d1eeaeb4934c0600ffaa916a7b73417d7',
    'https://deb.debian.org/debian/pool/non-free-firmware/f/firmware-nonfree/' + PACKAGE,
)
FILES = {
    './usr/lib/firmware/qcom/a650_gmu.bin':
        ('a650_gmu.bin', 41548, 'df79fa8482fcc7587bb239b9c9e2b24bce4729893b990fe3f82b30da8175b01c'),
    './usr/lib/firmware/qcom/a650_sqe.fw':
        ('a650_sqe.fw', 31964, 'c863ceac3a823af215205d7803776bfdc68098c2c2a5d2fd05b4aa77cd336b4b'),
    './usr/lib/firmware/qcom/sm8250/a650_zap.mbn':
        ('a650_zap.elf', 13964, '0624d84e0ecc5e08dce55e33c4e0e34a4c1221bb8b9b2716c699a2cb79fe99de'),
}


def checked(data, size, digest, name):
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f'{name}: size or SHA-256 changed')
    return data


def download():
    errors = []
    for url in SOURCES:
        try:
            with urllib.request.urlopen(url, timeout=120) as stream:
                if stream.status != 200 or not stream.geturl().startswith('https://'):
                    raise ValueError('unexpected firmware response')
                return stream.read(SIZE + 1)
        except (OSError, http.client.HTTPException) as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            errors.append(f'{url}: {error}')
    raise OSError('\n'.join(errors))


def payload(deb):
    # Verify the complete file **before** interpreting its ar or tar headers.
    checked(deb, SIZE, SHA256, PACKAGE)
    if not deb.startswith(b'!<arch>\n'):
        raise ValueError('bad Debian container')
    pos = 8
    data = None
    while pos < len(deb):
        header = deb[pos:pos + 60]
        if len(header) != 60 or header[58:] != b'\x60\n' or not header[48:58].strip().isdigit():
            raise ValueError('bad ar header')
        size = int(header[48:58])
        pos += 60
        end = pos + size
        if end + size % 2 > len(deb):
            raise ValueError('truncated ar member')
        if header[:16].strip().rstrip(b'/') == b'data.tar.xz':
            if data is not None:
                raise ValueError('duplicate data archive')
            data = deb[pos:end]
        pos = end + size % 2
    if not data:
        raise ValueError('missing data archive')
    selected = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:xz') as archive:
        for member in archive:
            if member.name not in FILES:
                continue
            name, size, digest = FILES[member.name]
            if not member.isfile() or member.size != size or name in selected:
                raise ValueError(f'bad firmware member {name}')
            with archive.extractfile(member) as stream:
                selected[name] = checked(stream.read(size + 1), size, digest, name)
    if len(selected) != len(FILES):
        raise ValueError('incomplete A650 set')
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--deb', type=Path, help='local package for offline verification')
    source.add_argument('--fetch', action='store_true', help='fetch this revision from Debian')
    parser.add_argument('--out', type=Path, help='create a fresh build-only directory')
    args = parser.parse_args()
    if args.fetch:
        deb = download()
    else:
        with args.deb.open('rb') as stream:
            deb = stream.read(SIZE + 1)
    chosen = payload(deb)
    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        for name, contents in chosen.items():
            with (args.out / name).open('xb') as stream:
                stream.write(contents)
    print('PASS Debian package and A650 SHA-256', {k: len(v) for k, v in chosen.items()})


if __name__ == '__main__':
    main()
