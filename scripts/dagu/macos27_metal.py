#!/usr/bin/env python3
"""Stage the pinned Turnip and Metal translator for an isolated A650 desktop probe."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

DEVICE = Path(__file__).resolve().parents[2]
UPSTREAM = DEVICE.parent / 'UniXNU'
PIN = 'ccd2dc1b4e25d518e007812f39ce375164c8cebe'
METAL = 'a28c12ee2abee7ad6297c43f54a2629a6c3c33d1'


def run(*command, cwd=None, env=None):
    subprocess.run(command, cwd=cwd, env=env, check=True)


def rev(path):
    return subprocess.check_output(['git', '-C', path, 'rev-parse', 'HEAD'], text=True).strip()


def stage_frontend(directory):
    """Adapt the staged A7xx defaults to A650 without changing the qualified Rust bridge."""
    for filename, edits in {
        'NativeAdrenoMetalPlugin.mm': [
            ('bootArgSet("tu-cb=0") ? "false" : "true"', '"false"'),
            ('bootArgSet("tu-fbc=0") ? "false" : "true"', '"false"'),
        ],
        'NativeBridgeMetalFrontend.mm': [
            ('if(!strcmp(name,"supportsExtendedXR10Formats") && (!strstr(getprogname(),"Poster") || !strcmp(getprogname(),"PosterBoard")))value=0;',
             'if(!strcmp(name,"supportsExtendedXR10Formats"))value=0;'),
            ('static BOOL familyForCaller(id self,SEL _cmd,NSUInteger family) {',
             'static BOOL familyForCaller(id self,SEL _cmd,NSUInteger family) {\n'
             ' if(family>=1001 && family<2000)return NO; // A650: withhold Apple GPU families'),
        ]
    }.items():
        path = directory / filename
        source = path.read_text()
        for old, new in edits:
            if source.count(old) != 1:
                raise ValueError('unreviewed A650 frontend input in ' + filename)
            source = source.replace(old, new)
        path.write_text(source)


def stage(tree):
    if rev(UPSTREAM) != PIN or rev(UPSTREAM / 'drivers/AdrenoMetal') != METAL:
        raise ValueError('expected the reviewed UniXNU and AdrenoMetal revisions')
    run('git', '-C', UPSTREAM, 'diff', '--exit-code', '--quiet', 'HEAD')
    tree.mkdir(exist_ok=False)
    drivers = tree / 'drivers'
    drivers.mkdir()
    for name in ('Adreno740', 'GopFramebuffer'):
        (drivers / name).symlink_to(UPSTREAM / 'drivers' / name, target_is_directory=True)
    plugin = drivers / 'AdrenoMetal'
    run('git', 'clone', '--quiet', '--no-hardlinks', '--no-checkout', UPSTREAM / 'drivers/AdrenoMetal', plugin)
    run('git', '-C', plugin, 'checkout', '--detach', METAL)
    stage_frontend(plugin)
    for name in ('kits', 'patches', 'profiles'):
        (tree / name).symlink_to(UPSTREAM / name, target_is_directory=True)
    shutil.copytree(UPSTREAM / 'scripts', tree / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
    # addon-add-dir preserves POSIX execution bits. copyfile does not, and the
    # embedded Turnip image must be executable on the target before sealing.
    recipe = tree / 'scripts/build-adreno-metal-plugin.py'
    content = recipe.read_text()
    copy = 'shutil.copyfile(TURNIP, turnip_lib)'
    if content.count(copy) != 1:
        raise ValueError('unexpected Turnip staging recipe')
    recipe.write_text(content.replace(copy, copy + '\nturnip_lib.chmod(0o755)'))
    bridge = tree / 'scripts/build-adreno-metal-bridge.py'
    recipe = bridge.read_text()
    marker = "    '0096-consumer-worker-start.patch',\n]]"
    if recipe.count(marker) != 1:
        raise ValueError('unexpected metal2vulkan patch queue')
    # Keep the upstream tree identity checks, including both board patches.
    additions = ('dagu-gpu-metal2vulkan-floor-a6xx.patch', 'dagu-macos27-shared-memory.patch')
    selected = [str(DEVICE / 'patches' / name) for name in additions]
    bridge.write_text(recipe.replace(marker, marker + '\nPATCHES.extend(Path(p) for p in ' + repr(selected) + ')'))
    return runpy.run_path(str(tree / 'scripts/build-boot-runtime.py'))


def fetch_mesa(tree):
    spec = json.loads((tree / 'scripts/data/adreno-compiler-inputs.json').read_text())
    pin = spec['mesa']
    source = tree / '.cache/mesa-work'
    source.mkdir(parents=True)
    run('git', 'init', '-q', source)
    for url in (pin['mirror'], pin['repository']):
        result = subprocess.run(['git', '-C', source, 'fetch', '--depth=1', url, pin['commit']])
        if result.returncode == 0:
            break
    else:
        raise ValueError('could not fetch the pinned Mesa commit')
    run('git', '-C', source, 'checkout', '--detach', 'FETCH_HEAD')
    if rev(source) != pin['commit']:
        raise ValueError('unreviewed Mesa source')
    for patch in spec['patches']:
        run('git', '-C', source, 'apply', tree / patch)


def build(tree):
    builder = stage(tree)
    translator = tree / '.cache/gpu-reference/metal2vulkan'
    pin = json.loads((tree / 'scripts/data/gpu-metal-vulkan-inputs.json').read_text())['translator']
    builder['checkout'](translator, pin)
    builder['script']('build-adreno-metal-bridge.py', '--target', 'macos27', '--manifest-only')
    floor = (translator / 'crates/metal2vulkan-runtime/src/floor.rs').read_text()
    required, _, optional = floor.partition('pub(crate) const OPTIONAL:')
    if ('storage_buffer8_bit_access => StorageBuffer8BitAccess' in required or
            'storage_buffer8_bit_access => StorageBuffer8BitAccess' not in optional or
            'first(SHARED_MEMORY).or_else(|| first(shared_fallback))' not in floor):
        raise ValueError('A650 buffer or memory negotiation missing')
    fetch_mesa(tree)
    plugin = builder['build_plugin']('macos27', pagesize=4096)
    bundle = plugin / 'NativeAdrenoMetal.bundle'
    run('codesign', '--verify', '--strict', '--deep', bundle)
    out = tree / 'build/a650-macos27.bin'
    run(sys.executable, tree / 'scripts/make-gpu-addon.py', '--prefix', 'GPUBundles', '--publish',
        '--no-daemon', out, env=dict(os.environ, ADRENO_PLUGIN_DIR=str(plugin)), cwd=tree)
    hashes = builder['addon_hashes'](out, tree / 'build/verified-addon')
    if len(hashes) < 2:
        raise ValueError('missing frontend or Turnip')
    print('PASS A650 build only:', out.stat().st_size, 'bytes,', len(hashes), 'signed objects')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', required=True, type=Path, help='new scratch directory with an existing parent')
    build(parser.parse_args().tree.resolve())
