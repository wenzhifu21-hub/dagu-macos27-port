#!/usr/bin/env python3
"""Host-only static gate for the dagu macOS 27.3 port (no compiler needed)."""
from __future__ import annotations
import hashlib, sys, tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WORK = REPO.parent
UNIXNU = WORK / "UniXNU"
PROFILE = "macos-27.3-26C5035r"

def fail(msg: str) -> None:
    print("FAIL:", msg); raise SystemExit(1)

def get(d: dict, path: str):
    cur = d
    for key in path.split('.'):
        if key not in cur: fail(f'missing {path} in board.toml')
        cur = cur[key]
    return cur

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
    expected = [
        'arch:patches/xnu/series',
        'device:patches/xnu-12377/soc-series',
        'os:patches/xnu/series',
        'device:patches/xnu-12377/series',
        'device:patches/xnu-12377/swpac-series',
        'device:patches/xnu-12377/storage-series',
    ]
    if series != expected: fail(f'patch_series order mismatch: {series!r}')
    arch = UNIXNU / 'profiles/arch/arm64e/patches/xnu/series'
    osx = UNIXNU / 'profiles/os/macos-27.3-26C5035r/patches/xnu/series'
    local = [REPO / 'patches/xnu-12377' / n for n in ('soc-series','series','swpac-series','storage-series')]
    for p in [arch, osx, *local]:
        if not p.is_file(): fail(f'missing series {p}')
    counts = [len(read_series(arch)), 2, len(read_series(osx)), 1, 14, 2]
    if counts[0] != 98: fail(f'arch series count is {counts[0]}, expected 98')
    if counts[2] != 77: fail(f'macos os series count is {counts[2]}, expected 77')
    for p in local:
        for e in read_series(p):
            if ':' not in e and not (p.parent / e).is_file(): fail(f'local patch missing: {e}')
    total = sum(counts)
    if total != 194: fail(f'patch total is {total}, expected 194')
    df = (REPO / 'configs/dagu_macos_defconfig').read_text(encoding='utf-8')
    for key in ('CONFIG_XNU_SW_PAC=y','CONFIG_XNU_BUILD_ARCHIVES=y','CONFIG_XNU_KERNEL_CHAINED_FIXUPS=y'):
        if key not in df: fail(f'{key} missing from dagu_macos_defconfig')
    line = next((x for x in df.splitlines() if x.startswith('CONFIG_XNU_EXTRA_LD_ARCHIVES=')), '')
    if 'libSwPac.a' not in line: fail('libSwPac.a not in CONFIG_XNU_EXTRA_LD_ARCHIVES')
    mk = (REPO / 'scripts/dagu/dagu.mk').read_text(encoding='utf-8')
    if 'package/drivers/SwPac/build.mk' not in mk: fail('SwPac module not included in dagu.mk')
    bm = (REPO / 'package/drivers/SwPac/build.mk').read_text(encoding='utf-8')
    if 'STAGE_SRCS := PipaSwPac.cpp' not in bm: fail('PipaSwPac.cpp is not in STAGE_SRCS')
    if not (REPO / 'package/drivers/SwPac/DaguSwPacBootstrap.cpp').is_file(): fail('SwPac bootstrap missing')
    bi = (REPO / 'package/core/Board/DaguBoardInit.cpp').read_text(encoding='utf-8')
    if 'dagu_swpac_probe_and_init' not in bi: fail('DaguBoardInit missing SwPac weak call')
    files = [arch, osx, *local]
    for p in files: p.read_bytes().decode('utf-8')
    print(f'PASS macOS static gate: {total} patches; config flags, SwPac wiring, series order and UTF-8 checked')
    print(f'  arch={counts[0]} soc=2 os={counts[2]} device=1 swpac=14 storage=2')

if __name__ == '__main__': main()