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
BACKUP_KEEP_PATH = 'lib/upgrade/keep.d/50-glinet-original-config'
BACKUP_DIRECTORY = 'root/babylon-maintenance/glinet-original-20261207'
DIAGNOSTIC_TARGETS = (
    'package/nomad/fastfetch/compile',
    'package/feeds/packages/btop/compile',
    'package/feeds/packages/usbutils/compile',
    'package/utils/util-linux/compile',
    'package/feeds/packages/pciutils/compile',
)


def run(*args, cwd=None, capture=False):
    result = subprocess.run([str(a) for a in args], cwd=cwd, check=True,
                            text=True, stdout=subprocess.PIPE if capture else None, umask=0o022)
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
    for source in [data['openwrt'], *data['feeds'].values(),
                   *data.get('package_sources', {}).values()]:
        if not re.fullmatch(r'[0-9a-f]{40}', source['commit']):
            raise ValueError('Every source must have a full Git commit pin')
    if any(not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9+_.-]*', name)
           for name in data.get('feed_packages', [])):
        raise ValueError('Invalid feed package name')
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


def verify_backup_overlay(overlay):
    """Ship the keep rule, never the private original configuration export."""
    keep = overlay / BACKUP_KEEP_PATH
    if not keep.is_file() or keep.is_symlink():
        raise ValueError('Missing regular GL.iNet backup keep rule')
    entries = [line for line in keep.read_text().splitlines()
               if line and not line.startswith('#')]
    if entries != ['/' + BACKUP_DIRECTORY + '/']:
        raise ValueError('Unexpected GL.iNet backup preservation rule')
    if keep.stat().st_mode & 0o777 != 0o644:
        raise ValueError('GL.iNet backup keep rule must have mode 0644')
    private = overlay / BACKUP_DIRECTORY
    if private.exists() or private.is_symlink():
        raise ValueError('Private GL.iNet backup must never be embedded in an image')
    return {'keep_rule_sha256': sha(keep), 'private_backup_embedded': False}


def prepare_package_sources(work, source):
    for name, spec in lock().get('package_sources', {}).items():
        if not re.fullmatch(r'[a-z0-9-]+', name):
            raise ValueError('Invalid external package source name')
        checkout = work / 'package-sources' / name
        checkout.parent.mkdir(parents=True, exist_ok=True)
        run('git', 'init', checkout)
        run('git', '-C', checkout, 'remote', 'add', 'origin', spec['url'])
        run('git', '-C', checkout, 'fetch', '--depth=1', 'origin', spec['commit'])
        run('git', '-C', checkout, 'checkout', '--detach', 'FETCH_HEAD')
        if run('git', 'rev-parse', 'HEAD', cwd=checkout, capture=True) != spec['commit']:
            raise ValueError(f'External package source revision mismatch: {name}')
        for subdir, destination in spec['packages'].items():
            if not re.fullmatch(r'[a-z0-9-]+', subdir) or not re.fullmatch(r'[a-z0-9-]+', destination):
                raise ValueError('Invalid external package directory')
            shutil.copytree(checkout / subdir, source / 'package/nomad' / destination)
        for patch in spec.get('patches', []):
            path = (ROOT / patch).resolve()
            if not path.is_relative_to(ROOT.resolve()):
                raise ValueError('External package patch escapes the recipe')
            run('patch', '--batch', '--fuzz=0', '-p1', '-i', path,
                cwd=source / 'package/nomad')


def generate_compatibility_overlays(source):
    for spec in lock().get('generated_overlays', []):
        origin = (source / spec['source']).resolve()
        destination = (source / 'files' / spec['destination']).resolve()
        if not origin.is_relative_to(source.resolve()) or not destination.is_relative_to((source / 'files').resolve()):
            raise ValueError('Compatibility overlay path escapes the prepared tree')
        if sha(origin) != spec['source_sha256']:
            raise ValueError('Compatibility overlay source checksum mismatch')
        content = origin.read_text()
        if content.count(spec['needle']) != spec['expected_count']:
            raise ValueError('Compatibility overlay context changed')
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content.replace(spec['needle'], spec['replacement']))
        destination.chmod(0o644)


def check_config(actual, seed):
    """Reject Kconfig silently dropping requested modules or changing choices."""
    resolved = set(actual.read_text().splitlines())
    requested = [line for line in seed.read_text().splitlines()
                 if line.startswith('CONFIG_') or
                 (line.startswith('# CONFIG_') and line.endswith(' is not set'))]
    # Kconfig serializes an explicit =n as a comment.
    requested = [f'# {line[:-2]} is not set' if line.endswith('=n') else line
                 for line in requested]
    enabled = {line.split('=', 1)[0] for line in resolved
               if line.startswith('CONFIG_') and not line.endswith('=n')}
    missing = []
    for line in requested:
        if line.startswith('# CONFIG_'):
            # Symbols from packages not installed into the tree are absent;
            # absence is disabled. Still reject either y or m for exclusions.
            if line.split()[1] in enabled:
                missing.append(line)
        elif line not in resolved:
            missing.append(line)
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
    if data.get('feed_packages'):
        run('./scripts/feeds', 'install', *data['feed_packages'], cwd=source)
    shutil.copytree(ROOT / 'packages', source / 'package/nomad')
    prepare_package_sources(work, source)
    shutil.copytree(ROOT / 'files', source / 'files')
    generate_compatibility_overlays(source)
    verify_backup_overlay(source / 'files')
    shutil.copy2(ROOT / 'configs/gl-x3000.config', source / '.config')
    run('make', 'RECURSIVE_DEP_IS_ERROR=1', 'defconfig', cwd=source)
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
    verify_backup_overlay(source / 'files')
    if run('git', 'rev-parse', 'HEAD', cwd=source, capture=True) != state['source_commit']:
        raise ValueError('Prepared source revision changed')
    for name, feed in lock()['feeds'].items():
        if run('git', 'rev-parse', 'HEAD', cwd=source / 'feeds' / name,
               capture=True) != feed['commit']:
            raise ValueError(f'Prepared feed revision changed: {name}')
    if state['source_inputs'] != source_inputs(source):
        raise ValueError('Prepared source, patch, or overlay changed')
    return state


def sign_packages(source):
    # The pinned OpenWrt build signs repository indexes, not each APK. Sign
    # packages explicitly before rebuilding indexes for standalone installs.
    packages = sorted({p.resolve() for p in (source / 'bin').rglob('*.apk')})
    if not packages:
        raise ValueError('No packages available for signing')
    apk = source / 'staging_dir/host/bin/apk'
    for package in packages:
        # apk-tools 3.0.5 retains adbsign state across its argument loop and may
        # report success after a file error. Use one file and verify each result.
        run(apk, 'adbsign', '--reset-signatures', '--sign', source / 'private-key.pem', package)
        run(apk, 'verify', '--keys-dir', source, package)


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
                       *DIAGNOSTIC_TARGETS):
            run('make', f'-j{jobs}', target, 'V=s', cwd=source)
    else:
        # Same prepared kernel configuration as the image. Do not run menuconfig
        # or add more kernel features while producing a matching package set.
        for target in ('tools/install', 'toolchain/install', 'target/linux/compile',
                       'package/system/apk/host/compile',
                       'package/libs/toolchain/compile', 'package/kernel/linux/compile',
                       'package/kernel/cryptodev-linux/compile',
                       'package/libs/openssl/compile'):
            run('make', f'-j{jobs}', target, 'V=s', cwd=source)
    sign_packages(source)
    run('make', f'-j{jobs}', 'package/index', 'V=s', cwd=source)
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
    preservation = verify_backup_overlay(source / 'files')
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
        staging_roots = list((source / 'build_dir').glob('target-*/root-mediatek'))
        if len(staging_roots) != 1:
            raise ValueError('Cannot verify backup preservation in a unique staged rootfs')
        verify_backup_overlay(staging_roots[0])
        preservation['verified_scope'] = 'source_overlay_and_staged_rootfs'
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
                'backup_preservation': preservation,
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
