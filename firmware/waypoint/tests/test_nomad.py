import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/nomad.py'
spec = importlib.util.spec_from_file_location('nomad', SCRIPT)
nomad = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nomad)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_rejects_silently_dropped_modem_driver(self):
        seed = self.root / 'seed'
        resolved = self.root / 'resolved'
        seed.write_text('CONFIG_PACKAGE_kmod-mhi-wwan-mbim=y\n')
        resolved.write_text('# CONFIG_PACKAGE_kmod-mhi-wwan-mbim is not set\n')
        with self.assertRaisesRegex(ValueError, 'Unresolved'):
            nomad.check_config(resolved, seed)

    def test_accepts_disabled_choices_and_optional_module(self):
        seed = self.root / 'seed'
        resolved = self.root / 'resolved'
        seed.write_text('CONFIG_TARGET_MULTI_PROFILE=n\nCONFIG_PACKAGE_kmod-cryptodev=m\n')
        resolved.write_text('# CONFIG_TARGET_MULTI_PROFILE is not set\nCONFIG_PACKAGE_kmod-cryptodev=m\n')
        nomad.check_config(resolved, seed)

    def test_absent_excluded_package_is_disabled_but_y_or_m_is_rejected(self):
        seed, resolved = self.root / 'seed', self.root / 'resolved'
        seed.write_text('# CONFIG_PACKAGE_legacy is not set\n')
        resolved.write_text('')
        nomad.check_config(resolved, seed)
        for value in ('y', 'm'):
            resolved.write_text(f'CONFIG_PACKAGE_legacy={value}\n')
            with self.assertRaisesRegex(ValueError, 'Unresolved'):
                nomad.check_config(resolved, seed)

    def test_optional_crypto_cannot_silently_become_installed(self):
        seed = self.root / 'seed'
        resolved = self.root / 'resolved'
        seed.write_text('CONFIG_PACKAGE_kmod-cryptodev=m\n')
        resolved.write_text('CONFIG_PACKAGE_kmod-cryptodev=y\n')
        with self.assertRaisesRegex(ValueError, 'Unresolved'):
            nomad.check_config(resolved, seed)

    def test_vendored_patch_tampering_fails(self):
        (self.root / 'patch').write_text('modified')
        (self.root / 'sources.lock.json').write_text(json.dumps({
            'openwrt': {'commit': 'a' * 40}, 'feeds': {},
            'vendored_sha256': {'patch': 'b' * 64}}))
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            nomad.lock(self.root)

    def test_feed_branch_instead_of_commit_fails(self):
        (self.root / 'sources.lock.json').write_text(json.dumps({
            'openwrt': {'commit': 'main'}, 'feeds': {}, 'vendored_sha256': {}}))
        with self.assertRaisesRegex(ValueError, 'full Git commit'):
            nomad.lock(self.root)


class BuildEnvironmentTests(unittest.TestCase):
    def test_commands_use_openwrt_umask_without_changing_parent(self):
        import os
        previous = os.umask(0o077)
        try:
            self.assertEqual(nomad.run('sh', '-c', 'umask', capture=True), '0022')
            self.assertEqual(os.umask(0o077), 0o077)
        finally:
            os.umask(previous)


class CompatibilityOverlayTests(unittest.TestCase):
    def test_exact_source_patch_and_rejects_source_or_context_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            origin = source / 'feeds/luci/modemmanager.js'
            origin.parent.mkdir(parents=True)
            origin.write_text("option('ipv4v6')\noption('ipv4v6')\n")
            spec = {'source': 'feeds/luci/modemmanager.js',
                    'destination': 'www/modemmanager.js',
                    'source_sha256': nomad.sha(origin), 'expected_count': 2,
                    'needle': "option('ipv4v6')",
                    'replacement': "option('ipv4|ipv6'); option('ipv4v6')"}
            with patch.object(nomad, 'lock', return_value={'generated_overlays': [spec]}):
                nomad.generate_compatibility_overlays(source)
                result = source / 'files/www/modemmanager.js'
                self.assertEqual(result.read_text().count("option('ipv4|ipv6')"), 2)
                self.assertEqual(result.stat().st_mode & 0o777, 0o644)
                spec['expected_count'] = 3
                with self.assertRaisesRegex(ValueError, 'context changed'):
                    nomad.generate_compatibility_overlays(source)
                origin.write_text('upstream changed')
                with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                    nomad.generate_compatibility_overlays(source)

    def test_backup_rule_rejects_symlink_or_wrong_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            overlay = Path(directory)
            keep = overlay / nomad.BACKUP_KEEP_PATH
            keep.parent.mkdir(parents=True)
            keep.write_text('/' + nomad.BACKUP_DIRECTORY + '/\n')
            keep.chmod(0o600)
            with self.assertRaisesRegex(ValueError, '0644'):
                nomad.verify_backup_overlay(overlay)
            target = keep.with_name('target')
            keep.rename(target)
            keep.symlink_to(target)
            with self.assertRaisesRegex(ValueError, 'regular'):
                nomad.verify_backup_overlay(overlay)


class PreparationTests(unittest.TestCase):
    """Exercise cloning, patching and source-change guards against a local Git repo.

    Only feeds and make are substitutes; this does not compile OpenWrt on CI.
    """
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.recipe = self.root / 'recipe'
        for directory in ('configs', 'files/etc', 'packages/test', 'scripts',
                          'patches/kernel', 'patches/openwrt'):
            (self.recipe / directory).mkdir(parents=True)
        (self.recipe / 'configs/gl-x3000.config').write_text('CONFIG_TEST=y\n')
        (self.recipe / 'files/etc/example').write_text('public default\n')
        keep = self.recipe / 'files' / nomad.BACKUP_KEEP_PATH
        keep.parent.mkdir(parents=True)
        keep.write_text('/' + nomad.BACKUP_DIRECTORY + '/\n')
        keep.chmod(0o644)
        (self.recipe / 'feeds.conf').write_text('')
        base = self.root / 'base'
        base.mkdir()
        self.git('init', '-q', base)
        self.git('-C', base, 'config', 'user.name', 'Fixture')
        self.git('-C', base, 'config', 'user.email', 'fixture@example.invalid')
        (base / 'board').write_text('before\n')
        (base / 'target/linux/generic/pending-6.12').mkdir(parents=True)
        (base / 'target/linux/generic/pending-6.12/keep').write_text('base patch\n')
        self.git('-C', base, 'add', '.')
        self.git('-C', base, 'commit', '-qm', 'fixture')
        commit = self.git('-C', base, 'rev-parse', 'HEAD')
        patchfile = self.recipe / 'patches/openwrt/board.patch'
        patchfile.write_text('--- a/board\n+++ b/board\n@@ -1 +1 @@\n-before\n+after\n')
        data = {'openwrt': {'url': str(base), 'commit': commit}, 'feeds': {},
                'vendored_sha256': {'patches/openwrt/board.patch': nomad.sha(patchfile)}}
        (self.recipe / 'sources.lock.json').write_text(json.dumps(data))
        self.git('init', '-q', self.recipe)
        self.git('-C', self.recipe, 'config', 'user.name', 'Fixture')
        self.git('-C', self.recipe, 'config', 'user.email', 'fixture@example.invalid')
        self.git('-C', self.recipe, 'add', '.')
        self.git('-C', self.recipe, 'commit', '-qm', 'recipe fixture')
        self.root_patch = patch.object(nomad, 'ROOT', self.recipe)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        # lock()'s default is bound to the real ROOT; direct callers pass the fixture.
        original_lock = nomad.lock
        self.lock_patch = patch.object(nomad, 'lock', side_effect=lambda: original_lock(self.recipe))
        self.lock_patch.start()
        self.addCleanup(self.lock_patch.stop)
        original_inputs = nomad.inputs
        self.inputs_patch = patch.object(nomad, 'inputs', side_effect=lambda: original_inputs(self.recipe))
        self.inputs_patch.start()
        self.addCleanup(self.inputs_patch.stop)
        original_run = nomad.run

        def run(*args, **kwargs):
            if str(args[0]) in ('make', './scripts/feeds'):
                return None
            return original_run(*args, **kwargs)
        self.run_patch = patch.object(nomad, 'run', side_effect=run)
        self.run_patch.start()
        self.addCleanup(self.run_patch.stop)
        self.work = self.root / 'work'

    @staticmethod
    def git(*args):
        return subprocess.check_output(['git', *map(str, args)], text=True).strip()

    def test_prepares_pinned_source_and_applies_patch(self):
        nomad.prepare(self.work)
        self.assertEqual((self.work / 'openwrt/board').read_text(), 'after\n')
        self.assertEqual((self.work / 'openwrt/files/etc/example').read_text(), 'public default\n')
        nomad.prepared(self.work)

    def test_refuses_to_overwrite_existing_tree(self):
        self.work.mkdir()
        sentinel = self.work / 'original'
        sentinel.write_text('keep me')
        with self.assertRaisesRegex(ValueError, 'existing build trees'):
            nomad.prepare(self.work)
        self.assertEqual(sentinel.read_text(), 'keep me')

    def test_rejects_config_drift_before_build(self):
        nomad.prepare(self.work)
        (self.work / 'openwrt/.config').write_text('CONFIG_DIFFERENT=y\n')
        with self.assertRaisesRegex(ValueError, 'configuration changed'):
            nomad.prepared(self.work)

    def test_rejects_local_overlay_changes(self):
        nomad.prepare(self.work)
        (self.work / 'openwrt/files/etc/example').write_text('unexpected change')
        with self.assertRaisesRegex(ValueError, 'source, patch, or overlay changed'):
            nomad.prepared(self.work)

    def test_rejects_recipe_drift(self):
        nomad.prepare(self.work)
        (self.recipe / 'configs/gl-x3000.config').write_text('CONFIG_DIFFERENT=y\n')
        with self.assertRaisesRegex(ValueError, 'Recipe changed'):
            nomad.prepared(self.work)

    def test_rejects_export_before_successful_build(self):
        nomad.prepare(self.work)
        with self.assertRaises(FileNotFoundError):
            nomad.export(self.work, self.root / 'output')

    def completed_fixture(self):
        nomad.prepare(self.work)
        source = self.work / 'openwrt'
        for directory in ('bin/targets/mediatek/filogic', 'bin/packages/test/base',
                          'build_dir/target-test/linux-mediatek_filogic/linux-6.12',
                          'staging_dir/host/bin', 'staging_dir/toolchain-test/bin'):
            (source / directory).mkdir(parents=True)
        (source / 'bin/targets/mediatek/filogic/nomad-glinet_gl-x3000-sysupgrade.bin').write_bytes(b'image')
        (source / 'bin/packages/test/base/example.apk').write_bytes(b'package')
        (source / 'build_dir/target-test/linux-mediatek_filogic/linux-6.12/.vermagic').write_text('abi-fixture')
        for name in ('private-key.pem', 'public-key.pem', 'key-build', 'key-build.pub'):
            (source / name).write_text(name)
        staged = source / 'build_dir/target-test/root-mediatek' / nomad.BACKUP_KEEP_PATH
        staged.parent.mkdir(parents=True)
        staged.write_text('/' + nomad.BACKUP_DIRECTORY + '/\n')
        staged.chmod(0o644)
        self.apk = source / 'staging_dir/host/bin/apk'
        self.apk.write_text('#!/bin/sh\nexit 0\n')
        self.apk.chmod(0o755)
        fwtool = source / 'staging_dir/host/bin/fwtool'
        fwtool.write_text('#!/bin/sh\nprintf \'{"supported_devices":["glinet,gl-x3000"]}\\n\' > "$2"\n')
        fwtool.chmod(0o755)
        compiler = source / 'staging_dir/toolchain-test/bin/test-gcc'
        compiler.write_text('#!/bin/sh\necho "fixture GCC"\n')
        compiler.chmod(0o755)
        (self.work / 'build-completed.json').write_text(json.dumps({'mode': 'image'}))
        return source

    def test_export_records_abi_and_checksums_and_excludes_private_keys(self):
        self.completed_fixture()
        output = self.root / 'output'
        nomad.export(self.work, output)
        manifest = json.loads((output / 'build-manifest.json').read_text())
        self.assertEqual(manifest['kernel_abi'], 'abi-fixture')
        self.assertFalse(manifest['hardware_tested'])
        self.assertEqual((output / 'public-key.pem').read_text(), 'public-key.pem')
        self.assertFalse(list(output.rglob('private-key.pem')))
        self.assertFalse(list(output.rglob('key-build')))
        for line in (output / 'SHA256SUMS').read_text().splitlines():
            digest, filename = line.split('  ', 1)
            self.assertEqual(nomad.sha(output / filename), digest)

    def test_bad_package_signature_prevents_export(self):
        self.completed_fixture()
        self.apk.write_text('#!/bin/sh\nexit 1\n')
        with self.assertRaises(subprocess.CalledProcessError):
            nomad.export(self.work, self.root / 'output')
        self.assertFalse((self.root / 'output').exists())

    def test_wrong_device_metadata_prevents_export(self):
        source = self.completed_fixture()
        fwtool = source / 'staging_dir/host/bin/fwtool'
        fwtool.write_text('#!/bin/sh\nprintf \'{"supported_devices":["other-device"]}\\n\' > "$2"\n')
        with self.assertRaisesRegex(ValueError, 'does not support GL-X3000'):
            nomad.export(self.work, self.root / 'output')
        self.assertFalse((self.root / 'output').exists())

    def test_private_backup_in_staged_rootfs_prevents_export(self):
        source = self.completed_fixture()
        private = source / 'build_dir/target-test/root-mediatek' / nomad.BACKUP_DIRECTORY
        private.mkdir(parents=True)
        (private / 'config.tar.gz').write_bytes(b'private fixture')
        with self.assertRaisesRegex(ValueError, 'must never be embedded'):
            nomad.export(self.work, self.root / 'output')
        self.assertFalse((self.root / 'output').exists())

    def test_missing_keep_rule_prevents_build_validation(self):
        nomad.prepare(self.work)
        (self.work / 'openwrt/files' / nomad.BACKUP_KEEP_PATH).unlink()
        with self.assertRaisesRegex(ValueError, 'backup keep rule'):
            nomad.prepared(self.work)

    def test_pinned_package_source_is_materialized(self):
        native = self.root / 'native'
        (native / 'mwan3').mkdir(parents=True)
        (native / 'mwan3/Makefile').write_text('native fixture\n')
        self.git('init', '-q', native)
        self.git('-C', native, 'config', 'user.name', 'Fixture')
        self.git('-C', native, 'config', 'user.email', 'fixture@example.invalid')
        self.git('-C', native, 'add', '.')
        self.git('-C', native, 'commit', '-qm', 'native source fixture')
        lockfile = self.recipe / 'sources.lock.json'
        data = json.loads(lockfile.read_text())
        data['package_sources'] = {'native': {'url': str(native),
            'commit': self.git('-C', native, 'rev-parse', 'HEAD'),
            'packages': {'mwan3': 'mwan3-nft'}}}
        lockfile.write_text(json.dumps(data))
        nomad.prepare(self.work)
        self.assertEqual((self.work / 'openwrt/package/nomad/mwan3-nft/Makefile').read_text(),
                         'native fixture\n')


class HealthTests(unittest.TestCase):
    def test_health_checks_surface_cellular_failure(self):
        script = SCRIPT.parent / 'healthcheck.sh'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            commands = {
                'ubus': '#!/bin/sh\necho "{}"\n',
                'jsonfilter': '#!/bin/sh\ncat >/dev/null\nexit 0\n',
                'uci': '#!/bin/sh\nexit 1\n',
                'mmcli': '#!/bin/sh\nexit 1\n',
                'mwan3': '#!/bin/sh\necho "interface wwan is offline"\n'}
            for name, content in commands.items():
                path = root / name
                path.write_text(content)
                path.chmod(0o755)
            import os
            env = dict(os.environ, PATH=f'{root}:/usr/bin:/bin')
            result = subprocess.run(['sh', script], text=True, capture_output=True, env=env)
            self.assertEqual(result.returncode, 1)
            self.assertIn('FAIL cellular-data', result.stdout)
            self.assertIn('FAIL mwan3-tracking', result.stdout)


class SigningTests(unittest.TestCase):
    def test_each_package_is_signed_and_verified_in_separate_invocations(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            packages = source / 'bin/packages/test'
            packages.mkdir(parents=True)
            first, second = packages / 'a.apk', packages / 'b.apk'
            first.write_bytes(b'a')
            second.write_bytes(b'b')
            (packages / 'duplicate.apk').symlink_to(first)
            with patch.object(nomad, 'run') as run:
                nomad.sign_packages(source)
            calls = [call.args for call in run.call_args_list]
            self.assertEqual([call[1] for call in calls], ['adbsign', 'verify'] * 2)
            self.assertEqual([call[-1] for call in calls], [first, first, second, second])
            self.assertTrue(all('--sign' in call for call in calls if call[1] == 'adbsign'))
            with patch.object(nomad, 'run', side_effect=subprocess.CalledProcessError(1, 'apk')):
                with self.assertRaises(subprocess.CalledProcessError):
                    nomad.sign_packages(source)


class DiagnosticsBuildTests(unittest.TestCase):
    def test_diagnostics_builds_all_five_recipes_without_kernel_compilation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            work = root / 'work'
            source = work / 'openwrt'
            source.mkdir(parents=True)
            (source / '.config').write_text('CONFIG_EXAMPLE=y\n')
            signing = root / 'signing'
            signing.mkdir()
            for name in ('private-key.pem', 'public-key.pem', 'key-build', 'key-build.pub'):
                (signing / name).write_text('fixture')
            (source / 'bin/packages/test').mkdir(parents=True)
            (source / 'bin/packages/test/tool.apk').write_bytes(b'fixture apk')
            with patch.object(nomad, 'prepared'), patch.object(nomad, 'run', return_value='public') as run:
                nomad.build(work, signing, 2, 'diagnostics')
            targets = [call.args[2] for call in run.call_args_list
                       if call.args[0] == 'make' and len(call.args) > 2]
            for target in nomad.DIAGNOSTIC_TARGETS:
                self.assertIn(target, targets)
            sign_call = next(i for i, call in enumerate(run.call_args_list) if len(call.args) > 1 and call.args[1] == 'adbsign')
            index_call = next(i for i, call in enumerate(run.call_args_list) if call.args[0] == 'make' and call.args[2] == 'package/index')
            self.assertLess(sign_call, index_call)
            self.assertNotIn('target/linux/compile', targets)
            self.assertNotIn('package/kernel/linux/compile', targets)
            self.assertEqual(json.loads((work / 'build-completed.json').read_text())['mode'], 'diagnostics')


if __name__ == '__main__':
    unittest.main()
