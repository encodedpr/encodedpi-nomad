#!/usr/bin/env python3
"""Apply reviewed, exact-source repairs without network or service operations.

All target roots and the private transaction directory are supplied by the
operator. Manifests contain version probes and literal edits, never commands.
Use a single coordinator and stop the affected application before replacing
imported source; this utility does not reload Python modules or restart services.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from email.parser import Parser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
import sys
import uuid


RECEIPT_NAME = "transaction.json"
_ALIAS = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}\Z")
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\Z")
_DIGEST = re.compile(r"[a-fA-F0-9]{64}\Z")


class RepairError(Exception):
    """A refused or incomplete repair; retained transaction data is not pruned."""

    def __init__(self, message: str, *, exit_code: int = 3):
        super().__init__(message)
        self.exit_code = exit_code


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _no_links(path: Path) -> None:
    """Reject existing symlinks and Windows junctions, including ancestors."""
    for part in reversed((path, *path.parents)):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise RepairError("Symbolic links and junctions are not repair targets")


def _absolute(path: Path | str) -> Path:
    value = Path(path).absolute()
    if ".." in value.parts:
        raise RepairError("Parent traversal is not allowed in supplied directories")
    _no_links(value)
    return value


def _roots(values: dict) -> dict[str, Path]:
    if not isinstance(values, dict) or not values:
        raise RepairError("At least one explicit target root is required")
    result = {}
    for alias, path in values.items():
        if not isinstance(alias, str) or not _ALIAS.fullmatch(alias):
            raise RepairError("Invalid target root alias")
        try:
            if isinstance(path, str) and not path:
                raise RepairError("Target roots must not be empty")
            root = _absolute(path)
        except (TypeError, ValueError) as exc:
            raise RepairError("Invalid target root directory") from exc
        if root == Path(root.anchor) or not root.is_dir():
            raise RepairError("Target roots must be existing, non-root directories")
        result[alias] = root
    return result


def _relative(value: str) -> PurePosixPath:
    if (not isinstance(value, str) or not value or "\\" in value or ":" in value
            or "\0" in value or PureWindowsPath(value).drive):
        raise RepairError("Manifest paths must be relative POSIX paths")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in value.split("/")):
        raise RepairError("Absolute paths and traversal are not allowed")
    return path


def _target(roots: dict[str, Path], alias: str, relative: str) -> Path:
    if not isinstance(alias, str) or alias not in roots:
        raise RepairError("Manifest refers to an unconfigured target root")
    path = roots[alias].joinpath(*_relative(relative).parts)
    _no_links(path)
    if not path.is_relative_to(roots[alias]):
        raise RepairError("Target escapes its configured root")
    return path


def _read(path: Path) -> bytes:
    _no_links(path)
    if not stat.S_ISREG(path.lstat().st_mode):
        raise RepairError("Repair inputs must be regular files")
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise RepairError("Repair inputs must be regular files")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            return stream.read()
    finally:
        os.close(fd)


def _keys(value: dict, required: set[str], optional: set[str] | None = None) -> None:
    if not isinstance(value, dict) or not required.issubset(value):
        raise RepairError("Malformed repair manifest or transaction")
    if set(value) - required - (optional or set()):
        raise RepairError("Unknown manifest fields are not executable extensions")


def _digest(value: str) -> str:
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise RepairError("A complete SHA-256 digest is required")
    return value.lower()


def _validate(manifest: dict, roots: dict[str, Path]) -> None:
    _keys(manifest, {"schema", "id", "probes", "files"}, {"description"})
    if type(manifest["schema"]) is not int or manifest["schema"] != 1:
        raise RepairError("Unsupported repair manifest schema")
    if not isinstance(manifest["id"], str) or not _IDENTIFIER.fullmatch(manifest["id"]):
        raise RepairError("Invalid repair identifier")
    if "description" in manifest and not isinstance(manifest["description"], str):
        raise RepairError("Manifest description must be text")
    if not isinstance(manifest["probes"], list) or not isinstance(manifest["files"], list) or not manifest["files"]:
        raise RepairError("A repair requires a file list and a probe list")
    targets = set()
    for item in manifest["files"]:
        _keys(item, {"root", "path", "before_sha256", "after_sha256", "edits"})
        path = _target(roots, item["root"], item["path"])
        canonical = os.path.normcase(str(path))
        if canonical in targets:
            raise RepairError("Duplicate physical repair target")
        targets.add(canonical)
        if _digest(item["before_sha256"]) == _digest(item["after_sha256"]):
            raise RepairError("A repair must change its input digest")
        if not isinstance(item["edits"], list) or not item["edits"]:
            raise RepairError("Each repair file needs literal edits")
        for edit in item["edits"]:
            _keys(edit, {"old", "new"}, {"count"})
            if (not isinstance(edit["old"], str) or not edit["old"]
                    or not isinstance(edit["new"], str) or edit["old"] == edit["new"]
                    or type(edit.get("count", 1)) is not int or edit.get("count", 1) < 1):
                raise RepairError("Invalid literal edit or expected occurrence count")
    for probe in manifest["probes"]:
        _validate_probe(probe, roots)


def _validate_probe(probe: dict, roots: dict[str, Path]) -> None:
    if not isinstance(probe, dict):
        raise RepairError("Malformed version probe")
    kind = probe.get("kind")
    if kind == "json":
        _keys(probe, {"root", "path", "kind", "key", "equals"})
        if not isinstance(probe["key"], list) or not probe["key"] or not all(isinstance(k, str) and k for k in probe["key"]):
            raise RepairError("JSON probes require an explicit key path")
    elif kind == "metadata":
        _keys(probe, {"root", "path", "kind", "field", "equals"})
        if not isinstance(probe["field"], str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", probe["field"]):
            raise RepairError("Invalid package metadata field")
    else:
        raise RepairError("Unknown version probe kind")
    if not isinstance(probe["equals"], str):
        raise RepairError("Version probe values must be explicit strings")
    _target(roots, probe["root"], probe["path"])


def _probe(probe: dict, roots: dict[str, Path]) -> bool:
    path = _target(roots, probe["root"], probe["path"])
    try:
        text = _read(path).decode("utf-8")
        if probe["kind"] == "json":
            value = json.loads(text)
            for key in probe["key"]:
                value = value[key]
        else:
            message = Parser().parsestr(text)
            values = message.get_all(probe["field"], [])
            if len(values) != 1:
                return False
            value = values[0]
        return value == probe["equals"]
    except (OSError, UnicodeError, ValueError, KeyError, TypeError):
        return False


def _edited(data: bytes, item: dict) -> bytes:
    try:
        text = data.decode("utf-8")
    except UnicodeError as exc:
        raise RepairError("Literal repairs require UTF-8 source") from exc
    for edit in item["edits"]:
        count = edit.get("count", 1)
        if text.count(edit["old"]) != count:
            raise RepairError("Literal edit occurrence count does not match reviewed source")
        text = text.replace(edit["old"], edit["new"])
    try:
        result = text.encode("utf-8")
    except UnicodeError as exc:
        raise RepairError("Literal edits must produce valid UTF-8 source") from exc
    if _sha(result) != _digest(item["after_sha256"]):
        raise RepairError("Computed output does not match the reviewed SHA-256")
    return result


def _plan(manifest: dict, values: dict) -> tuple[dict, dict[str, Path], list[dict]]:
    roots = _roots(values)
    _validate(manifest, roots)
    supported = all(_probe(probe, roots) for probe in manifest["probes"])
    rows = []
    work = []
    for item in manifest["files"]:
        path = _target(roots, item["root"], item["path"])
        try:
            data = _read(path)
        except FileNotFoundError:
            status = "unsupported"
        else:
            digest = _sha(data)
            if digest == _digest(item["after_sha256"]):
                status = "patched"
            elif digest == _digest(item["before_sha256"]):
                status = "original"
                result = _edited(data, item)
                info = path.stat()
                work.append({"item": item, "path": path, "before": data, "after": result,
                             "metadata": {"mode": stat.S_IMODE(info.st_mode), "uid": info.st_uid, "gid": info.st_gid}})
            else:
                status = "unsupported"
        rows.append({"root": item["root"], "path": item["path"], "status": status})
    statuses = {row["status"] for row in rows}
    status = "unsupported" if not supported or "unsupported" in statuses else (next(iter(statuses)) if len(statuses) == 1 else "mixed")
    return {"status": status, "files": rows, "versions_supported": supported}, roots, work


def inspect(manifest: dict, roots: dict) -> dict:
    """Read and validate a whole repair bundle without creating state files."""
    try:
        return _plan(manifest, roots)[0]
    except OSError as exc:
        raise RepairError("Unable to inspect a configured repair target") from exc


def _sync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _mkdir_private(path: Path) -> None:
    """Create each missing private directory and durably link it to its parent."""
    path = _absolute(path)
    missing = []
    current = path
    while not current.exists():
        missing.append(current)
        current = current.parent
    if not current.is_dir():
        raise RepairError("State parent is not a directory")
    for directory in reversed(missing):
        _no_links(directory)
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            _no_links(directory)
            if not directory.is_dir():
                raise RepairError("State path is not a directory")
        else:
            os.chmod(directory, 0o700)
            _sync_directory(directory)
            _sync_directory(directory.parent)
    _no_links(path)
    if not path.is_dir():
        raise RepairError("State path is not a directory")


@contextmanager
def _state_lock(state_dir: Path | str):
    """Fail fast if another apply/rollback uses the same private state directory.

    Every operator sharing targets must use the same state directory. This lock
    does not isolate independent package updaters or a second state directory.
    The empty lock file is retained to avoid unlink/reopen races.
    """
    state = _absolute(state_dir)
    if state == Path(state.anchor):
        raise RepairError("State directory must not be a filesystem root")
    _mkdir_private(state)
    path = state / ".manager.lock"
    _no_links(path)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o600)
    locked = False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise RepairError("State lock must be a regular file")
        if os.name == "nt":
            import msvcrt
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
                os.fsync(fd)
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RepairError("Another operation holds the repair state lock") from exc
        else:
            import fcntl
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RepairError("Another operation holds the repair state lock") from exc
        locked = True
        os.chmod(path, 0o600)
        os.fsync(fd)
        _sync_directory(state)
        yield state
    finally:
        if locked:
            if os.name == "nt":
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _replace_file(path: Path, data: bytes, metadata: dict | None = None) -> None:
    """Atomically replace one checked regular file, preserving its ownership/mode."""
    _no_links(path)
    if metadata is None:
        info = path.stat()
        metadata = {"mode": stat.S_IMODE(info.st_mode), "uid": info.st_uid, "gid": info.st_gid}
    temporary = path.with_name(path.name + ".guarded-repair-" + uuid.uuid4().hex + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        if hasattr(os, "chown"):
            os.chown(temporary, metadata["uid"], metadata["gid"])
        os.chmod(temporary, metadata["mode"])
        _no_links(path)
        os.replace(temporary, path)
        _sync_directory(path.parent)
    finally:
        if temporary.exists():
            temporary.unlink()


def _private_write(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as output:
        if hasattr(os, "fchmod"):
            os.fchmod(output.fileno(), 0o600)
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def _save_receipt(transaction: Path, receipt: dict) -> None:
    _no_links(transaction)
    path = transaction / RECEIPT_NAME
    data = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("utf-8")
    temporary = transaction / (".receipt-" + uuid.uuid4().hex + ".tmp")
    try:
        _private_write(temporary, data)
        _no_links(path)
        os.replace(temporary, path)
        _sync_directory(transaction)
    finally:
        if temporary.exists():
            temporary.unlink()


def _current(path: Path, expected: str) -> None:
    if _sha(_read(path)) != expected:
        raise RepairError("Target changed after preflight; refusing to overwrite it")


def _compensate(attempted: list[dict], receipt: dict, transaction: Path) -> bool:
    complete = True
    for entry in reversed(attempted):
        try:
            current = _sha(_read(entry["path"]))
            if current == entry["before_sha256"]:
                continue
            if current != entry["after_sha256"]:
                complete = False
                continue
            data = _read(transaction / entry["backup"])
            if _sha(data) != entry["before_sha256"]:
                complete = False
                continue
            _replace_file(entry["path"], data, entry["metadata"])
            _current(entry["path"], entry["before_sha256"])
        except (OSError, RepairError):
            complete = False
    receipt["state"] = "rolled_back" if complete else "recovery_required"
    receipt["updated_utc"] = _utc()
    try:
        _save_receipt(transaction, receipt)
    except OSError:
        complete = False
    return complete


def apply(manifest: dict, roots: dict, state_dir: Path | str) -> dict:
    """Apply known inputs only, retaining private exact preimages before writes."""
    try:
        plan, _, _ = _plan(manifest, roots)
        if plan["status"] == "unsupported":
            raise RepairError("Version or source is unsupported; no targets changed", exit_code=2)
        if plan["status"] == "patched":
            return {"status": "already_patched", "transaction": None}
        with _state_lock(state_dir) as state:
            # The first preflight avoids state writes for an ordinary no-op or
            # unsupported installation. Repeat under the shared operation lock.
            plan, _, work = _plan(manifest, roots)
            if plan["status"] == "unsupported":
                raise RepairError("Version or source changed before repair", exit_code=2)
            if plan["status"] == "patched":
                return {"status": "already_patched", "transaction": None}
            return _apply_transaction(manifest, work, state)
    except OSError as exc:
        raise RepairError("Unable to prepare the repair state or read targets") from exc


def _apply_transaction(manifest: dict, work: list[dict], state: Path) -> dict:
    transaction = None
    try:
        transaction = state / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + manifest["id"] + "-" + uuid.uuid4().hex[:12])
        _mkdir_private(transaction)
        backups = transaction / "files"
        _mkdir_private(backups)
        receipt = {"schema": 1, "manifest_id": manifest["id"], "state": "prepared", "created_utc": _utc(),
                   "probes": manifest["probes"], "files": []}
        for index, entry in enumerate(work):
            item = entry["item"]
            backup = f"files/{index:04d}.before"
            _private_write(transaction / backup, entry["before"])
            record = {"root": item["root"], "path": item["path"], "before_sha256": _digest(item["before_sha256"]),
                      "after_sha256": _digest(item["after_sha256"]), "backup": backup, "metadata": entry["metadata"]}
            receipt["files"].append(record)
        _sync_directory(backups)
        _save_receipt(transaction, receipt)
        attempted = []
        try:
            for entry, record in zip(work, receipt["files"]):
                _current(entry["path"], record["before_sha256"])
                attempted.append({**record, "path": entry["path"]})
                _replace_file(entry["path"], entry["after"], entry["metadata"])
                _current(entry["path"], record["after_sha256"])
            receipt["state"] = "applied"
            receipt["updated_utc"] = _utc()
            _save_receipt(transaction, receipt)
        except Exception as exc:
            restored = _compensate(attempted, receipt, transaction)
            message = "Repair failed; original files restored" if restored else "Repair incomplete; intervening changes preserved; manual recovery required"
            raise RepairError(message + "; retained transaction: " + str(transaction)) from exc
        return {"status": "applied", "transaction": str(transaction)}
    except OSError as exc:
        suffix = "; retained transaction: " + str(transaction) if transaction else ""
        raise RepairError("Repair I/O failed before target writes" + suffix) from exc


def _load_receipt(transaction: Path, roots: dict[str, Path]) -> tuple[dict, list[dict]]:
    try:
        receipt = json.loads(_read(transaction / RECEIPT_NAME))
    except (OSError, ValueError, UnicodeError) as exc:
        raise RepairError("Unable to read the retained transaction receipt") from exc
    _keys(receipt, {"schema", "manifest_id", "state", "created_utc", "probes", "files"}, {"updated_utc"})
    if (type(receipt["schema"]) is not int or receipt["schema"] != 1
            or not isinstance(receipt["state"], str)
            or receipt["state"] not in {"prepared", "applied", "rolled_back", "recovery_required"}):
        raise RepairError("Unsupported transaction receipt")
    if not isinstance(receipt["manifest_id"], str) or not _IDENTIFIER.fullmatch(receipt["manifest_id"]):
        raise RepairError("Invalid transaction identity")
    if not isinstance(receipt["files"], list) or not receipt["files"]:
        raise RepairError("Transaction has no retained file records")
    if not isinstance(receipt["probes"], list):
        raise RepairError("Invalid retained version probes")
    for probe in receipt["probes"]:
        _validate_probe(probe, roots)
    if not all(_probe(probe, roots) for probe in receipt["probes"]):
        raise RepairError("Package version changed; no files restored", exit_code=2)
    records = []
    seen = set()
    for item in receipt["files"]:
        _keys(item, {"root", "path", "before_sha256", "after_sha256", "backup", "metadata"})
        path = _target(roots, item["root"], item["path"])
        key = os.path.normcase(str(path))
        if key in seen:
            raise RepairError("Duplicate target in retained transaction")
        seen.add(key)
        if not isinstance(item["backup"], str) or not re.fullmatch(r"files/[0-9]{4,}\.before", item["backup"]):
            raise RepairError("Invalid retained backup path")
        _keys(item["metadata"], {"mode", "uid", "gid"})
        if any(type(value) is not int or value < 0 for value in item["metadata"].values()) or item["metadata"]["mode"] > 0o7777:
            raise RepairError("Invalid retained ownership or permissions")
        before = _digest(item["before_sha256"])
        after = _digest(item["after_sha256"])
        backup = transaction.joinpath(*_relative(item["backup"]).parts)
        data = _read(backup)
        if _sha(data) != before:
            raise RepairError("Retained backup does not match its preimage digest")
        current = _sha(_read(path))
        if current not in (before, after):
            raise RepairError("Rollback target changed; no files restored")
        records.append({**item, "path": path, "data": data, "current": current})
    return receipt, records


def rollback(transaction_dir: Path | str, roots: dict) -> dict:
    """Restore a retained transaction only when every target still matches it."""
    try:
        transaction = _absolute(transaction_dir)
        if not transaction.is_dir():
            raise RepairError("Transaction directory is unavailable")
        configured = _roots(roots)
        with _state_lock(transaction.parent):
            receipt, records = _load_receipt(transaction, configured)
            if receipt["state"] == "rolled_back":
                return {"status": "already_rolled_back"}
            restore = [item for item in records if item["current"] == item["after_sha256"]]
            for item in restore:
                _current(item["path"], item["after_sha256"])
                _replace_file(item["path"], item["data"], item["metadata"])
                _current(item["path"], item["before_sha256"])
            receipt["state"] = "rolled_back"
            receipt["updated_utc"] = _utc()
            _save_receipt(transaction, receipt)
            return {"status": "rolled_back" if restore else "already_rolled_back"}
    except OSError as exc:
        raise RepairError("Rollback I/O failed; retained preimages remain available") from exc


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise RepairError(message)


def main(argv: list[str] | None = None) -> int:
    """CLI defaults to read-only check; writes require apply or rollback."""
    parser = _ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", default="check", choices=("check", "apply", "rollback"))
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--root", action="append", default=[], metavar="ALIAS=PATH")
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--transaction", type=Path)
    try:
        args = parser.parse_args(argv)
        roots = {}
        for assignment in args.root:
            alias, separator, path = assignment.partition("=")
            if not separator or not path or alias in roots:
                raise RepairError("Roots require unique ALIAS=PATH assignments")
            roots[alias] = Path(path)
        if args.command == "rollback":
            if args.transaction is None or args.manifest is not None or args.state_dir is not None:
                raise RepairError("Rollback requires --transaction and explicit roots only")
            result = rollback(args.transaction, roots)
            code = 0
        else:
            if args.manifest is None or args.transaction is not None:
                raise RepairError("Check/apply require --manifest and explicit roots")
            manifest = json.loads(_read(_absolute(args.manifest)))
            if args.command == "apply":
                if args.state_dir is None:
                    raise RepairError("Apply requires a private --state-dir")
                result = apply(manifest, roots, args.state_dir)
                code = 0
            else:
                if args.state_dir is not None:
                    raise RepairError("Read-only check does not accept --state-dir")
                result = inspect(manifest, roots)
                code = {"patched": 0, "original": 1, "mixed": 1, "unsupported": 2}[result["status"]]
        print(json.dumps(result, sort_keys=True))
        return code
    except RepairError as exc:
        print(json.dumps({"status": "error", "message": str(exc)}), file=sys.stderr)
        return exc.exit_code
    except (OSError, ValueError, TypeError) as exc:
        print(json.dumps({"status": "error", "message": "Invalid input or unreadable manifest"}), file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
