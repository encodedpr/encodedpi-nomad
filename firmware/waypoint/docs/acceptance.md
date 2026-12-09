# Waypoint acceptance and recovery

Before replacing the working image, recover the exact video1 build records and
compare its resolved configuration, patches, files overlay, installed package
list, public signing key, and HA/camera services with this recipe. Record every
intentional difference. Preserve old build trees and their signing identity.

Keep the existing known-good firmware and its matching packages, a private
configuration backup, and the device-specific GL-X3000 recovery procedure on a
separate administration machine. Test recovery access with Ethernet before
depending on a new image. Bootloader and modem-firmware changes are separate
operations and are not part of this build system.

Run hardware acceptance on a spare device or during an agreed maintenance
window with local recovery access. Record the image's SHA-256 and the source
commit beside test results. Never include credentials or private backups in a
public release.

| Check | Evidence required |
|---|---|
| Image identity | GL-X3000 image metadata and SHA-256 agree with the build archive |
| Kernel/modules | Installed kernel dependency, package ABI, vermagic and signatures agree |
| LAN management | Ethernet, DHCP, DNS, SSH and LuCI reachable after a reboot |
| Wi-Fi | Both intended bands work, security configured, no unexpected open SSIDs |
| 5G | Modem enumerates, generic MBIM path connects, cellular traffic passes |
| IPv6 | Confirm independently on each intended uplink; registration is insufficient |
| Ethernet preference | Normal routing uses Ethernet while cellular stays available |
| Failover | In an authorized outage test, WAN loss moves traffic to cellular and restoration returns preference |
| Native multi-WAN | Only native backend/UI installed; correct policy and status APIs; no duplicate helpers or nftables chains |
| USB Ethernet | RTL8153 binds to r8152 with correct firmware/module ABI; no role assigned until explicitly chosen |
| Uplink controls | Cancel is unchanged; pending changes protected; checked apply rollback works; AP and 5G settings retained |
| Backup retention | Keep rule is mode 0644; private archive excluded from image; original files appear in a separately secured configuration backup |
| PCIe stability | Root-port boot argument and endpoint power setting present; sustained traffic avoids stalls |
| Camera/HA | Actual capture and existing Home Assistant monitoring/control work |
| Optional services | AdGuard/Travelmate remain disabled until deliberately provisioned |
| Crypto | Safexcel availability separated from actual use; no global OpenSSL activation |

`sh firmware/waypoint/scripts/healthcheck.sh` is intended to be run locally on the
router after copying that script there. It performs passive checks only, using
the existing `wan` and `wwan` interface names. It makes no connection itself.
An LTE-only location can fail the 5G check even when cellular Internet works;
record that environment rather than altering radio settings to satisfy a test.
It does not simulate an outage or prove failover.

The default exported manifest says `hardware_tested: false`. Keep a separate
dated acceptance record tied to the exact image digest; do not modify the
checksummed build archive merely to claim successful tests. Promote a draft
release only after the relevant checks pass and retain the previous release.

The backup retention test is for a future authorized maintenance task. Inspect
the completed image's filesystem and a configuration backup listing without
publishing private contents. The original directory must exist before an
upgrade; a keep rule cannot recreate it. Do not discard configuration when
preservation is required. Test both WAN loss and recovery, IPv4 and IPv6,
watchdog disabled state/cooldown, reboot persistence, and USB hotplug without
changing the role of a live port. No such device tests are run by repository CI.
