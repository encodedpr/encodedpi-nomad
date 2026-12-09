"""Exercise every planned row and restore field on a disposable local SQLite fixture."""

import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile

from heal import apply_bundle


plan = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    (root / ".storage").mkdir()
    path = root / "fixture.sqlite"
    db = sqlite3.connect(path)
    for table in ("states", "statistics", "statistics_short_term"):
        key = "state_id" if table == "states" else "id"
        rows = [c for c in plan["changes"] if c["table"] == table]
        columns = {k for c in rows for k in c["before"]} | {k for c in rows for k in c["identity"]}
        definitions = [f"{key} INTEGER PRIMARY KEY"] + [f"{c} {'TEXT' if table == 'states' and c == 'state' else 'REAL'}" for c in sorted(columns)]
        db.execute(f"CREATE TABLE {table} ({','.join(definitions)})")
        for row in rows:
            values = {key: row["id"]} | row["identity"] | row["before"]
            db.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})", list(values.values()))
    db.commit()
    document = {"data": []}
    records = {}
    for change in plan.get("restore_changes", []):
        record = records.setdefault(change["entity"], {"state": {"entity_id": change["entity"]}})
        current = record
        for part in change["path"][:-1]:
            current = current.setdefault(part, {})
        current[change["path"][-1]] = change["before"]
    document["data"] = list(records.values())
    restore = root / ".storage/core.restore_state"
    restore.write_text(json.dumps(document))

    def fingerprint():
        data = {table: db.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                for table in ("states", "statistics", "statistics_short_term")}
        data["restore"] = json.loads(restore.read_text())
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    before = fingerprint()
    applied = apply_bundle(path, root, plan)
    assert applied["changed"] == len(plan["changes"]), applied
    replay = apply_bundle(path, root, plan)
    assert replay["changed"] == replay["restore_fields_changed"] == 0, replay
    rolled_back = apply_bundle(path, root, plan, rollback=True)
    assert fingerprint() == before, "Rollback did not restore exact fixture preimages"
    db.close()
    print(json.dumps({"planned_rows": len(plan["changes"]), "apply": applied,
                      "second_apply": replay, "rollback": rolled_back,
                      "preimage_sha256": before, "rollback_exact": True}))
