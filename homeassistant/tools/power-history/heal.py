"""Audit retained Home Assistant power history; emits a repair plan before writes."""

import argparse
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import time
import tempfile
import copy
from decimal import Decimal
from zoneinfo import ZoneInfo


def weighted_stats(rows, start, end):
    numeric = []
    for timestamp, text in rows:
        try:
            value = float(text)
        except (TypeError, ValueError):
            raise ValueError("Cannot reconstruct a bucket containing missing measurements")
        if not math.isfinite(value):
            raise ValueError("Non-finite measurement")
        numeric.append((max(start, timestamp), value))
    if not numeric or numeric[0][0] >= end:
        raise ValueError("No measurements in bucket")
    duration = end - numeric[0][0]
    area = math.fsum((next_time - timestamp) * value
               for (timestamp, value), (next_time, _) in zip(numeric, numeric[1:] + [(end, 0)]))
    return {"mean": area / duration, "min": min(v for _, v in numeric),
            "max": max(v for _, v in numeric)}


def apply_plan(path, plan, rollback=False, changed_out=None):
    allowed = {"states": {"state"},
               "statistics": {"mean", "min", "max", "mean_weight", "state", "sum"},
               "statistics_short_term": {"mean", "min", "max", "mean_weight", "state", "sum"}}
    changed = already = 0
    db = sqlite3.connect(path, timeout=3)
    try:
        db.execute("BEGIN IMMEDIATE")
        for change in plan["changes"]:
            table = change["table"]
            before, after = ((change["after"], change["before"]) if rollback
                             else (change["before"], change["after"]))
            if table not in allowed or set(before) != set(after) or not set(before) <= allowed[table]:
                raise ValueError("Unsupported repair fields")
            columns = list(before)
            key = "state_id" if table == "states" else "id"
            identity = change.get("identity", {})
            expected_identity = {"metadata_id", "last_updated_ts"} if table == "states" else {"metadata_id", "start_ts"}
            if set(identity) != expected_identity:
                raise ValueError("Unsupported repair identity")
            if identity:
                actual_identity = db.execute(f"SELECT {','.join(identity)} FROM {table} WHERE {key}=?", (change["id"],)).fetchone()
                if actual_identity != tuple(identity.values()):
                    raise ValueError(f"Repair identity preimage changed: {table}/{change['id']}")
            row = db.execute(f"SELECT {','.join(columns)} FROM {table} WHERE {key}=?", (change["id"],)).fetchone()
            if row is not None and tuple(after[c] for c in columns) == row:
                already += 1
                continue
            if row is None or tuple(before[c] for c in columns) != row:
                raise ValueError(f"Repair preimage changed: {table}/{change['id']}")
            db.execute(f"UPDATE {table} SET {','.join(c+'=?' for c in columns)} WHERE {key}=?",
                       [after[c] for c in columns] + [change["id"]])
            if changed_out is not None:
                changed_out.append(change)
            changed += 1
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
    return {"changed": changed, "already_correct": already}


def layer_offset(observed_delta, raw_delta, correction, tolerance=Decimal("0.000051")):
    """Detect a prior partial repair independently for each cumulative representation."""
    actual, original = Decimal(str(observed_delta)), Decimal(str(raw_delta))
    if abs(actual - original) <= tolerance:
        return correction
    if abs(actual - (original - correction)) <= tolerance:
        return Decimal(0)
    raise ValueError("Counter layer disagrees with both original and repaired event increments")


def touched_buckets(start, end, width=300):
    return range(int(start // width) * width, int(math.ceil(end / width)) * width, width)


def energy_excess_events(target, source, maximum_wh_per_hour):
    """Prove excesses using contiguous matched source hours, without resetting healthy history."""
    events = []
    for old, new in zip(target, target[1:]):
        t = new["start_ts"]
        if t - old["start_ts"] != 3600 or t not in source or old["start_ts"] not in source:
            continue
        expected = source[t] - source[old["start_ts"]]
        actual = new["sum"] - old["sum"]
        excess = actual - expected
        if not -0.001 <= expected <= maximum_wh_per_hour or excess <= max(10, abs(expected) * .1):
            continue
        repeated = old["state"] is not None and old["state"] > 25 and abs(excess - old["state"]) <= max(1, abs(old["state"]) * 1e-5)
        impossible = (new["state"] is not None and new["state"] > maximum_wh_per_hour * 48
                      and actual > maximum_wh_per_hour * 2 and excess > abs(expected) * 4)
        if repeated or impossible:
            events.append({"start_ts": t, "source_increment_wh": expected, "observed_increment_wh": actual,
                           "excess_wh": excess, "reason": "Repeated previous meter state" if repeated else "Impossible meter jump corroborated by continuous source"})
    return events


def corrected_restore(document, changes, rollback=False):
    result = copy.deepcopy(document)
    records = {r.get("state", {}).get("entity_id"): r for r in result["data"]}
    changed = 0
    for change in changes:
        record = records[change["entity"]]
        for key in change["path"][:-1]:
            record = record[key]
        key = change["path"][-1]
        before, after = ((change["after"], change["before"]) if rollback else
                         (change["before"], change["after"]))
        if record[key] == after:
            continue
        if record[key] != before:
            raise ValueError("Restore preimage changed")
        record[key] = after
        changed += 1
    return result, changed


def apply_bundle(db_path, config, plan, rollback=False):
    """Caller must stop HA and retain a consistent DB/restore backup first."""
    restore_path = config / ".storage/core.restore_state"
    restore, count = corrected_restore(json.loads(restore_path.read_text()), plan.get("restore_changes", []), rollback)
    temporary = None
    try:
        if count:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=restore_path.parent,
                                             prefix="core.restore_state.heal-", delete=False) as f:
                temporary = Path(f.name)
                json.dump(restore, f, ensure_ascii=False, allow_nan=False)
                f.flush(); os.fsync(f.fileno())
            os.chmod(temporary, restore_path.stat().st_mode)
        applied = []
        result = apply_plan(db_path, plan, rollback, changed_out=applied)
        if temporary:
            try:
                os.replace(temporary, restore_path)
            except BaseException:
                apply_plan(db_path, {"changes": applied}, not rollback)
                raise
        return result | {"restore_fields_changed": count}
    finally:
        # A failed rename retains its exact temporary file for recovery, with private permissions.
        if temporary and temporary.exists():
            os.chmod(temporary, 0o600)


def isolated_spikes(rows, lower, upper, max_gap):
    """Replace only isolated impossible values bracketed by the same valid value."""
    repairs = []
    for before, bad, after in zip(rows, rows[1:], rows[2:]):
        try:
            left, value, right = (float(row[2]) for row in (before, bad, after))
        except (ValueError, TypeError):
            continue
        if (all(math.isfinite(v) for v in (left, value, right))
                and lower <= left <= upper and left == right
                and not lower <= value <= upper
                and 0 < bad[1] - before[1] <= max_gap
                and 0 < after[1] - bad[1] <= max_gap):
            repairs.append({"id": bad[0], "timestamp": bad[1],
                            "before": bad[2], "after": before[2]})
    return repairs


def known_yaml_nodes(config, registry):
    """Validate the two existing YAML nodes in this fleet's explicit repair profile."""
    path = config / "packages/power_energy_sensors.yaml"
    if not path.exists():
        return {}
    text = path.read_text()
    blocks = re.findall(r"(?m)^  - platform: integration\s*\n((?:^    [^\n]*(?:\n|$))*)", text)
    matches = lambda block, field, value: bool(re.search(r"(?m)^    " + re.escape(field) + r": " + re.escape(value) + r"\s*$", block))
    source = "sensor.mppt_70_lifetime_integrated_energy"
    meter = "sensor.mppt_70_solar_energy_today"
    source_block = next((b for b in blocks if matches(b, "unique_id", "mppt_70_lifetime_integrated_energy")), None)
    if source_block is None:
        return {}
    if not all(matches(source_block, k, v) for k, v in {"source": "sensor.mppt_70_power", "method": "left", "unit_prefix": "k", "round": "4"}.items()):
        raise ValueError("Known YAML solar integrator profile changed")
    section = text.split("\nutility_meter:\n", 1)
    match = re.search(r"(?m)^  mppt_70_solar_energy_today:\s*\n((?:^    [^\n]*(?:\n|$))*)", section[1] if len(section) == 2 else "")
    if match is None or not all(matches(match[1], k, v) for k, v in {"source": source, "cycle": "daily", "unique_id": "mppt_70_solar_energy_today"}.items()):
        raise ValueError("Known YAML solar utility-meter profile changed")
    entries = {r["entity_id"]: r for r in registry}
    if (entries.get(source, {}).get("platform") != "integration"
            or entries.get(meter, {}).get("platform") != "utility_meter"
            or entries[meter].get("unique_id") != "mppt_70_solar_energy_today_single_tariff"):
        raise ValueError("Known YAML solar entity identity changed")
    result = {source: {"domain": "integration", "inputs": ["sensor.mppt_70_power"], "method": "left"},
              meter: {"domain": "utility_meter", "inputs": [source], "method": None}}
    derived = config / "packages/van_derived_sensors.yaml"
    if derived.exists():
        match = re.search(r"(?ms)^        unique_id: van_net_power_balance\s*\n(.*?)(?=^      - name:|\Z)", derived.read_text())
        expression = "{{(states('sensor.mppt_70_power')|float(0)+states('sensor.shore_power_30a_output_power_1')|float(0)+states('sensor.dc_dc_xs_output_power')|float(0)-states('sensor.power_consumption')|float(0))|round(1)}}"
        net = entries.get("sensor.van_net_power_balance", {})
        if (match is None or expression not in ''.join(match[1].split())
                or net.get("platform") != "template" or net.get("unique_id") != "van_net_power_balance"):
            raise ValueError("Known YAML net-power formula or entity identity changed")
        result["sensor.van_net_power_balance"] = {"domain": "template", "method": None,
                                                "inputs": ["sensor.mppt_70_power", "sensor.shore_power_30a_output_power_1",
                                                           "sensor.dc_dc_xs_output_power", "sensor.power_consumption"]}
    return result


def inventory(config):
    entries = json.loads((config / ".storage/core.config_entries").read_text())["data"]["entries"]
    registry = json.loads((config / ".storage/core.entity_registry").read_text())["data"]["entities"]
    devices = json.loads((config / ".storage/core.device_registry").read_text())["data"]["devices"]
    device_map = {d["id"]: d for d in devices}
    owners = {e["entry_id"]: e for e in entries if e["domain"] in ("victron_ble", "bms_ble")}
    selected = {r["entity_id"] for r in registry if r.get("config_entry_id") in owners}
    dependencies = known_yaml_nodes(config, registry)
    selected |= set(dependencies)
    # Follow only existing HA helpers whose inputs already belong to the selected fleet.
    for _ in range(10):
        added = set()
        for e in entries:
            if e["domain"] not in ("template", "integration", "utility_meter", "min_max", "statistics", "filter"):
                continue
            options = e.get("options", {})
            refs = set(re.findall(r"(?:sensor|binary_sensor)\.[a-z0-9_]+", json.dumps(options)))
            if not refs & selected:
                continue
            for r in registry:
                if r.get("config_entry_id") == e["entry_id"]:
                    added.add(r["entity_id"])
                    dependencies[r["entity_id"]] = {"domain": e["domain"], "inputs": sorted(refs),
                                                     "method": options.get("method")}
        if added <= selected:
            break
        selected |= added
    entities = {}
    for r in registry:
        if r["entity_id"] not in selected:
            continue
        owner = owners.get(r.get("config_entry_id"), {})
        device = device_map.get(r.get("device_id"), {})
        # Titles contain battery serials; retain only the entity identity needed for exact repairs.
        entities[r["entity_id"]] = {"domain": owner.get("domain"), "model": device.get("model"),
                                      "disabled": r.get("disabled_by"),
                                      "dependency": dependencies.get(r["entity_id"])}
    return entities


def conservative_bounds(entity, unit):
    """Screening limits are deliberately broad; a flag is never itself an apply rule."""
    if unit == "%" and "health" not in entity:
        return 0, 100
    if unit == "V":
        return (0, 6) if re.search(r"cell|minimal|maximal|delta", entity) else (0, 60)
    if unit == "W" and "mppt" in entity:
        return 0, 5000
    if unit == "W" and "shore_power_30a" in entity:
        return 0, 1000
    if unit == "W" and "dc_dc_xs" in entity:
        return 0, 2000
    if unit == "W" and entity in ("sensor.battery_shunt_power", "sensor.battery_shunt_power_inverted"):
        return -5000, 5000
    if unit == "W" and entity in ("sensor.shunt_charging_power", "sensor.shunt_discharging_power"):
        return 0, 5000
    if unit == "W" and entity == "sensor.input_power":
        return 0, 8000
    if unit == "A" and "mppt" in entity and "current" in entity:
        return 0, 100
    if unit == "A" and entity == "sensor.battery_shunt_current":
        return -1000, 1000
    return None


def read_rows(db, sql, params=(), timeout=8):
    deadline = time.monotonic() + timeout
    db.set_progress_handler(lambda: time.monotonic() > deadline, 10000)
    try:
        return db.execute(sql, params).fetchall()
    finally:
        db.set_progress_handler(None, 0)


def build_plan(db_path, config, year):
    """Exact, inspectable row changes. This function never writes the recorder."""
    begin = datetime(year, 1, 1, tzinfo=ZoneInfo("America/Phoenix")).timestamp()
    end = min(time.time(), datetime(year + 1, 1, 1, tzinfo=ZoneInfo("America/Phoenix")).timestamp())
    db = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    entities = inventory(config)
    metadata = {r["statistic_id"]: dict(r) for r in read_rows(db, "SELECT * FROM statistics_meta")}
    state_ids = dict(read_rows(db, "SELECT entity_id,metadata_id FROM states_meta"))
    changes, incidents = {}, []
    affected_buckets = set()

    def change(table, row, fields, reason, entity):
        key = "state_id" if table == "states" else "id"
        item = changes.setdefault((table, row[key]), {"table": table, "id": row[key], "entity": entity,
                                                       "before": {}, "after": {}, "reason": reason})
        item["identity"] = {"metadata_id": row["metadata_id"],
                            "last_updated_ts" if table == "states" else "start_ts": row["last_updated_ts" if table == "states" else "start_ts"]}
        for name, value in fields.items():
            if name not in item["before"]:
                item["before"][name] = row[name]
            item["after"][name] = value

    def stats_rows(entity, table):
        return read_rows(db, f"SELECT * FROM {table} WHERE metadata_id=? AND start_ts>=? AND start_ts<? ORDER BY start_ts",
                         (metadata[entity]["id"], begin, end))

    def quarantine(table, row, entity, reason):
        change(table, row, {"mean": None, "min": None, "max": None}, reason, entity)
        incidents.append({"kind": "measurement_gap", "entity": entity, "table": table,
                          "start_ts": row["start_ts"], "before_min": row["min"], "before_max": row["max"], "reason": reason})

    repair_entities = {"sensor.mppt_70_power", "sensor.mppt_70_voltage", "sensor.mppt_70_current",
                       "sensor.mppt_solar_voltage", "sensor.mppt_solar_current"}
    for eid, meta in metadata.items():
        if eid not in entities and not re.match(r"^sensor\.(mppt_|dc_dc_|shore_power_|battery_shunt_|shunt_|input_power)", eid):
            continue
        bounds = conservative_bounds(eid, meta["unit_of_measurement"])
        if not bounds or eid not in repair_entities:
            continue
        for table in ("statistics", "statistics_short_term"):
            candidates = read_rows(db, f"SELECT * FROM {table} WHERE metadata_id=? AND start_ts>=? AND start_ts<? AND (min<? OR max>? OR mean<? OR mean>?) ORDER BY start_ts",
                                   (meta["id"], begin, end, bounds[0] - 1e-8, bounds[1] + 1e-8,
                                    bounds[0] - 1e-8, bounds[1] + 1e-8))
            for row in candidates:
                width = 3600 if table == "statistics" else 300
                sid = state_ids.get(eid)
                raw = read_rows(db, "SELECT state_id,last_updated_ts,state,metadata_id FROM states WHERE metadata_id=? AND last_updated_ts>=? AND last_updated_ts<? ORDER BY last_updated_ts",
                                (sid, row["start_ts"] - 30, row["start_ts"] + width + 30)) if sid else []
                fixes = isolated_spikes([(r["state_id"], r["last_updated_ts"], r["state"]) for r in raw], *bounds, 30)
                next_times = {f["id"]: next(r["last_updated_ts"] for r in raw if r["last_updated_ts"] > f["timestamp"]) for f in fixes}
                in_bucket = [f for f in fixes if f["timestamp"] < row["start_ts"] + width and next_times[f["id"]] > row["start_ts"]]
                if not in_bucket:
                    quarantine(table, row, eid, "Impossible aggregate; original raw samples are absent or cannot establish a replacement")
                    continue
                for fix in in_bucket:
                    original = next(r for r in raw if r["state_id"] == fix["id"])
                    change("states", original, {"state": fix["after"]}, "Isolated impossible sample bracketed by identical valid readings", eid)
                    affected_buckets.update((eid, b) for b in touched_buckets(fix["timestamp"], next_times[fix["id"]]))
                    if not any(i.get("raw_state_id") == fix["id"] for i in incidents):
                        incidents.append({"kind": "raw_sample", "entity": eid, "raw_state_id": fix["id"], **fix})

    # A source gap does not remove a previously stored derived aggregate. Quarantine only
    # the same reviewed parent hours with matching sum/clamp evidence and actual dependencies.
    parent_gaps = [i for i in incidents if i["kind"] == "measurement_gap"
                   and i["entity"] == "sensor.mppt_70_power" and i["table"] == "statistics"]
    for incident in parent_gaps:
        for eid in ("sensor.input_power", "sensor.power_consumption"):
            dependency = entities[eid].get("dependency") or {}
            if "sensor.mppt_70_power" not in dependency.get("inputs", []):
                raise ValueError("Derived power source mapping changed")
            rows = read_rows(db, "SELECT * FROM statistics WHERE metadata_id=? AND start_ts=?", (metadata[eid]["id"], incident["start_ts"]))
            if len(rows) != 1:
                continue
            row = rows[0]
            matching = (row["max"] == incident["before_max"] if eid == "sensor.input_power"
                        else row["max"] == 2000.0)
            if matching:
                quarantine("statistics", row, eid, "Same reviewed MPPT source-error hour; matching source sum or existing 2000 W clamp")

    net = "sensor.van_net_power_balance"
    if net in entities and net in metadata:
        # These six reviewed parent hours may already have been gapped by a prior run.
        reviewed_parent_hours = (1783306800., 1786834800., 1789884000., 1792411200., 1793037600., 1793962800.)
        for hour in reviewed_parent_hours:
            if not begin <= hour < end:
                continue
            parent = read_rows(db, "SELECT * FROM statistics WHERE metadata_id=? AND start_ts=?", (metadata["sensor.mppt_70_power"]["id"], hour))
            target = read_rows(db, "SELECT * FROM statistics WHERE metadata_id=? AND start_ts=?", (metadata[net]["id"], hour))
            parent_is_gap = parent and all(parent[0][k] is None for k in ("mean", "min", "max"))
            parent_is_reviewed_bad = parent and parent[0]["max"] is not None and parent[0]["max"] > 5000
            if target and (parent_is_gap or parent_is_reviewed_bad) and target[0]["max"] is not None and target[0]["max"] > 8000:
                quarantine("statistics", target[0], net, "Reviewed MPPT source-error hour; impossible positive net balance in verified charger-minus-usage formula")

    # The proven Dec 3 solar event also contaminated the inferred usage, whose clamp hid its size.
    solar_event = next((i for i in incidents if i.get("entity") == "sensor.mppt_70_power"
                        and i.get("before") == "19006" and i.get("after") == "35"
                        and abs(i.get("timestamp", 0) - 1796310312.501420) < 0.00001), None)
    if solar_event:
        t = solar_event["timestamp"]
        raw_after = read_rows(db, "SELECT last_updated_ts FROM states WHERE metadata_id=? AND last_updated_ts>? ORDER BY last_updated_ts LIMIT 1", (state_ids["sensor.mppt_70_power"], t))[0][0]
        if abs(raw_after - t - 1.087531) > 0.00001:
            raise ValueError("Known solar event duration changed")
        usage = read_rows(db, "SELECT state_id,last_updated_ts,state,metadata_id FROM states WHERE metadata_id=? AND last_updated_ts>=? AND last_updated_ts<?", (state_ids["sensor.power_consumption"], t, raw_after))
        for row in usage:
            terms = {}
            for entity in ("sensor.shore_power_30a_output_power_1", "sensor.dc_dc_xs_output_power", "sensor.battery_shunt_power"):
                values = read_rows(db, "SELECT state FROM states WHERE metadata_id=? AND last_updated_ts<=? ORDER BY last_updated_ts DESC LIMIT 1", (state_ids[entity], row["last_updated_ts"]))
                try:
                    terms[entity] = float(values[0][0])
                except (IndexError, ValueError):
                    # Matches the existing historical helper; this is not a new missing-data policy.
                    terms[entity] = 0.0
            load = float(solar_event["after"]) + terms["sensor.shore_power_30a_output_power_1"] + terms["sensor.dc_dc_xs_output_power"] - terms["sensor.battery_shunt_power"]
            change("states", row, {"state": str(round(min(2000, max(0, load)), 1))}, "Recalculate existing usage helper for the proven solar source error", "sensor.power_consumption")
            affected_buckets.add(("sensor.power_consumption", int(row["last_updated_ts"] // 300) * 300))
        input_rows = read_rows(db, "SELECT * FROM states WHERE metadata_id=? AND last_updated_ts>=? AND last_updated_ts<?", (state_ids["sensor.input_power"], t, raw_after))
        for row in input_rows:
            if row["state"] != "19006.0" and row["state"] != "19006":
                raise ValueError("Historical input-power formula requires independent reconstruction")
            change("states", row, {"state": "35.0"}, "Input sum shares the proven isolated solar error with other sources at zero", "sensor.input_power")
            affected_buckets.add(("sensor.input_power", int(row["last_updated_ts"] // 300) * 300))

    if net in entities and net in metadata and net in state_ids and begin <= 1796310312.503352 < end:
        rows = read_rows(db, "SELECT * FROM states WHERE metadata_id=? AND last_updated_ts>=? AND last_updated_ts<? ORDER BY last_updated_ts",
                         (state_ids[net], 1796310312.50, 1796310312.51))
        for row in rows:
            if float(row["state"]) != 17006:
                continue
            terms = []
            for eid in ("sensor.mppt_70_power", "sensor.shore_power_30a_output_power_1", "sensor.dc_dc_xs_output_power", "sensor.power_consumption"):
                values = read_rows(db, "SELECT state_id,state FROM states WHERE metadata_id=? AND last_updated_ts<=? ORDER BY last_updated_ts DESC LIMIT 1", (state_ids[eid], row["last_updated_ts"]))
                value = changes.get(("states", values[0]["state_id"]), {}).get("after", {}).get("state", values[0]["state"]) if values else "unavailable"
                try:
                    terms.append(float(value))
                except ValueError:
                    terms.append(0.)
            assert terms[0] == 35 and terms[3] == 76.6, "Known net-power source evidence changed"
            value = str(round(terms[0] + terms[1] + terms[2] - terms[3], 1))
            change("states", row, {"state": value}, "Recalculate verified net-balance formula from already-corrected contemporaneous sources", net)
            affected_buckets.add((net, int(row["last_updated_ts"] // 300) * 300))
            incidents.append({"kind": "derived_raw_sample", "entity": net, "raw_state_id": row["state_id"], "timestamp": row["last_updated_ts"],
                              "before": row["state"], "after": value})

    for eid, start in sorted(affected_buckets):
        if metadata[eid]["mean_type"] != 1:
            raise ValueError("Only arithmetic measurement statistics can be reconstructed")
        sid = state_ids[eid]
        preceding = read_rows(db, "SELECT state_id,last_updated_ts,state FROM states WHERE metadata_id=? AND last_updated_ts<? ORDER BY last_updated_ts DESC LIMIT 1", (sid, start))
        raw = preceding + read_rows(db, "SELECT state_id,last_updated_ts,state FROM states WHERE metadata_id=? AND last_updated_ts>=? AND last_updated_ts<? ORDER BY last_updated_ts", (sid, start, start + 300))
        sequence = [(r["last_updated_ts"], changes.get(("states", r["state_id"]), {}).get("after", {}).get("state", r["state"])) for r in raw]
        stat = weighted_stats(sequence, start, start + 300)
        rows = read_rows(db, "SELECT * FROM statistics_short_term WHERE metadata_id=? AND start_ts=?", (metadata[eid]["id"], start))
        if len(rows) != 1:
            raise ValueError("Missing exact five-minute statistics row")
        change("statistics_short_term", rows[0], stat, "Recompute arithmetic statistics from corrected retained raw samples", eid)
        hour = int(start // 3600) * 3600
        parts = read_rows(db, "SELECT * FROM statistics_short_term WHERE metadata_id=? AND start_ts>=? AND start_ts<? ORDER BY start_ts", (metadata[eid]["id"], hour, hour + 3600))
        effective = [dict(r) | changes.get(("statistics_short_term", r["id"]), {}).get("after", {}) for r in parts]
        if len(parts) != 12 or any(r["mean"] is None for r in effective):
            raise ValueError("Cannot reconstruct complete hourly measurement statistics")
        fields = {"mean": math.fsum(r["mean"] for r in effective) / 12,
                  "min": min(r["min"] for r in effective), "max": max(r["max"] for r in effective)}
        row = read_rows(db, "SELECT * FROM statistics WHERE metadata_id=? AND start_ts=?", (metadata[eid]["id"], hour))[0]
        change("statistics", row, fields, "Reaggregate twelve corrected five-minute rows using HA arithmetic semantics", eid)

    # Exact recorded-resolution counter repair for the corroborated retained event.
    restore_changes = []
    if solar_event:
        correction = Decimal("0.0057")
        event_end = raw_after
        source = "sensor.mppt_70_lifetime_integrated_energy"
        daily = "sensor.mppt_70_solar_energy_today"
        after = read_rows(db, "SELECT * FROM states WHERE metadata_id=? AND last_updated_ts>=? AND last_updated_ts<? ORDER BY last_updated_ts LIMIT 1", (state_ids[source], event_end, end))[0]
        previous = read_rows(db, "SELECT state FROM states WHERE metadata_id=? AND last_updated_ts<? ORDER BY last_updated_ts DESC LIMIT 1", (state_ids[source], event_end))[0][0]
        if abs(Decimal(after["state"]) - Decimal(previous) - correction) > Decimal("0.000001"):
            raise ValueError("Source integral no longer contains the observed 5.7 Wh increment; prior repair suspected")
        if any(metadata[eid]["unit_of_measurement"] != "kWh" for eid in (source, daily)):
            raise ValueError("Solar counter statistic units changed")
        # Preserve the actual utility reset epoch from recorded attributes, not today's timezone midnight.
        day_end = (int(event_end // 86400) + 1) * 86400
        daily_rows = read_rows(db, "SELECT s.*,a.shared_attrs FROM states s LEFT JOIN state_attributes a ON a.attributes_id=s.attributes_id WHERE s.metadata_id=? AND s.last_updated_ts>=? AND s.last_updated_ts<? ORDER BY s.last_updated_ts", (state_ids[daily], event_end, end))
        first_reset = json.loads(daily_rows[0]["shared_attrs"]).get("last_reset")
        day_end = next((r["last_updated_ts"] for r in daily_rows if json.loads(r["shared_attrs"]).get("last_reset") != first_reset), day_end)
        for eid, until in ((source, end), (daily, day_end)):
            for row in read_rows(db, "SELECT * FROM states WHERE metadata_id=? AND last_updated_ts>=? AND last_updated_ts<? ORDER BY last_updated_ts", (state_ids[eid], event_end, until)):
                try:
                    value = Decimal(row["state"]) - correction
                except Exception:
                    continue
                change("states", row, {"state": str(value)}, "Remove corroborated 0.0057 kWh recorded-resolution solar excess", eid)
            for table, width in (("statistics", 3600), ("statistics_short_term", 300)):
                all_rows = stats_rows(eid, table)
                event_index = next(i for i, r in enumerate(all_rows) if r["start_ts"] <= event_end < r["start_ts"] + width)
                event_row, prev_row = all_rows[event_index], all_rows[event_index - 1]
                raw_endpoints = []
                for r in (prev_row, event_row):
                    raw_endpoints.append(Decimal(read_rows(db, "SELECT state FROM states WHERE metadata_id=? AND last_updated_ts<? ORDER BY last_updated_ts DESC LIMIT 1", (state_ids[eid], r["start_ts"] + width))[0][0]))
                sum_offset = layer_offset(event_row["sum"] - prev_row["sum"], raw_endpoints[1] - raw_endpoints[0], correction)
                incidents.append({"kind": "counter_layer_evidence", "entity": eid, "table": table,
                                  "observed_sum_increment": event_row["sum"] - prev_row["sum"],
                                  "raw_counter_increment": str(raw_endpoints[1] - raw_endpoints[0]),
                                  "applied_sum_offset": str(sum_offset)})
                raw_values = read_rows(db, "SELECT last_updated_ts,state FROM states WHERE metadata_id=? AND last_updated_ts>=? AND last_updated_ts<? AND state NOT IN ('unknown','unavailable','') ORDER BY last_updated_ts", (state_ids[eid], event_end - width * 2, end))
                from bisect import bisect_left
                raw_times = [r[0] for r in raw_values]
                for row in all_rows:
                    if row["start_ts"] + width <= event_end:
                        continue
                    fields = {"sum": row["sum"] - float(sum_offset)} if row["sum"] is not None and sum_offset else {}
                    if eid == source or row["start_ts"] + width <= day_end:
                        if row["state"] is not None:
                            index = bisect_left(raw_times, row["start_ts"] + width) - 1
                            raw_value = Decimal(raw_values[index][1])
                            state_offset = layer_offset(row["state"], raw_value, correction)
                            if state_offset:
                                fields["state"] = row["state"] - float(state_offset)
                    if fields:
                        change(table, row, fields, "Correct measured-resolution cumulative solar excess", eid)
        restore = json.loads((config / ".storage/core.restore_state").read_text())["data"]
        for record in restore:
            eid = record.get("state", {}).get("entity_id")
            if eid not in (source, daily):
                continue
            fields = [("extra_data", "last_valid_state")]
            if eid == source:
                fields += [("state", "state"), ("extra_data", "native_value", "decimal_str")]
            else:
                fields += [("state", "attributes", "last_valid_state")]
            for path in fields:
                value = record
                for name in path:
                    value = value[name]
                restore_changes.append({"entity": eid, "path": list(path), "before": value,
                                        "after": str(Decimal(str(value)) - correction)})
        incidents.append({"kind": "solar_counter", "applied_kwh": str(correction), "theoretical_excess_wh": 5.730986278055555,
                          "rounding_quantum_wh": 0.1, "event_end": event_end, "daily_reset": day_end})

    units = {"Wh": 1.0, "kWh": 1000.0}
    trusted_rates = {"sensor.dc_dc_integrated_energy": 1500, "sensor.shunt_discharge_energy": 5000,
                     "sensor.shunt_charging_energy": 5000, "sensor.shore_power_energy": 1000,
                     "sensor.mppt_70_lifetime_integrated_energy": 2000, "sensor.grid_energy": 8000}
    for eid, info in entities.items():
        dependency = info.get("dependency") or {}
        inputs = dependency.get("inputs", [])
        if dependency.get("domain") != "utility_meter" or len(inputs) != 1 or inputs[0] not in trusted_rates:
            continue
        source = inputs[0]
        if eid not in metadata or source not in metadata:
            continue
        target_factor = units.get(metadata[eid]["unit_of_measurement"])
        source_factor = units.get(metadata[source]["unit_of_measurement"])
        if target_factor is None or source_factor is None:
            raise ValueError("Unsupported source/meter energy units")
        target_rows, source_rows = stats_rows(eid, "statistics"), stats_rows(source, "statistics")
        effective = lambda table, r: dict(r) | changes.get((table, r["id"]), {}).get("after", {})
        target_wh = [{"start_ts": r["start_ts"], "state": effective("statistics", r)["state"] * target_factor if r["state"] is not None else None,
                      "sum": effective("statistics", r)["sum"] * target_factor} for r in target_rows if r["sum"] is not None]
        source_wh = {r["start_ts"]: effective("statistics", r)["sum"] * source_factor for r in source_rows if r["sum"] is not None}
        events = energy_excess_events(target_wh, source_wh, trusted_rates[source])
        if eid == "sensor.dc_dc_xs_yield_today":
            for old, new in zip(target_wh, target_wh[1:]):
                actual = new["sum"] - old["sum"]
                if (new["start_ts"] == 1779264000.0 and new["state"] is not None
                        and new["state"] > 250000000 and abs(actual - 252498423.5803054) < 1):
                    events.append({"start_ts": new["start_ts"], "source_increment_wh": source_wh[new["start_ts"]] - source_wh[old["start_ts"]],
                                   "observed_increment_wh": actual, "excess_wh": actual,
                                   "reason": "Reviewed catastrophic utility jump during an existing negative source correction; true interval energy unknown",
                                   "gap": True})
        events.sort(key=lambda event: event["start_ts"])
        if not events:
            continue
        incidents.extend({"kind": "utility_excess", "entity": eid, "source": source, **event} for event in events)
        for table in ("statistics", "statistics_short_term"):
            rows = target_rows if table == "statistics" else stats_rows(eid, table)
            for row in rows:
                offset = math.fsum(event["excess_wh"] for event in events if event["start_ts"] <= row["start_ts"]) / target_factor
                fields = {}
                current = effective(table, row)
                if offset and current["sum"] is not None:
                    gap = any(event.get("gap") and event["start_ts"] <= row["start_ts"] < event["start_ts"] + 3600 for event in events)
                    fields["sum"] = None if gap else current["sum"] - offset
                if current["state"] is not None and current["state"] * target_factor > trusted_rates[source] * 48:
                    fields["state"] = None
                if fields:
                    change(table, row, fields, "Remove source-corroborated duplicate/impossible utility increments; gap unsupported enormous period state", eid)
        # Both representations must agree at an actual completed hour; don't silently repeat a partial fix.
        short = stats_rows(eid, "statistics_short_term")
        hourly_by_end = {r["start_ts"] + 3300: r for r in target_rows}
        common = next((r for r in reversed(short) if r["start_ts"] in hourly_by_end), None)
        if common:
            hour = hourly_by_end[common["start_ts"]]
            if abs(effective("statistics", hour)["sum"] - effective("statistics_short_term", common)["sum"]) > 0.001 / target_factor:
                raise ValueError(f"Existing partial statistics repair in {eid}; short-term and hourly sums disagree")

    # Native daily-yield counters are independent of the synthetic integrals. Missing raw data
    # cannot establish true interval energy: retain a gap and exclude its untrusted increment.
    for eid in ("sensor.mppt_70_yield_today", "sensor.mppt_solar_yield_today"):
        if eid not in metadata:
            continue
        factor = units.get(metadata[eid]["unit_of_measurement"])
        if factor is None:
            raise ValueError("Unsupported native solar-yield units")
        rows = stats_rows(eid, "statistics")
        unknown = []
        for previous, row in zip(rows, rows[1:]):
            if row["start_ts"] - previous["start_ts"] != 3600 or row["sum"] is None or previous["sum"] is None:
                continue
            delta = (row["sum"] - previous["sum"]) * factor
            # This reviewed incident has three independent impossible source fields and
            # zero native daily yield at both hourly endpoints; a rate-only rule is unsafe.
            reviewed_november_event = (eid == "sensor.mppt_70_yield_today"
                                      and row["start_ts"] == 1793962800.0
                                      and previous["state"] == row["state"] == 0
                                      and abs(delta - 530220) < .01)
            if reviewed_november_event:
                unknown.append({"start_ts": row["start_ts"], "excluded_increment_wh": delta})
        if not unknown:
            continue
        incidents.extend({"kind": "native_energy_gap", "entity": eid, "true_energy": "unknown", **event} for event in unknown)
        for table in ("statistics", "statistics_short_term"):
            for row in rows if table == "statistics" else stats_rows(eid, table):
                if row["sum"] is None:
                    continue
                offset = math.fsum(event["excluded_increment_wh"] for event in unknown if event["start_ts"] <= row["start_ts"]) / factor
                bad_interval = any(event["start_ts"] <= row["start_ts"] < event["start_ts"] + 3600 for event in unknown)
                if offset:
                    change(table, row, {"sum": None if bad_interval else row["sum"] - offset},
                           "Quarantine impossible native-yield interval; true energy unknown and omitted rather than reconstructed", eid)

    result = {"year": year, "timezone": "America/Phoenix", "created_utc": datetime.now(ZoneInfo("UTC")).isoformat(),
              "changes": sorted([c for c in changes.values() if c["before"] != c["after"]], key=lambda c: (c["table"], c["entity"], c["id"])),
              "restore_changes": restore_changes,
              "incidents": sorted(incidents, key=lambda i: (i["kind"], i.get("entity", ""), i.get("table", ""), i.get("start_ts", i.get("timestamp", 0))))}
    db.close()
    return result


def audit(db_path, config, year):
    zone = ZoneInfo("America/Phoenix")
    begin = datetime(year, 1, 1, tzinfo=zone).timestamp()
    end = datetime(year + 1, 1, 1, tzinfo=zone).timestamp()
    entities = inventory(config)
    db = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    db.execute("PRAGMA query_only=ON")
    stats = read_rows(db, "SELECT id,statistic_id,unit_of_measurement,has_mean,has_sum FROM statistics_meta")
    historical = re.compile(r"^sensor\.(?:mppt_|dc_dc_|shore_power_|battery_shunt_|r_121|bat_[a-e]_|d_(?:voltage|current|power|battery|stored_energy|cycles|delta_voltage|runtime)$)")
    result = {"year": year, "timezone": str(zone), "observed_utc": datetime.now(ZoneInfo("UTC")).isoformat(),
              "database": str(db_path), "entities": entities, "metrics": [], "flagged_statistics": []}
    for metadata_id, eid, unit, has_mean, has_sum in stats:
        if eid not in entities and not historical.search(eid):
            continue
        metric = {"entity": eid, "metadata_id": metadata_id, "unit": unit,
                  "has_mean": has_mean, "has_sum": has_sum, "historical_alias_or_removed": eid not in entities}
        state_meta = read_rows(db, "SELECT metadata_id FROM states_meta WHERE entity_id=?", (eid,))
        if state_meta:
            sid = state_meta[0][0]
            first = read_rows(db, "SELECT last_updated_ts FROM states WHERE metadata_id=? AND last_updated_ts>=? AND last_updated_ts<? ORDER BY last_updated_ts LIMIT 1", (sid, begin, end))
            last = read_rows(db, "SELECT last_updated_ts FROM states WHERE metadata_id=? AND last_updated_ts>=? AND last_updated_ts<? ORDER BY last_updated_ts DESC LIMIT 1", (sid, begin, end))
            metric["state_metadata_id"] = sid
            metric["raw_start"] = first[0][0] if first else None
            metric["raw_end"] = last[0][0] if last else None
        bounds = conservative_bounds(eid, unit)
        metric["screening_bounds"] = bounds
        metric["screening"] = "bounds_and_distribution" if bounds else "distribution_only_no_verified_limit"
        for table in ("statistics", "statistics_short_term"):
            rows = read_rows(db, f"SELECT id,start_ts,mean,min,max,state,sum FROM {table} WHERE metadata_id=? AND start_ts>=? AND start_ts<? ORDER BY start_ts", (metadata_id, begin, end))
            extrema = [v for row in rows for v in row[3:5] if v is not None]
            metric[table] = {"count": len(rows), "start": rows[0][1] if rows else None,
                             "end": rows[-1][1] if rows else None,
                             "minimum": min(extrema) if extrema else None,
                             "maximum": max(extrema) if extrema else None,
                             "first_state": rows[0][5] if rows else None,
                             "last_state": rows[-1][5] if rows else None,
                             "first_sum": rows[0][6] if rows else None,
                             "last_sum": rows[-1][6] if rows else None}
            if bounds:
                for row in rows:
                    values = [v for v in row[2:5] if v is not None]
                    if any(not math.isfinite(v) or not bounds[0] - 1e-8 <= v <= bounds[1] + 1e-8 for v in values):
                        result["flagged_statistics"].append({"entity": eid, "table": table, "row_id": row[0],
                                                             "start_ts": row[1], "mean": row[2], "min": row[3], "max": row[4],
                                                             "bounds": bounds, "repair_confidence": "requires_raw_evidence"})
        result["metrics"].append(metric)
    result["entities_without_statistics"] = sorted(set(entities) - {m["entity"] for m in result["metrics"]})
    db.close()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, default=2026)
    parser.add_argument("--db", type=Path, default=Path("/config/home-assistant_v2.db"))
    parser.add_argument("--config", type=Path, default=Path("/config"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--apply", type=Path)
    mode.add_argument("--rollback", type=Path)
    args = parser.parse_args()
    if args.apply or args.rollback:
        plan = json.loads((args.apply or args.rollback).read_text(encoding="utf-8-sig"))
        print(json.dumps(apply_bundle(args.db, args.config, plan, rollback=bool(args.rollback))))
    else:
        print(json.dumps(build_plan(args.db, args.config, args.year) if args.plan
                         else audit(args.db, args.config, args.year), allow_nan=False, separators=(",", ":")))
