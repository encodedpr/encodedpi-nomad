#!/bin/sh
# Passive checks only: no interface changes, module loads, service restarts,
# outage simulation, or modem commands that request a state transition.
set -u
failed=0
check() {
    if "$@"; then
        printf 'PASS %s\n' "$label"
    else
        printf 'FAIL %s\n' "$label"
        failed=1
    fi
}
interface_up() {
    state="$(ubus call "network.interface.$1" status 2>/dev/null | jsonfilter -e '@.up')"
    [ "$state" = true ]
}
board="$(ubus call system board | jsonfilter -e '@.board_name')"
label=gl-x3000
check test "$board" = glinet,gl-x3000
label=ethernet-wan
check interface_up wan
label=cellular-data
check interface_up wwan
label=mwan3-enabled
check test "$(uci -q get mwan3.wwan.enabled)" = 1
label=mwan3-tracking
status="$(mwan3 status 2>/dev/null)"
check sh -c 'printf "%s\n" "$1" | grep -Eq "interface wwan is online.*tracking is active"' sh "$status"
label=5g-registration
modem="$(mmcli -m any --output-keyvalue 2>/dev/null)"
check sh -c 'printf "%s\n" "$1" | grep -Eq "modem.generic.access-technologies.value.*5gnr"' sh "$modem"
label=pcie-root-power-management
check grep -qw pcie_port_pm=off /proc/cmdline
label=pcie-endpoint-power-management
check test "$(cat /sys/bus/pci/devices/0000:01:00.0/power/control 2>/dev/null)" = on
printf 'INFO A passing passive check does not establish failover under an outage.\n'
exit "$failed"
