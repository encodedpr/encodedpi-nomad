#!/bin/sh
# Source and offline behavior checks only; never contacts a router.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
python3 scripts/nomad.py check
python3 -m unittest discover -s tests -v
node tests/uplink-manager/test-overview.cjs
node tests/uplink-manager/inline-controls/test-inline.cjs
node tests/uplink-manager/discovery/test-discovery.cjs
for script in scripts/healthcheck.sh scripts/check.sh \
    files/etc/uci-defaults/94-waypoint-hostname \
    files/etc/uci-defaults/95-nomad-services \
    files/etc/hotplug.d/wwan/10-mhi-runtime-pm \
    files/etc/hotplug.d/iface/95-babylon-wwan-mtu \
    packages/waypoint-uplink-policy/files/usr/libexec/* \
    packages/waypoint-uplink-policy/files/etc/init.d/*
do
    sh -n "$script"
done
