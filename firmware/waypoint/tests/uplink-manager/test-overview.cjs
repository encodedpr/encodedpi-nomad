const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(process.argv[2] || path.join(__dirname,
  '../../packages/luci-app-uplink-manager/htdocs/luci-static/resources/view/uplink-manager/overview.js'), 'utf8');
const config = {
  interface: [
    { '.name': 'wan', enabled: '1', family: 'ipv4', track_ip: ['1.1.1.1'], down: '3', up: '3', interval: '10', reliability: '1' },
    { '.name': 'wwan', enabled: '1', family: 'ipv4', track_ip: ['1.1.1.1'], down: '3', up: '2', interval: '30', reliability: '1' }
  ],
  member: [{ '.name': 'ethernet_primary', interface: 'wan', metric: '1', weight: '1' },
    { '.name': 'cellular_backup', interface: 'wwan', metric: '2', weight: '1' }],
  policy: [{ '.name': 'wan_failover', use_member: ['ethernet_primary', 'cellular_backup'] }]
};
const healthy = () => ({ interfaces: Object.fromEntries(['wan','wwan','wan6'].map(name => [name,
  { status: 'online', tracking: 'active', up: true, track_ip: [{ip:'1.1.1.1',status:'up'}] }])) });
function element(tag, attrs, children) {
  if (children === undefined && (Array.isArray(attrs) || typeof attrs === 'string')) [children, attrs] = [attrs, {}];
  return {tag, attrs: attrs || {}, children: children || []};
}
async function render({report='Current policies:\nwan_failover:\n wan\n\n', mode='ethernet', status=healthy(), failed=false, network={}}={}) {
  const context = {view:{extend:x=>x}, rpc:{declare:options=>()=>failed ? Promise.reject(Error('unavailable')) : Promise.resolve(options.object === 'network.interface' ? Object.keys(network).map(interface=>({interface})) : status)},
    fs:{exec_direct:()=>failed ? Promise.reject(Error('unavailable')) : Promise.resolve(report),
      read:()=>failed ? Promise.reject(Error('unavailable')) : Promise.resolve(mode)},
    uci:{load:()=>Promise.resolve(), sections:(_name,type)=>config[type] || [], get:(name,section,option)=>network[section]?.[option]},
    controls:{render:()=>Promise.resolve(element('div',{},[]))},
    poll:{add:()=>{}}, E:element, L:{url:(...parts)=>'/cgi-bin/luci/'+parts.join('/'),resource:x=>x,resolveDefault:(p,d)=>p.catch(()=>d)},
    _:x=>x, document:{querySelector:()=>({appendChild:()=>{}})}, Date, Promise, console};
  const code = `(function(){${source}\n})()`;
  const view = vm.runInNewContext(code, context);
  const tree = await view.render(await view.load());
  assert.equal(view.handleSaveApply, null, 'overview must not apply configuration');
  return JSON.stringify(tree);
}
(async () => {
  let text=await render();
  assert.match(text,/Active IPv4 policy/);
  assert.match(text,/Selected for new IPv4 connections/);
  assert.match(text,/Ready.*standby/);
  assert.match(text,/IPv6 controller selection/);
  text=await render({report:'Current policies:\r\nwan_failover:\r\n wwan\r\n\r\n'});
  assert.match(text,/5G cellular.*selected/);
  text=await render({report:'Current policies:\nwan_failover:\n wan (50%)\n wwan (50%)\n\n'});
  assert.match(text,/Load sharing/);
  text=await render({report:'Current policies:\nwan_failover:\n default\n\n', mode:'offline'});
  assert.match(text,/Main routing table fallback/);
  assert.match(text,/Offline/);
  for (const report of ['', 'other_wan_failover:\n wan\n', 'wan_failover:\n unexpected result\n', 'wan_failover:\n wan\n wan\n', 'wan_failover:\n constructor\n', 'wan_failover:\n __proto__\n', 'wan_failover:\n wan (101%)\n']) {
    text=await render({report,mode:'invalid'}); assert.match(text,/Unknown/); assert.doesNotMatch(text,/Selected for new IPv4 connections/);
  }
  text=await render({failed:true}); assert.match(text,/Unavailable/); assert.doesNotMatch(text,/Ready.*standby/);
  assert.doesNotMatch(text,/Setup required/);
  text=await render({mode:'constructor'}); assert.match(text,/Unknown — controller state unavailable/);
  const status=healthy(); status.interfaces.wwan.tracking='paused';
  text=await render({status}); assert.match(text,/Not ready/);
  status.interfaces.wan.status='offline';
  text=await render({status}); assert.match(text,/Selected.*health check is not ready/);
  status.interfaces['<extra>']={status:'offline',tracking:'active'};
  text=await render({status}); assert.match(text,/<extra>/); assert.doesNotMatch(source,/innerHTML/);
  text=await render({mode:'cellular', network:{wifiwan:{proto:'dhcp'}}});
  assert.match(text,/5G cellular/);
  console.log('PASS: policy selection, fallback/unknown, health, IPv6, Wi-Fi setup, editor links and safe rendering');
})().catch(error=>{console.error(error);process.exitCode=1;});
