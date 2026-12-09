#!/usr/bin/env python3
"""Pinned OpenWrt preparation and builds. Never connects to a router."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DIAGNOSTIC_TARGETS = (
    'package/nomad/fastfetch/compile',
    'package/feeds/packages/btop/compile',
    'package/feeds/packages/usbutils/compile',
    'package/utils/util-linux/compile',
    'package/feeds/packages/pciutils/compile',
)


def run(*args, cwd=None, capture=False):
    result = subprocess.run([str(a) for a in args], cwd=cwd, check=True,
                            text=True, stdout=subprocess.PIPE if capture else None)
    return result.stdout.strip() if capture else None


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def inputs(root=ROOT):
    paths = [root / 'sources.lock.json', root / 'feeds.conf']
    for directory in ('configs', 'files', 'packages', 'patches', 'scripts'):
        paths.extend(p for p in (root / directory).rglob('*')
                     if p.is_file() and '__pycache__' not in p.parts)
    return {p.relative_to(root).as_posix(): sha(p) for p in sorted(paths)}


def lock(root=ROOT):
    data = json.loads((root / 'sources.lock.json').read_text())
    for source in [data['openwrt'], *data['feeds'].values()]:
        if not re.fullmatch(r'[0-9a-f]{40}', source['commit']):
            raise ValueError('Every source must have a full Git commit pin')
    for name, package in data.get('external_packages', {}).items():
        if not re.fullmatch(r'[0-9a-f]{40}', package['commit']):
            raise ValueError(f'External package requires a full Git commit: {name}')
        recipe = root / package['recipe']
        if not recipe.resolve().is_relative_to(root.resolve()):
            raise ValueError(f'External recipe path escapes the recipe root: {name}')
        if f"PKG_HASH:={package['source_sha256']}" not in recipe.read_text():
            raise ValueError(f'External package recipe hash differs from lock: {name}')
    for name, digest in data['vendored_sha256'].items():
        path = root / name
        if not path.resolve().is_relative_to(root.resolve()) or sha(path) != digest:
            raise ValueError(f'Vendored input checksum mismatch: {name}')
    expected = ''.join(f"src-git {name} {s['url']}^{s['commit']}\n"
                       for name, s in data['feeds'].items())
    if (root / 'feeds.conf').read_text() != expected:
        raise ValueError('feeds.conf differs from the source lock')
    return data


def check_config(actual, seed):
    """Reject Kconfig silently dropping requested modules or changing choices."""
    resolved = set(actual.read_text().splitlines())
    requested = [line for line in seed.read_text().splitlines()
                 if line.startswith('CONFIG_') or
                 (line.startswith('# CONFIG_') and line.endswith(' is not set'))]
    # Kconfig serializes an explicit =n as a comment.
    requested = [f'# {line[:-2]} is not set' if line.endswith('=n') else line
                 for line in requested]
    missing = [line for line in requested if line not in resolved]
    if missing:
        raise ValueError('Unresolved build selections:\n' + '\n'.join(missing))


def source_inputs(source):
    # Include ignored/untracked local patches and overlays, not just git diff.
    result = {'openwrt_diff': hashlib.sha256(run('git', 'diff', 'HEAD',
              cwd=source, capture=True).encode()).hexdigest()}
    for directory in ('files', 'package/nomad', 'target/linux/generic/pending-6.12',
                      'target/linux/generic/backport-6.12'):
        for path in sorted((source / directory).rglob('*')):
            if path.is_file():
                result[path.relative_to(source).as_posix()] = sha(path)
    for name in lock()['feeds']:
        diff = run('git', 'status', '--porcelain', '--untracked-files=all',
                   cwd=source / 'feeds' / name, capture=True)
        if diff:
            raise ValueError(f'Feed has unrecorded changes: {name}')
    return result


def prepare(work):
    data = lock()
    if work.exists():
        raise ValueError('Use a new work directory; existing build trees are preserved')
    work.mkdir(parents=True)
    source = work / 'openwrt'
    run('git', 'init', source)
    run('git', '-C', source, 'remote', 'add', 'origin', data['openwrt']['url'])
    run('git', '-C', source, 'fetch', '--depth=1', 'origin', data['openwrt']['commit'])
    run('git', '-C', source, 'checkout', '--detach', 'FETCH_HEAD')
    if run('git', 'rev-parse', 'HEAD', cwd=source, capture=True) != data['openwrt']['commit']:
        raise ValueError('OpenWrt revision mismatch')
    for patch in sorted((ROOT / 'patches/openwrt').glob('*.patch')):
        run('git', 'apply', '--check', patch, cwd=source)
        run('git', 'apply', patch, cwd=source)
    for patch in sorted((ROOT / 'patches/kernel').glob('*.patch')):
        directory = 'backport-6.12' if patch.name.startswith('614-') else 'pending-6.12'
        dest = source / 'target/linux/generic' / directory / patch.name
        if dest.exists():
            raise ValueError(f'Kernel patch already exists: {dest}')
        shutil.copy2(patch, dest)
    shutil.copy2(ROOT / 'feeds.conf', source / 'feeds.conf')
    run('./scripts/feeds', 'update', '-a', cwd=source)
    for name, feed in data['feeds'].items():
        if run('git', 'rev-parse', 'HEAD', cwd=source / 'feeds' / name,
               capture=True) != feed['commit']:
            raise ValueError(f'Feed revision mismatch: {name}')
    run('./scripts/feeds', 'install', '-a', cwd=source)
    shutil.copytree(ROOT / 'packages', source / 'package/nomad')
    shutil.copytree(ROOT / 'files', source / 'files')
    shutil.copy2(ROOT / 'configs/gl-x3000.config', source / '.config')
    run('make', 'defconfig', cwd=source)
    check_config(source / '.config', ROOT / 'configs/gl-x3000.config')
    state = {'inputs': inputs(), 'source_inputs': source_inputs(source),
             'config_sha256': sha(source / '.config'),
             'source_commit': data['openwrt']['commit']}
    (work / 'prepared.json').write_text(json.dumps(state, indent=2) + '\n')


def prepared(work):
    lock()
    state = json.loads((work / 'prepared.json').read_text())
    if state['inputs'] != inputs():
        raise ValueError('Recipe changed since preparation; prepare a new work directory')
    if state['config_sha256'] != sha(work / 'openwrt/.config'):
        raise ValueError('Build configuration changed since preparation')
    source = work / 'openwrt'
    if run('git', 'rev-parse', 'HEAD', cwd=source, capture=True) != state['source_commit']:
        raise ValueError('Prepared source revision changed')
    for name, feed in lock()['feeds'].items():
        if run('git', 'rev-parse', 'HEAD', cwd=source / 'feeds' / name,
               capture=True) != feed['commit']:
            raise ValueError(f'Prepared feed revision changed: {name}')
    if state['source_inputs'] != source_inputs(source):
        raise ValueError('Prepared source, patch, or overlay changed')
    return state


def build(work, signing, jobs, mode):
    prepared(work)
    source = work / 'openwrt'
    if (work / 'build-completed.json').exists():
        raise ValueError('This build already completed; prepare a new work directory')
    # Keep one stable package-signing identity across releases. Never generate one
    # silently and never retain a private key in the downloadable output.
    for name in ('private-key.pem', 'public-key.pem', 'key-build', 'key-build.pub'):
        origin = signing / name
        if not origin.is_file():
            raise ValueError(f'Missing signing input: {origin}')
    for name in ('private-key.pem', 'public-key.pem', 'key-build', 'key-build.pub'):
        shutil.copyfile(signing / name, source / name)
        (source / name).chmod(0o600 if name in ('private-key.pem', 'key-build') else 0o644)
    private_public = run('openssl', 'pkey', '-in', source / 'private-key.pem',
                         '-pubout', cwd=source, capture=True)
    public = run('openssl', 'pkey', '-pubin', '-in', source / 'public-key.pem',
                 '-pubout', cwd=source, capture=True)
    if private_public != public:
        raise ValueError('Package signing private/public key mismatch')
    run('make', f'-j{jobs}', 'download', cwd=source)
    if mode == 'image':
        run('make', f'-j{jobs}', 'V=s', cwd=source)
    elif mode == 'diagnostics':
        # These are user-space tools; producing their packages needs no kernel
        # image, module configuration change, or router connection.
        for target in ('tools/install', 'toolchain/install',
                       'package/system/apk/host/compile', 'package/libs/toolchain/compile',
                       *DIAGNOSTIC_TARGETS, 'package/index'):
            run('make', f'-j{jobs}', target, 'V=s', cwd=source)
    else:
        # Same prepared kernel configuration as the image. Do not run menuconfig
        # or add more kernel features while producing a matching package set.
        for target in ('tools/install', 'toolchain/install', 'target/linux/compile',
                       'package/system/apk/host/compile',
                       'package/libs/toolchain/compile', 'package/kernel/linux/compile',
                       'package/kernel/cryptodev-linux/compile',
                       'package/libs/openssl/compile', 'package/index'):
            run('make', f'-j{jobs}', target, 'V=s', cwd=source)
    prepared(work)
    (work / 'build-completed.json').write_text(json.dumps({
        'mode': mode, 'completed_at_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'hostname': socket.gethostname(), 'config_sha256': sha(source / '.config'),
        'public_signing_key_sha256': sha(source / 'public-key.pem')}, indent=2) + '\n')


def export(work, output):
    state = prepared(work)
    completion = json.loads((work / 'build-completed.json').read_text())
    if output.exists():
        raise ValueError('Use a new output directory; previous releases are immutable')
    source = work / 'openwrt'
    images = list((source / 'bin/targets/mediatek/filogic').glob('*glinet_gl-x3000*sysupgrade.bin'))
    if completion['mode'] == 'image' and len(images) != 1:
        raise ValueError('Expected exactly one GL-X3000 sysupgrade image')
    apks = sorted((source / 'bin').rglob('*.apk'))
    if not apks:
        raise ValueError('No matching packages were built')
    apk = source / 'staging_dir/host/bin/apk'
    for start in range(0, len(apks), 64):
        run(apk, 'verify', '--keys-dir', source, *apks[start:start + 64])
    if images:
        metadata_file = work / 'image-metadata.json'
        run(source / 'staging_dir/host/bin/fwtool', '-i', metadata_file, images[0])
        metadata = json.loads(metadata_file.read_text())
        if 'glinet,gl-x3000' not in metadata.get('supported_devices', []):
            raise ValueError('Image metadata does not support GL-X3000')
    kernel_abis = list((source / 'build_dir').glob('target-*/linux-mediatek_filogic/linux-*/.vermagic'))
    if completion['mode'] != 'diagnostics' and len(kernel_abis) != 1:
        raise ValueError('Cannot identify a unique kernel ABI')
    compilers = sorted(p for p in source.glob('staging_dir/toolchain-*/bin/*-gcc')
                       if p.is_file() and os.access(p, os.X_OK))
    if not compilers:
        raise ValueError('Cannot identify the target compiler')
    compiler = run(compilers[0], '--version', capture=True)
    output.mkdir(parents=True)
    for image in images:
        shutil.copy2(image, output / image.name)
    shutil.copytree(source / 'bin/packages', output / 'packages')
    target = source / 'bin/targets/mediatek/filogic'
    if (target / 'packages').exists():
        shutil.copytree(target / 'packages', output / 'target-packages', symlinks=False)
    for pattern in ('*.manifest', '*buildinfo', 'profiles.json', '*.bom.cdx.json'):
        for path in target.glob(pattern):
            shutil.copy2(path, output / path.name)
    shutil.copy2(source / '.config', output / 'resolved.config')
    shutil.copy2(source / 'public-key.pem', output / 'public-key.pem')
    shutil.copy2(source / 'key-build.pub', output / 'firmware-signing-public.key')
    for name in ('configs', 'files', 'packages', 'patches', 'scripts'):
        shutil.copytree(ROOT / name, output / 'recipe' / name,
                        ignore=shutil.ignore_patterns('__pycache__'))
    for name in ('feeds.conf', 'sources.lock.json'):
        shutil.copy2(ROOT / name, output / 'recipe' / name)
    manifest = {'schema_version': 1, 'device': 'glinet,gl-x3000',
                'kernel_abi': kernel_abis[0].read_text().strip() if len(kernel_abis) == 1 else None,
                'inputs': state['inputs'], 'source_inputs': state['source_inputs'],
                'build': completion,
                'sources': lock(), 'hardware_tested': False,
                'recipe_commit': run('git', 'rev-parse', 'HEAD', cwd=ROOT, capture=True),
                'recipe_git_status': run('git', 'status', '--porcelain', '--', str(ROOT),
                                         cwd=ROOT, capture=True),
                'compiler': compiler}
    (output / 'build-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    records = [f'{sha(p)}  {p.relative_to(output).as_posix()}'
               for p in sorted(output.rglob('*')) if p.is_file()]
    (output / 'SHA256SUMS').write_text('\n'.join(records) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['check', 'prepare', 'build', 'export'])
    parser.add_argument('--work', type=Path, default=ROOT / 'work')
    parser.add_argument('--output', type=Path, default=ROOT / 'dist')
    parser.add_argument('--signing-dir', type=Path)
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--mode', choices=['image', 'packages', 'diagnostics'], default='image')
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error('--jobs must be positive')
    if args.command == 'check':
        lock()
        print('Pinned sources and vendored input hashes verified.')
    elif args.command == 'prepare':
        prepare(args.work.resolve())
    elif args.command == 'build':
        if not args.signing_dir:
            parser.error('build requires --signing-dir outside the repository')
        if args.signing_dir.resolve().is_relative_to(ROOT.parents[1]):
            parser.error('Keep signing keys outside the repository')
        build(args.work.resolve(), args.signing_dir.resolve(), args.jobs, args.mode)
    else:
        export(args.work.resolve(), args.output.resolve())


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f'nomad: {error}', file=sys.stderr)
        sys.exit(1)
