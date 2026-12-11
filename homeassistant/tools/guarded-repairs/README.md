# Guarded Home Assistant repairs

A small, standard-library Python tool for reapplying reviewed source repairs
after a known-version reinstall or update. It checks versions and exact file
bytes, recognizes an existing repair, retains private preimages, and refuses
unfamiliar input. It never connects to devices, downloads packages, reads HA
credentials, changes entity options, restarts services or publishes anything.

Use Python 3.13 or later. Stop the affected application before applying or
rolling back imported code, then activate it through your normal approved
management process. The tool does not replace Python modules already in memory.

## Included recipes

| Recipe | Supported input | Result |
| --- | --- | --- |
| `tuya-local-2026.10.0-polling.json` | Official Tuya Local 2026.10.0 source | Per-device background polling option, default 30 seconds, range 5–300; push retained; received-DP counters in diagnostics |
| `aiobmsble-0.33.0-cancellation.json` | Official aiobmsble 0.33.0; Bleak 3.1.0 installed | Connection readiness, same-client cancellation cleanup and fresh GATT discovery |
| `bms-ble-2.20.0-deadlines.json` | Official BMS BLE 2.20.0 coordinator; aiobmsble 0.33.0 and Bleak 3.1.0 | Bounded setup/poll/shutdown and one missing-characteristic retry within the poll deadline |
| `ha-2026.10.4-bleak-3.1-pins.json` | Exact HA 2026.10.4 source; Bleak 3.1.0 installed | Align three HA Bluetooth dependency pins with that installed wheel |

Recipes contain source edits and hashes, not a deployment's entities, addresses,
keys, captures or backups. [SOURCES.json](SOURCES.json) records upstream release,
commit, blob and artifact identities. Matching a version number alone is not
enough: every source file must also match a reviewed before or after hash.
Different versions, local edits and changed formatting can be refused.

The manager does **not** install the Bleak or aiobmsble wheels. Supply and verify
compatible dependencies separately, preferably in an isolated image before a
live change. The recorded artifact checksums do not authorize a download or
installation. Package installation is outside the file transaction.

The BMS cleanup budget is cooperative. The reviewed Redodo path has no alive
task; this is not an unconditional five-second guarantee for arbitrary plugins
that suppress cancellation. Battery models, capacities and sample values are
not configured by these recipes.

## Check, apply and roll back

All installation roots are explicit. Root names are aliases used by a recipe;
the examples below are illustrative administrator paths, not detected targets.

```sh
python3 manager.py check \
  --manifest recipes/tuya-local-2026.10.0-polling.json \
  --root config=/srv/homeassistant/config
```

The omitted command also means `check`. Check is read-only and does not create
a state directory. Its exit codes are:

| Code | Meaning |
| --- | --- |
| 0 | Every target already has the reviewed repair |
| 1 | Reviewed original or mixed original/repaired files; an application can be planned |
| 2 | Unsupported version or source; no target writes |
| 3 | Invalid input or controlled operation failure; inspect the result |

After stopping the affected application and reviewing a successful plan:

```sh
python3 manager.py apply \
  --manifest recipes/tuya-local-2026.10.0-polling.json \
  --root config=/srv/homeassistant/config \
  --state-dir /var/lib/nomad/repair-transactions
```

The BMS library recipe also needs the installed Python package directory:

```sh
python3 manager.py check \
  --manifest recipes/aiobmsble-0.33.0-cancellation.json \
  --root python=/opt/homeassistant/lib/python3.14/site-packages
```

The HA pin recipe needs both `python` and `core`; the coordinator recipe needs
both `python` and `config`. `core` is the directory containing `requirements_all.txt`
and the `homeassistant` source directory, not the configuration directory.

Apply prints a transaction directory. Keep it private and outside Git:

```sh
python3 manager.py rollback \
  --transaction /var/lib/nomad/repair-transactions/TRANSACTION_DIRECTORY \
  --root config=/srv/homeassistant/config
```

Supply the same root aliases used by that transaction. Rollback checks all
preimages, current hashes and version probes before restoring anything. An
upstream upgrade or intervening edit causes refusal. Do not force old files over
a new version or retry blindly after an error. Retained `transaction.json` and
preimages support a deliberate manual recovery, including an interrupted apply.
Backups are not pruned by this tool.

## Persistence and update integration

Source under an HA `/config` bind mount survives container recreation, but an
integration update can replace it. Python packages in a container layer can be
lost when the container is recreated. A `docker restart` alone does not test that
case. Keep repair recipes, the manager and transaction state on durable storage.

For automatic known-version restoration, an administrator can call `apply` from
the installation's **before-service-start** boundary. It must run before each HA
process starts, including an HA UI restart, after required offline dependencies
are available. A Docker-only initialization hook can miss an integration update
followed by an internal HA restart. Preserve and verify the installation's stock
launcher rather than replacing its allocation settings or shutdown semantics.

Choose an explicit unsupported-version policy. A refused recipe must not become
an automatic restart loop. A launcher can retain an actionable status and remain
idle until an administrator reviews the new version; it must still respond to
ordinary termination. No startup hook or timer is installed by this repository.

Pin and review the image you intend to use. Keep installation-specific launch
configuration, any offline wheels, status files, runtime-image checkpoints and
credentials outside Git. A checkpoint can contain private runtime data and must
not be published. Supporting an old known image does not imply that an arbitrary
future image or integration release has been tested.

## Transaction and concurrency boundary

Every file in a recipe is inspected before target mutation. Exact preimages and
a durable receipt are retained in mode-0700 directories with mode-0600 files.
Atomic file replacement preserves target mode and ownership. If a later write
fails, compensation restores recognized changed targets; unrecognized edits are
retained for manual recovery rather than overwritten.

All cooperating operators must use one state directory. A nonblocking advisory
lock serializes apply and rollback there, and apply repeats its plan after
acquiring the lock. Independent package updaters and another state directory are
outside that lock. Stop the application and coordinate writers; hashes are not
a multiwriter filesystem transaction or protection from a hostile root user.
Bundle application and a later service activation are separate operations.

## Validation

```sh
python3 -B -m unittest discover -s tests -v
```

Tests use synthetic installations and temporary files only. They cover version
and source refusal, no-op and mixed states, path escapes and symlinks, exact
backups, durable directory ordering, shared locks, rollback drift and failures
before and after a rename. Linux additionally exercises ownership/modes and FIFO
rejection. They perform no service, network, device or Git operations.

The recipes have also been exercised against their verified upstream inputs in
an isolated matching HA image. That checks source application and dependencies;
it is not hardware validation for another installation. Tuya DP counters report
received data, including repeated equal values, and do not establish a device's
physical measurement rate. Missing readings remain missing.

## Upstream notices

Tuya recipe snippets derive from [Tuya Local 2026.10.0](https://github.com/make-all/tuya-local/tree/2026.10.0).
Its notice is retained in [licenses/tuya-local-LICENSE.md](licenses/tuya-local-LICENSE.md).
The BMS recipes derive from [aiobmsble](https://pypi.org/project/aiobmsble/0.33.0/)
and [BMS BLE](https://github.com/patman15/BMS_BLE-HA/tree/2d2ca6a0857e7620b65f92c9d01976f8252c6cc7),
under Apache-2.0. The HA dependency-pin edits concern
[Home Assistant Core 2026.10.4](https://github.com/home-assistant/core/tree/2026.10.4),
under Apache-2.0. These are local downstream repairs, not upstream releases.
