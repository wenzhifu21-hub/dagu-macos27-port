#!/usr/bin/env python3
"""Host-only static gate for the dagu macOS 27.3 port (no compiler needed)."""
from __future__ import annotations
import hashlib
import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WORK = REPO.parent
UNIXNU = WORK / "UniXNU"
PROFILE = "macos-27.3-26C5035r"

# Ordered entry names and SHA-256s of the LF-normalized patch files. The
# framework pin is ccd2dc1b. Review the actual diff before updating a pin.
SERIES = (
    ('arch:patches/xnu/series', 98, 'f0afc487c2cf0cb2ff2fc4c26a587907942f7902fae3ed4aeddf0b9c08d28994'),
    ('device:patches/xnu-12377/soc-series', 2, '7ff47fdd4e53cf22ae76b389295e77790d7539ab6d9a0f894b04fc3ac9acace1'),
    ('os:patches/xnu/series', 77, 'b618118d60ea680ba1d6235af37c0ec769dea1a45ac025782582756658f8af04'),
    ('device:patches/xnu-12377/series', 1, '77789cd7998f21c97bac03884ea52a0acd10a3c2c28114f08cb46cb6a2ae3426'),
    ('device:patches/xnu-12377/native-series', 5, '614890e20450be6dbf16471495433a4396c32670f373a2ded69ba9a7526b8c14'),
    ('device:patches/xnu-12377/storage-series', 2, 'faf80b5348b2a8c0f37c085fb885f6c948ae361f4a93ff9dd86d800ed198a195'),
)

def validate_profile(board, config, make, bridge, init):
    selected = board['os_overrides'][PROFILE]
    kernel = selected['kernel']
    if kernel['defconfig'] != 'dagu_macos_defconfig':
        raise ValueError('unexpected macOS defconfig')
    if kernel['config_fragments'] != ['arch:configs/common.config', 'soc:configs/sm8250.config',
                                      'os:configs/macos.config']:
        raise ValueError('unexpected profile fragments')
    values = {}
    for line in config.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        key, eq, value = line.partition('=')
        if not eq or key in values or not re.fullmatch('CONFIG_XNU_[A-Z0-9_]+', key):
            raise ValueError('duplicate or malformed config key ' + key)
        values[key] = value
    for key in ('BUILD_ARCHIVES', 'KERNEL_CHAINED_FIXUPS', 'OWNER_ROOT_AUDIT', 'OWNER_ROOT_TRUST',
                'OWNER_BOOT_MANIFEST', 'OWNER_CACHE_MOUNT', 'OWNER_CACHE_STARTUP', 'SOURCE_CORECRYPTO14'):
        if values.get('CONFIG_XNU_' + key) != 'y':
            raise ValueError('required setting missing or disabled: ' + key)
    if values.get('CONFIG_XNU_CRYPTO_BOOTSTRAP') != '"source"':
        raise ValueError('unexpected crypto bootstrap')
    if values.get('CONFIG_XNU_EXTRA_LD_ARCHIVES', '').count('/libMacProviders.a') != 1:
        raise ValueError('expected one MacProviders archive')
    inputs = '\n'.join([str(values), make, init, bridge, str(kernel), *selected['payload']['kernel_args']])
    if re.search(r'sw[-_]?pac|rewrite-arm64e|(?:disable|no)[-_]?pac|pac[-_]?(?:off|disable)|'
                 r'\b(?:amfi|cs_enforcement_disable|cs_debug|no_compat_check)\b', inputs, re.I):
        raise ValueError('retired compatibility option or unsupported security override')
    if make.count('include $(DEVICE)/package/core/MacProviders/build.mk') != 1:
        raise ValueError('missing MacProviders recipe')
    if not re.search(r'^SRCS\s*:=\s*DaguWeakProviderStubs\.cpp$', bridge, re.M):
        raise ValueError('unexpected MacProviders sources')

def check_manifest(entries, files, pin):
    digest = hashlib.sha256()
    for name, data in zip(entries, files, strict=True):
        digest.update(name.encode('utf-8') + b'\0' + hashlib.sha256(data.replace(b'\r\n', b'\n')).digest())
    if digest.hexdigest() != pin:
        raise ValueError('ordered patch digest changed: ' + digest.hexdigest())

def fail(msg: str) -> None:
    print("FAIL:", msg); raise SystemExit(1)

def read_series(path: Path):
    entries = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if s and not s.startswith('#'): entries.append(s)
    return entries

def main() -> None:
    board = tomllib.loads((REPO / 'board.toml').read_text(encoding='utf-8'))
    if board['package']['defconfig'].get(PROFILE) != 'dagu_macos_defconfig': fail('macos defconfig mapping')
    series = board['os_overrides'][PROFILE]['kernel']['patch_series']
    expected = [entry[0] for entry in SERIES]
    if series != expected: fail(f'patch_series order mismatch: {series!r}')
    roots = {'device': REPO, 'arch': UNIXNU / 'profiles/arch/arm64e',
             'os': UNIXNU / 'profiles/os' / PROFILE}

    def resolve(reference, relative_to):
        scope, sep, rel = reference.partition(':')
        if sep and scope not in roots:
            fail(f'unrecognised patch scope: {reference}')
        p = ((roots[scope] / rel) if sep else relative_to / reference).resolve()
        if not (p.is_relative_to(REPO.resolve()) or p.is_relative_to(UNIXNU.resolve())):
            fail(f'patch outside checkout: {reference}')
        if not p.is_file() or not p.stat().st_size:
            fail(f'empty or missing patch file: {p}')
        return p

    counts, seen = [], set()
    for reference, expected_count, pin in SERIES:
        manifest = resolve(reference, REPO)
        entries = read_series(manifest)
        counts.append(len(entries))
        if len(entries) != expected_count:
            fail(f'{reference} contains {len(entries)} entries, expected {expected_count}')
        files = []
        for entry in entries:
            p = resolve(entry, manifest.parent)
            if p in seen:
                fail(f'duplicate patch: {p}')
            seen.add(p)
            files.append(p.read_bytes())
        try:
            check_manifest(entries, files, pin)
        except ValueError as error:
            fail(f'{reference}: {error}')
    total = len(seen)
    if total != 185: fail(f'patch total is {total}, expected 185')
    df = (REPO / 'configs/dagu_macos_defconfig').read_text(encoding='utf-8')
    mk = (REPO / 'scripts/dagu/dagu.mk').read_text(encoding='utf-8')
    bm = (REPO / 'package/core/MacProviders/build.mk').read_text(encoding='utf-8')
    bi = (REPO / 'package/core/Board/DaguBoardInit.cpp').read_text(encoding='utf-8')
    try:
        validate_profile(board, df, mk, bm, bi)
    except ValueError as error:
        fail(str(error))
    print(f'PASS macOS static gate: {total} pinned patches, native arm64e build profile, MacProviders')
    print(f'  arch={counts[0]} soc={counts[1]} os={counts[2]} device={counts[3]} native={counts[4]} storage={counts[5]}')
    print('Build checks only. The dagu boot CPU does not meet the native arm64e requirements.')

if __name__ == '__main__': main()
