const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const elements=new Map();
function el(id){if(!elements.has(id))elements.set(id,{value:'',hidden:false,innerHTML:'',textContent:'',querySelectorAll(){return []},addEventListener(){},classList:{toggle(){},add(){},remove(){}}});return elements.get(id);}
const context=vm.createContext({Intl,Date,URL,URLSearchParams,console,window:{},
  document:{getElementById:el,querySelector(){return null},addEventListener(){}},
  location:{search:'',href:'https://example.test/'},setTimeout(){},clearTimeout(){},setInterval(){}});
vm.runInContext(fs.readFileSync('web/app.js','utf8').split('(async()=>{showView(')[0],context);
vm.runInContext(fs.readFileSync('web/diary.js','utf8'),context);
vm.runInContext(`
  var SelfViewDiary=window.SelfViewDiary;
  const p={start:0,end:60,app:'p.words',label:'手机学习',device:'p',platform:'android',metric:'foreground'};
  const t={start:30,end:120,app:'t.words',label:'平板学习',device:'t',platform:'android',metric:'foreground'};
  const category={purpose:'learning',label:'学习',apps:['p.words','t.words']};
  const pBlock={start:0,end:60,recorded_seconds:60,platforms:['android'],episode_indexes:[0],title:'手机学习'};
  const tBlock={start:30,end:120,recorded_seconds:90,platforms:['android'],episode_indexes:[1],title:'平板学习'};
  state.data={date:'2026-10-20',start:0,end:86400,screen_seconds:120,hourly:[120],sessions:[p,t],
    devices:[{id:'p',name:'X100',platform:'android',device_kind:'phone'},{id:'t',name:'MagicPad 2',platform:'android',device_kind:'tablet'}],
    phone:{usage_label:'手机与平板',categories:[category],device_views:[
      {id:'p',name:'X100',device_kind:'phone',hourly:[60],screen_seconds:60,categories:[{...category,apps:['p.words']}],blocks:[pBlock]},
      {id:'t',name:'MagicPad 2',device_kind:'tablet',hourly:[90],screen_seconds:90,categories:[{...category,apps:['t.words']}],blocks:[tBlock]}]}};
  state.experience={blocks:[pBlock,tBlock]};
  state.behavior={episodes:[{...p,device_name:'X100',apps:[{app:p.app,label:p.label}]},{...t,device_name:'MagicPad 2',apps:[{app:t.app,label:t.label}]}]};
  state.view='apps';renderApps();SelfViewDiary.renderApps();
`,context);
assert.equal(el('usage-device-filter').hidden,false);
assert.match(el('usage-device').innerHTML,/MagicPad 2/);
assert.equal(vm.runInContext('duration(appRows())',context),120,'all devices overlap is counted once');
el('usage-device').value='t';el('usage-device').onchange();
assert.equal(vm.runInContext('duration(appRows())',context),90);
assert.match(el('mobile-apps-title').textContent,/MagicPad 2/);
assert.match(el('all-apps').innerHTML,/平板学习/);
assert.doesNotMatch(el('all-apps').innerHTML,/手机学习/);
assert.match(el('activity-timeline').innerHTML,/平板学习/);
assert.doesNotMatch(el('activity-timeline').innerHTML,/手机学习/);
assert.match(el('hourly-chart').innerHTML,/使用2分/);
assert.equal(vm.runInContext('state.data.screen_seconds',context),120,'device filter does not rewrite overview total');
el('usage-device').value='p';el('usage-device').onchange();
assert.equal(vm.runInContext('duration(appRows())',context),60);
assert.match(el('all-apps').innerHTML,/手机学习/);
assert.doesNotMatch(el('activity-timeline').innerHTML,/平板学习/);
el('usage-device').value='all';el('usage-device').onchange();
assert.equal(vm.runInContext('duration(appRows())',context),120);
assert.match(el('activity-timeline').innerHTML,/手机学习/);
assert.match(el('activity-timeline').innerHTML,/平板学习/);
console.log('Mobile device filtering keeps application totals, hourly chart and activity origin consistent');
