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
