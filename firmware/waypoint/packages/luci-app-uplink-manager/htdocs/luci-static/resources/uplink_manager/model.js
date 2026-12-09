'use strict';
'require baseclass';
'require uci';

function list(value) { return Array.isArray(value) ? value.slice() : value ? [value] : []; }
function fail(message) { throw new Error(_(message)); }
function checkType(config, name, type) {
	var section = uci.get(config, name);
	if (section && section['.type'] !== type) fail('A reserved Wi-Fi section name is already used by another configuration type.');
	return section;
}

return baseclass.extend({
	security: function(result) {
		var e = result && result.encryption;
		if (!e) return null;
		if (e.enabled === false || e.enabled === 0) return 'none';
		var auth = list(e.authentication), wpa = list(e.wpa).map(Number);
		if (auth.indexOf('owe') >= 0) return 'owe';
		if (auth.indexOf('sae') >= 0) return auth.indexOf('psk') >= 0 ? 'sae-mixed' : 'sae';
		return auth.indexOf('psk') >= 0 && wpa.indexOf(2) >= 0 ? 'psk2' : null;
	},
	requireCleanSession: function() {
		return uci.changes().then(function(changes) {
			if (Object.keys(changes).some(function(config) { return changes[config] && Object.keys(changes[config]).length; }))
				fail('There are pending configuration changes. Apply or revert them before starting another action.');
		});
	},
	planJoin: function(input) {
		var radio = uci.sections('wireless', 'wifi-device').find(function(item) { return item['.name'] === input.radio && item.disabled !== '1'; });
		if (!radio) fail('Choose an enabled Wi-Fi radio.');
		if (typeof input.ssid !== 'string' || !input.ssid.length || new TextEncoder().encode(input.ssid).length > 32)
			fail('Network name must contain 1–32 UTF-8 bytes.');
		if (['none', 'owe', 'psk2', 'sae', 'sae-mixed'].indexOf(input.encryption) < 0)
			fail('This Wi-Fi security mode is not supported by the inline connector.');
		var station = checkType('wireless', 'um_wifi', 'wifi-iface');
		if (station && (station.mode !== 'sta' || station.network !== 'wifiwan'))
			fail('The reserved station belongs to another connection.');
		if (uci.sections('wireless', 'wifi-iface').some(function(item) {
			return item['.name'] !== 'um_wifi' && list(item.network).indexOf('wifiwan') >= 0;
		})) fail('Another wireless profile already uses wifiwan. Manage that profile before using this connector.');
		var net = checkType('network', 'wifiwan', 'interface');
		if (net && (net.proto !== 'dhcp' || net.device || net.type)) fail('wifiwan already has a different network configuration.');
		var tracker = checkType('mwan3', 'wifiwan', 'interface');
		if (tracker && tracker.family !== 'ipv4') fail('wifiwan already has a different health-check family.');
		var policy = uci.get('mwan3', 'wan_failover');
		if (!policy || policy['.type'] !== 'policy') fail('The wan_failover policy is missing.');
		var members = uci.sections('mwan3', 'member'), policyMembers = list(policy.use_member);
		var ethernet = members.find(function(item) { return item.interface === 'wan' && policyMembers.indexOf(item['.name']) >= 0; });
		if (!ethernet) fail('Ethernet must remain a member of the failover policy.');
		var priority = Number(input.priority);
		if (!/^[0-9]+$/.test(String(input.priority)) || priority < 1 || priority > 256 || priority <= Number(ethernet.metric || 1))
			fail('Wi-Fi priority must be below Ethernet: use a larger number, up to 256.');
		var zone = uci.sections('firewall', 'zone').find(function(item) { return item.name === 'wan'; });
		if (!zone || zone.masq !== '1') fail('A masquerading WAN firewall zone is required.');
		var member = members.find(function(item) { return item.interface === 'wifiwan'; });
		var memberName = member ? member['.name'] : 'um_wifi';
		if (!member && uci.get('mwan3', memberName)) fail('The reserved Wi-Fi priority member name is already in use.');
		var key = input.key || '';
		if (['psk2', 'sae', 'sae-mixed'].indexOf(input.encryption) >= 0) {
			if (!key && station && station.ssid === input.ssid && station.encryption === input.encryption) key = station.key || '';
			var keyBytes = new TextEncoder().encode(key).length;
			if (!(keyBytes >= 8 && keyBytes <= 63) && !(input.encryption === 'psk2' && /^[a-fA-F0-9]{64}$/.test(key)))
				fail('Enter an 8–63 byte password (or a 64-digit hexadecimal WPA2 key). Unicode characters can use multiple bytes.');
		}
		var networks = list(zone.network);
		if (networks.indexOf('wifiwan') < 0) networks.push('wifiwan');
		if (policyMembers.indexOf(memberName) < 0) policyMembers.push(memberName);
		var routeMetric = net && net.metric ? net.metric : String(Math.max(20, ...uci.sections('network', 'interface').map(function(item) { return Number(item.metric) || 0; })) + 10);
		var ethernetRoute = Number(uci.get('network', 'wan', 'metric') || 0);
		if (!/^[0-9]+$/.test(String(routeMetric)) || Number(routeMetric) <= ethernetRoute || Number(routeMetric) > 65535 ||
			uci.sections('network', 'interface').some(function(item) { return item['.name'] !== 'wifiwan' && item.metric != null && Number(item.metric) === Number(routeMetric); }))
			fail('Wi-Fi needs a unique route metric larger than Ethernet, up to 65535.');
		var plan = [
			{ config: 'network', name: 'wifiwan', type: 'interface', values: { proto: 'dhcp', auto: '1', disabled: null, metric: routeMetric } },
			{ config: 'firewall', name: zone['.name'], type: 'zone', values: { network: networks } },
			{ config: 'wireless', name: 'um_wifi', type: 'wifi-iface', values: {
				device: input.radio, mode: 'sta', network: 'wifiwan', ssid: input.ssid, encryption: input.encryption,
				key: ['none', 'owe'].indexOf(input.encryption) >= 0 ? null : key, disabled: '0', bssid: null,
				ieee80211w: input.encryption === 'sae' || input.encryption === 'owe' ? '2' : input.encryption === 'sae-mixed' ? '1' : null
			} },
			{ config: 'mwan3', name: 'wifiwan', type: 'interface', values: Object.assign(tracker ? {} : {
				family: 'ipv4', initial_state: 'offline', track_ip: ['1.1.1.1', '8.8.8.8'], reliability: '1',
				count: '1', timeout: '3', interval: '15', failure_interval: '5', recovery_interval: '5', down: '3', up: '2'
			}, { enabled: '1' }) },
			{ config: 'mwan3', name: memberName, type: 'member', values: { interface: 'wifiwan', metric: String(priority), weight: member && member.weight || '1' } },
			{ config: 'mwan3', name: 'wan_failover', type: 'policy', values: { use_member: policyMembers } }
		];
		return plan;
	},
	planDisconnect: function() {
		var station = uci.get('wireless', 'um_wifi'), net = uci.get('network', 'wifiwan');
		if (!station || station.mode !== 'sta' || station.network !== 'wifiwan' || !net || net.proto !== 'dhcp')
			fail('There is no Uplink Manager Wi-Fi connection to disconnect.');
		return [
			{ config: 'wireless', name: 'um_wifi', type: 'wifi-iface', values: { disabled: '1' } },
			{ config: 'network', name: 'wifiwan', type: 'interface', values: { auto: '0' } }
		];
	},
	stage: function(plan) {
		plan.forEach(function(item) {
			if (!uci.get(item.config, item.name)) uci.add(item.config, item.type, item.name);
			Object.keys(item.values).forEach(function(option) {
				if (item.values[option] === null) uci.unset(item.config, item.name, option);
				else uci.set(item.config, item.name, option, item.values[option]);
			});
		});
	}
});
