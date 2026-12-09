# Uplink integration and provenance

This update stores source and recipes only. It performs no router connection,
installation, workflow build dispatch, flashing, reboot, or live routing change.
The product is **Waypoint**. Historical `babylon-*` file, service, nftables and
state identifiers remain unchanged to match the existing router and avoid
creating duplicate controllers. These are compatibility paths, not new branding.

## Source inputs

| Component | Recorded source | Integration |
|---|---|---|
| Uplink Manager | Router Upgrades thread `01a24f9f-84b1-7f31-963a-4d039142286a`, 0.4 turn `01a2598f-ce6c-76f0-a6aa-78a32456b4fa` | Recovered helper modules, ACL, menu, view and offline tests; packaged as 0.4.0-r3 |
| Native multi-WAN | [Sysrous/mwan3-nftables](https://github.com/Sysrous/mwan3-nftables/tree/0db2c3cf1d930d0cd5b50a624c36b3190422b596) | Exact commit used by the recorded router installation, fetched during preparation; upstream licenses retained |
| Policy helpers | Same Router Upgrades thread, turns `01a255b9-4ab2-7450-be64-fbc0c9055d3b` and `01a25603-83e8-7aa1-8045-ac297e5bd38f` | Recovered cellular watchdog, IPv6 selector, service definitions and nftables include |
| Backup keep rule | Plan Build Metadata Documentation thread `01a25828-c9e0-7842-b61e-8b034546fc95` | Preserve the original GL.iNet backup directory in future configuration-retaining upgrades |
| RTL8153 | OpenWrt pinned release kernel recipe | Select `kmod-usb-net-rtl8152` and `r8152-firmware`; no historical binary module copied |

Recovered source files are hash-pinned in `sources.lock.json`. Chat records are
source provenance, not verification of this new firmware. Private diagnostics,
source archives, configuration exports and deployment scripts are not included.
The original Uplink Manager archive was not recreated byte-for-byte: this
integration adapts its overview to host the recovered controls, removes duplicate
read-only sections, fixes package dependencies and moves its tests into this
repository. The recheck adds cold-page configuration loading, fresh Wi-Fi
ownership checks and the OpenWrt package discovery marker. The compiled native
backend uses the target architecture rather than the upstream `all` label,
and explicitly selects rpcd along with its plugin. Its integration release is
3-r2. The app is GPL-2.0-only, with full text in its `COPYING` file; the
repository's Apache license does not override that package license.

## Package and policy behavior

Preparation copies the two native upstream packages to `package/nomad` and applies
the checksum-pinned patch with zero fuzz. The backend is renamed `mwan3-nft`,
excludes legacy `mwan3` in Kconfig, and retains the existing `/etc/config/mwan3`
conffile and service/API paths. Its native LuCI UI depends on this backend and
excludes the legacy UI in Kconfig. Both legacy packages are disabled in the
recipe. Only required feed packages and their dependencies are installed into the build
tree, avoiding unrelated LuCI dependency cycles. ModemManager remains an explicit
image selection; the protocol-agnostic policy helpers do not pull it transitively.
The backend owns the baseline policy; the helper package does not install
a second copy of `/etc/config/mwan3`.

The baseline is `wan_failover`: Ethernet member metric 1, cellular metric 2.
The separate `wan6` tracker supplies IPv6 health. Ethernet IPv6 is preferred only
when both Ethernet health checks are online and its address/default gateway are
available. Cellular takes over otherwise when its IPv6 route is available.
The helper uses protocol-99 IPv6 routes and deprecated address lifetimes, with a
native fw4 nftables gate keeping cellular IPv6 in standby while Ethernet is
selected. Link-local and multicast router output remain available. These helpers
assume GL-X3000 `eth0` WAN, `wwan0` cellular and `br-lan`; they are not a generic
arbitrary-interface IPv6 manager. Wi-Fi and added Ethernet WAN controls manage
IPv4 only.

The cellular watchdog checks once a minute after a three-minute boot grace,
requires three consecutive failed checks, and reconnects only `wwan`, with a
15-minute cooldown. It honors `network.wwan.auto=0`. It never resets modem
hardware or reboots. The packaged baseline does not supply APN, SIM secrets or
carrier configuration. The recorded working setup used generic MBIM, one bearer
session 0, `iptype=ipv4|ipv6`, MTU 1472, and network route metrics 10/20.
The `wwan` MTU hotplug hook honors an explicit UCI MTU, falling back to 1472.
A generated, exact-source-hash-checked ModemManager LuCI overlay adds the
`ipv4|ipv6` choice to the pinned upstream view; it retains existing choices and
does not alter UCI on page load. No modem runtime script is replaced.

Uplink Manager preserves Ethernet priority, cellular configuration and existing
APs while offering explicit priority/health edits, Wi-Fi connections, discovery,
and free-adapter WAN/LAN roles. Detection and Cancel write nothing. Changes use
fresh ownership checks, reject pending/dirty configuration and invoke LuCI's
native checked apply. LAN bridging rejects VLAN/shared/busy bridge cases. Driver
binding makes an adapter discoverable; it does not assign that adapter a role.

## Original configuration backup

Only this mode-0644 rule is shipped:

```
/lib/upgrade/keep.d/50-glinet-original-config
    /root/babylon-maintenance/glinet-original-20261207/
```

The private original backup remains on the device and in separately protected
copies. Preparation and export reject that directory in the image overlay.
Full-image export additionally verifies the rule and absence of the private
backup in the unique staged root filesystem. These are staging checks, not an
extraction test of a completed firmware image. The rule preserves an existing
backup; it cannot recreate one. Any future configuration-discarding upgrade
would bypass preservation and is outside this integration.

## Build and device limits

The RTL8152 driver includes RTL8153-family support and is built against the new
image's kernel. Historical signed driver APKs for video1 are not distributed as
compatible with a new image. Module ABI and package signatures must be verified
on the eventual Skynet output. Native packages, the generated LuCI overlay and
the policy defaults have source/offline checks here, but no full OpenWrt build
or new hardware validation has occurred. Reconcile complete video1 inputs and
private device configuration before deployment. Keep the current working 5G,
failover configuration, original backup and recovery image available.
