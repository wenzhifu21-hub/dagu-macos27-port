# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check rejection of malformed chains using text-only disposable fixtures."""
from pathlib import Path
import tempfile
import check_patch_chain as c

def reject(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return 1
    raise ValueError('unexpected acceptance')

def test(tmp):
    fw,dev = tmp/'fw', tmp/'dev'
    fw.mkdir()
    dev.mkdir()
    profile=fw/'profiles/os'/c.PROFILE/'profile.toml'
    profile.parent.mkdir(parents=True)
    profile.write_text(f'[os]\narch="arm64e"\nxnu_revision="{c.REVISION}"\n',encoding='utf-8')
    board=dev/'board.toml'
    def board_data(entries):
        return f'[os_overrides."{c.PROFILE}".kernel]\npatch_series={entries!r}\n'
    stages = [s for _,s,_ in c.STAGES]
    board.write_text(board_data(stages), encoding='utf-8')
    manifests={}
    for label, reference, count in c.STAGES:
        scope, rel=reference.split(':',1)
        base={'arch':fw/'profiles/arch/arm64e','device':dev,'os':profile.parent}[scope]
        manifest=base/rel
        manifests[label] = manifest
        manifest.parent.mkdir(parents=True, exist_ok=True)
        names=c.DEVICE_FILES.get(label, [f'{label}-{n:03}.patch' for n in range(count)])
        manifest.write_text('\n'.join(names)+'\n',encoding='utf-8')
        for path in names:
            (manifest.parent/path).write_text('text fixture\n', encoding='utf-8')
    count=0
    good = c.make_plan(fw, dev)
    if sum(len(p) for _,p in good)!=185:
        raise ValueError('good fixture failed')
    if c.make_plan(dev / '..' / 'fw', fw / '..' / 'dev') != good:
        raise ValueError('equivalent roots produced different plans')
    if c.contained(dev / '..' / 'fw', profile.relative_to(fw).as_posix()) != profile.resolve():
        raise ValueError('alias did not return canonical member')
    count+=reject(c.contained, dev / '..' / 'fw', '../dev/board.toml')
    count+=reject(c.contained,fw,'../dev/board.toml')
    count+=reject(c.contained,fw,'file:stream')
    count+=reject(c.contained,fw,'C:/data/some.patch')
    count+=reject(c.contained,fw,'//server/share/fixture.patch')
    for ordered in (stages[:3]+stages[4:]+stages[3:4], [s.replace('native-series','swpac-series') for s in stages]):
        board.write_text(board_data(ordered),encoding='utf-8')
        count+=reject(c.make_plan,fw,dev)
    board.write_text(board_data(stages),encoding='utf-8')
    for label in ('arch','native','storage'):
        m=manifests[label]
        raw=m.read_text(encoding='utf-8').splitlines()
        for bad in (raw[:-1], [raw[0]]+raw[:-1]):
            m.write_text('\n'.join(bad), encoding='utf-8')
            count+=reject(c.make_plan,fw,dev)
        m.write_text('\n'.join(raw), encoding='utf-8')
    profile.write_text('[os]\narch="arm64e"\nxnu_revision="invalid"\n',encoding='utf-8')
    count+=reject(c.make_plan,fw,dev)
    print('PASS',count,'manifest, ordering, duplicate, source and scope negative controls')

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as scratch:
        test(Path(scratch))
