# Waypoint diagnostic tools

The router's new project name is **Waypoint**, with `waypoint` as the intended
hostname. A first-boot default names newly provisioned images `waypoint` when
their name is still OpenWrt/Nomad. Existing configured hostnames are preserved;
repository naming does not change a live device's hostname.

| Command | OpenWrt package | Recipe |
|---|---|---|
| `fastfetch` | `fastfetch` 2.72.0 | Custom [`packages/fastfetch/Makefile`](../packages/fastfetch/Makefile) |
| `btop` | `btop` 1.4.7 | Pinned packages feed: `admin/btop/Makefile` |
| `lsusb` | `usbutils` 019 | Pinned packages feed: `utils/usbutils/Makefile` |
| `lscpu` | `lscpu`, from util-linux 2.41.5 | Pinned OpenWrt: `package/utils/util-linux/Makefile` |
| `lspci` | `pciutils` | Pinned packages feed: `utils/pciutils/Makefile` |

All five are selected in `configs/gl-x3000.config`. Existing upstream recipes
remain pinned through `sources.lock.json`; they are not copied and allowed to
drift independently. Fastfetch's version, source commit, download URL and
SHA-256 are recorded there too. The source archive hash was verified locally.

Fastfetch uses its bundled yyjson library and a musl build. Desktop/GPU/image
libraries and Lua are disabled. Its default terminal display focuses on OS,
CPU, memory, storage, uptime, and local addresses. It does not run on SSH login
or change shell startup files automatically.

## Build packages on Skynet

Use the [normal preparation/signing setup](../README.md), then choose
`diagnostics` in **Waypoint firmware build**, or run:

```sh
python3 firmware/waypoint/scripts/nomad.py prepare --work "$BUILD_ROOT"
python3 firmware/waypoint/scripts/nomad.py build --work "$BUILD_ROOT" \
  --signing-dir "$HOME/.config/nomad/signing" --mode diagnostics --jobs 8
python3 firmware/waypoint/scripts/nomad.py export --work "$BUILD_ROOT" \
  --output "$BUILD_ROOT/export"
```

Use a new `BUILD_ROOT` and a new export directory as described in the main guide.
This mode builds user-space packages rather than kernel modules or a firmware
image. Dependencies such as libstdc++, libusb, libudev, USB IDs, and libsmartcols
are resolved by OpenWrt's package dependency graph.

## Install later on the existing router

No connection or installation was performed for this request. From a trusted
terminal on a machine connected to the router's LAN, first inspect:

```sh
ubus call system board
apk --print-arch
for tool in fastfetch btop lsusb lscpu lspci; do command -v "$tool" || true; done
apk add --simulate btop usbutils lscpu pciutils
```

The simulation establishes whether the router's currently configured feeds can
provide the four standard packages and which dependencies would change. If the
plan is appropriate, install with the same command without `--simulate`.
Fastfetch needs the custom package unless the router's own feed already offers
one. Transfer a verified signed build archive through the trusted administration
path, retain its directory structure, and use matching signed repositories as
described in the main guide. Review the simulated transaction before installing
the built packages. Do not force dependencies, disable signature checks, or run
a general system upgrade to obtain these tools.

The existing router must trust the package signing key; use the existing key
when possible. Never send private signing keys or SSH credentials through chat.

After installation, check `fastfetch --version`, `btop --version`, `lsusb`,
`lscpu`, and `lspci`. Run `btop` interactively in a terminal to check rendering.
Hardware inventories and CLI versions do not establish cellular/failover health;
use the separate passive health check when router access is available.
