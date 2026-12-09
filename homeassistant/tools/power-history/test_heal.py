import unittest
import sqlite3
import tempfile
import json
from unittest.mock import patch
from pathlib import Path

from decimal import Decimal
from heal import apply_bundle, apply_plan, corrected_restore, energy_excess_events, isolated_spikes, known_yaml_nodes, layer_offset, touched_buckets, weighted_stats


class IsolatedSpikeTests(unittest.TestCase):
    def test_recorded_mppt_spike(self):
        rows = [(1, 1796310309.516399, "35"),
                (2, 1796310312.501420, "19006"),
                (3, 1796310313.588951, "35")]
        self.assertEqual(isolated_spikes(rows, 0, 2000, 30),
                         [{"id": 2, "timestamp": rows[1][1], "before": "19006", "after": "35"}])

    def test_missing_neighbor_is_not_reconstructed(self):
        self.assertEqual(isolated_spikes([(1, 0, "unavailable"), (2, 1, "19006"),
                                         (3, 2, "35")], 0, 2000, 30), [])

    def test_sustained_and_unbounded_events_are_not_reconstructed(self):
        self.assertEqual(isolated_spikes([(1, 0, "35"), (2, 1, "19006"),
                                         (3, 2, "19006"), (4, 3, "35")], 0, 2000, 30), [])
        self.assertEqual(isolated_spikes([(1, 0, "35"), (2, 120, "19006"),
                                         (3, 121, "35")], 0, 2000, 30), [])

    def test_legitimate_step_is_unchanged_and_replay_is_idempotent(self):
        valid = [(1, 0, "35"), (2, 1, "900"), (3, 2, "900")]
        self.assertEqual(isolated_spikes(valid, 0, 2000, 30), [])
        healed = [(1, 0, "35"), (2, 1, "35"), (3, 2, "35")]
        self.assertEqual(isolated_spikes(healed, 0, 2000, 30), [])


class RepairTests(unittest.TestCase):
    def test_known_yaml_chain_is_included_and_changed_source_is_rejected(self):
        text = """sensor:
  - platform: integration
    source: sensor.mppt_70_power
    unique_id: mppt_70_lifetime_integrated_energy
    unit_prefix: k
    round: 4
    method: left

utility_meter:
  mppt_70_solar_energy_today:
    source: sensor.mppt_70_lifetime_integrated_energy
    unique_id: mppt_70_solar_energy_today
    cycle: daily
"""
        registry = [{"entity_id": "sensor.mppt_70_lifetime_integrated_energy", "platform": "integration"},
                    {"entity_id": "sensor.mppt_70_solar_energy_today", "platform": "utility_meter",
                     "unique_id": "mppt_70_solar_energy_today_single_tariff"}]
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder)
            (config / "packages").mkdir()
            path = config / "packages/power_energy_sensors.yaml"
            path.write_text(text)
            self.assertEqual(known_yaml_nodes(config, registry)["sensor.mppt_70_solar_energy_today"]["inputs"],
                             ["sensor.mppt_70_lifetime_integrated_energy"])
            path.write_text(text.replace("    source: sensor.mppt_70_power", "    source: sensor.other"))
            with self.assertRaises(ValueError):
                known_yaml_nodes(config, registry)

    def test_known_net_formula_dependency_is_included_and_changed_sign_is_rejected(self):
        solar = """sensor:
  - platform: integration
    source: sensor.mppt_70_power
    unique_id: mppt_70_lifetime_integrated_energy
    unit_prefix: k
    round: 4
    method: left

utility_meter:
  mppt_70_solar_energy_today:
    source: sensor.mppt_70_lifetime_integrated_energy
    unique_id: mppt_70_solar_energy_today
    cycle: daily
"""
        formula = """      - name: Van Net Power Balance
        unique_id: van_net_power_balance
        state: >
          {{ (states('sensor.mppt_70_power') | float(0)
            + states('sensor.shore_power_30a_output_power_1') | float(0)
            + states('sensor.dc_dc_xs_output_power') | float(0)
            - states('sensor.power_consumption') | float(0)) | round(1) }}
"""
        registry = [{"entity_id": "sensor.mppt_70_lifetime_integrated_energy", "platform": "integration"},
                    {"entity_id": "sensor.mppt_70_solar_energy_today", "platform": "utility_meter", "unique_id": "mppt_70_solar_energy_today_single_tariff"},
                    {"entity_id": "sensor.van_net_power_balance", "platform": "template", "unique_id": "van_net_power_balance"}]
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder)
            (config / 'packages').mkdir()
            (config / 'packages/power_energy_sensors.yaml').write_text(solar)
            path = config / 'packages/van_derived_sensors.yaml'
            path.write_text(formula)
            self.assertIn('sensor.power_consumption', known_yaml_nodes(config, registry)['sensor.van_net_power_balance']['inputs'])
            path.write_text(formula.replace("- states('sensor.power_consumption')", "+ states('sensor.power_consumption')"))
            with self.assertRaises(ValueError):
                known_yaml_nodes(config, registry)

    def test_time_weighted_mean_preserves_real_step(self):
        self.assertEqual(weighted_stats([(0, "10"), (10, "20")], 0, 30),
                         {"mean": 50 / 3, "min": 10.0, "max": 20.0})

    def test_float_reduction_is_stable_across_python_sum_versions(self):
        result = weighted_stats([(0, "1e16"), (1, "1"), (2, "-1e16")], 0, 3)
        self.assertEqual(result["mean"], 1 / 3)

    def test_apply_is_idempotent_and_rollback_restores_exact_preimage(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.db"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE states (state_id INTEGER PRIMARY KEY,state TEXT,metadata_id INTEGER,last_updated_ts REAL)")
            db.execute("INSERT INTO states VALUES (7,'19006',42,1.5)")
            db.commit(); db.close()
            plan = {"changes": [{"table": "states", "id": 7, "identity": {"metadata_id": 42,"last_updated_ts": 1.5},
                                  "before": {"state": "19006"}, "after": {"state": "35"}}]}
            self.assertEqual(apply_plan(path, plan), {"changed": 1, "already_correct": 0})
            self.assertEqual(apply_plan(path, plan), {"changed": 0, "already_correct": 1})
            self.assertEqual(apply_plan(path, plan, rollback=True), {"changed": 1, "already_correct": 0})
            db = sqlite3.connect(path)
            self.assertEqual(db.execute("SELECT state FROM states WHERE state_id=7").fetchone()[0], "19006")
            db.close()

    def test_drift_aborts_whole_transaction(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.db"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE states (state_id INTEGER PRIMARY KEY,state TEXT,metadata_id INTEGER,last_updated_ts REAL)")
            db.executemany("INSERT INTO states VALUES (?,?,42,1.5)", [(1, "19006"), (2, "changed")])
            db.commit(); db.close()
            plan = {"changes": [{"table": "states", "id": i, "identity": {"metadata_id": 42,"last_updated_ts": 1.5},
                                  "before": {"state": "19006"}, "after": {"state": "35"}}
                                 for i in (1, 2)]}
            with self.assertRaisesRegex(ValueError, "preimage"):
                apply_plan(path, plan)
            db = sqlite3.connect(path)
            self.assertEqual(db.execute("SELECT state FROM states WHERE state_id=1").fetchone()[0], "19006")
            db.close()

    def test_cross_boundary_spike_touches_both_buckets(self):
        self.assertEqual(list(touched_buckets(299, 301)), [0, 300])

    def test_partial_statistics_repair_is_not_applied_twice(self):
        correction = Decimal("0.0057")
        self.assertEqual(layer_offset(0.0084, 0.0084, correction), correction)
        self.assertEqual(layer_offset(0.0027, 0.0084, correction), 0)
        with self.assertRaises(ValueError):
            layer_offset(0.2, 0.0084, correction)

    def test_restore_keeps_rounded_source_and_unrounded_accumulator_consistent(self):
        doc = {"data": [{"state": {"entity_id": "source", "state": "267.9521"},
                          "extra_data": {"native_value": {"decimal_str": "267.9521"},
                                         "last_valid_state": "267.9520534694427777777707692"}}]}
        changes = [{"entity": "source", "path": path, "before": before,
                    "after": str(Decimal(before) - Decimal("0.0057"))}
                   for path, before in [(["state", "state"], "267.9521"),
                                        (["extra_data", "native_value", "decimal_str"], "267.9521"),
                                        (["extra_data", "last_valid_state"], "267.9520534694427777777707692")]]
        result, count = corrected_restore(doc, changes)
        self.assertEqual(count, 3)
        data = result["data"][0]
        self.assertEqual(Decimal(data["state"]["state"]), round(Decimal(data["extra_data"]["last_valid_state"]), 4))
        self.assertEqual(corrected_restore(result, changes)[1], 0)
        self.assertEqual(corrected_restore(result, changes, rollback=True)[0], doc)
        old = Decimal(doc["data"][0]["extra_data"]["last_valid_state"])
        new = Decimal(data["extra_data"]["last_valid_state"])
        self.assertEqual(round(old + Decimal(".001234"), 4) - Decimal("267.9521"),
                         round(new + Decimal(".001234"), 4) - Decimal("267.9464"))

    def test_missing_measurements_are_not_silently_averaged(self):
        with self.assertRaises(ValueError):
            weighted_stats([(0, "10"), (10, "unavailable")], 0, 30)

    def test_daily_meter_duplicate_reset_is_removed_but_healthy_delta_is_kept(self):
        target = [{"start_ts": 0, "state": 1000, "sum": 2000},
                  {"start_ts": 3600, "state": 0, "sum": 3000},
                  {"start_ts": 7200, "state": 100, "sum": 3100}]
        events = energy_excess_events(target, {0: 5000, 3600: 5000, 7200: 5100}, 1500)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["excess_wh"], 1000)

    def test_catastrophic_meter_jump_requires_contiguous_source_evidence(self):
        target = [{"start_ts": 0, "state": 1829, "sum": 412928},
                  {"start_ts": 3600, "state": 250805423, "sum": 252911352}]
        self.assertEqual(len(energy_excess_events(target, {0: 250000, 3600: 250100}, 1500)), 1)
        self.assertEqual(energy_excess_events(target, {3600: 250100}, 1500), [])

    def test_failed_restore_rename_reverts_only_rows_changed_by_this_attempt(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder)
            (config / ".storage").mkdir()
            restore = {"data": [{"state": {"entity_id": "source", "state": "5"}}]}
            restore_path = config / ".storage/core.restore_state"
            restore_path.write_text(json.dumps(restore))
            path = config / "db.sqlite"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE states (state_id INTEGER PRIMARY KEY,state TEXT,metadata_id INTEGER,last_updated_ts REAL)")
            db.executemany("INSERT INTO states VALUES (?,?,42,1.5)", [(1, "35"), (2, "19006")])
            db.commit(); db.close()
            plan = {"changes": [{"table": "states", "id": i,
                                  "identity": {"metadata_id": 42,"last_updated_ts": 1.5},
                                  "before": {"state": "19006"}, "after": {"state": "35"}} for i in (1, 2)],
                    "restore_changes": [{"entity": "source", "path": ["state", "state"],
                                         "before": "5", "after": "4"}]}
            with patch("heal.os.replace", side_effect=OSError("rename failure")):
                with self.assertRaises(OSError):
                    apply_bundle(path, config, plan)
            db = sqlite3.connect(path)
            self.assertEqual(db.execute("SELECT state FROM states ORDER BY state_id").fetchall(), [("35",), ("19006",)])
            db.close()
            self.assertEqual(json.loads(restore_path.read_text()), restore)


if __name__ == "__main__":
    unittest.main()
