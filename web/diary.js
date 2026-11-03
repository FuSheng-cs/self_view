'use strict';
window.SelfViewDiary=(()=>{
  let limit=24;
  function categoryRows(rows,total,interactive=true){return rows.length?rows.map(c=>`<${interactive?'button':'div'} class="category-row" ${interactive?`data-category="${esc(c.purpose)}" aria-label="${esc(c.label)}，${timeLabel(c.seconds)}，查看应用"`:""}><span><strong>${esc(c.label)}</strong><time>${timeLabel(c.seconds)}</time></span><i aria-hidden="true" style="--share:${Math.max(1,Math.min(100,c.seconds/Math.max(1,total)*100))}%"></i></${interactive?'button':'div'}>`).join(''):empty('分类会自动整理','收到手机使用记录后，就能看到时间主要用在哪。');}
  function placeRows(rows){return rows.length?rows.slice(0,6).map(p=>`<div class="place-total"><h3>${esc(p.name.replace(/ · 西校园$/,''))}</h3><strong>${p.seconds===null?'—':'约 '+timeLabel(p.seconds)}</strong><p>${p.seconds===null?'尚无可累计的停留':`${p.visits}段停留${p.uncertain_seconds?' · 部分定位较模糊':''}`}</p></div>`).join(''):empty('停留记录正在积累','多次位置采样支持后，会自动汇总常去地点。');}
  function health(){const h=state.experience?.service;if(!h)return;$('diary-health').className='diary-health '+h.state;$('diary-health').innerHTML=`<span class="service-dot" aria-hidden="true"></span><span>${esc(h.title)}</span><small>${esc(h.detail)}</small>${h.needs_action?'<button class="text-button" data-go="devices">查看设置</button>':''}`;}
  function row(block){
    const where=block.locations?.[0],indexes=block.episode_indexes.filter(i=>state.behavior?.episodes[i]).slice().sort((a,b)=>state.behavior.episodes[b].start-state.behavior.episodes[a].start||state.behavior.episodes[b].end-state.behavior.episodes[a].end);
    const deviceNames=state.data.devices.length>1?[...new Set(indexes.map(i=>state.behavior.episodes[i].device_name).filter(Boolean))]:[];
    return `<article class="diary-entry"><div class="diary-time"><time>${clock(block.start)}</time><span>${clock(block.end)}</span></div><div class="diary-content"><h3>${esc(block.title)}</h3><p>${deviceNames.length?esc(deviceNames.join('、'))+' · ':''}记录 ${timeLabel(block.recorded_seconds)}${where?`<span class="entry-separator" aria-hidden="true">·</span>${esc(where.name)}${where.confidence==='supported'?'':'附近'}`:''}</p>${block.has_short_breaks?'<p class="entry-qualification">短暂间隔未计入使用</p>':''}<details data-panel-key="entry:${block.start}"><summary>详情</summary><div class="entry-details">${indexes.slice(0,30).map(i=>{const e=state.behavior.episodes[i];return `<div><span>${clock(e.start)}–${clock(e.end)}</span><span>${esc(e.apps.map(a=>a.label||a.app).join('、')||e.state_label)}${state.data.devices.length>1&&e.device_name?' · '+esc(e.device_name):''}</span>${!state.demo?`<button class="text-button" data-entry-index="${i}">补充说明</button>`:''}</div>`;}).join('')}</div></details></div></article>`;
  }
  function renderActivity(){
    const timeline=$('activity-timeline');if(!timeline)return;
    $('new-activity-label').disabled=state.demo||!state.behavior;
    const x=state.experience;if(!x){timeline.innerHTML=empty('记录正在整理','收到数据后会自动显示。');return;}
    const open=new Set([...timeline.querySelectorAll('details[open][data-panel-key]')].map(el=>el.dataset.panelKey));
    const deviceView=state.data.phone?.device_views?.find(d=>d.id===state.appDevice);
    const blocks=(deviceView?.blocks||x.blocks).filter(b=>b.platforms.every(p=>p==='android')).slice().sort((a,b)=>b.start-a.start||b.end-a.end);
    $('behavior-status').textContent=blocks.length?`${blocks.length}个片段，最新在前`:'收到记录后自动出现';
    timeline.innerHTML=blocks.slice(0,limit).map(row).join('')||empty('这一天还没有手机使用片段','收到手机记录后自动显示。');
    $('more-activity').hidden=blocks.length<=limit;
    timeline.querySelectorAll('[data-entry-index]').forEach(b=>b.onclick=()=>SelfViewBehavior.edit(state.behavior.episodes[Number(b.dataset.entryIndex)]));
    for(const el of timeline.querySelectorAll('details[data-panel-key]'))el.open=open.has(el.dataset.panelKey);
  }
  function render(){
    const x=state.experience;if(!x)return;
    $('diary-brief').textContent=x.brief;
    $('first-run').hidden=!x.onboarding;
    for(const node of [$('phone-primary'),$('common-places-panel'),document.querySelector('.life-context')])if(node)node.hidden=x.onboarding;
    health();
    if($('overview-categories'))$('overview-categories').innerHTML=categoryRows(state.data.phone?.categories||[],state.data.screen_seconds);
    if($('common-place-list'))$('common-place-list').innerHTML=placeRows(state.data.phone?.common_places||[]);
    const source=$('personal-context-source');if(source)source.textContent=state.data.devices.some(d=>d.device_kind==='tablet')?'仅以'+(state.data.personal_context?.device_name||'主手机')+'估算，不使用平板位置或使用间隔。':'';
    if($('dorm-panel'))$('dorm-panel').hidden=!state.data.dorm_limit?.configured;
    const sleep=state.data.sleep;
    const sleepPanel=document.querySelector('.sleep-panel');if(sleepPanel)sleepPanel.hidden=sleep?.status==='insufficient_data'&&!sleep?.last_phone_use_end&&!sleep?.first_phone_use_start&&!sleep?.wake_at;
  }
  const moreActivity=$('more-activity');if(moreActivity)moreActivity.onclick=()=>{limit+=24;renderActivity();};
  return {render,renderApps:renderActivity,categoryRows,placeRows,reset(){limit=24;}};
})();
