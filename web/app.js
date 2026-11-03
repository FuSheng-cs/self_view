'use strict';
const $=id=>document.getElementById(id);
const state={demo:false,loggedIn:false,view:'overview',data:null,appHour:null,sessionLimit:50,appCategory:null,appDevice:null,journeyRange:null,mapMode:'route',picking:false,place:null,archived:[],request:0,repairDevice:null};
const appUrl=path=>typeof SelfViewSpace==='undefined'?path:SelfViewSpace.url(path);
const appBase=()=>typeof SelfViewSpace==='undefined'?location.origin:SelfViewSpace.baseURL();
const colors=['#397dac','#279282','#8b78ad','#b98a45','#567e9d','#ae7586'];
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const dateFormat=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'});
const today=()=>dateFormat.format(new Date());
const clock=ts=>new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(ts*1000));
function timeLabel(seconds){if(seconds>0&&seconds<60)return '不足1分';const m=Math.max(0,Math.round(seconds/60));return m>=60?`${Math.floor(m/60)}小时 ${m%60}分`:`${m}分`;}
function ago(ts){if(!ts)return '尚无记录';const n=Math.max(0,Date.now()/1000-ts);return n<60?'刚刚':n<3600?`${Math.floor(n/60)}分钟前`:n<86400?`${Math.floor(n/3600)}小时前`:`${Math.floor(n/86400)}天前`;}
function stamp(ts){return ts?`${dateFormat.format(new Date(ts*1000))===$('date').value?'':dateFormat.format(new Date(ts*1000)).slice(5)+' '}${clock(ts)}`:'尚无记录';}
function toast(message,undo){$('toast-text').textContent=message;$('toast').hidden=false;$('toast-undo').hidden=!undo;$('toast-undo').onclick=undo?async()=>{try{await undo();$('toast').hidden=true;}catch(e){toast(e.message);}}:null;clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('toast').hidden=true,undo?9000:4500);}
async function api(path,options={}){
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),20000);
  try{
    const response=await fetch(appUrl(path),{...options,signal:controller.signal,headers:{'Content-Type':'application/json',...options.headers}});
    let data;try{data=await response.json();}catch{const error=new Error(response.status>=500?'服务器暂时不可用，请稍后重试。':'未能读取记录，请稍后刷新。');error.status=response.status;throw error;}
    if(!response.ok){const error=new Error(typeof data.detail==='string'?data.detail:'操作未完成，请检查输入后重试。');error.status=response.status;throw error;}return data;
  }catch(error){if(error.name==='AbortError')throw new Error('连接超时，已有记录仍保留，请稍后重试。');if(error instanceof TypeError)throw new Error('暂时无法连接服务器，请检查网络后重试。');throw error;}
  finally{clearTimeout(timer);}
}
const empty=(title,detail,action='')=>`<div class="empty-state"><h3>${esc(title)}</h3><p>${esc(detail)}</p>${action}</div>`;
function union(intervals){const result=[];for(const [a,b] of intervals.filter(([a,b])=>b>a).sort((a,b)=>a[0]-b[0])){const p=result.at(-1);if(p&&a<=p[1])p[1]=Math.max(p[1],b);else result.push([a,b]);}return result;}
const duration=rows=>union(rows.map(s=>[s.start,s.end])).reduce((n,[a,b])=>n+b-a,0);
const phoneSessions=()=>state.data.sessions.filter(s=>s.platform==='android'&&s.metric==='foreground');
const mobileUsageLabel=()=>state.data?.phone?.usage_label||'手机';
const selectedDeviceUsage=()=>state.data?.phone?.device_views?.find(d=>d.id===state.appDevice);
const appDeviceSessions=()=>phoneSessions().filter(s=>!state.appDevice||s.device===state.appDevice);
function clipped(rows,range){if(!range)return rows;return rows.map(s=>({...s,start:Math.max(s.start,state.data.start+range[0]),end:Math.min(s.end,state.data.start+range[1])})).filter(s=>s.end>s.start);}
function summarize(rows){const groups=new Map();for(const s of rows){if(!groups.has(s.app))groups.set(s.app,{app:s.app,label:s.label,rows:[],devices:new Set()});const g=groups.get(s.app);g.rows.push(s);g.devices.add(s.device);}return [...groups.values()].map(g=>({...g,seconds:duration(g.rows),devices:[...g.devices]})).sort((a,b)=>b.seconds-a.seconds);}
function categoryFor(app){return state.data.phone?.categories.find(c=>c.apps.includes(app));}
function appRows(){let rows=clipped(appDeviceSessions(),state.appHour===null?null:[state.appHour*3600,(state.appHour+1)*3600]);const q=$('app-search').value.trim().toLowerCase();return rows.filter(s=>(!state.appCategory||categoryFor(s.app)?.purpose===state.appCategory)&&(!q||s.label.toLowerCase().includes(q)||s.app.toLowerCase().includes(q)));}
function latestPoint(data=state.data){return data.tracks.flatMap(t=>t.latest?[{...t.latest,device:t.device}]:t.segments.flat().map(p=>({lon:p[0],lat:p[1],ts:p[2],accuracy:p[3],device:t.device}))).sort((a,b)=>b.ts-a.ts)[0];}
function phoneStatus(field){return Math.max(0,...state.data.devices.filter(d=>d.platform==='android').map(d=>d.status?.[field]||0));}
function locationWarning(s,now=Date.now()/1000){
  if(s.enabled===false)return '';
  if(s.location_health==='permission_denied'||s.permission_location==='denied')return '设备上次报告定位权限未开启，应用时长仍可记录。';
  if(s.location_health==='system_off'||s.location_enabled===false)return '设备上次报告系统定位已关闭，重新开启后才能继续采样。';
  if(s.location_save_error)return s.location_save_error;
  if(s.location_health==='stale')return '设备上次报告位置采样延迟，正在尝试恢复；服务运行和上传成功均不代表已得到新位置。';
  const observed=s.location_observed_until||s.location_collected_until;
  if(observed&&now-observed>1200)return '位置样本已超过20分钟未更新，可在手机检查定位和后台权限；已有记录保留。';
  return '';
}
function locationDiagnostics(s,deviceId){
  if(!s.location_health)return '';
  const rows=[['采样来源',s.location_last_source||'等待新样本'],['采集方式',s.location_backend||'等待报告'],['目标采样间隔',s.location_interval_seconds?`约${Math.round(s.location_interval_seconds/60)}分钟（系统可能延迟）`:'等待报告'],['本机最新位置',stamp(s.location_observed_until)],['最近订阅请求',stamp(s.location_requested_at)],['最近收到定位回调',stamp(s.location_last_callback_at)],['最近写入位置',stamp(s.location_last_saved_at)],['最近尝试恢复',stamp(s.location_last_recovery_at)],['自动恢复次数',Number(s.location_recovery_count)||0]];
  return `<details data-panel-key="location:${esc(deviceId)}"><summary>定位采集诊断</summary><p class="fine-print">这是设备上次上传的状态。回调可能包含旧缓存；本机最新位置才表示真实采样进度，服务器收到的位置可能稍晚。</p><dl>${rows.map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join('')}</dl>${[s.location_gms_error,s.location_native_error].filter(Boolean).map(v=>`<p class="fine-print">${esc(v)}</p>`).join('')}</details>`;
}

function showView(view,{scroll=true}={}){const names={overview:state.data&&state.data.date!==today()?'这一天':'今天',apps:'应用时间',places:'地点行迹',insights:'本周回顾',devices:'设置'};if(!names[view])view='overview';state.view=view;document.querySelectorAll('.view').forEach(v=>v.hidden=v.id!==view+'-view');document.querySelectorAll('[data-view]').forEach(b=>{b.classList.toggle('active',(b.dataset.view===view||(view==='insights'&&b.dataset.view==='overview')));if(b.dataset.view===view||(view==='insights'&&b.dataset.view==='overview'))b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');});$('page-title').textContent=names[view];const url=new URL(location.href);url.searchParams.set('view',view);history.replaceState({},'',url);if(state.data)renderView();if(scroll)window.scrollTo({top:0,behavior:'instant'});}
function scheduleReadRetry(date,request){
  clearTimeout(state.retryTimer);state.retryAttempt=(state.retryAttempt||0)+1;
  state.retryTimer=setTimeout(()=>{
    if(request!==state.request||date!==$('date').value||!state.loggedIn)return;
    if(document.hidden||state.picking||document.querySelector('dialog[open]')){scheduleReadRetry(date,request);return;}
    load({quiet:true});
  },Math.min(300000,30000*2**Math.min(4,state.retryAttempt-1)));
}
async function load({quiet=false}={}){
  clearTimeout(state.retryTimer);const request=++state.request,date=$('date').value;if(!date)return;
  if(!quiet)$('loading').hidden=false;$('refresh').disabled=true;$('notice').hidden=true;
  try{
    const data=await api(`${state.demo?'/api/v1/demo':'/api/v1/experience/day'}?date=${encodeURIComponent(date)}`);
    if(request!==state.request)return;
    const changedDate=state.data?.date!==data.date;
    const open=new Set([...document.querySelectorAll('details[open][data-panel-key]')].map(el=>el.dataset.panelKey));
    state.data=data;state.behavior=data.behavior||null;state.experience=data.experience||null;state.readFailed=false;state.retryAttempt=0;
    if(typeof SelfViewBehavior!=='undefined')SelfViewBehavior.received(data.behavior,changedDate);
    if(changedDate&&typeof SelfViewDiary!=='undefined')SelfViewDiary.reset();
    render();for(const el of document.querySelectorAll('details[data-panel-key]'))if(open.has(el.dataset.panelKey))el.open=true;
  }catch(e){
    if(request!==state.request)return;
    if(e.status===401&&!state.demo){state.loggedIn=false;openLogin();}
    else{
      const retry=!state.demo&&(!e.status||e.status>=500||e.status===429);
      state.readFailed=retry;
      $('notice').textContent=(state.data?`暂时没能更新，仍保留 ${state.data.date} 的记录。`:'暂时无法读取记录。')+(retry?'正在自动重试。':e.message);
      $('notice').hidden=false;if(retry)scheduleReadRetry(date,request);
    }
  }finally{if(request===state.request){$('loading').hidden=true;$('refresh').disabled=false;}}
}

function render(){const d=state.data;$('demo-banner').hidden=!state.demo;$('logout').hidden=!state.loggedIn;$('mobile-logout').hidden=!state.loggedIn;$('export').disabled=state.demo;$('date-line').textContent=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'long',day:'numeric',weekday:'long'}).format(new Date(d.start*1000));if(state.view==='overview')$('page-title').textContent=d.date===today()?'今天':'这一天';$('today').hidden=d.date===today();$('next').disabled=$('date').value>=today();updateFreshness();renderView();}
function updateFreshness(){if(!state.data)return;const devices=state.data.devices.filter(d=>d.platform==='android'&&!d.revoked),updated=phoneStatus('usage_collected_until'),received=Math.max(0,...devices.map(d=>d.received||0));$('freshness').textContent=state.demo?'演示记录':devices.length>1?`${devices.length}台设备 · 最近同步${ago(received)}`:devices.length?(updated?`${mobileUsageLabel()}记录截至 ${stamp(updated)}`:'等待首次上传'):'等待设备首次上传';$('freshness').classList.toggle('stale',!state.demo&&state.data.date===today()&&devices.some(d=>!d.status?.usage_collected_until||Date.now()/1000-d.status.usage_collected_until>3600));}
function renderView(){if(state.view==='overview'){renderOverview();renderSleep();renderDormLimit();}if(state.view==='apps')renderApps();if(state.view==='places')renderJourney();if(state.view==='devices')renderDevices();if(window.SelfViewBehavior)SelfViewBehavior.render(state.view);}
function renderDormLimit(){
  const d=state.data.dorm_limit,valid=d?.configured&&Number.isFinite(d.eligible_seconds);
  $('dorm-used').textContent=valid?timeLabel(d.eligible_seconds):'—';
  const hasBounds=valid&&Number.isFinite(d.possible_upper_seconds);
  $('dorm-balance-label').textContent=d?.exceeded?'已超出':'剩余参考额度';
  $('dorm-balance').textContent=valid?timeLabel(d.exceeded?d.exceeded_seconds:(d.remaining_seconds??Math.max(0,(d.limit_seconds??7200)-d.eligible_seconds))):'—';
  $('dorm-progress').value=valid?Math.min(d.limit_seconds,d.eligible_seconds):0;
  $('dorm-panel').classList.toggle('over',!!d?.exceeded);$('dorm-panel').classList.toggle('possible',!!d?.possibly_exceeded);
  $('dorm-status').textContent=!d?.configured?'请先在调整规则中选择寝室地点。':!valid?'定位记录不足，暂时无法判断。':d.exceeded?'记录到的寝室停留已超过2小时。':d.possibly_exceeded?'部分时段地点不确定，当前只显示有记录支持的停留。':d.status==='at_limit'?'记录到的寝室停留已达到2小时。':'已有定位支持的停留尚未达到2小时；完整判断仍需看数据缺口。';
  $('dorm-rule').textContent=d?.excluded_windows?`不计入：${d.excluded_windows.night}、${d.excluded_windows.lunch}。地点：${d.place_names.join('、')||'未选择'}。`:'';
  const notes=[d?.uncertain_seconds?`另有约${timeLabel(d.uncertain_seconds)}可能在寝室，未直接计入。`:'',d?.unknown_seconds?`另有${timeLabel(d.unknown_seconds)}地点无法判定${d.unobserved_seconds?`，其中${timeLabel(d.unobserved_seconds)}缺少位置`:''}。`:'',d?.location_gap_count?'存在定位采样缺口。':'',d?.location_stale?'新位置超过20分钟未更新。':'',d?.data_note||'按已有定位估计；缺少记录不能证明全天未超限。'];
  $('dorm-quality').textContent=notes.filter(Boolean).join(' ');$('edit-dorm-policy').disabled=state.demo||!d;
}
function openDormPolicy(){
  if(state.demo||!state.data?.dorm_limit)return;const p=state.data.dorm_limit.policy;
  $('dorm-place').innerHTML='<option value="">按名称自动识别宿舍／寝室／公寓</option>'+(state.data.places||[]).map(x=>`<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('');
  $('dorm-place').value=p.place_ids?.[0]||'';$('dorm-lunch-start').value=p.lunch_start;$('dorm-lunch-end').value=p.lunch_end;$('dorm-error').textContent='';$('dorm-dialog').showModal();
}
async function saveDormPolicy(event){
  event.preventDefault();if(state.dormSaving)return;const lo=$('dorm-lunch-start').value,hi=$('dorm-lunch-end').value;
  if(!lo||!hi||lo<'08:00'||hi>'22:00'||hi<=lo){$('dorm-error').textContent='午休须在08:00–22:00内，结束时间应晚于开始时间。';return;}
  state.dormSaving=true;const controls=$('dorm-form').querySelectorAll('button,input,select');controls.forEach(x=>x.disabled=true);$('dorm-error').textContent='';
  try{const id=$('dorm-place').value;await api('/api/v1/dorm-policy',{method:'PUT',body:JSON.stringify({lunch_start:lo,lunch_end:hi,place_ids:id?[id]:null})});$('dorm-dialog').close();await load({quiet:true});toast('寝室停留规则已保存');}
  catch(error){$('dorm-error').textContent=error.message;}finally{state.dormSaving=false;controls.forEach(x=>x.disabled=false);}
}
function renderSleep(){
  const d=state.data,s=d.sleep,previous=dateFormat.format(new Date((d.start-86400)*1000));
  $('sleep-night').textContent=`${previous.slice(5).replace('-','月')}日 晚 → ${d.date.slice(5).replace('-','月')}日 早`;
  const estimated=s?.status==='estimated'&&Number.isFinite(s.estimated_seconds)&&s.estimated_seconds>=0;
  $('sleep-duration').textContent=estimated?timeLabel(s.estimated_seconds):'—';
  $('sleep-status').textContent=estimated?(s.wake_source==='manual'?`起床时间已修改${s.awake_seconds?' · 已扣除中途用机 '+timeLabel(s.awake_seconds):''}`:'预估睡眠 · 按夜间手机使用间隔计算'):s?.reason||'等待夜间使用记录，缺少记录不表示没有睡眠。';
  $('sleep-bedtime').textContent=s?.last_phone_use_end?stamp(s.last_phone_use_end):'未收到记录';
  const wake=s?.wake_at??s?.first_phone_use_start;
  $('sleep-wake').textContent=wake?clock(wake):'等待记录';
  $('sleep-wake-label').textContent=s?.wake_source==='manual'?'起床时间 · 手动确认':'早上首次使用';
  $('edit-sleep-wake').disabled=state.demo;
  const interruptions=s?.interruptions||[];$('sleep-interruptions').hidden=!interruptions.length;
  $('sleep-interruptions').innerHTML=interruptions.length?`<h3>中途醒来 <span>${interruptions.length}次</span></h3><ul>${interruptions.map(x=>`<li><strong>${clock(x.start)}${x.end?'–'+clock(x.end):''}</strong><span>${x.end?`已记录用机 ${timeLabel(x.seconds)}${x.end_confirmed?'':' · 结束时间待确认'}`:'原起床时间 · 未记录用机时长'}</span></li>`).join('')}</ul>`:'';
  $('sleep-method').textContent=s?.method_note||'用夜间最后一次手机使用结束，到早上首次使用的间隔估算，归到早上日期。';
  $('sleep-warning').textContent=(s?.warnings||[]).join(' ');$('sleep-warning').hidden=!(s?.warnings||[]).length;
}
function openSleepEditor(){
  if(state.demo||!state.data)return;
  state.sleepEditDate=state.data.date;$('sleep-edit-date').textContent=`修改 ${state.sleepEditDate} 的记录`;
  $('sleep-wake-input').value=clock(Date.now()/1000);$('sleep-edit-error').textContent='';
  $('sleep-restore').hidden=state.data.sleep?.wake_source!=='manual';$('sleep-dialog').showModal();
}
async function saveSleepWake(restore=false){
  if(state.sleepSaving)return;const date=state.sleepEditDate;
  const value=$('sleep-wake-input').value,wake=Date.parse(`${date}T${value}:00+08:00`)/1000;
  if(!restore&&(!Number.isFinite(wake)||wake>Date.now()/1000)){$('sleep-edit-error').textContent='请选择有效且不晚于当前的起床时间。';return;}
  state.sleepSaving=true;$('sleep-edit-error').textContent='';
  const controls=$('sleep-form').querySelectorAll('button,input');controls.forEach(x=>x.disabled=true);
  try{
    const result=await api(`/api/v1/sleep/${encodeURIComponent(date)}/wake`,{method:restore?'DELETE':'PUT',...(!restore?{body:JSON.stringify({wake_at:wake})}:{})});
    if(!restore&&state.data?.date===date){state.data.sleep=result;renderSleep();}
    $('sleep-dialog').close();toast(restore?'已恢复自动识别':'起床时间已保存，此前醒来已记入中途醒来');await load({quiet:true});
  }catch(error){$('sleep-edit-error').textContent=error.message;}
  finally{state.sleepSaving=false;controls.forEach(x=>x.disabled=false);}
}
function hourlyButtons(target,selected=null){const hours=selectedDeviceUsage()?.hourly||state.data.hourly;if(target==='app-hours'){$(target).innerHTML='<button class="hour-chip '+(selected===null?'selected':'')+'" data-app-all="true" aria-pressed="'+(selected===null)+'"><span>全天</span><small>'+timeLabel(state.data.screen_seconds)+'</small></button>'+hours.map((s,h)=>`<button class="hour-chip ${selected===h?'selected':''}" data-app-hour="${h}" aria-label="${h}时至${h+1}时，使用${timeLabel(s)}" aria-pressed="${selected===h}"><span>${String(h).padStart(2,'0')}:00</span><small>${timeLabel(s)}</small></button>`).join('');if(selected!==null){const b=$(target).querySelector('[aria-pressed="true"]');$(target).scrollLeft=Math.max(0,b.offsetLeft-$(target).offsetLeft-$(target).clientWidth/2+b.offsetWidth/2);}return;}$(target).innerHTML=hours.map((s,h)=>`<button class="hour-button ${s?'':'empty'} ${selected===h?'selected':''}" data-app-hour="${h}" aria-label="${h}时至${h+1}时，使用${timeLabel(s)}" aria-pressed="${selected===h}" title="${h}:00–${h+1}:00 · ${timeLabel(s)}"><i style="--height:${Math.max(4,s/3600*100)}%"></i></button>`).join('');}
function renderAppList(apps,target,limit=Infinity,{clickable=true}={}){if(!apps.length){const searching=target==='all-apps'&&$('app-search').value.trim();$(target).innerHTML=empty(searching?'没有匹配的应用':'这个时段没有应用记录',searching?'换一个应用名称，或点击“查看全天”清除筛选。':'收到记录后会自动补齐。');return;}const max=apps[0].seconds||1;$(target).innerHTML=apps.slice(0,limit).map((a,i)=>{const color=colors[i%colors.length],tag=clickable?'button':'div';return `<${tag} class="app-row" ${clickable?`data-app="${esc(a.app)}"`:''}><span class="app-icon" style="--color:${color};--tint:${color}14">${esc(a.label.slice(0,1)||'·')}</span><span class="app-detail"><span class="app-title"><span>${esc(a.label||a.app)}</span><strong>${timeLabel(a.seconds)}</strong></span><span class="app-source">${esc(categoryFor(a.app)?.label||'其他应用')}</span><span class="app-track"><i style="--color:${color};--width:${Math.max(1,a.seconds/max*100)}%"></i></span></span></${tag}>`;}).join('');}
function renderOverview(){const d=state.data,m=Math.round(d.screen_seconds/60),label=mobileUsageLabel();$('mobile-usage-title').textContent=label+'使用';$('total-time').innerHTML=phoneSessions().length?`${Math.floor(m/60)}<span>小时</span>${String(m%60).padStart(2,'0')}<span>分钟</span>`:state.experience?.metrics.phone_seconds===0?'0<span>分钟</span>':'—';const until=phoneStatus('usage_collected_until');$('total-caption').textContent=phoneSessions().length?(d.devices.length>1?'按手机与平板的使用区间去重，同一时刻只计一次。':`按实际使用时段合并${until?' · 记录截至 '+stamp(until):''}`):d.devices.length?'这一天尚无移动设备使用记录':'连接手机或平板后自动记录';}
function sessionRows(rows,limit=Infinity){const sorted=rows.filter(s=>s.metric==='foreground').slice().sort((a,b)=>b.start-a.start);return sorted.length?sorted.slice(0,limit).map(s=>`<div class="session-row"><span>${clock(s.start)}–${clock(s.end)}</span><span>${esc(s.label)}</span><strong>${timeLabel(s.end-s.start)}</strong></div>`).join(''):empty('没有使用明细','此时段没有采集到前台记录。');}
function renderCategoryFilters(){const categories=selectedDeviceUsage()?.categories||state.data.phone?.categories||[];$('app-category-filter').innerHTML=[{purpose:'all',label:'全部应用'},...categories].map(c=>`<button class="category-chip ${(!state.appCategory&&c.purpose==='all')||state.appCategory===c.purpose?'selected':''}" data-category="${esc(c.purpose)}" aria-pressed="${(!state.appCategory&&c.purpose==='all')||state.appCategory===c.purpose}">${esc(c.label)}</button>`).join('');}
function renderApps(){
  const views=state.data.phone?.device_views||[];
  if(state.appDevice&&!views.some(d=>d.id===state.appDevice))state.appDevice=null;
  const selected=selectedDeviceUsage(),label=mobileUsageLabel();
  $('usage-device-filter').hidden=views.length<2;
  $('usage-device').innerHTML='<option value="all">全部移动设备</option>'+views.map(d=>`<option value="${esc(d.id)}">${esc(d.name)} · ${d.device_kind==='tablet'?'平板':'手机'}</option>`).join('');
  $('usage-device').value=state.appDevice||'all';
  $('mobile-apps-title').textContent=selected?selected.name+'的使用时间':label+'使用时间';
  $('mobile-distribution-title').textContent='一天的'+(selected?selected.name:label)+'使用分布';
  $('mobile-activity-title').textContent=(selected?selected.name:label)+'使用片段';
  const rows=appRows();$('app-range-label').textContent=(state.appHour===null?'全天':`${state.appHour}:00–${state.appHour+1}:00`)+(state.appCategory?' · '+(categoryFor(rows[0]?.app)?.label||'分类'):'')+` · ${timeLabel(duration(rows))}`;
  if($('hourly-chart'))hourlyButtons('hourly-chart',state.appHour);
  $('clear-app-filter').hidden=state.appHour===null&&!$('app-search').value&&!state.appCategory;
  renderCategoryFilters();renderAppList(summarize(rows),'all-apps');$('session-count').textContent=`${rows.length}条`;$('session-list').innerHTML=sessionRows(rows,state.sessionLimit);$('more-sessions').hidden=rows.length<=state.sessionLimit;
}
function renderAppCategory(){
  const detail=state.detailApp;if(!detail)return;
  const options=state.data.phone?.category_options||{},meta=state.data.phone?.app_categories?.find(a=>a.app===detail.app);
  const rule=state.data.phone?.rules?.find(r=>r.app===detail.app),category=categoryFor(detail.app);
  $('detail-app-id').textContent=`分类：${category?.label||'其他应用'} · ${rule?'你的分类':'自动识别'}`;
  $('detail-category').innerHTML=`<option value="__auto__">自动识别${meta?'（'+esc(meta.automatic_label)+'）':''}</option>`+Object.entries(options).map(([id,label])=>`<option value="${esc(id)}">${esc(label)}</option>`).join('');
  $('detail-category').value=rule?.purpose||'__auto__';
  $('detail-category-reset').hidden=!rule||state.demo;
  $('detail-category').disabled=$('detail-category-save').disabled=state.demo||!meta;
  $('detail-category-note').textContent=state.demo?'演示中不能修改分类。':'保存后用于这个应用的所有日期，后续自动沿用。原始使用时长不变。';
}
function openApp(app){
  const rows=(state.view==='overview'?phoneSessions():appRows()).filter(s=>s.app===app),a=summarize(rows)[0];if(!a)return;
  state.detailApp={app,label:a.label||app,date:state.data.date};
  $('detail-app-name').textContent=a.label;$('detail-app-time').textContent=timeLabel(a.seconds);
  $('detail-category-status').textContent='';$('detail-category-error').textContent='';
  renderAppCategory();$('detail-app-sessions').innerHTML=sessionRows(rows,100);$('app-dialog').showModal();
}
async function saveAppCategory(restore=false){
  const detail=state.detailApp;if(!detail||state.demo||state.categorySaving)return;
  const selected=restore?'__auto__':$('detail-category').value;
  const options=state.data.phone?.category_options||{};
  if(selected!=='__auto__'&&!Object.hasOwn(options,selected)){$('detail-category-error').textContent='请选择有效分类。';return;}
  const previous=categoryFor(detail.app)?.purpose;
  state.categorySaving=true;
  for(const id of ['detail-category','detail-category-save','detail-category-reset'])$(id).disabled=true;
  $('detail-category-error').textContent='';$('detail-category-status').textContent='正在保存…';
  try{
    if(selected==='__auto__')await api('/api/v1/behavior/app-rules/'+encodeURIComponent(detail.app),{method:'DELETE'});
    else await api('/api/v1/behavior/app-rules',{method:'PUT',body:JSON.stringify({app:detail.app,label:detail.label,purpose:selected})});
    // Follow the edited app when it moves out of the currently selected class.
    if(state.appCategory===previous)state.appCategory=selected==='__auto__'?null:selected;
    await load({quiet:true});
    if(state.detailApp===detail){
      if(!state.readFailed&&state.data.date===detail.date)renderAppCategory();
      $('detail-category-status').textContent=state.readFailed?'分类已保存，网络恢复后自动更新统计。':selected==='__auto__'?'已恢复自动分类，统计已更新。':'分类已保存，后续自动沿用，统计已更新。';
    }
  }catch(error){if(state.detailApp===detail){$('detail-category-status').textContent='';$('detail-category-error').textContent=error.message;}}
  finally{state.categorySaving=false;for(const id of ['detail-category','detail-category-save','detail-category-reset'])$(id).disabled=false;}
}

function stayName(s){return s.confidence==='approximate'&&s.name!=='未命名地点'?s.name.replace(/ · 西校园$/,'')+'附近':s.name;}
function clipStay(s,lo,hi){
  const start=Math.max(s.start,lo),end=Math.min(s.end,hi),result={...s,start,end,duration:end-start,range_clipped:start!==s.start||end!==s.end};
  if(s.evidence){result.evidence=s.evidence.filter(e=>e.end>start&&e.start<end).map(e=>({...e,start:Math.max(start,e.start),end:Math.min(end,e.end)}));result.confirmed_seconds=result.evidence.filter(e=>e.confidence==='supported').reduce((n,e)=>n+e.end-e.start,0);result.uncertain_seconds=result.duration-result.confirmed_seconds;result.confidence=s.place_id&&result.confirmed_seconds/result.duration>=.8?'supported':'approximate';}
  return result;
}
function journeyData(){const d=state.data;if(!state.journeyRange)return d;const [lo,hi]=state.journeyRange.map(t=>t+d.start);return {...d,tracks:d.tracks.map(t=>({...t,latest:null,gaps:(t.gaps||[]).filter(g=>g.end>lo&&g.start<hi).map(g=>({...g,start:Math.max(g.start,lo),end:Math.min(g.end,hi),duration:Math.min(g.end,hi)-Math.max(g.start,lo)})),segments:t.segments.map(seg=>seg.filter(p=>p[2]>=lo&&p[2]<hi)).filter(seg=>seg.length)})),stays:d.stays.filter(s=>s.end>lo&&s.start<hi).map(s=>clipStay(s,lo,hi))};}
function renderJourney(){const d=journeyData(),p=latestPoint(d),points=d.tracks.reduce((n,t)=>n+t.segments.flat().length,0);$('location-time').textContent=p?clock(p.ts):'尚无记录';$('location-accuracy').textContent=p?`${stamp(p.ts)} · 精度约 ${Math.round(p.accuracy)}米`:'定位授权并采样后显示';$('stay-total').textContent=d.stays.length?`约 ${timeLabel(d.stays.reduce((n,s)=>n+s.duration,0))}`:'—';$('location-samples').textContent=`${points}个可用样本 · ${d.stays.length}段停留`;
  const advice=[];if(!state.demo&&state.data.date===today()){const warnings=[...new Set(state.data.devices.filter(x=>x.platform==='android'&&!x.revoked&&x.device_kind!=='tablet').map(x=>locationWarning(x.status||{})).filter(Boolean))];advice.push(...warnings);const latest=latestPoint(state.data);if(!warnings.length&&latest&&Date.now()/1000-latest.ts>1200)advice.push(`最近收到的位置来自 ${stamp(latest.ts)}，新采样可能尚未上传，当前所在位置可能已改变。`);}if(p&&p.accuracy>80)advice.push('此位置样本精度较低，附近楼宇可能无法准确区分。');const omitted=d.tracks.reduce((n,t)=>n+(t.omitted_points||0),0);if(omitted)advice.push(`${omitted}个精度较差或异常的样本未连入路线。`);$('location-advice').hidden=!advice.length;$('location-advice').textContent=advice.join(' ');
  $('map-route').classList.toggle('selected',state.mapMode==='route');$('map-route').setAttribute('aria-pressed',state.mapMode==='route');$('map-places').classList.toggle('selected',state.mapMode==='places');$('map-places').setAttribute('aria-pressed',state.mapMode==='places');$('map-caption').textContent=state.journeyRange?`${$('journey-from').value}–${$('journey-to').value} 的位置记录`:'高德地图 · 位置按采样时间显示';
  SelfViewMap.render($('large-map'),d,{mode:state.mapMode,demo:state.demo,picking:state.picking,onPick:pickPlace,onSelect:focusStay});renderStays(d);renderPlaces();
}
function boundaryText(window,kind){if(!window)return '';if(window.earliest&&window.latest)return `${kind}区间 ${stamp(window.earliest)}–${stamp(window.latest)}`;return kind==='到达'?`到达不晚于 ${stamp(window.latest)}；更早边界未知`:`离开不早于 ${stamp(window.earliest)}；更晚边界未知`;}
function stayCard(s){
  const evidence=Number.isFinite(s.confirmed_seconds)?`<p class="stay-meta">较明确定位 ${timeLabel(s.confirmed_seconds)}${s.uncertain_seconds?` · 地点不确定 ${timeLabel(s.uncertain_seconds)}`:''}</p>`:'';
  const uncertainty=s.uncertain_seconds>0?`<details class="stay-explanation" data-panel-key="stay-reason:${esc(s.device||'')}:${s.start}"><summary>为什么有不确定时长？</summary><p>约 ${timeLabel(s.uncertain_seconds)}的采样还不足以确定具体地点${s.nearby_places?.length>1?'，定位误差范围可能覆盖多个常去地点':''}。这部分没有算入较明确定位，无需手动确认。后续补传会自动重算；较早样本未必能补全。</p><p>较明确的区间要求相邻采样能指向同一地点，且精度足够、与相邻地点能区分。采样次数多不等于能辨认具体建筑。</p></details>`:'';
  const bounds=s.arrival_window?`<p class="stay-meta stay-boundary">${esc(boundaryText(s.arrival_window,'到达'))}<br>${esc(boundaryText(s.departure_window,'离开'))}</p>`:'';
  return `<article class="stay-item"><div class="stay-heading"><button class="stay-title" data-stay="${s.index}">${esc(stayName(s))}</button><span class="estimate-pill">${s.short_visit?'短到访':s.confidence==='approximate'?'地点不确定':'位置较稳定'}</span></div><div class="stay-duration">约 ${timeLabel(s.duration)}</div><p class="stay-meta">${s.range_clipped?'筛选时段':'采样覆盖'} ${clock(s.start)}–${clock(s.end)} · ${s.samples}次采样</p>${evidence}${uncertainty}${bounds}<p class="stay-meta">精度参考约 ${Math.round(s.uncertainty)}米${s.max_uncertainty?` · 最差约 ${Math.round(s.max_uncertainty)}米`:''}</p>${s.nearby_places?.length>1?`<p class="stay-meta">可能覆盖的地点（不代表到访）：${esc(s.nearby_places.join('、'))}</p>`:''}${!s.place_id&&!state.demo?`<button class="text-button" data-name-stay="${s.index}">命名这个地点</button>`:''}</article>`;
}
function renderStays(d){const rows=d.stays.map((s,i)=>({...s,index:i,type:'stay'}));for(const t of d.tracks)for(const gap of t.gaps||[])if(!state.journeyRange||gap.end>d.start+state.journeyRange[0]&&gap.start<d.start+state.journeyRange[1])rows.push({...gap,type:'gap'});rows.sort((a,b)=>a.start-b.start);$('full-stays').innerHTML=rows.length?rows.map(s=>s.type==='gap'?`<div class="gap-item">${stamp(s.start)}–${stamp(s.end)}<br>缺少位置采样，这段时间未推测路线或停留。</div>`:stayCard(s)).join(''):empty('还没有可确认的停留','至少需要多次位置采样支持。单个位置点不会被当成一段停留。');}
function renderPlaces(){$('saved-places').innerHTML=(state.data.places||[]).map(p=>{const warnings=(state.data.place_diagnostics||[]).filter(w=>w.place_ids.includes(p.id));return `<article class="saved-place"><strong>${esc(p.name)}</strong><p>识别范围 ${Math.round(p.radius)}米</p>${warnings.map(w=>`<p class="place-overlap">与${esc(w.place_names.filter(n=>n!==p.name).join('、'))}范围重叠，中心相距约${Math.round(w.distance_meters)}米，这些区域会自动保留不确定性。</p>`).join('')}<div class="place-actions"><button class="text-button" data-focus-place="${esc(p.id)}">在地图查看</button><button class="text-button" data-edit-place="${esc(p.id)}">编辑</button><button class="danger-text" data-hide-place="${esc(p.id)}">隐藏</button></div></article>`;}).join('')||empty('给常去的地方起个名字','可以标记宿舍、教学楼和图书馆，随后辨认各处停留。');}
function focusStay(index){const s=journeyData().stays[Number(index)];if(s)SelfViewMap.action($('large-map'),{type:'focus',lat:s.lat,lon:s.lon,radius:s.uncertainty,label:stayName(s)});}
function editPlace(p){if(state.demo){toast('演示中不能修改地点');return;}state.place={...p};$('place-name').value=p.name==='未命名地点'?'':p.name||'';$('place-radius').value=p.radius||60;$('place-dialog-title').textContent=p.id?'编辑地点':'保存地点';$('place-position').textContent='已选好地图位置，保存后生效。';$('place-dialog').showModal();}
function startPicking(){if(state.demo){toast('演示中不能保存地点');return;}state.picking=true;state.mapMode='places';$('place-dialog').close();showView('places',{scroll:false});$('map-help').hidden=false;$('large-map').parentElement.classList.add('picking');$('large-map').scrollIntoView({block:'center',behavior:'smooth'});}
function cancelPicking(){state.picking=false;$('map-help').hidden=true;$('large-map').parentElement.classList.remove('picking');if(state.data&&state.view==='places')renderJourney();}
function pickPlace(lat,lon){if(!state.picking)return;state.place={...state.place,lat,lon};state.picking=false;$('map-help').hidden=true;$('large-map').parentElement.classList.remove('picking');const name=$('place-name').value,radius=$('place-radius').value;editPlace({...state.place,name,radius:Number(radius)});renderJourney();}
async function archivePlace(id){if(state.demo)return;await api('/api/v1/places/'+encodeURIComponent(id),{method:'DELETE'});await load({quiet:true});toast('地点已隐藏，原始位置记录仍保留',()=>restorePlace(id));if($('archived-details').open)await loadArchived();}
async function restorePlace(id){await api('/api/v1/places/'+encodeURIComponent(id)+'/restore',{method:'POST'});await load({quiet:true});await loadArchived();}
async function loadArchived(){if(state.demo){$('archived-places').textContent='演示中没有隐藏地点。';return;}state.archived=(await api('/api/v1/places?include_archived=true')).filter(p=>p.archived);$('archived-places').innerHTML=state.archived.map(p=>`<div class="archived-place"><span>${esc(p.name)}</span><button class="text-button" data-restore-place="${esc(p.id)}">恢复</button></div>`).join('')||'<p class="fine-print">没有隐藏的地点。</p>';}

function renderDevices(){
  const opened=new Set([...$('devices-list').querySelectorAll('details[open][data-panel-key]')].map(el=>el.dataset.panelKey));
  const now=Date.now()/1000;
  const networkNames={available:'已记录',partial:'系统提供了部分汇总',no_buckets:'等待系统汇总',permission_denied:'系统暂未提供',unsupported:'暂不可用',warming_up:'正在初始化',counter_reset:'正在重建计数',not_collected:'等待首次记录',unavailable:'等待系统提供'};
  $('devices-list').innerHTML=state.data.devices.filter(d=>d.platform==='android').map(d=>{
    const s=d.status||{},stale=!d.received||now-d.received>3600,paused=s.enabled===false;
    const issue=state.experience?.service.issues?.find(x=>x.device===d.id);
    const status=d.revoked?'已停用':paused?'已暂停':issue?'设置需留意':stale?'等待补传':'自动记录中';
    return `<article class="device-card"><div class="device-top"><h3>${esc(d.name)}<small class="device-kind-label">${d.device_kind==='tablet'?'平板':'手机'}</small></h3><span class="device-state ${issue?'stale':''}">${status}</span></div><dl class="device-summary"><dt>上次同步</dt><dd>${ago(d.received)}</dd><dt>应用记录</dt><dd>${stamp(s.usage_collected_until)}</dd><dt>个人位置依据</dt><dd>${d.id===state.data.personal_context?.device_id?'主手机 · '+stamp(s.location_collected_until):d.device_kind==='tablet'?'平板位置不参与个人行迹':'使用主手机位置'}</dd><dt>应用流量</dt><dd>${esc(networkNames[s.network_collection_state]||'等待设备报告')}</dd></dl>${issue?`<p class="device-advice">${esc(issue.message)}</p>`:''}${stale&&!d.revoked?'<p class="fine-print">离线记录保存在设备上，联网后会自动补传。</p>':''}<details data-panel-key="record:${esc(d.id)}"><summary>记录详情</summary><dl><dt>客户端版本</dt><dd>${esc(s.app_version||'尚未报告')}</dd><dt>本机待传（快照）</dt><dd>${Number.isFinite(s.queue_size)?s.queue_size+'条':'尚未报告'}</dd>${d.platform==='android'?`<dt>定位服务</dt><dd>${esc(s.location_state||'等待设备报告')}</dd><dt>后台任务</dt><dd>${stamp(s.last_worker_at)}</dd><dt>最近同步方式</dt><dd>${esc(s.last_worker_reason||'尚未报告')}</dd>`:''}</dl>${d.platform==='android'?locationDiagnostics(s,d.id):''}${s.error?`<p class="fine-print">${esc(s.error)}</p>`:''}</details><details data-panel-key="manage:${esc(d.id)}"><summary>设备管理</summary><p class="fine-print">修复连接可保留原设备身份和未上传记录，停用不会删除历史。</p>${!state.demo?`<button class="text-button" data-repair-device="${esc(d.id)}">为原设备重新配对</button>${!d.revoked?`<button class="text-button danger-text" data-revoke="${esc(d.id)}">停用设备上传凭据</button>`:''}`:''}</details></article>`;
  }).join('')||empty('连接后自动记录','在这台设备完成一次安装和授权，之后无需每天打开采集端。');
  for(const el of $('devices-list').querySelectorAll('details[data-panel-key]'))el.open=opened.has(el.dataset.panelKey);
  $('setup-details').open=!state.data.devices.some(d=>!d.revoked);
  if($('mcp-connections').closest('details').open)loadMcpConnections().catch(e=>{$('mcp-connections').textContent=e.message;});
}

async function loadMcpConnections(){
  const target=$('mcp-connections');
  if(state.demo){target.textContent='演示不会连接真实账号或显示个人授权。';return;}
  const rows=await api('/api/v1/mcp/connections');
  target.innerHTML=rows.map(r=>{const active=!r.revoked&&r.expires>Date.now()/1000;return `<div class="mcp-connection"><div><strong>${esc(r.name)}</strong><p>${r.revoked?'已撤销':active?'允许只读访问':'已到期'} · 最近访问：${ago(r.last_used)}</p><p>授权到期：${stamp(r.expires)}</p></div>${active?`<button class="text-button danger-text" data-revoke-mcp="${esc(r.id)}">撤销授权</button>`:''}</div>`;}).join('')||'<p class="fine-print">暂无授权。添加服务器并在本站允许只读访问后，连接会显示在这里。</p>';
}
function openLogin(){if(!$('login-dialog').open){$('login-dialog').showModal();$('password').focus();}}
function resetFilters(){state.appHour=null;state.sessionLimit=50;state.appCategory=null;state.appDevice=null;state.journeyRange=null;$('app-search').value='';}
async function enterDemo(){state.demo=true;$('login-dialog').close();resetFilters();await load();}
async function leaveDemo(){state.demo=false;resetFilters();if(state.loggedIn)await load();else{state.data=null;openLogin();}}
function setDate(value){state.followToday=value===today();$('date').max=today();$('date').value=value;state.appHour=null;state.sessionLimit=50;state.journeyRange=null;state.appCategory=null;cancelPicking();const url=new URL(location.href);url.searchParams.set('date',value);history.replaceState({},'',url);load();}
function updateDateBoundary(){
  const current=today();$('date').max=current;
  if(state.followToday&&$('date').value!==current&&state.loggedIn&&!state.demo&&!state.picking&&!document.querySelector('dialog[open]')){setDate(current);return true;}
  if(state.data){$('today').hidden=state.data.date===current;$('next').disabled=$('date').value>=current;}
  return false;
}
function moveDate(n){const date=new Date($('date').value+'T12:00:00+08:00');date.setDate(date.getDate()+n);setDate(dateFormat.format(date));}
function readRange(prefix){const seconds=v=>{const [h,m]=v.split(':').map(Number);return h*3600+m*60;};const a=seconds($(prefix+'-from').value),b=seconds($(prefix+'-to').value);if(!Number.isFinite(a)||!Number.isFinite(b)||b<=a){toast('结束时间需要晚于开始时间。跨天记录请分别查看。');return null;}return [a,b===86340?86400:b];}
document.addEventListener('click',async event=>{const b=event.target.closest('button');if(!b)return;try{
  if(b.dataset.view)showView(b.dataset.view);if(b.dataset.go)showView(b.dataset.go);
  if(b.dataset.close){$(b.dataset.close).close();if(b.dataset.close==='place-dialog')cancelPicking();}
  if(b.dataset.appHour!==undefined){state.appHour=Number(b.dataset.appHour);state.sessionLimit=50;showView('apps');}
  if(b.dataset.appAll){state.appHour=null;state.sessionLimit=50;renderApps();}
  if(b.dataset.category){state.appCategory=b.dataset.category==='all'?null:b.dataset.category;state.appHour=null;$('app-search').value='';state.sessionLimit=50;showView('apps');}
  if(b.dataset.app)openApp(b.dataset.app);
  if(b.dataset.stay!==undefined)focusStay(b.dataset.stay);
  if(b.dataset.nameStay!==undefined)editPlace(journeyData().stays[Number(b.dataset.nameStay)]);
  if(b.dataset.editPlace){const p=state.data.places.find(p=>p.id===b.dataset.editPlace);if(p)editPlace(p);}
  if(b.dataset.focusPlace){state.mapMode='places';renderJourney();const p=state.data.places.find(p=>p.id===b.dataset.focusPlace);if(p)SelfViewMap.action($('large-map'),{type:'focus',lat:p.lat,lon:p.lon,radius:p.radius,label:p.name});$('large-map').scrollIntoView({block:'center',behavior:'smooth'});}
  if(b.dataset.hidePlace){b.disabled=true;await archivePlace(b.dataset.hidePlace);}
  if(b.dataset.restorePlace){b.disabled=true;await restorePlace(b.dataset.restorePlace);toast('地点已恢复');}
  if(b.dataset.revokeMcp){b.disabled=true;await api('/api/v1/mcp/connections/'+encodeURIComponent(b.dataset.revokeMcp),{method:'DELETE'});await loadMcpConnections();toast('只读授权已撤销，手机采集和网站登录继续有效');}
  if(b.dataset.repairDevice){const d=state.data.devices.find(d=>d.id===b.dataset.repairDevice);$('device-kind').value=d.device_kind||'phone';$('device-kind').disabled=true;state.repairDevice=d.id;$('device-name').value=d.name;$('device-platform').value=d.platform;$('device-platform').disabled=true;$('pair-title').textContent='为原设备重新配对';$('pair-form').hidden=false;$('pair-result').hidden=true;$('pair-dialog').showModal();}
  if(b.dataset.map)SelfViewMap.action($('large-map'),{type:b.dataset.map});

  if(b.dataset.revoke){if(!confirm('停用这台设备的上传凭据？已有记录会保留。'))return;await api('/api/v1/devices/'+encodeURIComponent(b.dataset.revoke),{method:'DELETE'});await load();toast('已停用设备上传凭据');}
}catch(e){toast(e.message);b.disabled=false;}});
$('date').max=today();const requestedDate=new URLSearchParams(location.search).get('date');state.followToday=!requestedDate;$('date').value=requestedDate&&/^\d{4}-\d{2}-\d{2}$/.test(requestedDate)&&requestedDate<=today()?requestedDate:today();$('date').onchange=()=>setDate($('date').value||today());$('previous').onclick=()=>moveDate(-1);$('next').onclick=()=>moveDate(1);$('today').onclick=()=>setDate(today());$('refresh').onclick=()=>load();$('app-search').oninput=()=>{state.sessionLimit=50;if(state.data)renderApps();};$('clear-app-filter').onclick=()=>{state.appHour=null;state.appCategory=null;$('app-search').value='';renderApps();};$('more-sessions').onclick=()=>{state.sessionLimit+=50;renderApps();};
$('login-demo').onclick=enterDemo;$('open-demo').onclick=enterDemo;$('leave-demo').onclick=leaveDemo;$('login-dialog').addEventListener('cancel',e=>e.preventDefault());$('login-form').onsubmit=async e=>{e.preventDefault();const b=e.submitter;b.disabled=true;$('login-error').textContent='';try{const info=await api('/api/v1/login',{method:'POST',body:JSON.stringify({password:$('password').value})});$('password').value='';state.loggedIn=true;state.demo=false;$('login-dialog').close();if(typeof SelfViewSpace==='undefined'||SelfViewSpace.authenticated(info))await load();}catch(error){$('login-error').textContent=error.message;}finally{b.disabled=false;}};
$('logout').onclick=async()=>{try{await api('/api/v1/logout',{method:'POST'});location.reload();}catch(e){toast(e.message);}};
$('mobile-logout').onclick=()=>$('logout').click();
$('add-device').onclick=()=>{if(state.demo){toast('请返回真实记录后连接设备');return;}state.repairDevice=null;$('device-kind').value='phone';$('device-kind').disabled=false;$('device-name').value='';$('device-platform').value='android';$('device-platform').disabled=false;$('pair-title').textContent='连接一台设备';$('pair-form').hidden=false;$('pair-result').hidden=true;$('pair-dialog').showModal();};$('pair-form').onsubmit=async e=>{e.preventDefault();e.submitter.disabled=true;try{const r=await api('/api/v1/pairing',{method:'POST',body:JSON.stringify({name:$('device-name').value.trim(),platform:$('device-platform').value,device_kind:$('device-kind').value,device_id:state.repairDevice||undefined})});$('pair-code').textContent=r.code;$('pair-server').value=appBase();$('pair-detail').textContent=state.repairDevice?'先在原采集端暂停记录，再输入此修复码。设备身份和待传数据会保留。':'在采集端输入这个一次性配对码';$('pair-result').hidden=false;$('pair-form').hidden=true;}catch(error){toast(error.message);}finally{e.submitter.disabled=false;}};
$('copy-pair').onclick=async()=>{try{await navigator.clipboard.writeText(`服务器：${appBase()}\n配对码：${$('pair-code').textContent}`);toast('连接信息已复制');}catch{toast('浏览器未允许复制，请长按配对码复制。');}};
$('mcp-connections')?.closest?.('details')?.addEventListener('toggle',()=>{if($('mcp-connections').closest('details').open)loadMcpConnections().catch(e=>{$('mcp-connections').textContent=e.message;});});
$('copy-mcp-url').onclick=async()=>{try{await navigator.clipboard.writeText($('mcp-url').textContent);toast('MCP 连接地址已复制');}catch{toast('浏览器未允许复制，请选中连接地址复制。');}};
$('new-place').onclick=()=>{state.place={};$('place-name').value='';$('place-radius').value='60';startPicking();};$('adjust-place').onclick=startPicking;$('cancel-pick').onclick=cancelPicking;$('place-dialog').addEventListener('cancel',cancelPicking);
$('place-form').onsubmit=async e=>{e.preventDefault();if(!state.place||!Number.isFinite(state.place.lat)){toast('请先在地图上选择位置');return;}const name=$('place-name').value.trim();if(!name){toast('请填写地点名称');return;}const b=e.submitter;b.disabled=true;try{const p=state.place;await api('/api/v1/places'+(p.id?'/'+encodeURIComponent(p.id):''),{method:p.id?'PUT':'POST',body:JSON.stringify({name,lat:p.lat,lon:p.lon,radius:Number($('place-radius').value),note:p.note||''})});$('place-dialog').close();state.picking=false;state.place=null;await load({quiet:true});toast('地点已保存');}catch(error){toast(error.message);}finally{b.disabled=false;}};
$('map-route').onclick=()=>{state.mapMode='route';renderJourney();SelfViewMap.action($('large-map'),{type:'fit'});};$('map-places').onclick=()=>{state.mapMode='places';renderJourney();SelfViewMap.action($('large-map'),{type:'fit'});};$('retry-map').onclick=()=>{SelfViewMap.reset($('large-map'));renderJourney();};$('archived-details').addEventListener('toggle',()=>{if($('archived-details').open)loadArchived().catch(e=>toast(e.message));});
$('journey-range').onsubmit=e=>{e.preventDefault();const range=readRange('journey');if(range){state.journeyRange=range;renderJourney();SelfViewMap.action($('large-map'),{type:'fit'});}};$('journey-all-day').onclick=()=>{state.journeyRange=null;$('journey-from').value='00:00';$('journey-to').value='23:59';renderJourney();};$('export').onclick=()=>{if(!state.demo)location.href=appUrl('/api/v1/export?scope=phone&date='+encodeURIComponent(state.data.date));};
$('usage-device').onchange=()=>{state.appDevice=$('usage-device').value==='all'?null:$('usage-device').value;state.appHour=null;state.appCategory=null;state.sessionLimit=50;renderApps();if(window.SelfViewDiary)SelfViewDiary.renderApps();};
$('edit-sleep-wake').onclick=openSleepEditor;
$('detail-category-form').onsubmit=e=>{e.preventDefault();saveAppCategory();};
$('detail-category-reset').onclick=()=>saveAppCategory(true);
$('detail-category').onchange=()=>{$('detail-category-status').textContent='';$('detail-category-error').textContent='';};
$('edit-dorm-policy').onclick=openDormPolicy;
$('dorm-form').onsubmit=saveDormPolicy;
$('dorm-dialog').addEventListener('cancel',e=>{if(state.dormSaving)e.preventDefault();});
$('sleep-use-now').onclick=()=>{$('sleep-wake-input').value=clock(Date.now()/1000);$('sleep-edit-error').textContent='';};
$('sleep-form').onsubmit=e=>{e.preventDefault();saveSleepWake();};
$('sleep-restore').onclick=()=>saveSleepWake(true);
$('sleep-dialog').addEventListener('cancel',e=>{if(state.sleepSaving)e.preventDefault();});
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&!updateDateBoundary()&&state.loggedIn&&($('date').value===today()||state.readFailed)&&!document.querySelector('dialog[open]'))load({quiet:true});});
globalThis.addEventListener?.('online',()=>{if(state.readFailed&&state.loggedIn&&!document.hidden&&!state.picking&&!document.querySelector('dialog[open]'))load({quiet:true});});
setInterval(()=>{if(!document.hidden&&updateDateBoundary())return;updateFreshness();if(!document.hidden&&state.loggedIn&&!state.demo&&!state.readFailed&&$('date').value===today()&&!state.picking&&!document.querySelector('dialog[open]'))load({quiet:true});},60000);
(async()=>{showView(new URLSearchParams(location.search).get('view')||'overview',{scroll:false});try{const info=await api('/api/v1/me');state.loggedIn=true;if(typeof SelfViewSpace==='undefined'||SelfViewSpace.authenticated(info))await load();}catch{openLogin();}})();
