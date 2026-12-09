# Validation at initial repository integration

Performed in the Codex Cloud workspace before the initial push:

- 15 Python tests passed. They cover local Git preparation, patch application,
  preservation of existing trees, silent Kconfig omissions, optional crypto
  remaining uninstalled, source/config/overlay drift, export before a build,
  checksum manifests, omission of signing private keys, rejection of a bad
  package signature, rejection of another device's image, and passive health
  check failure reporting.
- `nomad.py check` verified all full source pins, feed definitions, and vendored
  SHA-256 values.
- Both GitHub workflows parsed as YAML.
- All three shell scripts passed `sh -n`.
- The OpenWrt device-tree patch passed `git apply --check` against upstream
  commit `64900e756efa667774214f9c6b17c113222e01f7`.
- All three kernel patches applied sequentially with `patch --fuzz=0` against
  their original files retrieved from `gregkh/linux` tag `v6.12.112`. The PCI ID
  patch applied with a line-number offset of 16; its context matched exactly.
- The pinned packages feed was inspected: `btop` exists; `fastfetch` does not,
  so the latter was omitted rather than leaving an unresolvable selection.

The package-signature and image-metadata tests use fixture tools to exercise
failure handling; they do not certify real output binaries. Source pins identify
inputs, not an independently verified reproducible binary result.

## Waypoint diagnostic tools update

The recipes and workflow names were changed to Waypoint. Fastfetch was added as
a custom package rather than an upstream feed selection. Its 2.72.0 release
archive SHA-256, Git tag commit, bundled yyjson source, license file and the
requested CMake option names were checked against upstream. btop, usbutils,
pciutils, and util-linux/lscpu were located in their pinned upstream sources.
All five tools are selected for images, and a separate `diagnostics` build mode
produces their user-space packages without a kernel build. The suite now has
16 passing tests, including coverage of this mode's selected build targets.
Renamed workflows parse as YAML, and the shell scripts pass syntax checks.

No connection or installation was performed after the user's instruction to
defer router access. The source checks do not establish cross-compilation or
runtime compatibility; those remain for the Skynet build and device acceptance.

Not performed: full OpenWrt `defconfig`/compilation, a Skynet runner registration,
signing-key recovery, a firmware release, a router connection, a flash, module
loading, or hardware acceptance. Exact video1 build inputs and custom runtime
services still need recovery before deployment. Future workflow results and
hardware acceptance records must be attached to their actual build/image hashes.

## Native uplink integration

Source/offline checks for this integration:

- 23 Python tests exercise preparation/export guards, exact-source compatibility
  overlay generation, original-backup exclusion and keep-rule validation,
  external package materialization, cellular recovery disable/threshold/cooldown,
  and Ethernet/cellular IPv6 selection.
- Three Node suites exercise Uplink Manager status, inline controls and adapter
  discovery/roles, including no writes on load or Cancel, stale/dirty/pending
  guards, LAN/VLAN safety, existing 5G/AP preservation and native checked apply.
- `scripts/check.sh` runs the source lock, Python, Node and shell syntax checks
  in hosted CI and the manual Skynet build preflight. It never contacts a router.
- The native package patch was checked with zero fuzz against its exact upstream
  Git revision, and the generated ModemManager view against its pinned LuCI
  source hash and both expected insertion points.

These source/materialization checks do not compile the native packages or prove
firmware runtime compatibility. Full firmware/package compilation and device
acceptance remain pending. No build dispatch, router login, flash, module
installation or live interface change was performed for this integration.

## Recheck after integration

The recheck found and corrected cold-page Wi-Fi configuration loading, stale
Wi-Fi ownership handling, the missing LuCI package discovery marker, the native
backend's architecture label, and missing image-option/video-core selections.
Feed installation is now limited to the requested packages and recursive
dependencies; installing every optional LuCI app exposed unrelated Kconfig
cycles. The native backend selects rpcd explicitly, and the helpers no longer
require ModemManager transitively; the image still selects MBIM/ModemManager.

The pinned OpenWrt packaging code signs indexes rather than each standalone APK.
The build now signs and verifies every unique APK before rebuilding indexes.
The pinned apk-tools adbsign implementation is invoked once per file because
its per-call signature state is not reset between arguments and it can log a
file failure while returning success. Verification failures stop completion.

Validation now includes 26 offline Python tests and all three Node suites,
including a regression that failed before the cold-load fix. Actual source
preparation and Kconfig resolution run in a separate hosted CI job; compilation
of firmware, cross-compilation of packages, module ABI verification and real
APK signing remain for Skynet. No router access or flashing is part of the
recheck. The Cloud configuration audit uses user-owned host tools; no system
package installation or target firmware compilation is required.

The real pinned source configuration was also resolved in Cloud after supplying
host dependencies in a user-owned prefix. All requested positive selections
resolved, including the five diagnostic tools, ModemManager/MBIM, native
multi-WAN/UI, RTL8153 driver/firmware, and UVC/video-core. Source/feed fingerprints
and the backup overlay passed validation. Uninstalled excluded packages have no
Kconfig symbol; the checker now treats absence as disabled while rejecting both
`y` and `m` for exclusions. Required positive selections remain strict.
Preparation rejects recursive Kconfig dependencies. Optional dependency warnings
from unselected upstream features remain; they are not enabled in this target.
