'use strict';
window.SelfViewDiary=(()=>{
  let limit=24;
  const labels={android:'手机',windows:'电脑',linux:'电脑',macos:'电脑',user:'你的说明'};
  function health(){
    const h=state.experience?.service;if(!h)return;
    $('diary-health').className='diary-health '+h.state;
    $('diary-health').innerHTML=`<span class="service-dot" aria-hidden="true"></span><span>${esc(h.title)}</span><small>${esc(h.detail)}</small>${h.needs_action?'<button class="text-button" data-go="devices">查看设置</button>':''}`;
  }
  function filter(block){const v=$('activity-device').value;return v==='all'||block.platforms.some(p=>v==='android'?p==='android':p!=='android'&&p!=='user');}
  function scoped(block){
    const selected=$('activity-device').value;if(selected==='all')return block;
    const indexes=block.episode_indexes.filter(i=>{const e=state.behavior.episodes[i];return selected==='android'?e.platform==='android':!['android','user'].includes(e.platform);});
    const rows=indexes.map(i=>state.behavior.episodes[i]);
    const appSpans=rows.flatMap(e=>e.apps.map(a=>({...e,app:a.app,label:a.label})));
    const apps=summarize(appSpans).map(a=>({app:a.app,label:a.label,seconds:a.seconds}));
    const start=Math.min(...rows.map(r=>r.start)),end=Math.max(...rows.map(r=>r.end)),recorded=duration(rows);
    const manual=rows.find(r=>r.user_label&&r.purpose_source==='user_confirmed');
    return {...block,start,end,recorded_seconds:recorded,span_seconds:end-start,episode_indexes:indexes,apps,
      platforms:[...new Set(rows.map(r=>r.platform))],locations:[],has_short_breaks:recorded<end-start,
      title:manual?.user_label||apps.slice(0,2).map(a=>a.label||a.app).join('、')||'设备使用'};
  }
  function row(block){
    const where=block.locations?.[0];
    const devices=[...new Set(block.platforms.map(p=>labels[p]||p))].join('、');
    const indexes=block.episode_indexes.filter(i=>state.behavior?.episodes[i]);
    return `<article class="diary-entry ${esc(block.kind)}"><div class="diary-time"><time>${clock(block.start)}</time><span>${clock(block.end)}</span></div><div class="diary-content"><h3>${esc(block.title)}</h3><p>${esc(devices)}<span class="entry-separator">·</span>记录 ${timeLabel(block.recorded_seconds)}${where?`<span class="entry-separator">·</span>${esc(where.name)}${where.confidence==='supported'?'':'附近'}`:''}</p>${block.qualification?`<p class="entry-qualification">${esc(block.qualification)}</p>`:''}${block.has_short_breaks?'<p class="entry-qualification">含短暂间隔，间隔未计入使用</p>':''}<details data-panel-key="entry:${block.start}:${block.kind}"><summary>详情</summary><div class="entry-details">${indexes.slice(0,30).map(i=>{const e=state.behavior.episodes[i];return `<div><span>${clock(e.start)}–${clock(e.end)}</span><span>${esc(e.apps.map(a=>a.label||a.app).join('、')||e.state_label)}</span>${!state.demo?`<button class="text-button" data-entry-index="${i}">补充说明</button>`:''}</div>`;}).join('')}<p class="fine-print">类别由应用线索自动整理，不能据此确定具体内容或专注程度。原始记录始终保留。</p></div></details></div></article>`;
  }
  function render(){
    $('new-activity-label').disabled=state.demo||!state.behavior;
    const x=state.experience;if(!x){$('activity-timeline').innerHTML=empty('记录正在整理','收到数据后会自动显示。');return;}
    const open=new Set([...$('activity-timeline').querySelectorAll('details[open][data-panel-key]')].map(el=>el.dataset.panelKey));
    $('diary-brief').textContent=x.brief;
    $('first-run').hidden=!x.onboarding;
    document.querySelector('.diary-layout').hidden=x.onboarding;
    $('behavior-ribbon').hidden=x.onboarding;
    health();
    const m=x.metrics;
    $('behavior-ribbon').innerHTML=[['手机使用',m.phone_seconds,'phone'],['电脑交互',m.computer_interactive_seconds,'interactive'],['电脑运行',m.machine_seconds,'background']].map(([name,value,cls])=>`<div class="${cls}"><span>${name}</span><strong>${value===null?'—':timeLabel(value)}</strong></div>`).join('');
    const blocks=x.blocks.filter(filter).map(scoped);
    $('behavior-status').textContent=blocks.length?`${blocks.length}个片段，自动整理`:'收到使用记录后自动出现';
    $('activity-timeline').innerHTML=blocks.slice(0,limit).map(row).join('')||empty('这段时间还没有用机记录','记录会在后台补齐，也可能是在没有使用设备。');
    $('more-activity').hidden=blocks.length<=limit;
    $('activity-timeline').querySelectorAll('[data-entry-index]').forEach(b=>b.onclick=()=>SelfViewBehavior.edit(state.behavior.episodes[Number(b.dataset.entryIndex)]));
    for(const el of $('activity-timeline').querySelectorAll('details[data-panel-key]'))el.open=open.has(el.dataset.panelKey);
    $('machine-panel').hidden=!x.machine_blocks.length||$('activity-device').value==='android';
    $('machine-list').innerHTML=x.machine_blocks.slice(0,4).map(b=>`<div class="machine-row"><time>${clock(b.start)}–${clock(b.end)}</time><div><strong>${b.apps.length?'前台：'+esc(b.apps.map(a=>a.label||a.app).slice(0,2).join('、')):'电脑任务'}</strong><p>有机器活动，未计入人的交互</p></div><span>${timeLabel(b.recorded_seconds)}</span></div>`).join('');
    $('dorm-panel').hidden=!state.data.dorm_limit?.configured;
    const sleep=state.data.sleep;
    document.querySelector('.sleep-panel').hidden=sleep?.status==='insufficient_data'&&!sleep?.last_phone_use_end&&!sleep?.first_phone_use_start&&!sleep?.wake_at;
    document.querySelector('.journey-preview').hidden=!state.data.stays.length;
  }
  $('activity-device').onchange=()=>{limit=24;render();};
  $('more-activity').onclick=()=>{limit+=24;render();};
  return {render,reset(){limit=24;}};
})();
