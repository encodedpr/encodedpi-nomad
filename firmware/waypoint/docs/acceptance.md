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
