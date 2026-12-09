# Waypoint / Nomad firmware

A maintained OpenWrt build recipe for the **GL.iNet GL-X3000 (Spitz AX)**,
alongside encodedpi's existing Home Assistant configuration. GitHub stores the
recipe, checks it, and resolves the pinned OpenWrt configuration; **Skynet builds Linux firmware**. Deployment is manual.

## What is included

- Official OpenWrt `v25.12.6`, pinned to commit
  `64900e756efa667774214f9c6b17c113222e01f7`.
- Every upstream package feed pinned to its release commit in `sources.lock.json`.
- Reviewed RM520N PCI ID, PCIe power management, MHI receive-header, and skb
  patches from the pinned Jeeves reference. See [patch provenance](patches/README.md).
- MHI/MBIM, ModemManager, LuCI, USB UVC camera support, and Safexcel driver.
- Pinned native nftables multi-WAN (`mwan3-nft`), Uplink Manager 0.4.0-r3,
  Ethernet-first / 5G-backup defaults, IPv6 preference and bounded cellular recovery.
- RTL8152/RTL8153 USB Ethernet driver and firmware, rebuilt for each image's ABI.
  Uplink Manager detects free adapters and offers explicit WAN or LAN roles.
- Original GL.iNet backup keep rule; private backup contents are never embedded.
  See [uplink integration and provenance](docs/uplink-integration.md).
- AdGuard Home and Travelmate installed but disabled at first boot; vnStat2 UI.
- Optional cryptodev/OpenSSL integration built as packages, not installed in the
  image. Safexcel is not enabled globally for OpenSSL.
- A small `nomad-release` package, passive health checks, build records,
  package-signature checks, and GL-X3000 image-metadata validation.
- `fastfetch`, `btop`, `lsusb`, `lscpu`, and `lspci`; see the
  [diagnostic tools recipes and installation guide](docs/diagnostic-tools.md).

**This is a new build candidate, not a captured copy of the router's installed
`25.12.6-x3000-video1` firmware.** The Router Upgrades chat supplied source pins,
patch references, and requirements. The later Uplink Manager source and policy helpers have been recovered from
those records and integrated. The exact video1 `.config`, complete local patch
set, management/HA and camera services, signing identity, and private runtime
configuration still need reconciliation before
using this image to replace the working router. A newer OpenWrt base should be
evaluated as a separate source/patch update, not silently substituted here.

The historical installed kernel was `6.12.112`, with compatibility hash
`6c3cf4978325310bdc536b0eaae20dd3`. That is a **historical reference**, not an
assertion that this recipe's packages match the running router. The actual new
ABI is read from the completed build and recorded in `build-manifest.json`.

## Local checks

From the repository root:

```sh
sh firmware/waypoint/scripts/check.sh
```

These check source locks and behavior without compiling Linux. GitHub runs them
on a hosted runner for pushes and pull requests. A separate hosted job prepares
the real pinned sources and resolves Kconfig without compiling firmware. The offline tests use local Git fixtures
for source preparation and patching; they do not substitute for a real firmware
build or hardware tests.

## Build on Skynet

Use Python 3 and Node.js 22 for offline checks. Use an unprivileged Linux x86_64 build account, with at least 8 GB available RAM
and 40 GB free disk. Install OpenWrt build dependencies before using the workflow.
For a Debian/Ubuntu host, the usual starting set is:

```sh
sudo apt-get install build-essential clang flex bison gawk gcc-multilib \
  g++-multilib gettext git libncurses-dev libssl-dev python3 python3-setuptools \
  rsync unzip zlib1g-dev file wget curl zstd subversion swig time
```

Check [OpenWrt's build prerequisites](https://openwrt.org/docs/guide-developer/toolchain/install-buildsystem)
against Skynet's actual distribution. Builds do not run package installation or
`sudo` automatically.

Keep a stable, backed-up signing directory **outside the checkout** containing:

```text
private-key.pem   APK ECDSA private key
public-key.pem    matching APK public key
key-build        usign private key
key-build.pub    matching usign public key
```

Prefer the existing router signing identity once recovered and verified. If
creating a new distribution identity, generate keys locally on Skynet (with
OpenSSL and `usign`) and retain their backup. Changing signing identities requires
an explicit trust migration on devices. No private key belongs in GitHub
artifacts, logs, this repository, or this chat.

Example with a verified signing directory already available:

```sh
git clone https://github.com/encodedpr/encodedpi-nomad.git
cd encodedpi-nomad
BUILD_ROOT="$HOME/builds/nomad-$(date -u +%Y%m%dT%H%M%SZ)"
python3 firmware/waypoint/scripts/nomad.py prepare --work "$BUILD_ROOT"
python3 firmware/waypoint/scripts/nomad.py build --work "$BUILD_ROOT" \
  --signing-dir "$HOME/.config/nomad/signing" --jobs 8
python3 firmware/waypoint/scripts/nomad.py export --work "$BUILD_ROOT" \
  --output "$BUILD_ROOT/export"
```

Preparation refuses an existing work directory, applies patches with context
checks, verifies feed commits, recursively installs only the curated feed package
selection, resolves Kconfig, and rejects lost selections. Commands use the
OpenWrt-required umask 022. After compilation, every APK is explicitly signed
and verified before signed repository indexes are rebuilt.
The build checks that sources, overlays, and configuration have not changed.
Outputs retain the exact resolved config, recipe, feed pins, source-change
fingerprints, kernel ABI, public keys, build host/time, compiler version, and
SHA-256 manifest. Bootloader artifacts are not exported.

`--mode packages` compiles the optional cryptodev/OpenSSL package set under the
same prepared kernel configuration. It does not discover or reconstruct the
running router's ABI. To add a new kernel feature, change the recipe and build a
new image and package set together.

`--mode diagnostics` builds the five requested user-space tools and their
dependencies without compiling a kernel image. It exports a signed package set
with no kernel ABI requirement; it still requires a package compatibility review
on the installed router. Fastfetch 2.72.0 has its own hash-pinned recipe because
it is absent from the pinned upstream feed. The other tools use upstream recipes.

## GitHub Actions on Skynet

1. Add a dedicated repository runner on Skynet using **Settings → Actions →
   Runners → New self-hosted runner**, with labels `self-hosted, linux, x64, skynet`.
2. Set `NOMAD_SIGNING_DIR` in the runner service's environment to the protected
   signing directory. Restart that runner service after changing its environment.
3. Run **Waypoint firmware build** from `main`, choosing `image`, `packages`,
   or `diagnostics`.
4. Download `waypoint-build` from the completed run. Optionally request a draft
   GitHub release when starting the workflow. Drafts retain candidates beyond
   the 30-day Actions artifact retention period.

Only manual dispatch from `main` uses Skynet. Pull requests never execute on the
self-hosted runner. A run creates its own work directory, preserves old builds,
and performs no router login, flash, interface change, or service restart.
No runner has been registered by adding these files.

## Package repositories and updates

Custom kernel modules cannot use the official OpenWrt kernel feed. The image's
`distfeeds.list` is intentionally empty: its matching signed package repositories
are retained in the build archive under `packages/` and `target-packages/`.
This also prevents accidental mixing of the locally built OpenSSL packages with
packages from another build.

On a separate administration host, serve the **unmodified directory tree** over
HTTPS. Verify `SHA256SUMS` from a trusted copy and use the public key associated
with that build. Add the actual `packages.adb` index URLs to a local
`/etc/apk/repositories.d/nomad.list` on the intended device. The URLs depend on
where you host the archive; this repository does not assume a Pages site or
publish one. Use release-specific paths and retain earlier package sets.

Before any installation on the existing router, compare its full kernel package
dependency with the built package metadata, including the compatibility hash.
`uname -r` alone is insufficient. Do not force dependencies or disable signature
checks to install a mismatching module.

## Hardware acceptance and rollout

See [acceptance and recovery](docs/acceptance.md). The packaged multi-WAN baseline
uses `wan` first, `wwan` as cellular backup, and a `wan6` health tracker for the
separate IPv6 controller. Existing saved UCI configuration must be preserved and
reviewed during any future upgrade. No first-boot script overwrites network,
wireless, firewall, carrier/APN settings, or existing multi-WAN configuration.
A fresh device still needs its private cellular and firewall configuration
supplied locally. The ModemManager UI exposes the working `ipv4|ipv6` MBIM mode
without forcing a change to the device's existing setting. Historical settings
and hardware assumptions are recorded in the integration document.

Never treat a source check, successful compilation, or QEMU boot as proof that
the real modem, Wi-Fi, camera, and failover work. This repository's workflows
stop at producing a candidate and optional draft release.
