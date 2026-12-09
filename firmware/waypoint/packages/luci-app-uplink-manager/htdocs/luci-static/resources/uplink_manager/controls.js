'use strict';
'require baseclass';
'require form';
'require uci';
'require ui';
'require rpc';
'require poll';
'require uplink_manager.model as model';
'require uplink_manager.discovery as discovery';

var scan = rpc.declare({ object: 'iwinfo', method: 'scan', params: ['device'], nobatch: true, expect: { results: [] }, reject: true });
function label(name) {
	var names = { wan: _('Ethernet'), wwan: _('5G cellular'), wifiwan: _('Wi-Fi uplink'), wan6: _('Ethernet IPv6') };
	return Object.prototype.hasOwnProperty.call(names, name) ? names[name] : name;
}
function button(text, action, disabled) {
	return E('button', { 'class': 'cbi-button cbi-button-action', type: 'button', disabled: disabled || null,
		style: 'min-height:44px;max-width:100%;white-space:normal',
		click: ui.createHandlerFn(null, function() { return Promise.resolve().then(action).catch(function(error) {
			ui.addNotification(null, E('p', {}, [error.message || _('Action failed. Please try again.')]), 'error');
		}); }) }, [text]);
}
function field(id, title, input) { return E('div', { 'class': 'cbi-value' }, [E('label', { 'class': 'cbi-value-title', for: id }, [title]), E('div', { 'class': 'cbi-value-field' }, [input])]); }
function applySavedChanges() {
	return ui.changes.init().then(function() { ui.changes.apply(true); });
}
function labelPriorityInputs(node) {
	node.querySelectorAll('input[id]').forEach(function(input) {
		var parts = input.id.split('.');
		if (parts.length === 5 && parts[2] === 'mwan3' && (parts[4] === 'metric' || parts[4] === 'weight'))
			input.setAttribute('aria-label', label(uci.get('mwan3', parts[3], 'interface')) + ' ' + (parts[4] === 'metric' ? _('priority') : _('weight')));
	});
}

return baseclass.extend({
	render: function() {
		var dirty = false, writable = L.hasViewPermission();
		var m = new form.Map('mwan3', _('Priority and health checks'), _('Ethernet stays preferred. Larger priority numbers are backups; equal backup numbers share traffic according to weight.'));
		var s = m.section(form.GridSection, 'member', _('IPv4 priority'));
		s.addremove = false; s.anonymous = false; s.nodescriptions = true; s.renderRowActions = function() { return E('td', {}); };
		var o = s.option(form.DummyValue, 'interface', _('Connection'));
		o.cfgvalue = function(id) { return label(uci.get('mwan3', id, 'interface')); };
		o = s.option(form.Value, 'metric', _('Priority')); o.datatype = 'range(1,256)'; o.rmempty = false; o.editable = true;
		o.validate = function(id, value) {
			var members = uci.sections('mwan3', 'member'), ethernet = members.find(function(item) { return item.interface === 'wan'; });
			if (!ethernet) return _('Ethernet priority is missing.');
			if (uci.get('mwan3', id, 'interface') === 'wan') return String(value) === String(ethernet.metric || 1) || _('Keep Ethernet at its current preferred priority.');
			return Number(value) > Number(ethernet.metric || 1) || _('Backup priority must be a larger number than Ethernet.');
		};
		o = s.option(form.Value, 'weight', _('Weight')); o.datatype = 'range(1,1000)'; o.rmempty = false; o.editable = true;
		uci.sections('mwan3', 'interface').forEach(function(iface) {
			var section = m.section(form.NamedSection, iface['.name'], 'interface');
			var renderSection = section.render.bind(section);
			section.render = function() { return renderSection().then(function(node) {
				return E('details', { 'class': 'cbi-section' }, [E('summary', {}, [label(iface['.name']) + ' — ' + _('health checks')]), node]);
			}); };
			var targets = section.option(form.DynamicList, 'track_ip', _('Internet probe targets'));
			targets.datatype = 'host'; targets.rmempty = false;
			targets.validate = function(id, value) { return value && value.length ? true : _('Keep at least one external Internet probe target.'); };
			[['down', _('Failures before offline'), '100'], ['up', _('Successes before recovery'), '100'],
			 ['reliability', _('Required successful targets'), '100'], ['interval', _('Normal check interval (seconds)'), '3600'],
			 ['timeout', _('Probe timeout (seconds)'), '60'], ['failure_interval', _('Interval while failing (seconds)'), '3600'],
			 ['recovery_interval', _('Interval while recovering (seconds)'), '3600']].forEach(function(item) {
				var option = section.option(form.Value, item[0], item[1]); option.datatype = 'range(1,' + item[2] + ')'; option.rmempty = false;
				if (item[0] === 'reliability') option.validate = function(id, value) {
					var targetValues = targets.formvalue(id) || [];
					return Number(value) <= targetValues.length || _('Required successes cannot exceed the number of probe targets.');
				};
			});
		});
		var radioOptions = uci.sections('wireless', 'wifi-device').filter(function(item) { return item.disabled !== '1'; }).map(function(item) {
			return E('option', { value: item['.name'] }, [item['.name'] + (item.band ? ' · ' + item.band : '')]);
		});
		var radio = E('select', { id: 'um-radio', 'class': 'cbi-input-select' }, radioOptions);
		var results = E('div', { 'aria-live': 'polite' }, []);
		function cleanAction() {
			if (dirty) return Promise.reject(new Error(_('Apply or reset the priority/health edits before changing uplinks.')));
			return model.requireCleanSession();
		}
		function freshWifiAction() {
			return cleanAction().then(function() {
				var configs = ['network', 'wireless', 'mwan3', 'firewall'];
				configs.forEach(function(name) { uci.unload(name); });
				return Promise.all(configs.map(function(name) { return uci.load(name); }));
			});
		}
		var detected = E('div', { 'aria-live': 'polite' }, [E('em', { 'class': 'spinning' }, [_('Detecting network interfaces…')])]);
		var inventorySignature;
		function showEnrollment(candidate) {
			var members = uci.sections('mwan3', 'member');
			var priority = E('input', { id: 'um-add-priority', type: 'number', min: '2', max: '256', 'class': 'cbi-input-text', value: String(Math.max(1, ...members.map(function(item) { return Number(item.metric) || 1; })) + 1) });
			ui.showModal(_('Add uplink to failover'), [
				E('p', {}, [candidate.kind === 'device' ? _('Ethernet device: ') + candidate.device : _('Network interface: ') + candidate.name]),
				E('p', {}, [candidate.kind === 'device' ? _('This creates a DHCP IPv4 WAN connection on this unused Ethernet device.') : _('This adds health tracking and policy membership to the existing connection.')]),
				field('um-add-priority', _('Backup priority (larger than Ethernet)'), priority),
				E('p', {}, [_('Ethernet stays preferred and current 5G settings are preserved. Equal backup priorities share traffic. The selected uplink is assigned to the WAN firewall zone and applied with connectivity protection.')]),
				E('div', { 'class': 'right' }, [button(_('Cancel'), ui.hideModal), button(_('Add and apply'), function() {
					return cleanAction().then(function() {
						['network', 'mwan3', 'firewall'].forEach(function(name) { uci.unload(name); });
						return Promise.all(['network', 'mwan3', 'firewall'].map(function(name) { return uci.load(name); }));
					}).then(function() { return discovery.read(); }).then(function(snapshot) {
						var plan = discovery.plan(snapshot, { id: candidate.id, identity: candidate.identity, priority: priority.value });
						model.stage(plan); return uci.save();
					}).then(function() { ui.hideModal(); return applySavedChanges(); });
				}, !writable)])
			]);
		}
		function showBridge(candidate, bridge) {
			ui.showModal(_('Bridge adapter into LAN'), [
				E('p', {}, [_('Ethernet device: ') + candidate.device + ' → ' + bridge.device]),
				E('p', {}, [_('This adds the adapter to the existing LAN bridge. Devices connected here join the same LAN and use its existing DHCP server and firewall settings. No WAN or failover entry is created. The adapter then appears under assigned/protected devices.')]),
				E('p', {}, [_('Connect LAN devices or a switch only. Connecting another upstream network can expose the LAN or introduce another DHCP server. Avoid a second cable path that creates a network loop.')]),
				E('p', {}, [_('Existing LAN ports, Ethernet uplink, Wi-Fi and 5G settings are preserved. LuCI applies with connectivity protection.')]),
				E('div', { 'class': 'right' }, [button(_('Cancel'), ui.hideModal), button(_('Bridge and apply'), function() {
					return cleanAction().then(function() {
						uci.unload('network'); return uci.load('network');
					}).then(function() { return discovery.read(); }).then(function(snapshot) {
						model.stage(discovery.planBridge(snapshot, { id: candidate.id, identity: candidate.identity, bridgeIdentity: bridge.identity }));
						return uci.save();
					}).then(function() { ui.hideModal(); return applySavedChanges(); });
				}, !writable)])
			]);
		}
		function refreshInventory() {
			return discovery.read().then(function(snapshot) {
				var inventory = discovery.classify(snapshot), signature = JSON.stringify(inventory);
				if (signature === inventorySignature) return;
				inventorySignature = signature;
				var rows = inventory.available.map(function(candidate) {
					return E('div', { 'class': 'cbi-value' }, [
						E('div', {}, [candidate.kind === 'device' ? _('Ethernet device ') + candidate.device : candidate.name + ' · ' + candidate.device]),
						E('p', {}, [candidate.linked ? _('Link present — Internet health is checked after enrollment') : _('No active link yet — not Internet healthy')]),
						E('div', { style: 'display:flex;flex-wrap:wrap;gap:.5rem' }, [
							button(candidate.kind === 'device' ? _('Use as WAN') : _('Add to failover'), function() { showEnrollment(candidate); }, !writable),
							candidate.kind === 'device' ? button(_('Bridge into LAN'), function() { showBridge(candidate, inventory.lanBridge); }, !writable || !inventory.lanBridge) : null
						])
					]);
				});
				if (inventory.available.some(function(candidate) { return candidate.kind === 'device'; }) && !inventory.lanBridge) rows.push(E('p', {}, [_('LAN bridging is unavailable here. A direct, unshared LAN bridge without VLAN filtering is required; use Network → Interfaces for other bridge layouts.')]));
				if (!rows.length) rows.push(E('p', {}, [_('No unregistered uplinks detected. New Ethernet devices appear automatically once Linux exposes a network device; USB hardware with a missing driver cannot carry traffic yet.')]));
				if (inventory.protected.length) rows.push(E('details', {}, [E('summary', {}, [_('Already assigned or protected devices')]),
					E('ul', {}, inventory.protected.map(function(item) { return E('li', {}, [item.name + ': ' + item.reason]); }))]));
				detected.replaceChildren.apply(detected, rows);
			}).catch(function() {
				if (inventorySignature !== 'unavailable') detected.replaceChildren(E('p', { role: 'alert' }, [_('Interface detection is unavailable. Existing connections and edits are unchanged.')]));
				inventorySignature = 'unavailable';
			});
		}
		function showConnect(network) {
			var saved = uci.get('wireless', 'um_wifi') || {};
			var ssid = E('input', { id: 'um-ssid', 'class': 'cbi-input-text', type: 'text', value: network ? network.ssid || '' : saved.ssid || '', autocomplete: 'off' });
			var encryption = E('select', { id: 'um-encryption', 'class': 'cbi-input-select' }, [
				['psk2', 'WPA2-Personal'], ['sae', 'WPA3-Personal'], ['sae-mixed', 'WPA2/WPA3-Personal'], ['owe', 'Enhanced Open (OWE)'], ['none', _('Open — no encryption')]
			].map(function(item) { return E('option', { value: item[0], selected: item[0] === (network ? model.security(network) : saved.encryption || 'psk2') || null }, [item[1]]); }));
			var password = E('input', { id: 'um-key', 'class': 'cbi-input-text', type: 'password', value: '', autocomplete: 'new-password', placeholder: saved.ssid ? _('Leave blank to reuse this saved network’s password') : '' });
			var members = uci.sections('mwan3', 'member'), member = members.find(function(item) { return item.interface === 'wifiwan'; });
			var priority = E('input', { id: 'um-priority', 'class': 'cbi-input-text', type: 'number', min: '2', max: '256', value: member ? member.metric : String(Math.max(1, ...members.map(function(item) { return Number(item.metric) || 1; })) + 1) });
			ui.showModal(_('Connect Wi-Fi uplink'), [
				field('um-ssid', _('Network name (SSID)'), ssid), field('um-encryption', _('Security'), encryption), field('um-key', _('Password'), password), field('um-priority', _('Wi-Fi priority (larger than Ethernet)'), priority),
				E('p', {}, [_('Connect creates a separate IPv4 Wi-Fi uplink and adds it to failover. Your access point settings and cellular connection are preserved. A shared radio may briefly interrupt Wi-Fi clients. LuCI will apply with connectivity protection.')]),
				E('div', { 'class': 'right' }, [button(_('Cancel'), function() { password.value = ''; ui.hideModal(); }), button(_('Connect and apply'), function() {
					return freshWifiAction().then(function() {
						var plan = model.planJoin({ radio: radio.value, ssid: ssid.value, encryption: encryption.value, key: password.value, priority: priority.value });
						model.stage(plan);
						return uci.save();
				}).then(function() { password.value = ''; ui.hideModal(); return applySavedChanges(); });
				}, !writable)])
			]);
		}
		var wifi = E('div', { 'class': 'cbi-section' }, [
			E('h3', {}, [_('Wi-Fi uplink / repeater')]),
			E('p', {}, [_('Scan for an upstream network or enter its name. Waypoint continues serving its own Wi-Fi. Wi-Fi uplink uses IPv4; IPv6 keeps the existing Ethernet/5G preference.')]),
			field('um-radio', _('Radio for upstream Wi-Fi'), radio),
			E('p', {}, [_('Scanning a shared radio can briefly affect connected Wi-Fi clients.')]),
			E('div', { style: 'display:flex;flex-wrap:wrap;gap:.5rem' }, [
			button(_('Scan Wi-Fi'), function() {
				var device = radio.value;
				if (!uci.sections('wireless', 'wifi-device').some(function(item) { return item['.name'] === device && item.disabled !== '1'; })) throw new Error(_('Choose an enabled radio.'));
				results.replaceChildren(E('em', { 'class': 'spinning' }, [_('Scanning…')]));
				return scan(device).then(function(networks) {
					results.replaceChildren.apply(results, networks.length ? networks.map(function(network) {
						var supported = model.security(network) !== null;
						return E('div', { 'class': 'cbi-value' }, [E('span', {}, [network.ssid || _('Hidden network'), ' · ', String(network.signal), ' dBm ']),
							button(supported ? _('Connect…') : _('Unsupported security'), function() { showConnect(network); }, !supported || !writable)]);
					}) : [E('p', {}, [_('No networks found. Try another radio or enter a network name.')])]);
				}).catch(function(error) { results.replaceChildren(E('p', { role: 'alert' }, [_('Scan failed. Your connection settings have not changed.')])); throw error; });
			}, !writable || !radioOptions.length),
			button(_('Enter network / reconnect saved'), function() { showConnect(null); }, !writable || !radioOptions.length),
			button(_('Disconnect Wi-Fi uplink'), function() {
				ui.showModal(_('Disconnect Wi-Fi uplink?'), [E('p', {}, [_('Ethernet and 5G remain available. The saved Wi-Fi credentials are retained.')]),
					E('div', { 'class': 'right' }, [button(_('Cancel'), ui.hideModal), button(_('Disconnect and apply'), function() {
						return freshWifiAction().then(function() { model.stage(model.planDisconnect()); return uci.save(); }).then(function() { ui.hideModal(); return applySavedChanges(); });
					}, !writable)])]);
			}, !writable || !uci.get('wireless', 'um_wifi'))]), results
		]);
		return m.render().then(function(node) {
			labelPriorityInputs(node);
			node.addEventListener('input', function() { dirty = true; }); node.addEventListener('change', function() { dirty = true; });
			refreshInventory(); poll.add(refreshInventory, 5);
			return E('div', {}, [E('div', { 'class': 'cbi-section' }, [E('h3', {}, [_('Detected interfaces')]),
				E('p', {}, [_('New interfaces are detected automatically. Use an unused Ethernet adapter as a WAN uplink or bridge it into LAN. WAN priorities and health checks are below. Detection itself never configures a device.')]), detected]), node, E('div', { 'class': 'cbi-page-actions' }, [
				button(_('Reset priority & checks'), function() { uci.unload('mwan3'); return m.load().then(function() { return m.reset(); }).then(function() { labelPriorityInputs(node); dirty = false; }); }, m.readonly),
				button(_('Apply priority & checks'), function() { return model.requireCleanSession().then(function() { return m.save(); }).then(function() { dirty = false; return applySavedChanges(); }); }, m.readonly)
			]), wifi]);
		});
	}
});
