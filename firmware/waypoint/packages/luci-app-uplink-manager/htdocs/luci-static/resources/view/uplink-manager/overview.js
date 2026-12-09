'use strict';
'require view';
'require rpc';
'require fs';
'require poll';
'require uci';
'require uplink_manager.controls as controls';

var callStatus = rpc.declare({ object: 'mwan3', method: 'status', params: ['section'], expect: {} });
var callInterfaces = rpc.declare({ object: 'network.interface', method: 'dump', expect: { interface: [] } });

function list(value) { return Array.isArray(value) ? value : value ? [value] : []; }

function readStatus() {
	return Promise.all([
		callStatus('interfaces').catch(function() { return null; }),
		fs.exec_direct('/usr/sbin/mwan3', ['status']).catch(function() { return ''; }),
		fs.read('/var/run/babylon/ipv6-uplink').catch(function() { return ''; }),
		callInterfaces().catch(function() { return null; })
	]);
}

function label(name) {
	var labels = { wan: _('Ethernet'), wwan: _('5G cellular'), wan6: _('Ethernet IPv6'), wifiwan: _('Wi-Fi uplink') };
	return Object.prototype.hasOwnProperty.call(labels, name) ? labels[name] : name;
}

function policySelection(report) {
	// The nftables port's policy RPC is broken; its existing read-only CLI reports the actual selection.
	// shortcut: wan_failover is the current policy; add a selector when supporting other policy names.
	var lines = String(report).split(/\r?\n/), start = lines.indexOf('wan_failover:');
	if (start < 0) return null;
	var members = [];
	for (var i = start + 1; i < lines.length && /^\s+\S/.test(lines[i]); i++) {
		var match = lines[i].match(/^\s+([A-Za-z0-9_.-]+)(?: \((\d+)%\))?\s*$/);
		if (!match || Number(match[2] || 0) > 100 || members.some(function(item) { return item.name === match[1]; })) return null;
		members.push({ name: match[1], percent: match[2] });
	}
	return members.length ? members : null;
}

function link(path, text) {
	return E('a', { 'class': 'cbi-button', href: L.url.apply(L, path.split('/')) }, [text]);
}

function summary(title, text) {
	return E('div', { 'class': 'cbi-section' }, [E('h3', [title]), E('p', [text])]);
}

function renderStatus(data) {
	var interfaces = data[0] && data[0].interfaces, selection = policySelection(data[1]);
	var configured = uci.sections('mwan3', 'interface'), known = configured.map(function(item) { return item['.name']; });
	var fallback = Object.assign(Object.create(null), { 'default': _('Main routing table fallback'), blackhole: _('Drop traffic'), unreachable: _('Reject traffic') });
	var selected = selection && selection.filter(function(item) { return !fallback[item.name]; });
	var valid = selection && selection.every(function(item) { return fallback[item.name] || known.indexOf(item.name) >= 0; });
	var active = _('Unknown — policy status is unavailable or unrecognized');
	if (valid && selection.length === 1 && fallback[selection[0].name]) active = fallback[selection[0].name];
	else if (valid && selected.length === selection.length)
		active = (selected.length > 1 ? _('Load sharing: ') : '') + selected.map(function(item) {
			return label(item.name) + ' — ' + _('selected') + (item.percent ? ' (' + item.percent + '%)' : '');
		}).join(', ');
	else valid = false;
	var mode = String(data[2]).trim();
	var modes = Object.assign(Object.create(null), { ethernet: _('Ethernet'), cellular: _('5G cellular'), offline: _('Offline') });
	var ipv6 = modes[mode] || _('Unknown — controller state unavailable');
	var rows = [E('tr', { 'class': 'tr table-titles' }, [
		E('th', { 'class': 'th' }, [_('Connection')]), E('th', { 'class': 'th' }, [_('Health checks')]), E('th', { 'class': 'th' }, [_('Traffic role')])
	])];
	var names = Array.from(new Set(known.concat(Object.keys(interfaces || {}))));
	names.forEach(function(name) {
		var state = interfaces && interfaces[name], healthy = state && state.up && state.status === 'online' && state.tracking === 'active';
		var chosen = valid && selected.some(function(item) { return item.name === name; });
		var role = !valid ? _('Unknown') : (healthy ? _('Ready — standby') : _('Not ready'));
		if (chosen) role = healthy ? _('Selected for new IPv4 connections') : _('Selected — health check is not ready');
		if (name === 'wan6') role = _('IPv6 health tracker; see controller selection above');
		var details = !state ? [_('Unavailable')] : [
			(state.status === 'online' ? _('Online') : state.status === 'offline' ? _('Offline') : _('Unknown')) +
			' · ' + _('Tracking: ') + (state.tracking || _('Unknown'))
		];
		if (state) list(state.track_ip).forEach(function(probe) {
			details.push(E('div', {}, [String(probe.ip) + ': ' + String(probe.status)]));
		});
		rows.push(E('tr', { 'class': 'tr' }, [E('td', { 'class': 'td', 'data-title': _('Connection') }, [label(name), E('div', {}, [name])]),
			E('td', { 'class': 'td', 'data-title': _('Health checks') }, details), E('td', { 'class': 'td', 'data-title': _('Traffic role') }, [role])]));
	});
	return E('div', {}, [
        summary(_('Active IPv4 policy — wan_failover'), active),
        summary(_('IPv6 controller selection'), ipv6),
        E('p', {}, [_('IPv6 reports the existing controller’s last applied selection, not an independent Internet test. Cellular IPv6 stays in standby while Ethernet is selected.')]),
        !interfaces ? E('p', { role: 'alert' }, [_('Unavailable — live health could not be read; previous green status has been cleared.')]) : '',
        E('table', { 'class': 'table cbi-section-table' }, rows),
        E('p', {}, [_('Priority, health checks, Wi-Fi connections and detected adapter roles are managed below. Detection and polling do not change routing. Apply changes explicitly with LuCI connectivity protection.')]),
        E('details', {}, [E('summary', {}, [_('Advanced native configuration')]),
            link('admin/network/mwan3/rule', _('Traffic rules')),
            link('admin/network/network', _('Network connections')),
            link('admin/status/mwan3/detail', _('Detailed failover status'))])
    ]);
}

return view.extend({
	load: function() { return Promise.all([Promise.all(['mwan3', 'network', 'wireless', 'firewall'].map(function(name) { return uci.load(name); })), readStatus()]); },
	render: function(data) {
		var status = E('div', {}, [renderStatus(data[1])]);
		poll.add(function() { return readStatus().then(function(result) { status.replaceChildren(renderStatus(result)); }); }, 5);
		return controls.render().then(function(editor) {
			return E('div', { 'class': 'cbi-map' }, [E('h2', {}, [_('Uplink Manager')]), status, editor]);
		});
	},
	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
