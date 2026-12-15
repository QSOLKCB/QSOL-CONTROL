"""Lossless, size-bounded transport for the pinned NEXUS World Ark format."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

LIMIT = 1048576
FORMAT = 'qsol-world-ark-package/1'
NAME = re.compile(r'(?:ARK_MANIFEST\.json|SHA256SUMS|FORMAT\.md|RECOVERY\.md|(?:objects|manifests)/[0-9a-f]{64}\.json)')


def encode(value):
    return json.dumps(value, separators=(',', ':'), sort_keys=True,
                      allow_nan=False, ensure_ascii=False).encode()


def check(condition):
    if not condition:
        raise ValueError('invalid or oversized Ark')


def pack(root):
    check(root.is_dir() and not root.is_symlink())
    files = {}
    remaining = LIMIT
    for item in root.rglob('*'):
        name = item.relative_to(root).as_posix()
        check(not item.is_symlink())
        if item.is_dir():
            check(name in ('objects', 'manifests'))
            continue
        check(item.is_file() and NAME.fullmatch(name) and len(files) < 512)
        with item.open('rb') as stream:
            content = stream.read(remaining + 1)
        remaining -= len(content)
        check(remaining >= 0)
        files[name] = base64.b64encode(content).decode()
    package = encode(dict(protocol=FORMAT, files=files))
    check(len(package) <= LIMIT)
    return package


def unpack(blob, root):
    check(len(blob) <= LIMIT)
    package = json.loads(blob)
    check(encode(package) == blob and set(package) == {'protocol','files'}
          and package['protocol'] == FORMAT)
    files = package['files']
    check(isinstance(files, dict) and 4 <= len(files) <= 512)
    root.mkdir(mode=0o700)
    for name, value in files.items():
        check(NAME.fullmatch(name) and isinstance(value, str))
        content = base64.b64decode(value, validate=True)
        check(base64.b64encode(content).decode() == value)
        target = root / name
        target.parent.mkdir(mode=0o700, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(content)


def recover(store, source, target):
    verified = store.verify_ark(source)
    restored = store.restore_ark(source, target)  # native fresh target and object reread
    check(verified['status'] == 'verified' and restored['status'] == 'restored'
          and verified['ark_ref'] == restored['source_ark_ref']
          and verified['recognized_head_ref'] == restored['recognized_head_ref']
          and restored['in_place_overwrite'] is False)
    return {key: verified[key] for key in ('ark_ref', 'recognized_head_ref',
                                          'generation', 'object_count', 'manifest_count')}


def _worker():
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (6, 6))
    resource.setrlimit(resource.RLIMIT_AS, (160 << 20, 160 << 20))
    os.umask(0o077)
    sys.path.insert(0, sys.argv[2])
    from nexus_runtime.world_continuity import ContinuityWorldStore as Store
    root = Path.cwd()
    source = root / 'ark'
    data = sys.stdin.buffer.read(LIMIT + 1)
    check(len(data) <= LIMIT)
    if sys.argv[3] == 'checkpoint':
        world = Store(root / 'new')
        world.create_object('workspace_checkpoint', json.loads(data),
                            {'source': 'qsol-control-workspace/1', 'authority': 'none'})
        world.create_ark(source)
        data = pack(source)
    else:
        unpack(data, source)
    info = recover(Store, source, root / 'fresh')
    sys.stdout.buffer.write(encode(info) + b'\n' + data)


def verify(vendor, data, *, checkpoint=False):
    """No user-selected paths, environment credentials or network destinations."""
    check(len(data) <= LIMIT)
    with TemporaryDirectory(prefix='qsol-ark-') as scratch:
        result = subprocess.run(
            [sys.executable, '-B', '-I', str(Path(__file__).resolve()), '--worker',
             str((vendor / 'nexus/src').resolve(strict=True)), 'checkpoint' if checkpoint else 'verify'],
            input=data, capture_output=True, timeout=10, cwd=scratch, env={})
    check(result.returncode == 0)
    header, blob = result.stdout.split(b'\n', 1)
    check(len(blob) <= LIMIT and (checkpoint or blob == data))
    return {**json.loads(header), 'sha256': hashlib.sha256(blob).hexdigest(),
            'bytes': len(blob), 'recovery': 'fresh_target_verified'}, blob


def main():
    from deployment.pinned_sources import VENDOR, verify_sources
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['pack', 'restore'])
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    verify_sources()
    os.umask(0o077)
    if args.action == 'pack':
        info, data = verify(VENDOR, pack(args.source))
        with args.destination.open('xb') as dest:
            dest.write(data)
    else:
        with args.source.open('rb') as stream:
            info, data = verify(VENDOR, stream.read(LIMIT + 1))
        sys.path.insert(0, str(VENDOR / 'nexus/src'))
        from nexus_runtime.world_continuity import ContinuityWorldStore as Store
        with TemporaryDirectory() as scratch:
            root = Path(scratch) / 'ark'
            unpack(data, root)
            recover(Store, root, args.destination.absolute())
    print(json.dumps(info, indent=2))


if __name__ == '__main__':
    if sys.argv[1:2] == ['--worker']:
        _worker()
    else:
        main()
