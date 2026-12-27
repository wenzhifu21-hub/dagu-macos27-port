#!/usr/bin/env python3
"""Use the pinned UniXNU IPSW reader to extract three whole disk images into a NEW directory."""
import argparse
from pathlib import Path
import sys

import macos27_root as root

sys.path.insert(0, str(root.UNIXNU / 'scripts'))
from unixnu.cli import Context, parser
from unixnu.ipsw import Ipsw
from unixnu.userdata import disk_blocks, image_size


def extract(target):
    repo = root.HERE.parents[1]
    # Do not run the kernel build. Construct its context to permit a cold SoC fetch.
    ctx = Context(parser().parse_args(['build', 'kernel', '--os', 'macos-27', '-D', str(repo),
                                       '--config', str(repo / 'unixnu.gha.toml')]))
    windows = ctx.board['userdata']['windows']
    root.require(tuple(w['name'] for w in windows) == root.NAMES, 'unexpected image set')
    root.directory(target.parent)
    target.mkdir(mode=0o700, exist_ok=False)
    source = Ipsw(ctx)
    report = root.image['plan']()
    for window in windows:
        name = window['name']
        image = source.disk_image(window['component'])
        size = image_size(image)
        root.require(8192 <= size < 47 * 1024**3 and size % 512 == 0, f'unexpected {name} size')
        row = report['inputs'][name]
        path = target / row['filename']
        with path.open('xb') as out:
            for block in disk_blocks(image, size):
                out.write(block)
            root.require(out.tell() == size, f'{name} length mismatch')
        print(f'Extracted {name} ({size} bytes)', flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--images', type=Path, required=True)
    extract(p.parse_args().images)
