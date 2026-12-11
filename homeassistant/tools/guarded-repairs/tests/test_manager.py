"""Offline safety contract for the generic, version-checked repair manager.

All installations and values are disposable synthetic fixtures. These tests do
not invoke a service, connect to a device, or run a package manager.
"""

from copy import deepcopy
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


MANAGER_PATH = Path(__file__).resolve().parents[1] / "manager.py"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_manager():
    if not MANAGER_PATH.is_file():
        raise AssertionError("The guarded repair manager has not been implemented")
    spec = importlib.util.spec_from_file_location("guarded_repair_manager_test", MANAGER_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class ManagerSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="generic-repair-test-")
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.config = self.work / "config"
        self.python = self.work / "python"
        self.config.mkdir()
        self.python.mkdir()
        self.roots = {"config": self.config, "python": self.python}
        self.state = self.work / "private-state"
        self.first = self.config / "custom_components" / "sample" / "source.py"
        self.second = self.python / "sample" / "driver.py"
        self.first.parent.mkdir(parents=True)
        self.second.parent.mkdir(parents=True)
        self.before = [b"POLL_SECONDS = 30\n", b"READY = False\n"]
        self.after = [b"POLL_SECONDS = 10\n", b"READY = True\n"]
        self.first.write_bytes(self.before[0])
        self.second.write_bytes(self.before[1])
        version = self.first.parent / "manifest.json"
        version.write_text(json.dumps({"version": "1.0"}), encoding="utf-8")
        self.metadata = self.python / "sample-1.0.dist-info" / "METADATA"
        self.metadata.parent.mkdir()
        self.metadata.write_text("Metadata-Version: 2.1\nName: sample\nVersion: 1.0\n", encoding="utf-8")
        self.manifest = {
            "schema": 1,
            "id": "sample-poll-and-cleanup",
            "probes": [
                {"root": "config", "path": "custom_components/sample/manifest.json",
                 "kind": "json", "key": ["version"], "equals": "1.0"},
                {"root": "python", "path": "sample-1.0.dist-info/METADATA",
                 "kind": "metadata", "field": "Version", "equals": "1.0"},
            ],
            "files": [
                {"root": "config", "path": "custom_components/sample/source.py",
                 "before_sha256": sha(self.before[0]), "after_sha256": sha(self.after[0]),
                 "edits": [{"old": "POLL_SECONDS = 30", "new": "POLL_SECONDS = 10", "count": 1}]},
                {"root": "python", "path": "sample/driver.py",
                 "before_sha256": sha(self.before[1]), "after_sha256": sha(self.after[1]),
                 "edits": [{"old": "READY = False", "new": "READY = True", "count": 1}]},
            ],
        }

    def assert_original(self):
        self.assertEqual(self.first.read_bytes(), self.before[0])
        self.assertEqual(self.second.read_bytes(), self.before[1])

    def assert_patched(self):
        self.assertEqual(self.first.read_bytes(), self.after[0])
        self.assertEqual(self.second.read_bytes(), self.after[1])

    def apply(self, module=None):
        module = module or load_manager()
        return module.apply(self.manifest, self.roots, self.state)

    def test_check_recognizes_original_without_writing(self):
        manager = load_manager()
        before = {p.relative_to(self.work): p.read_bytes() for p in self.work.rglob("*") if p.is_file()}
        plan = manager.inspect(self.manifest, self.roots)
        self.assertEqual(plan["status"], "original")
        self.assertEqual([f["status"] for f in plan["files"]], ["original", "original"])
        after = {p.relative_to(self.work): p.read_bytes() for p in self.work.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        self.assertFalse(self.state.exists())

    def test_apply_retains_exact_preimages_and_receipt(self):
        result = self.apply()
        self.assertEqual(result["status"], "applied")
        self.assert_patched()
        transaction = Path(result["transaction"])
        self.assertTrue(transaction.is_relative_to(self.state))
        self.assertTrue((transaction / "transaction.json").is_file())
        retained = [p.read_bytes() for p in transaction.rglob("*") if p.is_file()]
        for original in self.before:
            self.assertIn(original, retained, "Exact original bytes are needed for rollback")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(transaction.stat().st_mode), 0o700)
            self.assertTrue(all(stat.S_IMODE(p.stat().st_mode) == 0o600
                                for p in transaction.rglob("*") if p.is_file()))

    def test_already_patched_apply_is_idempotent_without_state_writes(self):
        manager = load_manager()
        self.first.write_bytes(self.after[0])
        self.second.write_bytes(self.after[1])
        self.assertEqual(manager.inspect(self.manifest, self.roots)["status"], "patched")
        result = manager.apply(self.manifest, self.roots, self.state)
        self.assertEqual(result, {"status": "already_patched", "transaction": None})
        self.assertFalse(self.state.exists())
        self.assert_patched()

    def test_mixed_installation_repairs_only_remaining_original(self):
        manager = load_manager()
        self.first.write_bytes(self.after[0])
        self.assertEqual(manager.inspect(self.manifest, self.roots)["status"], "mixed")
        with patch.object(manager, "_replace_file", wraps=manager._replace_file) as replace:
            result = manager.apply(self.manifest, self.roots, self.state)
        target_calls = [Path(call.args[0]) for call in replace.call_args_list
                        if Path(call.args[0]) in (self.first, self.second)]
        self.assertNotIn(self.first, target_calls)
        self.assertIn(self.second, target_calls)
        self.assert_patched()
        manager.rollback(Path(result["transaction"]), self.roots)
        self.assertEqual(self.first.read_bytes(), self.after[0], "Rollback must not undo an earlier installation")
        self.assertEqual(self.second.read_bytes(), self.before[1])

    def test_unknown_source_refuses_entire_bundle_before_any_write(self):
        manager = load_manager()
        self.second.write_bytes(b"unfamiliar upstream change\n")
        self.assertEqual(manager.inspect(self.manifest, self.roots)["status"], "unsupported")
        with self.assertRaises(manager.RepairError):
            manager.apply(self.manifest, self.roots, self.state)
        self.assertEqual(self.first.read_bytes(), self.before[0])
        self.assertEqual(self.second.read_bytes(), b"unfamiliar upstream change\n")
        self.assertFalse(self.state.exists())

    def test_unknown_json_version_refuses_even_matching_source(self):
        manager = load_manager()
        (self.first.parent / "manifest.json").write_text('{"version":"2.0"}', encoding="utf-8")
        self.assertEqual(manager.inspect(self.manifest, self.roots)["status"], "unsupported")
        with self.assertRaises(manager.RepairError):
            self.apply(manager)
        self.assert_original()
        self.assertFalse(self.state.exists())

    def test_unknown_distribution_version_refuses(self):
        manager = load_manager()
        self.metadata.write_text("Name: sample\nVersion: 2.0\n", encoding="utf-8")
        self.assertEqual(manager.inspect(self.manifest, self.roots)["status"], "unsupported")
        with self.assertRaises(manager.RepairError):
            self.apply(manager)
        self.assert_original()

    def test_missing_version_evidence_refuses(self):
        manager = load_manager()
        self.metadata.unlink()
        self.assertEqual(manager.inspect(self.manifest, self.roots)["status"], "unsupported")
        with self.assertRaises(manager.RepairError):
            self.apply(manager)
        self.assert_original()

    def test_unexpected_edit_count_never_writes(self):
        manager = load_manager()
        self.manifest["files"][0]["edits"][0]["count"] = 2
        with self.assertRaises(manager.RepairError):
            self.apply(manager)
        self.assert_original()
        self.assertFalse(self.state.exists())

    def test_incorrect_claimed_output_hash_never_writes(self):
        manager = load_manager()
        self.manifest["files"][0]["after_sha256"] = sha(b"a different result\n")
        with self.assertRaises(manager.RepairError):
            self.apply(manager)
        self.assert_original()
        self.assertFalse(self.state.exists())

    def test_duplicate_targets_are_invalid(self):
        manager = load_manager()
        self.manifest["files"].append(deepcopy(self.manifest["files"][0]))
        with self.assertRaises(manager.RepairError):
            manager.inspect(self.manifest, self.roots)
        self.assert_original()

    def test_different_aliases_cannot_hide_duplicate_physical_target(self):
        manager = load_manager()
        self.roots["same_config"] = self.config
        duplicate = deepcopy(self.manifest["files"][0])
        duplicate["root"] = "same_config"
        self.manifest["files"].append(duplicate)
        with self.assertRaises(manager.RepairError):
            manager.inspect(self.manifest, self.roots)
        self.assert_original()

    def test_file_path_escape_and_absolute_paths_are_invalid(self):
        manager = load_manager()
        for path in ("../escape.py", "/tmp/escape.py", "C:/escape.py", "custom_components/../../escape.py", "sample\\..\\escape.py"):
            with self.subTest(path=path):
                manifest = deepcopy(self.manifest)
                manifest["files"][0]["path"] = path
                with self.assertRaises(manager.RepairError):
                    manager.inspect(manifest, self.roots)
        self.assert_original()

    def test_probe_path_escape_is_invalid(self):
        manager = load_manager()
        self.manifest["probes"][0]["path"] = "../version.json"
        with self.assertRaises(manager.RepairError):
            manager.inspect(self.manifest, self.roots)
        self.assert_original()

    def test_unknown_root_alias_is_invalid(self):
        manager = load_manager()
        self.manifest["files"][0]["root"] = "unconfigured"
        with self.assertRaises(manager.RepairError):
            manager.inspect(self.manifest, self.roots)

    def test_malformed_target_aliases_raise_controlled_errors(self):
        manager = load_manager()
        for alias in (None, [], {}, 7):
            with self.subTest(alias=alias):
                manifest = deepcopy(self.manifest)
                manifest["files"][0]["root"] = alias
                with self.assertRaises(manager.RepairError):
                    manager.inspect(manifest, self.roots)
        self.assert_original()

    def test_malformed_and_empty_root_directories_are_invalid(self):
        manager = load_manager()
        for value in (None, [], {}, ""):
            with self.subTest(value=value):
                roots = {**self.roots, "config": value}
                with self.assertRaises(manager.RepairError):
                    manager.inspect(self.manifest, roots)
        self.assert_original()

    def test_colon_and_alternate_stream_paths_are_invalid(self):
        manager = load_manager()
        for value in ("sample.py:stream", "nested:stream/source.py", "sample.py::$DATA"):
            with self.subTest(path=value):
                manifest = deepcopy(self.manifest)
                manifest["files"][0]["path"] = value
                with self.assertRaises(manager.RepairError):
                    manager.inspect(manifest, self.roots)
        self.assert_original()

    def test_invalid_unicode_edit_raises_a_controlled_error(self):
        manager = load_manager()
        self.manifest["files"][0]["edits"][0]["new"] = "invalid surrogate: \ud800"
        with self.assertRaises(manager.RepairError):
            self.apply(manager)
        self.assert_original()
        self.assertFalse(self.state.exists())

    def test_malformed_manifest_is_invalid(self):
        manager = load_manager()
        for manifest in (None, {}, {**self.manifest, "schema": 2}, {**self.manifest, "files": []},
                         {**self.manifest, "id": "../escape"}):
            with self.subTest(manifest=manifest):
                with self.assertRaises(manager.RepairError):
                    manager.inspect(manifest, self.roots)
        self.assert_original()

    def test_symlink_target_is_rejected(self):
        manager = load_manager()
        original = self.first.read_bytes()
        other = self.work / "outside.py"
        other.write_bytes(original)
        self.first.unlink()
        try:
            self.first.symlink_to(other)
        except OSError:
            self.first.write_bytes(original)
            self.skipTest("This host cannot create unprivileged symlinks")
        with self.assertRaises(manager.RepairError):
            manager.inspect(self.manifest, self.roots)
        self.assertEqual(other.read_bytes(), original)

    def test_symlink_ancestor_is_rejected(self):
        manager = load_manager()
        outside = self.work / "outside-directory"
        outside.mkdir()
        (outside / "source.py").write_bytes(self.before[0])
        (outside / "manifest.json").write_text('{"version":"1.0"}', encoding="utf-8")
        link = self.config / "linked"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("This host cannot create unprivileged symlinks")
        self.manifest["files"][0]["path"] = "linked/source.py"
        with self.assertRaises(manager.RepairError):
            manager.inspect(self.manifest, self.roots)
        self.assertEqual((outside / "source.py").read_bytes(), self.before[0])

    def test_mid_bundle_failure_restores_previously_changed_files(self):
        manager = load_manager()
        original_replace = manager._replace_file
        failed = False

        def fail_second(path, data, *args, **kwargs):
            nonlocal failed
            if Path(path) == self.second and not failed:
                failed = True
                raise OSError("synthetic replacement failure")
            return original_replace(path, data, *args, **kwargs)

        with patch.object(manager, "_replace_file", side_effect=fail_second):
            with self.assertRaises(manager.RepairError):
                self.apply(manager)
        self.assertTrue(failed, "The fixture must fail after the first successful replacement")
        self.assert_original()
        self.assertTrue(self.state.exists(), "A failed transaction must retain recovery evidence")

    def test_compensation_never_overwrites_an_intervening_edit(self):
        manager = load_manager()
        original_replace = manager._replace_file
        intervening = b"changed independently while transaction was in progress\n"
        failed = False

        def fail_after_external_edit(path, data, *args, **kwargs):
            nonlocal failed
            if Path(path) == self.second and not failed:
                failed = True
                self.first.write_bytes(intervening)
                raise OSError("synthetic failure with concurrent source change")
            return original_replace(path, data, *args, **kwargs)

        with patch.object(manager, "_replace_file", side_effect=fail_after_external_edit):
            with self.assertRaises(manager.RepairError):
                self.apply(manager)
        self.assertEqual(self.first.read_bytes(), intervening)
        self.assertEqual(self.second.read_bytes(), self.before[1])

    def test_failure_after_replace_still_restores_every_changed_target(self):
        manager = load_manager()
        original_replace = manager._replace_file
        failed = False

        def fail_after_commit(path, data, *args, **kwargs):
            nonlocal failed
            result = original_replace(path, data, *args, **kwargs)
            if Path(path) == self.second and not failed:
                failed = True
                # A durability/metadata failure can occur after atomic rename.
                raise OSError("synthetic failure after replacement committed")
            return result

        with patch.object(manager, "_replace_file", side_effect=fail_after_commit):
            with self.assertRaises(manager.RepairError):
                self.apply(manager)
        self.assertTrue(failed)
        self.assert_original()

    def test_transaction_and_new_parent_directories_are_synced_before_targets(self):
        manager = load_manager()
        self.state = self.work / "new-parent" / "nested" / "state"
        synced = []
        original_sync = manager._sync_directory
        original_replace = manager._replace_file

        def sync(path):
            synced.append(Path(path))
            return original_sync(path)

        def replace(path, data, *args, **kwargs):
            if Path(path) in (self.first, self.second):
                for required in (self.work, self.work / "new-parent", self.state.parent, self.state):
                    self.assertIn(required, synced, "Persist new directory links before mutating source")
                transactions = [p for p in self.state.iterdir() if p.is_dir()]
                self.assertEqual(len(transactions), 1)
                self.assertIn(transactions[0], synced)
                self.assertTrue((transactions[0] / "transaction.json").is_file())
                preimages = [p.read_bytes() for p in transactions[0].rglob("*") if p.is_file()]
                for original in self.before:
                    self.assertIn(original, preimages, "All preimages must exist before the first target changes")
            return original_replace(path, data, *args, **kwargs)

        with patch.object(manager, "_sync_directory", side_effect=sync), \
                patch.object(manager, "_replace_file", side_effect=replace):
            self.apply(manager)
        self.assert_patched()

    def test_shared_state_lock_prevents_competing_apply(self):
        manager = load_manager()
        with manager._state_lock(self.state):
            # Read-only inspection does not contend for an operation lock.
            self.assertEqual(manager.inspect(self.manifest, self.roots)["status"], "original")
            with self.assertRaises(manager.RepairError):
                self.apply(manager)
            self.assert_original()
        self.apply(manager)
        self.assert_patched()

    def test_shared_state_lock_prevents_competing_rollback(self):
        manager = load_manager()
        transaction = Path(self.apply(manager)["transaction"])
        with manager._state_lock(self.state):
            with self.assertRaises(manager.RepairError):
                manager.rollback(transaction, self.roots)
            self.assert_patched()
        manager.rollback(transaction, self.roots)
        self.assert_original()

    def test_explicit_rollback_restores_exact_bytes_and_is_idempotent(self):
        manager = load_manager()
        transaction = Path(self.apply(manager)["transaction"])
        self.assert_patched()
        self.assertEqual(manager.rollback(transaction, self.roots)["status"], "rolled_back")
        self.assert_original()
        self.assertEqual(manager.rollback(transaction, self.roots)["status"], "already_rolled_back")
        self.assert_original()

    def test_rollback_drift_refuses_all_restores(self):
        manager = load_manager()
        transaction = Path(self.apply(manager)["transaction"])
        self.second.write_bytes(b"newer library installed after repair\n")
        with self.assertRaises(manager.RepairError):
            manager.rollback(transaction, self.roots)
        self.assertEqual(self.first.read_bytes(), self.after[0], "Rollback must preflight every target before restoring any")
        self.assertEqual(self.second.read_bytes(), b"newer library installed after repair\n")

    def test_corrupted_backup_refuses_all_restores(self):
        manager = load_manager()
        transaction = Path(self.apply(manager)["transaction"])
        backups = [p for p in transaction.rglob("*") if p.is_file() and p.read_bytes() == self.before[1]]
        self.assertEqual(len(backups), 1)
        backups[0].write_bytes(b"corrupted recovery data\n")
        with self.assertRaises(manager.RepairError):
            manager.rollback(transaction, self.roots)
        self.assert_patched()

    def test_rollback_refuses_changed_distribution_version(self):
        manager = load_manager()
        transaction = Path(self.apply(manager)["transaction"])
        self.metadata.write_text("Name: sample\nVersion: 2.0\n", encoding="utf-8")
        with self.assertRaises(manager.RepairError):
            manager.rollback(transaction, self.roots)
        self.assert_patched()

    def test_rollback_refuses_changed_integration_version(self):
        manager = load_manager()
        transaction = Path(self.apply(manager)["transaction"])
        (self.first.parent / "manifest.json").write_text('{"version":"2.0"}', encoding="utf-8")
        with self.assertRaises(manager.RepairError):
            manager.rollback(transaction, self.roots)
        self.assert_patched()

    def test_cli_defaults_to_read_only_check(self):
        manager = load_manager()
        manifest_path = self.work / "manifest.json"
        manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        output = io.StringIO()
        with redirect_stdout(output):
            result = manager.main(["--manifest", str(manifest_path),
                                   "--root", "config=" + str(self.config),
                                   "--root", "python=" + str(self.python)])
        self.assertEqual(result, 1)
        self.assertEqual(json.loads(output.getvalue())["status"], "original")
        self.assert_original()
        self.assertFalse(self.state.exists())

    def test_cli_rejects_duplicate_root_aliases(self):
        manager = load_manager()
        manifest_path = self.work / "manifest.json"
        manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        errors = io.StringIO()
        with redirect_stderr(errors):
            result = manager.main(["--manifest", str(manifest_path),
                                   "--root", "config=" + str(self.config),
                                   "--root", "config=" + str(self.config),
                                   "--root", "python=" + str(self.python)])
        self.assertEqual(result, 3)
        self.assertEqual(json.loads(errors.getvalue())["status"], "error")
        self.assert_original()
        self.assertFalse(self.state.exists())

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO safety is verified on POSIX")
    def test_fifo_target_is_rejected_without_blocking(self):
        self.first.unlink()
        os.mkfifo(self.first)
        manifest_path = self.work / "manifest.json"
        manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        # The child is bounded so a regression cannot hang the whole suite.
        result = subprocess.run([sys.executable, "-B", str(MANAGER_PATH), "check",
                                 "--manifest", str(manifest_path),
                                 "--root", "config=" + str(self.config),
                                 "--root", "python=" + str(self.python)],
                                capture_output=True, text=True, timeout=3)
        self.assertEqual(result.returncode, 3)
        self.assertEqual(json.loads(result.stderr)["status"], "error")
        self.assertEqual(self.second.read_bytes(), self.before[1])

    @unittest.skipIf(os.name == "nt", "POSIX mode preservation is verified on Linux")
    def test_target_file_mode_is_preserved(self):
        manager = load_manager()
        self.first.chmod(0o640)
        self.second.chmod(0o600)
        transaction = Path(self.apply(manager)["transaction"])
        self.assertEqual(stat.S_IMODE(self.first.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(self.second.stat().st_mode), 0o600)
        manager.rollback(transaction, self.roots)
        self.assertEqual(stat.S_IMODE(self.first.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(self.second.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
