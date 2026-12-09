'use strict';
'require baseclass';
'require rpc';

var readDevices = rpc.declare({ object: 'luci-rpc', method: 'getNetworkDevices', expect: { '': {} }, reject: true });
var readInterfaces = rpc.declare({ object: 'network.interface', method: 'dump', expect: { interface: [] }, reject: true });
var readConfig = rpc.declare({ object: 'uci', method: 'get', params: ['config'], expect: { values: {} }, reject: true });
function own(object, key) { return Object.prototype.hasOwnProperty.call(object || {}, key) ? object[key] : undefined; }
function list(value) { return Array.isArray(value) ? value.slice() : typeof value === 'string' ? value.split(/\s+/).filter(Boolean) : []; }
function sections(config, type) { return Object.keys(config).filter(function(name) { return config[name]['.type'] === type; }).map(function(name) { return Object.assign(Object.create(null), config[name], { '.name': name }); }); }
function fail(message) { throw new Error(_(message)); }
function refs(network, value, depth) {
	if ((depth || 0) > 8) return [];
	return list(value).flatMap(function(name) {
		if (name.charAt(0) === '@') {
			var section = own(network, name.slice(1));
			return section ? refs(network, section.device || section.ifname, (depth || 0) + 1) : [];
		}
		return [name.split(':')[0]];
	});
}
function parents(name) { return name.indexOf('.') >= 0 ? [name, name.split('.')[0]] : [name]; }

return baseclass.extend({
	read: function() {
		return Promise.all([readDevices(), readInterfaces(), readConfig('network'), readConfig('mwan3'), readConfig('firewall')]).then(function(data) {
			return { devices: data[0], interfaces: data[1], network: data[2], mwan3: data[3], firewall: data[4] };
		});
	},
	classify: function(snapshot) {
		if (!snapshot || !snapshot.devices || !Array.isArray(snapshot.interfaces) || !snapshot.network || !snapshot.mwan3 || !snapshot.firewall)
			fail('Interface inventory is unavailable.');
		var net = snapshot.network, devices = snapshot.devices, configured = sections(net, 'interface');
		var zones = sections(snapshot.firewall, 'zone'), policy = own(snapshot.mwan3, 'wan_failover');
		var managed = new Set(list(policy && policy.use_member).map(function(name) { return own(snapshot.mwan3, name); }).filter(function(member) { return member && member['.type'] === 'member'; }).map(function(member) { return member.interface; }));
		var owners = new Map(), reserved = new Map(), interfaceRefs = new Map();
		function claim(device, owner) { parents(device).forEach(function(name) { if (!owners.has(name)) owners.set(name, new Set()); owners.get(name).add(owner); }); }
		configured.forEach(function(section) {
			var runtime = snapshot.interfaces.find(function(item) { return item.interface === section['.name']; });
			var names = Array.from(new Set(refs(net, section.device || section.ifname).concat(refs(net, runtime && runtime.device), refs(net, runtime && runtime.l3_device))));
			interfaceRefs.set(section['.name'], names);
			names.forEach(function(name) { claim(name, section['.name']); });
			var otherZone = zones.some(function(zone) { return zone.name !== 'wan' && list(zone.network).indexOf(section['.name']) >= 0; });
			if (otherZone || section['.name'] === 'lan' || section['.name'] === 'loopback') names.forEach(function(name) { parents(name).forEach(function(parent) { reserved.set(parent, _('LAN, guest or another firewall zone')); }); });
		});
		sections(net, 'device').concat(sections(net, 'bridge-vlan')).forEach(function(section) {
			if (section.type === 'bridge' && section.name) reserved.set(section.name, _('Configured bridge — protected'));
			refs(net, section.ports).forEach(function(name) { claim(name, section.name || section.device || section['.name']); parents(name).forEach(function(parent) { reserved.set(parent, _('Configured bridge or VLAN port — protected')); }); });
			refs(net, section.ifname).forEach(function(name) { claim(name, section.name || section['.name']); parents(name).forEach(function(parent) { reserved.set(parent, _('Configured VLAN parent — protected')); }); });
			if (section.type === '8021q' || section.type === '8021ad') refs(net, section.name).forEach(function(name) { claim(name, section['.name']); });
		});
		Object.keys(devices).forEach(function(name) {
			var device = devices[name];
			if (device.bridge || device.flags && device.flags.loopback) reserved.set(name, _('Bridge or loopback device — protected'));
			if (device.master) reserved.set(name, _('Bridge member — keep its existing role'));
			list(device.ports).forEach(function(port) { parents(port).forEach(function(parent) { reserved.set(parent, _('Bridge port — keep its existing role')); }); });
		});
		var available = [], protectedRows = [];
		configured.forEach(function(section) {
			var name = section['.name'];
			if (managed.has(name)) return;
			var names = interfaceRefs.get(name), reason = '';
			if (['dhcp', 'static', 'pppoe', 'modemmanager', 'qmi', 'mbim', 'ncm', '3g'].indexOf(section.proto) < 0) return;
			if (!names.length) reason = _('No usable network device yet');
			if (section.type === 'bridge') reason = _('Configured bridge — protected');
			var assignedWan = zones.some(function(zone) { return zone.name === 'wan' && list(zone.network).indexOf(name) >= 0; });
			if (!assignedWan && names.some(function(device) { return own(devices, device) && devices[device].wireless; })) reason = _('Wireless role is not explicitly assigned to WAN');
			if (names.some(function(device) { return parents(device).some(function(parent) { return reserved.has(parent); }); })) reason = _('LAN or bridge ownership — protected');
			if (names.some(function(device) { return parents(device).some(function(parent) {
				return owners.has(parent) && Array.from(owners.get(parent)).some(function(owner) { return owner !== name && own(net, owner) && net[owner].proto !== 'dhcpv6'; });
			}); })) reason = _('Device is shared with another configured connection');
			if (reason) { protectedRows.push({ name: name, reason: reason }); return; }
			var runtime = snapshot.interfaces.find(function(item) { return item.interface === name; });
			available.push({ id: 'interface:' + name, kind: 'interface', name: name, device: names.join(', '),
				identity: JSON.stringify([section.proto, names, names.map(function(device) { return own(devices, device) && devices[device].ifindex; })]),
				linked: !!(runtime && runtime.up), needsZone: !assignedWan });
		});
		Object.keys(devices).forEach(function(name) {
			var device = devices[name], flags = device.flags || {};
			if (device.type !== 1 || device.devtype !== 'ethernet' || device.wireless || device.bridge || flags.loopback || flags.pointtopoint || flags.noarp) return;
			var reason = reserved.get(name) || (owners.has(name) ? _('Already assigned to ') + Array.from(owners.get(name)).join(', ') : '');
			if (reason) { protectedRows.push({ name: name, reason: reason }); return; }
			if (!device.ifindex || name.indexOf('.') >= 0 || device.ipaddrs && device.ipaddrs.length || (device.ip6addrs || []).some(function(address) { return !/^fe[89ab][0-9a-f]:/i.test(String(address.address || address.addr || address)); })) return;
			available.push({ id: 'device:' + name, kind: 'device', name: 'wan_' + name.replace(/[^A-Za-z0-9_]/g, '_').slice(0, 11), device: name,
				identity: String(device.ifindex), linked: !!(device.link && device.link.carrier), needsZone: true });
		});
		return { available: available, protected: protectedRows, managed: Array.from(managed), lanBridge: this.lanBridge(snapshot) };
	},
	lanBridge: function(snapshot) {
		var net = snapshot.network, lan = own(net, 'lan');
		if (!lan || lan['.type'] !== 'interface' || lan.proto !== 'static' || lan.disabled === '1' || lan.type === 'bridge' || typeof lan.device !== 'string' || !lan.device || refs(net, lan.device).length !== 1 || lan.device.charAt(0) === '@') return null;
		var bridges = sections(net, 'device').filter(function(section) { return section.type === 'bridge' && section.name === lan.device; });
		if (bridges.length !== 1) return null;
		var bridge = bridges[0], device = own(snapshot.devices, lan.device);
		if (!device || !device.bridge || device.master || bridge.vlan_filtering && bridge.vlan_filtering !== '0' || sections(net, 'bridge-vlan').some(function(section) { return section.device === lan.device; })) return null;
		var zones = sections(snapshot.firewall, 'zone').filter(function(zone) { return list(zone.network).indexOf('lan') >= 0; });
		if (zones.length !== 1 || zones[0].name !== 'lan' || sections(snapshot.mwan3, 'member').some(function(member) { return member.interface === 'lan'; }) || own(snapshot.mwan3, 'lan')) return null;
		var occupied = new Set([lan.device].concat(refs(net, bridge.ports), list(device.ports)).flatMap(parents));
		if (sections(net, 'interface').some(function(section) {
			if (section['.name'] === 'lan') return false;
			var runtime = snapshot.interfaces.find(function(item) { return item.interface === section['.name']; });
			return refs(net, section.device || section.ifname).concat(refs(net, runtime && runtime.device), refs(net, runtime && runtime.l3_device)).some(function(name) { return parents(name).some(function(parent) { return occupied.has(parent); }); });
		})) return null;
		return { name: bridge['.name'], device: lan.device, ports: list(bridge.ports), identity: JSON.stringify([bridge['.name'], lan.device, list(bridge.ports), device.ifindex]) };
	},
	planBridge: function(snapshot, request) {
		var inventory = this.classify(snapshot), candidate = inventory.available.find(function(item) { return item.id === request.id; });
		if (!candidate || candidate.kind !== 'device' || candidate.identity !== request.identity) fail('Only an unchanged, unused Ethernet device can be bridged. Refresh the detected list.');
		var bridge = inventory.lanBridge;
		if (!bridge || bridge.identity !== request.bridgeIdentity) fail('The LAN bridge changed or is not eligible. Use a direct LAN bridge without VLAN filtering.');
		return [{ config: 'network', name: bridge.name, type: 'device', values: { ports: bridge.ports.concat(candidate.device) } }];
	},
	plan: function(snapshot, request) {
		var candidate = this.classify(snapshot).available.find(function(item) { return item.id === request.id; });
		if (!candidate || candidate.identity !== request.identity) fail('The interface changed, disappeared or is now in use. Refresh the detected list.');
		var net = snapshot.network, cfg = snapshot.mwan3, name = candidate.name;
		if (!/^[A-Za-z0-9_]{1,15}$/.test(name)) fail('The interface name cannot be used safely by mwan3.');
		if (candidate.kind === 'device' && own(net, name)) fail('The generated WAN interface name is already in use.');
		var policy = own(cfg, 'wan_failover'), members = sections(cfg, 'member');
		if (!policy || policy['.type'] !== 'policy') fail('The failover policy is missing.');
		var policyMembers = list(policy.use_member);
		var primary = members.find(function(item) { return item.interface === 'wan' && policyMembers.indexOf(item['.name']) >= 0; });
		if (!primary) fail('Keep the primary Ethernet member in the failover policy.');
		var priority = Number(request.priority);
		var primaryPriority = Number(primary.metric || 1);
		if (!Number.isInteger(primaryPriority) || primaryPriority < 1 || primaryPriority > 256) fail('The primary Ethernet priority needs repair first.');
		if (!/^[0-9]+$/.test(String(request.priority)) || priority <= primaryPriority || priority > 256) fail('Use a backup priority larger than Ethernet, up to 256.');
		var tracker = own(cfg, name);
		if (tracker && (tracker['.type'] !== 'interface' || tracker.family !== 'ipv4')) fail('The interface name conflicts with another mwan3 section.');
		var memberName = 'um_' + name.slice(0, 12);
		if (own(cfg, memberName)) fail('The priority member name is already in use.');
		var zone = sections(snapshot.firewall, 'zone').find(function(item) { return item.name === 'wan' && item.masq === '1'; });
		if (!zone) fail('A masquerading WAN firewall zone is required.');
		var existing = candidate.kind === 'interface' ? own(net, name) : {};
		var metrics = sections(net, 'interface').filter(function(item) { return item['.name'] !== name; }).map(function(item) { return Number(item.metric) || 0; });
		var routeMetric = Number(existing.metric), ethernetMetric = Number(own(net, 'wan') && net.wan.metric || 0);
		if (!Number.isInteger(ethernetMetric) || ethernetMetric < 0 || ethernetMetric > 65535) fail('The primary Ethernet route metric needs repair first.');
		if (!Number.isInteger(routeMetric) || routeMetric <= ethernetMetric || metrics.indexOf(routeMetric) >= 0) routeMetric = Math.max(20, ...metrics) + 10;
		if (!Number.isInteger(routeMetric) || routeMetric > 65535) fail('No safe route metric is available.');
		var networks = list(zone.network);
		if (networks.indexOf(name) < 0) networks.push(name);
		if (policyMembers.indexOf(memberName) < 0) policyMembers.push(memberName);
		return [
			{ config: 'network', name: name, type: 'interface', values: Object.assign(candidate.kind === 'device' ? { proto: 'dhcp', device: candidate.device } : {}, { metric: String(routeMetric), auto: '1', disabled: null }) },
			{ config: 'firewall', name: zone['.name'], type: 'zone', values: { network: networks } },
			{ config: 'mwan3', name: name, type: 'interface', values: Object.assign(tracker ? {} : { family: 'ipv4', initial_state: 'offline', track_ip: ['1.1.1.1', '8.8.8.8'], reliability: '1', count: '1', timeout: '3', interval: '15', failure_interval: '5', recovery_interval: '5', down: '3', up: '2' }, { enabled: '1' }) },
			{ config: 'mwan3', name: memberName, type: 'member', values: { interface: name, metric: String(priority), weight: '1' } },
			{ config: 'mwan3', name: 'wan_failover', type: 'policy', values: { use_member: policyMembers } }
		];
	}
});
