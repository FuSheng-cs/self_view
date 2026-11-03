const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const elements=new Map();
function element(id){if(!elements.has(id))elements.set(id,{value:'',hidden:false,disabled:false,innerHTML:'',textContent:'',dataset:{},showModal(){this.open=true},close(){this.open=false},addEventListener(){},querySelectorAll(){return []},classList:{toggle(){},add(){},remove(){}}});return elements.get(id);}
const context=vm.createContext({Intl,Date,URL,URLSearchParams,console,AbortController,window:{},
  document:{getElementById:element,addEventListener(){},querySelector(){return null}},
  location:{href:'https://example.test/',search:''},setTimeout(){},clearTimeout(){},setInterval(){}});
vm.runInContext(fs.readFileSync('web/app.js','utf8').split('(async()=>{showView(')[0],context);
vm.runInContext(fs.readFileSync('web/diary.js','utf8'),context);

async function main(){
  vm.runInContext(`
    state.data={date:'2026-10-20',start:0,end:86400,devices:[],stays:[],sessions:[{start:100,end:220,platform:'android',metric:'foreground',app:'words',label:'单词应用',device:'phone'}],phone:{categories:[{purpose:'unknown',label:'其他应用',seconds:120,apps:['words']}],rules:[],category_options:{learning:'学习',unknown:'其他应用'},app_categories:[{app:'words',purpose:'unknown',source:'unknown',automatic_purpose:'unknown',automatic_label:'其他应用'}]}};
    state.view='apps';openApp('words');
  `,context);
  assert.equal(element('app-dialog').open,true);
  assert.equal(element('detail-category').value,'__auto__');
  assert.match(element('detail-category').innerHTML,/学习/);
  element('detail-category').value='learning';
  vm.runInContext(`var calls=[];api=async(path,options)=>{calls.push({path,options});throw new Error('临时失败')};`,context);
  await vm.runInContext('saveAppCategory()',context);
  assert.equal(element('detail-category').value,'learning','failed write retains the chosen category');
  assert.equal(element('app-dialog').open,true);
  assert.equal(element('detail-category-save').disabled,false);
  assert.match(element('detail-category-error').textContent,/临时失败/);
  vm.runInContext(`
    state.appCategory='unknown';
    api=async(path,options)=>{calls.push({path,options})};
    load=async()=>{state.readFailed=false;state.data.phone.rules=[{app:'words',purpose:'learning'}];state.data.phone.categories=[{purpose:'learning',label:'学习',apps:['words'],seconds:120}]};
  `,context);
  await vm.runInContext('saveAppCategory()',context);
  const call=JSON.parse(vm.runInContext('JSON.stringify(calls.at(-1))',context));
  assert.equal(call.options.method,'PUT');
  assert.deepEqual(JSON.parse(call.options.body),{app:'words',label:'单词应用',purpose:'learning'});
  assert.equal(element('detail-category').value,'learning');
  assert.equal(vm.runInContext('state.appCategory',context),'learning','filtered list follows reclassified app');
  assert.match(element('detail-app-id').textContent,/学习.*你的分类/);
  vm.runInContext(`load=async()=>{state.readFailed=false;state.data.phone.rules=[];state.data.phone.categories=[{purpose:'unknown',label:'其他应用',apps:['words'],seconds:120}]}`,context);
  await vm.runInContext('saveAppCategory(true)',context);
  assert.equal(element('detail-category').value,'__auto__');
  assert.equal(element('detail-category-reset').hidden,true);
  assert.match(vm.runInContext('calls.at(-1).path',context),/words$/);
  assert.equal(vm.runInContext('calls.at(-1).options.method',context),'DELETE');
  assert.equal(vm.runInContext('state.appCategory',context),null);
  assert.equal(vm.runInContext('state.data.sessions[0].end',context),220);

  vm.runInContext(`
    state.behavior={episodes:Array.from({length:30},(_,i)=>({start:100+i*100,end:150+i*100,apps:[{app:'a',label:'应用'}]}))};
    state.experience={blocks:Array.from({length:30},(_,i)=>({start:100+i*100,end:150+i*100,recorded_seconds:50,platforms:['android'],title:'片段'+i,episode_indexes:[i]}))};
    window.SelfViewDiary.renderApps();
  `,context);
  let timeline=element('activity-timeline').innerHTML;
  assert.ok(timeline.indexOf('片段29')<timeline.indexOf('片段28'),'latest blocks come first');
  assert.equal(timeline.includes('<h3>片段0</h3>'),false,'first page includes newest 24 blocks');
  assert.match(element('behavior-status').textContent,/最新在前/);
  assert.equal(vm.runInContext('state.experience.blocks[0].title',context),'片段0','source chronology is preserved for AI and indexes');
  element('more-activity').onclick();
  timeline=element('activity-timeline').innerHTML;
  assert.ok(timeline.includes('<h3>片段0</h3>'),'pagination reaches oldest blocks');
  const html=vm.runInContext(`stayCard({start:100,end:4000,confirmed_seconds:180,uncertain_seconds:3720,confidence:'approximate',name:'实验室',nearby_places:['实验室','教学楼'],uncertainty:51,samples:39,place_id:'lab'})`,context);
  assert.match(html,/地点不确定/);assert.match(html,/无需手动确认/);assert.doesNotMatch(html,/待确认/);
  assert.match(html,/不代表到访/);
  console.log('App detail category save/failure/reset, newest-first pagination and location uncertainty wording passed');
}
main().catch(error=>{console.error(error);process.exitCode=1});
