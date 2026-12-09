# LuCI Uplink Manager 0.4.0

Inline controls for a mobile OpenWrt router, using native LuCI forms, UCI and iwinfo. The application owns its view, three small helper modules, menu and ACL. It does not replace the routing engine or start a daemon.

Open **Network -> Uplink Manager**, `/cgi-bin/luci/admin/network/uplinks`.

## Controls

- **Detected interfaces:** unused Ethernet devices and configured, eligible WAN connections appear automatically, including hotplugged USB adapters after their driver binds. Use as WAN opens a native dialog with a configurable backup priority; configured logical uplinks retain Add to failover. Bridge into LAN offers a separate confirmation for adding a free Ethernet adapter to the existing LAN bridge. Detection never starts DHCP or changes routing; only Add and apply stages configuration. LAN/bridge/AP devices and already-owned or addressed raw devices are protected. A carrier indicator is not an Internet health test.

- **IPv4 priority:** editable member priorities and weights on the page. Ethernet keeps its current preferred priority; backup priorities must be larger. Equal backup priorities share new policy-routed connections according to weight. Existing sessions may need to reconnect after failover.
- **Health checks:** expand Ethernet, cellular or Ethernet IPv6 to edit probe targets, consecutive failure/recovery counts, required successful targets, normal/failing/recovery intervals and timeout. Apply validates the native LuCI form.
- **Wi-Fi:** choose an enabled radio, Scan Wi-Fi, select Connect, or enter an SSID manually. WPA2-Personal, WPA3-Personal, mixed WPA2/WPA3, OWE and open networks are supported. Enterprise/unknown security is rejected rather than downgraded. The password is masked and never included in logs. SSID whitespace is preserved, with a 32 UTF-8 byte limit.
- **Saved connection:** reconnect the add-on-owned profile without showing its password, or disconnect while retaining its credentials. This connector manages one saved upstream profile; it is not a replacement for Travelmate's multi-profile roaming.

The page only reads status at load. Scanning and configuration changes require explicit buttons. Live status polling never replaces editable form DOM. Apply/Connect refuse pre-existing pending UCI changes instead of silently committing another task's edits. Priority/health edits must be applied or reset before connecting Wi-Fi or adding an uplink. Discovery reads fresh snapshots without unloading the active form cache and revalidates device identity and ownership before staging changes.

Saved changes refresh LuCI's change metadata, then invoke `ui.changes.apply(true)` for native checked apply and connectivity rollback. This starts an asynchronous apply; live health/selection indicates the resulting connection state. It does not claim association succeeded when a request was merely sent.

## Wi-Fi setup and preservation

Connect plans/validates all changes before staging them. It creates DHCP IPv4 `network.wifiwan`, adds it to the existing masquerading WAN firewall zone, creates owned station `wireless.um_wifi`, and adds an IPv4 mwan3 tracker/member to `wan_failover`. New Wi-Fi defaults after existing backup members; the dialog allows an explicit lower-priority-than-Ethernet ranking. Route metrics must be unique and larger than Ethernet. Existing AP sections, cellular `network.wwan`, Ethernet settings and existing primary/backup member priorities remain unchanged. Name collisions and conflicting existing profiles are rejected.

No Travelmate setup command is run, and Travelmate stays in its current state. The native setup command has immediate commit/reload behavior unsuitable for this protected staged workflow. Existing Travelmate-owned profiles sharing wifiwan require management outside this single-profile connector; they are not overwritten.

Applying Wi-Fi changes can briefly interrupt AP clients on the shared radio and can change its channel. Wi-Fi uplink here is IPv4; the existing router's existing IPv6 controller continues preferring Ethernet and using cellular on failure.

## Adapter roles

Unused raw Ethernet adapters offer two explicit roles:

- **Use as WAN:** DHCP IPv4, WAN firewall assignment, health tracking and configurable failover priority.
- **Bridge into LAN:** append that adapter to the current LAN bridge's ports. Connected devices share the LAN's existing addresses, DHCP server and firewall policy. No WAN/failover entry is created. Existing ports, bridge options, AP and modem configuration remain unchanged.

The bridge action requires a direct static LAN interface with one unshared modern bridge, sole LAN-zone ownership, and no VLAN filtering or bridge-VLAN sections. Busy adapters are protected. Existing assigned adapters must be managed with native Network -> Interfaces before changing roles. Creating arbitrary bridges, moving live WAN/LAN ports and VLAN bridge editing are outside this action.

The confirmation names the adapter and bridge, explains DHCP/access effects and warns about upstream networks and network loops. A fresh snapshot revalidates both candidate and target before staging. Detection and Cancel change nothing. Once bridged, the adapter moves into the protected/assigned list. Connect LAN clients or a switch, not an upstream network or a second path forming a loop.

## New Ethernet uplinks

Adding an unused Ethernet device creates a uniquely named DHCP IPv4 interface, assigns it to the existing WAN firewall zone, and creates an IPv4 mwan3 tracker and dedicated member in `wan_failover`. Adding an eligible configured logical interface retains its protocol. Ethernet primary stays first, 5G configuration stays intact, and no member used by another policy is rewritten. New backups default after existing priorities; equal priorities share traffic. An adapter without a matching driver cannot appear as a usable network device.

Additional Ethernet uplinks here are IPv4; this does not extend the existing router's separate Ethernet/cellular IPv6 controller to new uplinks.

## Waypoint package integration

This source is packaged as **0.4.0-r3** for Waypoint GL-X3000, using the pinned
native `mwan3-nft` backend and its native LuCI application. It expects existing
`wan`, `wwan`, `wan6` and `wan_failover` configuration. `wwan` means cellular;
`wifiwan` means Wi-Fi. The optional `/var/run/babylon/ipv6-uplink` state reports
the controller's last applied selection, not independent reachability. Internal
historical path names remain for compatibility. See
[provenance and build limits](../../docs/uplink-integration.md).

The overview was adapted to render the recovered inline controls while keeping
status polling separate from the editable form. The GPL-2.0-only license applies
to this application; see `COPYING`. Narrow ACLs allow status/device/peer reads,
UCI configuration scopes and explicit Wi-Fi scans. They do not grant generic
shell, firmware, credential-management or arbitrary file-write operations.

Run all repository checks from the repository root:

```sh
sh firmware/waypoint/scripts/check.sh
```

Three offline Node suites cover status parsing, inline controls and adapter
roles. They do not establish a successful native APK build or hardware behavior.
Build Linux packages on Skynet using the Waypoint build recipe. Package files
are installed through standard LuCI paths; kernel modules must be rebuilt for
the matching image ABI. No router installation or deployment is part of these
recipes or their checks.
