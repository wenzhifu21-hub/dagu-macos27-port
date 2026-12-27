#!/usr/bin/env python3
"""Host-only static gate for the dagu macOS 27.3 port (no compiler needed)."""
from __future__ import annotations
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WORK = REPO.parent
UNIXNU = WORK / "UniXNU"
PROFILE = "macos-27.3-26C5035r"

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
    expected = [
        'arch:patches/xnu/series',
        'device:patches/xnu-12377/soc-series',
        'os:patches/xnu/series',
        'device:patches/xnu-12377/series',
        'device:patches/xnu-12377/swpac-series',
        'device:patches/xnu-12377/storage-series',
    ]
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
    for reference, expected_count in zip(series, [98, 2, 77, 1, 14, 2], strict=True):
        manifest = resolve(reference, REPO)
        entries = read_series(manifest)
        counts.append(len(entries))
        if len(entries) != expected_count:
            fail(f'{reference} contains {len(entries)} entries, expected {expected_count}')
        for entry in entries:
            p = resolve(entry, manifest.parent)
            if p in seen:
                fail(f'duplicate patch: {p}')
            seen.add(p)
    total = len(seen)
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
    print(f'PASS macOS static gate: {total} patches; config flags, SwPac wiring, series order and UTF-8 checked')
    print(f'  arch={counts[0]} soc={counts[1]} os={counts[2]} device={counts[3]} swpac={counts[4]} storage={counts[5]}')

if __name__ == '__main__': main()
