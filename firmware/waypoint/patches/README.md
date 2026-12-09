# Patch provenance

The three kernel patches and `files/etc/hotplug.d/wwan/10-mhi-runtime-pm`
are retained from https://github.com/vjt/openwrt-glinet-x3000 at
`dad075713cab71aad8022be1531a202c6233d444` (`jeeves-r15`). Existing authorship
and commit messages are retained. The code remains under its upstream Linux /
OpenWrt licensing; the repository's Apache license does not relicense it.

- `gl-x3000-quectel-pci-id.patch`: recognize the RM520N PCI subsystem ID.
- `gl-x3000-mhi-wwan-mbim-mac-header.patch`: initialize the receive MAC header,
  including for traffic redirected through an IFB.
- `614-v6.13-net-skb_reset_mac_len-must-check-if-mac_header-was-set.patch`:
  retain the associated skb guard. Installed into `backport-6.12`.
- `001-x3000-pcie-port-pm.patch`: generated here against the pinned OpenWrt
  source; carries the reference's `pcie_port_pm=off` boot argument.
- The WWAN hotplug script pins endpoint runtime power management on.

No vendor bootloader, modem firmware, third-party flashing helper, or complete
Jeeves overlay is included. `sources.lock.json` records every vendored input's
SHA-256. A patch mismatch fails preparation.
