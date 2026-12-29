#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Offline XNU patch replay using a disposable, index-only Git repository.

Reads the pinned source commit directly from a local object database. No
checkout, hooks, remote, build or existing index is used to apply patches.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
import tempfile
import tomllib


PROFILE = 'macos-27.3-26C5035r'
REVISION = 'ac9718fb1af618d5ce8678d0dc6e8a58f252216f'
SOURCE_TREE = 'cba06fba7c9d041633c55cfa3e3130fc367a5a1b'
FINAL_TREE = 'cd7abacc5f18dd544f664c3802388a1974233190'
ORDERED_SHA256 = '472ce3c227d9a2926c2862ef20f56585ec30ea3c4ba1b776db9750cbb09c3ec8'
STAGES = (
    ('arch', 'arch:patches/xnu/series', 98),
    ('soc', 'device:patches/xnu-12377/soc-series', 2),
    ('os', 'os:patches/xnu/series', 77),
    ('device', 'device:patches/xnu-12377/series', 1),
    ('native', 'device:patches/xnu-12377/native-series', 5),
    ('storage', 'device:patches/xnu-12377/storage-series', 2),
)
DEVICE_FILES = {
    'soc': ['soc-sheng-platform-power.patch', 'soc-native-smp-secondary.patch'],
    'device': ['dagu-macos27-device-stage1.patch'],
    'native': ['04-macos-4k-512g-user-va.patch', '05-macos-lockdown-mode-state-public.patch',
               '06-smp-clean-cpu-ttep.patch', '11-iodmacommand-dma-noncoherent.patch',
               '12-gpu-addon-verify-recreate.patch'],
    'storage': ['dagu-macos27-stack-shift.patch', 'dagu-usb-root-recovery.patch'],
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def private_env(tmp: Path):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0',
               GIT_NO_REPLACE_OBJECTS='1', GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='',
               GIT_ATTR_NOSYSTEM='1', LC_ALL='C', TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp))
    return env


def git(cwd, env, *args, data=b''):
    proc = subprocess.run(['git', '--no-replace-objects', '-c', 'core.autocrlf=false',
                           '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=' + os.devnull, *args],
                          input=data, capture_output=True, env=env, cwd=cwd, timeout=90)
    if proc.returncode:
        # Report only relative patch offsets. Never emit local roots or the failing source context.
        errors = re.findall(rb'error: patch failed: ([a-zA-Z0-9_./-]+:[0-9]+)\r?$', proc.stderr, re.M)
        detail = ', '.join(s.decode() for s in errors if not s.startswith(b'/') and b'..' not in s)
        raise ValueError(f'git {args[0]} failed ({proc.returncode})' + (f' at {detail}' if detail else ''))
    return proc.stdout


def contained(root: Path, relative: str):
    win = PureWindowsPath(relative)
    require(relative and not win.anchor and ':' not in relative and '\\' not in relative,
            'expected a repository-relative path')
    root = root.resolve(strict=True)
    target = (root / relative).resolve(strict=True)
    require(target.is_relative_to(root) and target.is_file(), 'expected a file inside its repository')
    return target


def make_plan(framework, device):
    # TemporaryDirectory on macOS can name /var while resolve returns
    # /private/var. Use one canonical root for every containment comparison.
    framework = framework.resolve(strict=True)
    device = device.resolve(strict=True)
    arch = 'profiles/arch/arm64e'
    os_dir = 'profiles/os/' + PROFILE
    scopes = {'arch': (framework, arch), 'os': (framework, os_dir), 'device': (device, '')}

    def resolve(ref, cwd=None):
        scope, sep, path = ref.partition(':')
        if sep:
            require(scope in scopes, 'unknown patch scope')
            root, base = scopes[scope]
            return root, contained(root, str(Path(base, path).as_posix()))
        require(cwd is not None, 'expected a qualified patch series')
        root, parent = cwd
        return root, contained(root, (parent.relative_to(root) / ref).as_posix())

    profile = tomllib.loads(contained(framework, os_dir + '/profile.toml').read_text(encoding='utf-8'))
    board = tomllib.loads(contained(device, 'board.toml').read_text(encoding='utf-8'))
    require(profile['os']['xnu_revision'] == REVISION and profile['os']['arch'] == 'arm64e',
            'unexpected XNU profile')
    require(board['os_overrides'][PROFILE]['kernel']['patch_series'] == [x[1] for x in STAGES],
            'unexpected patch series or order')
    plan, seen = [], set()
    for label, reference, count in STAGES:
        repo, manifest = resolve(reference)
        entries = [s.strip() for s in manifest.read_text(encoding='utf-8').splitlines()
                   if s.strip() and not s.lstrip().startswith('#')]
        require(len(entries) == count, 'wrong patch count in ' + label)
        if label in DEVICE_FILES:
            require(entries == DEVICE_FILES[label], 'unexpected patch selection in ' + label)
        patches = []
        for entry in entries:
            root, path = resolve(entry, (repo, manifest.parent))
            require(path not in seen and path.suffix == '.patch' and root == repo,
                    'duplicate, invalid or cross-repository patch')
            seen.add(path)
            patches.append((root, path))
        plan.append((label, patches))
    return plan


def patch_bytes(repo, path, env, line_endings):
    data = path.read_bytes()
    require(data and len(data) < 64 << 20, 'missing or oversized patch')
    if line_endings == 'committed-lf' and b'\r\n' in data:
        blob = git(repo, env, 'cat-file', 'blob', 'HEAD:' + path.relative_to(repo).as_posix())
        require(b'\r' not in blob and data.replace(b'\r\n', b'\n') == blob,
                'line ending variant differs from committed LF blob')
        return blob, True
    return data, False


def replay(source, stages, revision, expected_tree, tmp, line_endings):
    """Apply the ordered series only in a new, private Git object store and index."""
    env = private_env(tmp)
    objects = source / '.git/objects'
    require(objects.is_dir() and os.pathsep not in str(objects)
            and not (objects / 'info/alternates').exists(), 'expected a local standalone XNU object store')
    scratch = tmp / 'index.git'
    git(tmp, env, 'init', '--bare', '--quiet', '--template=', '--object-format=sha1', str(scratch))
    # Limit history traversal to the same revision even for a full local clone.
    (scratch / 'shallow').write_text(revision + '\n', encoding='ascii')
    shared = dict(env, GIT_ALTERNATE_OBJECT_DIRECTORIES=objects.as_posix())

    def local(*args, data=b''):
        return git(scratch, shared, *args, data=data).strip()

    require(local('rev-parse', '--verify', revision + '^{tree}').decode() == expected_tree,
            'wrong XNU tree')
    local('fsck', '--no-progress', '--no-dangling', '--no-reflogs', revision)
    local('read-tree', revision)
    require(local('write-tree').decode() == expected_tree, 'source index mismatch')
    summary = dict(revision=revision, source_tree=expected_tree, line_endings=line_endings,
                   source_paths=local('ls-files', '-z').count(b'\0'), committed_lf=[], stages=[])
    sequence = hashlib.sha256()
    total = 0
    for label, patches in stages:
        for repo, path in patches:
            total += 1
            patch, changed = patch_bytes(repo, path, env, line_endings)
            if changed:
                summary['committed_lf'].append(path.name)
            sequence.update(label.encode() + b'\0' + path.relative_to(repo).as_posix().encode()
                            + b'\0' + hashlib.sha256(patch).digest())
            try:
                local('apply', '--cached', '--check', '-', data=patch)
                local('apply', '--cached', '-', data=patch)
            except ValueError as exc:
                raise ValueError(f'patch {total} in {label} ({path.name}): {exc}') from exc
        summary['stages'].append(dict(name=label, count=len(patches), cumulative=total,
                                      tree=local('write-tree').decode()))
    summary.update(patch_count=total, ordered_sha256=sequence.hexdigest(),
                   final_paths=local('ls-files', '-z').count(b'\0'))
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for flag in ('framework', 'device', 'xnu'):
        ap.add_argument('--' + flag, type=Path, required=True)
    ap.add_argument('--temp-root', type=Path, help='existing directory outside all input trees')
    ap.add_argument('--line-endings', choices=('as-is', 'committed-lf'), default='as-is',
                    help='explicitly allow committed LF blobs for matching Windows CRLF copies')
    args = ap.parse_args()
    try:
        inputs = [p.resolve(strict=True) for p in (args.framework, args.device, args.xnu)]
        temp_root = (args.temp_root or Path(tempfile.gettempdir())).resolve(strict=True)
        require(temp_root.is_dir() and all(not temp_root.is_relative_to(p) for p in inputs),
                'temporary directory must be outside the source trees')
        stages = make_plan(*inputs[:2])
        with tempfile.TemporaryDirectory(prefix='patch-chain-', dir=temp_root) as temp:
            result = replay(inputs[2], stages, REVISION, SOURCE_TREE, Path(temp), args.line_endings)
        require(result['ordered_sha256'] == ORDERED_SHA256, 'patch bytes or order changed')
        require(result['stages'][-1]['tree'] == FINAL_TREE, 'unexpected patched XNU tree')
        print(json.dumps(result, indent=2))
    except (ValueError, KeyError) as exc:
        ap.exit(1, f'FAIL: {exc}\n')
    except (OSError, subprocess.SubprocessError) as exc:
        ap.exit(1, f'FAIL: {type(exc).__name__}\n')


if __name__ == '__main__':
    main()
