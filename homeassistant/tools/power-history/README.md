# Power history repair

`heal.py` audits the configured Victron devices, battery banks, their dependent helpers, and historical recorder statistics. It prints an audit or an exact repair plan; it writes the database only with `--apply` or `--rollback`.

This is a maintenance tool for this installation's Home Assistant recorder schema and reviewed 2026 incidents. Its entity mappings, physical limits, and incident-specific corrections need review before use on a different installation or year. It does not change Bluetooth sampling or filter future readings, and it is not an automatic repair service.

It discovers UI helpers from the registries and validates explicit YAML profiles for the solar integral, daily solar meter, and Van Net Power Balance. Those profiles must match the deployed configuration; this tool does not parse arbitrary YAML dependencies.

## Requirements

- Python 3.9 or later with SQLite and the `America/Phoenix` timezone available. The Home Assistant Linux environment provides these; a Windows Python installation may lack timezone data.
- Access to the recorder SQLite database and its matching `/config` directory, including entity/device registries and `.storage/core.restore_state`.
- A private output directory outside this repository. Audits, plans, backups, and restore data contain runtime information and must not be committed.

Run the commands below from this directory on the machine holding the database. Replace the example paths with the actual deployed paths. A stopped Home Assistant container cannot run `docker exec`; use host Python with its mounted configuration path, or an existing suitable maintenance environment.

## Audit and preview

These commands open the database read-only:

```sh
python3 heal.py --year 2026 --db /path/to/config/home-assistant_v2.db --config /path/to/config > /private/output/audit-2026.json
python3 heal.py --year 2026 --db /path/to/config/home-assistant_v2.db --config /path/to/config --plan > /private/output/repair-plan-2026.json
```

Review the selected entities, retained coverage, incidents, row identities, before/after values, and restore changes. Raw samples may have been purged while hourly statistics remain. A screening flag alone is not evidence for an automatic correction.

Exercise the reviewed plan against a disposable SQLite fixture before applying it:

```sh
python3 verify_plan.py /private/output/repair-plan-2026.json
```

This checks the planned rows and restore fields, a second apply, and exact rollback. It does not modify the deployed database or establish that the proposed corrections are physically justified.

The repair rules distinguish:

- Isolated impossible measurements with sufficient retained evidence for a replacement.
- Older contaminated aggregates that become gaps, with their originals retained in the plan and backup.
- Demonstrated duplicate or impossible utility-meter increments corroborated by source-counter history.
- Explicitly reviewed native-counter intervals whose true energy is unknown and is excluded rather than invented.

Legitimate steps, missing evidence, unverified shunt load limits, and battery-health calibration above 100% must not be treated as generic outliers. Earlier partial repairs are checked separately for raw values, statistics, and restored counters. Review recorded reset boundaries and units; today's timezone schedule does not establish historical reset times.

## Apply a reviewed plan

1. Cleanly stop Home Assistant and verify it has stopped. Do not edit the live recorder or restore file.
2. Back up the stopped recorder database and matching `.storage/core.restore_state` together. Retain the deployed tool, exact plan, and checksums with that backup, outside Git.
3. Generate the final plan against the stopped snapshot and review it. An earlier preview may no longer match the final saved state.
4. Apply that exact plan:

   ```sh
   python3 heal.py --db /path/to/config/home-assistant_v2.db --config /path/to/config --apply /private/output/repair-plan-2026.json
   ```

5. Verify the changed rows and restore values, then start Home Assistant. Check the affected current counters, the next real source update, and the next completed five-minute statistics period for an unintended jump or reset.

The application checks row identity and before/after values and refuses drift. Reapplying an unchanged plan to unchanged repaired data is idempotent. Generate and review a new plan for a later maintenance run; do not assume an old plan remains applicable after normal recording resumes.

Database and restore-file changes span two files. Retain the matching backup for recovery from interruption between them. The tool does not stop/start Home Assistant or create a full backup for you.

## Rollback

Stop Home Assistant before rollback and retain a matching snapshot of its current state:

```sh
python3 heal.py --db /path/to/config/home-assistant_v2.db --config /path/to/config --rollback /private/output/repair-plan-2026.json
```

Rollback checks that affected values still match the recorded repair. If normal operation or another repair has changed them, investigate the drift rather than forcing the old plan. Restore the matching database/restore backup only as a separate, reviewed recovery operation; doing so also discards recordings made after that backup.

## Tests

The synthetic tests do not access Home Assistant or a deployed database:

```sh
python3 -m unittest discover -s . -p 'test_*.py' -v
```
