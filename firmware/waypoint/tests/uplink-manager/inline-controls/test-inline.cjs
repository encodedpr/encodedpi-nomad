const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '../../../packages/luci-app-uplink-manager/htdocs/luci-static/resources');
let writes = [], scans = 0, applies = 0, maps = [], applyOrder = [], modal = null, notices = [];
const fixtures = () => ({
  mwan3: {
    wan: {'.type':'interface',enabled:'1',family:'ipv4',track_ip:['1.1.1.1'],down:'3',up:'3'},
    wwan: {'.type':'interface',enabled:'1',family:'ipv4',track_ip:['1.1.1.1'],down:'3',up:'2'},
    ethernet_primary: {'.type':'member',interface:'wan',metric:'1',weight:'1'},
    cellular_backup: {'.type':'member',interface:'wwan',metric:'2',weight:'1'},
    wan_failover: {'.type':'policy',use_member:['ethernet_primary','cellular_backup']}
  },
  network: {lan:{'.type':'interface',proto:'static',device:'br-lan'},bridge:{'.type':'device',type:'bridge',name:'br-lan',ports:['eth1']},wan:{'.type':'interface',proto:'dhcp',device:'eth0',metric:'10'},wwan:{'.type':'interface',proto:'modemmanager',apn:'test-apn',metric:'20'}},
  wireless: {radio0:{'.type':'wifi-device'},ap0:{'.type':'wifi-iface',mode:'ap',device:'radio0',ssid:'Existing AP',key:'existing-test-key'}},
  firewall: {lan_zone:{'.type':'zone',name:'lan',network:['lan']},wan_zone:{'.type':'zone',name:'wan',network:['wan','wwan'],masq:'1'}}
});
let data = fixtures(), pending = {}, loaded = new Set(), onLoad = null;
const uci = {
  load:config=>{loaded.add(config);if(onLoad)onLoad(config);return Promise.resolve();}, unload(config){loaded.delete(config);},
  get:(config,section,option)=>!loaded.has(config) ? undefined : option === undefined ? data[config]?.[section] : data[config]?.[section]?.[option],
  sections:(config,type)=>Object.entries(loaded.has(config) ? data[config]||{} : {}).filter(([,s])=>s['.type']===type).map(([name,s])=>({...s,'.name':name})),
  add:(config,type,name)=>{writes.push(['add',config,name]);data[config][name]={'.type':type};return name;},
  set:(config,section,option,value)=>{writes.push(['set',config,section,option]);data[config][section][option]=value;},
  unset:(config,section,option)=>{writes.push(['unset',config,section,option]);delete data[config][section][option];},
  save:()=>Promise.resolve(), changes:()=>Promise.resolve(pending)
};
function E(tag,attrs,children) {
  if (children===undefined && (Array.isArray(attrs)||typeof attrs==='string')) [children,attrs]=[attrs,{}];
  return {tag,attrs:attrs||{},children:children||[],value:attrs?.value||'',checked:false,disabled:!!attrs?.disabled,events:{},
    replaceChildren(...nodes){this.children=nodes;},appendChild(node){this.children.push(node);},addEventListener(event,handler){this.events[event]=handler;},querySelectorAll(){return [];}};
}
class FormMap {
  constructor(config,title) {this.config=config;this.title=title;this.children=[];maps.push(this);}
  section(type,name,title) {
    const section={sectiontype:name,title,children:[],option(type,option,title,description) {
      const field={type,option,title,description,map:this.map,value(){},depends(){},formvalue:()=>undefined};
      this.children.push(field);return field;
    },render:()=>Promise.resolve(E('div',{},[]))};section.map=this;this.children.push(section);return section;
  }
  render(){return Promise.resolve(E('div',{'class':'cbi-map'},[E('h3',{},[this.title]),...this.children.map(s=>E('section',{},s.children.map(o=>E('input',{'aria-label':o.title,'data-option':o.option,'data-type':o.datatype}))))]));}
  save(){return Promise.resolve();}
  reset(){return Promise.resolve();}
}
const context={E,uci,TextEncoder,Promise,console,Date,Set,Map,
  _:s=>s,baseclass:{extend:x=>x},view:{extend:x=>x},
  form:{Map:FormMap,GridSection:class{},NamedSection:class{},DummyValue:class{},Value:class{},DynamicList:class{},Flag:class{}},
  ui:{createHandlerFn:(_this,fn,...args)=>(...rest)=>fn.apply(_this,[...args,...rest]),showModal:(title,nodes)=>(modal=E('div',{'data-title':title},nodes)),hideModal(){modal=null;},addNotification(_title,node){notices.push(node);},changes:{init(){applyOrder.push('init');return Promise.resolve();},apply(checked){assert.equal(checked,true);assert.equal(applyOrder.at(-1),'init');applyOrder.push('apply');applies++;}}},
  rpc:{declare:options=>(...args)=>{
    if(options.object==='iwinfo'){scans++;return Promise.resolve([]);}
    if(options.object==='network.interface')return Promise.resolve([]);
    return Promise.resolve({interfaces:{wan:{status:'online',tracking:'active',up:true},wwan:{status:'online',tracking:'active',up:true}}});
  }},
  fs:{exec_direct:()=>Promise.resolve('Current policies:\nwan_failover:\n wan\n\n'),read:()=>Promise.resolve('ethernet')},
  poll:{add(){}},L:{url:(...parts)=>'/cgi-bin/luci/'+parts.join('/'),hasViewPermission:()=>true,resolveDefault:(p,d)=>p.catch(()=>d),bind:(fn,self,...args)=>fn.bind(self,...args)}
};
function load(file){return vm.runInNewContext('(function(){'+fs.readFileSync(path.join(root,file),'utf8')+'\n})()',context);}
function find(tree,predicate){if(!tree||typeof tree!=='object')return null;if(predicate(tree))return tree;for(const child of Array.isArray(tree.children)?tree.children:[tree.children]){const match=find(child,predicate);if(match)return match;}return null;}
(async()=>{
  const modelFile=path.join(root,'uplink_manager/model.js');
  context.model=fs.existsSync(modelFile)?load('uplink_manager/model.js'):{};
  context.discovery={read:()=>Promise.reject(Error('inventory unavailable'))};
  const controlsFile=path.join(root,'uplink_manager/controls.js');
  context.controls=fs.existsSync(controlsFile)?load('uplink_manager/controls.js'):{render:()=>Promise.resolve(E('div',{},[]))};
  const view=process.argv[2] ? vm.runInNewContext('(function(){'+fs.readFileSync(process.argv[2],'utf8')+'\n})()',context) : load('view/uplink-manager/overview.js');
  const tree=await view.render(await view.load());
  assert.ok(find(tree,n=>n.tag==='button'&&JSON.stringify(n.children).includes('Apply priority & checks')),'priority/health Apply button must be on this page');
  assert.ok(find(tree,n=>n.tag==='input'&&n.attrs['data-option']==='metric'),'priority must have an editable field');
  assert.ok(find(tree,n=>n.tag==='input'&&n.attrs['data-option']==='down'),'failure threshold must have an editable field');
  assert.ok(find(tree,n=>n.tag==='button'&&JSON.stringify(n.children).includes('Scan Wi-Fi')),'Wi-Fi scan must be on this page');
  assert.equal(find(tree,n=>n.attrs?.id==='um-radio').children.length,1,'a cold page must load wireless configuration and expose its enabled radio');
  assert.equal(writes.length,0,'render/load must not stage changes');assert.equal(scans,0,'render/load must not scan');assert.equal(applies,0);
  const applyButton=find(tree,n=>n.tag==='button'&&JSON.stringify(n.children).includes('Apply priority & checks'));
  await applyButton.attrs.click();assert.equal(applies,1);assert.deepEqual(applyOrder,['init','apply']);applies=0;
  const model=context.model;
  assert.equal(model.security({encryption:{enabled:false}}),'none');
  assert.equal(model.security({encryption:{enabled:true,wpa:[2],authentication:['psk']}}),'psk2');
  assert.equal(model.security({encryption:{enabled:true,wpa:[2,3],authentication:['psk','sae']}}),'sae-mixed');
  assert.equal(model.security({encryption:{enabled:true,wpa:[2],authentication:['802.1x']}}),null);
  assert.equal(model.security({}),null);
  const request={radio:'radio0',ssid:'  Trusted WiFi  ',encryption:'psk2',key:'test-password',priority:'3'};
  const original=JSON.stringify(data), plan=model.planJoin(request);
  assert.equal(JSON.stringify(data),original,'planning must not mutate configuration');
  model.stage(plan);
  assert.equal(data.wireless.um_wifi.ssid,request.ssid,'SSID whitespace must be preserved');
  assert.equal(data.network.wifiwan.proto,'dhcp');assert.equal(data.wireless.um_wifi.network,'wifiwan');
  assert.equal(data.mwan3.um_wifi.interface,'wifiwan');assert.equal(data.mwan3.um_wifi.metric,'3');
  assert.deepEqual(JSON.parse(JSON.stringify(data.mwan3.wan_failover.use_member)),['ethernet_primary','cellular_backup','um_wifi']);
  const before=JSON.parse(original);
  for(const [config,section] of [['network','wan'],['network','wwan'],['wireless','ap0'],['mwan3','ethernet_primary'],['mwan3','cellular_backup']])assert.deepEqual(data[config][section],before[config][section]);
  data=fixtures();writes=[];
  for(const invalid of [{...request,radio:'evil; command'},{...request,encryption:'enterprise'},{...request,key:'short'},{...request,key:'é'.repeat(32)},{...request,ssid:'é'.repeat(17)},{...request,priority:'1'}]) {
    assert.throws(()=>model.planJoin(invalid));assert.equal(writes.length,0);
  }
  for(const [config,section,value] of [['network','wifiwan',{'.type':'interface',proto:'modemmanager'}],['wireless','um_wifi',{'.type':'wifi-iface',mode:'ap'}],['mwan3','um_wifi',{'.type':'rule'}],['mwan3','um_wifi',{'.type':'member',interface:'unrelated'}]]) {
    data=fixtures();data[config][section]=value;assert.throws(()=>model.planJoin(request));assert.equal(writes.length,0);
  }
  for (const metric of ['5','10','20','not-a-number','70000']) {
    data=fixtures();data.network.wifiwan={'.type':'interface',proto:'dhcp',metric};assert.throws(()=>model.planJoin(request));assert.equal(writes.length,0);
  }
  data=fixtures();data.network.wifiwan={'.type':'interface',proto:'dhcp',metric:'30',disabled:'1'};
  model.stage(model.planJoin(request));assert.equal(data.network.wifiwan.disabled,undefined);writes=[];
  data=fixtures();model.stage(model.planJoin(request));writes=[];model.stage(model.planDisconnect());
  assert.equal(data.wireless.um_wifi.disabled,'1');assert.equal(data.network.wifiwan.auto,'0');
  pending={wireless:[['set','other','key','sensitive-test-value']]};
  await assert.rejects(model.requireCleanSession());assert.equal(applies,0);
  pending={};await model.requireCleanSession();
  data=fixtures();writes=[];applies=0;applyOrder=[];
  context.discovery=load('uplink_manager/discovery.js');
  context.discovery.read=async()=>({network:data.network,mwan3:data.mwan3,firewall:data.firewall,
    devices:{eth0:{type:1,devtype:'ethernet',ifindex:2},eth1:{type:1,devtype:'ethernet',ifindex:3,master:'br-lan'},'br-lan':{bridge:true,ifindex:4,ports:['eth1']},eth2:{type:1,devtype:'ethernet',ifindex:8}},
    interfaces:[{interface:'lan',device:'br-lan'},{interface:'wan',device:'eth0'},{interface:'wwan',l3_device:'wwan0'}]});
  const roleTree=await context.controls.render();await new Promise(setImmediate);
  const action=(tree,text)=>find(tree,n=>n.tag==='button'&&n.children.includes(text));
  assert.ok(action(roleTree,'Use as WAN'));assert.ok(action(roleTree,'Bridge into LAN'));
  assert.equal(writes.length,0);assert.equal(applies,0);
  await action(roleTree,'Use as WAN').attrs.click();
  assert.equal(modal.attrs['data-title'],'Add uplink to failover');
  await action(modal,'Cancel').attrs.click();assert.equal(writes.length,0);
  await action(roleTree,'Bridge into LAN').attrs.click();
  assert.equal(modal.attrs['data-title'],'Bridge adapter into LAN');
  assert.ok(JSON.stringify(modal.children).includes('br-lan'));
  assert.ok(JSON.stringify(modal.children).includes('existing DHCP server'));
  await action(modal,'Cancel').attrs.click();assert.equal(writes.length,0);assert.equal(applies,0);
  await action(roleTree,'Bridge into LAN').attrs.click();
  pending={network:[['set','other','metric','50']]};
  await action(modal,'Bridge and apply').attrs.click();assert.equal(writes.length,0);assert.equal(applies,0);assert.ok(notices.length);
  pending={};notices=[];data.network.bridge.ports.push('eth9');
  await action(modal,'Bridge and apply').attrs.click();assert.equal(writes.length,0);assert.equal(applies,0);assert.ok(notices.length);
  data=fixtures();notices=[];
  find(roleTree,n=>n.attrs?.class==='cbi-map').events.input();
  await action(modal,'Bridge and apply').attrs.click();assert.equal(writes.length,0);assert.equal(applies,0);assert.ok(notices.length);
  const cleanTree=await context.controls.render();await new Promise(setImmediate);
  await action(cleanTree,'Bridge into LAN').attrs.click();
  await action(modal,'Bridge and apply').attrs.click();
  assert.deepEqual(writes,[['set','network','bridge','ports']]);
  assert.deepEqual(JSON.parse(JSON.stringify(data.network.bridge.ports)),['eth1','eth2']);
  assert.equal(applies,1);assert.deepEqual(applyOrder,['init','apply']);
  data=fixtures();writes=[];applies=0;notices=[];
  const joinTree=await context.controls.render();await new Promise(setImmediate);
  await action(joinTree,'Enter network / reconnect saved').attrs.click();
  find(modal,n=>n.attrs?.id==='um-ssid').value='New uplink';
  find(modal,n=>n.attrs?.id==='um-key').value='test-password';
  find(modal,n=>n.attrs?.id==='um-encryption').value='psk2';
  onLoad=config=>{if(config==='wireless')data.wireless.um_wifi={'.type':'wifi-iface',mode:'ap',ssid:'Externally added AP'};};
  await action(modal,'Connect and apply').attrs.click();
  assert.equal(writes.length,0,'re-read UCI and reject a profile claimed by another task');
  assert.equal(applies,0);assert.ok(notices.length);assert.equal(data.wireless.um_wifi.mode,'ap');onLoad=null;
  data=fixtures();data.network.bridge.vlan_filtering='1';writes=[];
  const vlanTree=await context.controls.render();await new Promise(setImmediate);
  assert.equal(action(vlanTree,'Bridge into LAN').disabled,true);assert.equal(writes.length,0);
  console.log('PASS: inline fields/actions, Wi-Fi preservation, WAN/LAN role dialogs, cancel/pending/stale/dirty guards and checked bridge apply');
})().catch(error=>{console.error(error);process.exitCode=1;});
