const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const file=path.resolve(__dirname,'../../../packages/luci-app-uplink-manager/htdocs/luci-static/resources/uplink_manager/discovery.js');
const ethernet=index=>({type:1,devtype:'ethernet',wireless:false,ifindex:index,flags:{},link:{carrier:false}});
function fixture(){return {
  devices:{eth0:ethernet(2),eth1:{...ethernet(3),master:'br-lan'},'br-lan':{...ethernet(4),bridge:true,ports:['eth1','phy0-ap0']},wwan0:{devtype:'wwan',flags:{pointtopoint:true}},'phy0-ap0':{...ethernet(5),wireless:true,master:'br-lan'},eth2:ethernet(8)},
  interfaces:[{interface:'wan',device:'eth0',l3_device:'eth0',up:true},{interface:'wan6',device:'eth0',up:true},{interface:'wwan',l3_device:'wwan0',up:true},{interface:'lan',device:'br-lan',up:true}],
  network:{wan:{'.type':'interface',proto:'dhcp',device:'eth0',metric:'10'},wan6:{'.type':'interface',proto:'dhcpv6',device:'eth0'},wwan:{'.type':'interface',proto:'modemmanager',metric:'20'},lan:{'.type':'interface',proto:'static',device:'br-lan'},bridge:{'.type':'device',name:'br-lan',type:'bridge',ports:['eth1']}},
  firewall:{wan:{'.type':'zone',name:'wan',masq:'1',network:['wan','wan6','wwan']},lan:{'.type':'zone',name:'lan',network:['lan']}},
  mwan3:{wan:{'.type':'interface',family:'ipv4'},wwan:{'.type':'interface',family:'ipv4'},ethernet_primary:{'.type':'member',interface:'wan',metric:'1',weight:'1'},cellular_backup:{'.type':'member',interface:'wwan',metric:'2',weight:'1'},wan_failover:{'.type':'policy',use_member:['ethernet_primary','cellular_backup']}}
};}
const context={baseclass:{extend:x=>x},_:x=>x,rpc:{declare:()=>()=>Promise.reject(Error('inventory unavailable'))}};
const app=fs.existsSync(file)?vm.runInNewContext('(function(){'+fs.readFileSync(file,'utf8')+'\n})()',context):{classify:()=>({available:[]})};
let data=fixture();
assert.ok(app.classify(data).available.some(x=>x.id==='device:eth2'),'a new unused USB Ethernet device must be detected');
const before=JSON.stringify(data), candidate=app.classify(data).available.find(x=>x.id==='device:eth2');
assert.equal(candidate.linked,false,'carrier is not Internet health');
const plan=app.plan(data,{id:candidate.id,identity:candidate.identity,priority:'3'});
assert.equal(JSON.stringify(data),before,'discovery/planning must never mutate snapshots');
assert.ok(plan.some(x=>x.config==='network'&&x.values.device==='eth2'&&x.values.proto==='dhcp'));
assert.ok(plan.some(x=>x.config==='mwan3'&&x.name==='wan_failover'&&x.values.use_member.length===3));
assert.ok(!plan.some(x=>x.config==='wireless'||x.name==='ethernet_primary'||x.name==='cellular_backup'||x.config==='network'&&['wan','wan6','wwan','lan'].includes(x.name)));
assert.throws(()=>app.plan(data,{id:candidate.id,identity:candidate.identity,priority:'1'}));
delete data.devices.eth2;assert.equal(app.classify(data).available.length,0);assert.throws(()=>app.plan(data,{id:candidate.id,identity:candidate.identity,priority:'3'}));
data=fixture();data.devices.eth2.ifindex=99;assert.throws(()=>app.plan(data,{id:candidate.id,identity:candidate.identity,priority:'3'}));
data=fixture();data.devices.eth2.master='br-lan';assert.equal(app.classify(data).available.length,0);
data=fixture();data.network.vlan={'.type':'device',type:'8021q',name:'eth2.7',ifname:'eth2'};assert.equal(app.classify(data).available.length,0);
data.network.extra={'.type':'interface',proto:'dhcp',device:'eth2'};assert.equal(app.classify(data).available.length,0);
data=fixture();data.network.guestbridge={'.type':'device',type:'bridge',name:'br-guest',ports:['eth2']};data.network.extra={'.type':'interface',proto:'dhcp',device:'eth2'};assert.equal(app.classify(data).available.length,0);
data=fixture();data.network.guestbridge={'.type':'device',type:'bridge',name:'br-guest',ports:['eth2.7']};data.network.extra={'.type':'interface',proto:'dhcp',device:'eth2'};assert.equal(app.classify(data).available.length,0);
data=fixture();data.devices['br-extra']={...ethernet(9),bridge:true,ports:['phy0-ap0']};data.network.extra={'.type':'interface',proto:'dhcp',device:'br-extra'};assert.equal(app.classify(data).available.some(x=>x.id==='interface:extra'),false);
data=fixture();data.devices.eth2.ip6addrs=[{address:'fd00::2'}];assert.equal(app.classify(data).available.length,0);
data=fixture();data.devices.eth2.ip6addrs=[{address:'fe80::2'}];assert.equal(app.classify(data).available.length,1);
data=fixture();data.network.extra={'.type':'interface',proto:'dhcp',device:'eth2',metric:'30'};data.firewall.wan.network.push('extra');
let rows=app.classify(data).available;assert.equal(rows.length,1);assert.equal(rows[0].id,'interface:extra');
let logicalPlan=app.plan(data,{id:rows[0].id,identity:rows[0].identity,priority:'3'});assert.ok(logicalPlan.some(x=>x.config==='mwan3'&&x.name==='extra'));
data.mwan3.other_policy_member={'.type':'member',interface:'extra',metric:'50',weight:'10'};
logicalPlan=app.plan(data,{id:rows[0].id,identity:rows[0].identity,priority:'3'});assert.ok(!logicalPlan.some(x=>x.name==='other_policy_member'));
data.firewall.lan.network.push('extra');assert.equal(app.classify(data).available.length,0);
data=fixture();data.network.bad={'.type':'interface',proto:'dhcp',device:'eth1'};assert.equal(app.classify(data).available.some(x=>x.id==='interface:bad'),false);
data=fixture();data.network.tunnel={'.type':'interface',proto:'wireguard',device:'eth2'};assert.equal(app.classify(data).available.length,0);
data=fixture();data.network.bad={'.type':'interface',proto:'dhcp',device:'@lan'};assert.equal(app.classify(data).available.some(x=>x.id==='interface:bad'),false);
data=fixture();data.mwan3.um_wan_eth2={'.type':'rule'};assert.throws(()=>app.plan(data,{id:candidate.id,identity:candidate.identity,priority:'3'}));
data=fixture();data.mwan3.ethernet_primary.metric='broken';assert.throws(()=>app.plan(data,{id:candidate.id,identity:candidate.identity,priority:'3'}));
// LAN role changes append only a free physical port to the existing LAN bridge.
data=fixture();
const target=app.lanBridge(data);
assert.ok(target,'a direct non-VLAN LAN bridge must be eligible');
const bridgeRequest={id:candidate.id,identity:candidate.identity,bridgeIdentity:target.identity};
const pristine=JSON.stringify(data), bridgePlan=app.planBridge(data,bridgeRequest);
assert.equal(JSON.stringify(data),pristine);
assert.deepEqual(JSON.parse(JSON.stringify(bridgePlan)),[{config:'network',name:'bridge',type:'device',values:{ports:['eth1','eth2']}}]);
for(const change of [
 d=>delete d.devices.eth2,
 d=>d.devices.eth2.ifindex=99,
 d=>d.devices.eth2.master='br-lan',
 d=>d.network.extra={'.type':'interface',proto:'dhcp',device:'eth2'},
 d=>d.network.bridge.ports.push('eth3'),
 d=>d.network.bridge.vlan_filtering='1',
 d=>d.network.vlan={'.type':'bridge-vlan',device:'br-lan',vlan:'3'},
 d=>d.network.lan.type='bridge',
 d=>d.network.lan.device='@other',
 d=>d.network.duplicate={...d.network.bridge},
 d=>d.firewall.wan.network.push('lan'),
 d=>d.mwan3.another={'.type':'member',interface:'lan',metric:'3'},
 d=>d.network.other={'.type':'interface',proto:'dhcp',device:'@lan'},
 d=>d.devices['br-lan'].bridge=false,
 d=>delete d.network.bridge
]) {
 const changed=fixture();change(changed);assert.throws(()=>app.planBridge(changed,bridgeRequest));
}
data=fixture();data.network.bridge.stp='1';data.network.bridge.igmp_snooping='1';
assert.equal(app.planBridge(data,bridgeRequest).length,1);
assert.equal(data.network.bridge.stp,'1');assert.equal(data.network.bridge.igmp_snooping,'1');
data=fixture();data.network.extra={'.type':'interface',proto:'dhcp',device:'eth2'};
const logical=app.classify(data).available.find(x=>x.id==='interface:extra');
assert.throws(()=>app.planBridge(data,{id:logical.id,identity:logical.identity,bridgeIdentity:target.identity}));
assert.throws(()=>app.classify({...fixture(),devices:null}));
app.read().then(()=>{throw Error('failed inventory must reject');},()=>console.log('PASS: hotplug, logical uplinks, raw devices, LAN/VLAN/alias protection, stale identity, collisions, rank and preservation'));
