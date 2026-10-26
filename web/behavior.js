'use strict';
(() => {
  const purposes={development:'开发工具',reading:'阅读／学习',video:'视频',audio:'音频',communication:'沟通',browsing:'浏览器使用',work:'工作／学习',leisure:'休闲',unknown:'待判断'};
  let insightDate='',insightRequest=0,insightLoading=false;
  const options=()=>Object.entries(purposes).map(([key,name])=>`<option value="${key}">${name}</option>`).join('');
  const bytes=n=>n===null||n===undefined?'未采集':n<1024?`${n} B`:n<1048576?`${(n/1024).toFixed(1)} KB`:n<1073741824?`${(n/1048576).toFixed(1)} MB`:`${(n/1073741824).toFixed(2)} GB`;
  function renderNetwork(){
    const doc=state.behavior;
    if(!doc){$('network-evidence').innerHTML=empty('尚无网络证据',state.behaviorError||'请先连接新版采集端。应用和位置记录不受影响。');return;}
    const groups=new Map();
    for(const n of doc.network_windows){const key=`${n.device}:${n.network_scope}:${n.app||'unknown'}:${n.network_type}`;if(!groups.has(key))groups.set(key,{...n,count:0,rx:0,tx:0,hasBytes:false,coarse:n.network_scope==='uid',cross:0});const g=groups.get(key);g.count++;g.cross+=!n.fully_within_day;if(n.fully_within_day&&n.status==='available'&&n.rx_bytes!==null&&n.tx_bytes!==null){g.rx+=n.rx_bytes;g.tx+=n.tx_bytes;g.hasBytes=true;}g.start=Math.min(g.start,n.start);g.end=Math.max(g.end,n.end);}
    $('network-evidence').innerHTML=groups.size?`<div class="network-rows">${[...groups.values()].sort((a,b)=>(b.rx+b.tx)-(a.rx+a.tx)).slice(0,25).map(g=>`<div><div><strong>${esc(g.network_scope==='device'?'电脑整机物理网卡':g.label||g.app||'共享或暂未识别的应用')}</strong><p>${g.network_type==='mobile'?'移动网络':g.network_type==='wifi'?'Wi-Fi':'物理网络'} · ${g.count}个${g.coarse?'系统汇总时段':'采样窗口'}${g.cross?' · 跨日部分未分摊':''}</p></div><div><span>↓ ${bytes(g.hasBytes?g.rx:null)}</span><span>↑ ${bytes(g.hasBytes?g.tx:null)}</span></div></div>`).join('')}</div><p class="fine-print">仅累计完全落在当天的有效窗口，不代表全天总流量。手机汇总时段可能跨小时；电脑流量不能归给前台应用。这里只展示前25组，完整记录可下载。</p>`:empty('这一天还没有网络证据','旧记录不含流量；更新采集端后逐步出现，不会把缺失补成0。');
  }
  async function insights(force=false){
    if(state.demo){$('weekly-behavior').innerHTML=empty('演示不生成行为洞察','回到自己的记录后可以查看。');return;}
    const date=state.data?.date;if(!date||insightLoading===date&&!force||insightDate===date&&!force)return;
    const request=++insightRequest;insightLoading=date;
    $('weekly-behavior').textContent='正在整理本周有依据的规律…';
    try{
      const [week,ruleSet,labels]=await Promise.all([api(`/api/v1/behavior/week?date=${date}`),api('/api/v1/behavior/app-rules'),api(`/api/v1/behavior/labels?date=${date}`)]);
      if(request!==insightRequest||state.data.date!==date)return;
      insightDate=date;
      $('weekly-behavior').innerHTML=`<div class="section-heading"><div><h2>本周可观察的规律</h2><p>${week.week_start} 至 ${week.through} · ${week.days_with_use_evidence.length}天有使用证据</p></div></div>${week.hourly_patterns.length?`<ol class="pattern-list">${week.hourly_patterns.slice(0,6).map(p=>`<li><span>${String(p.hour).padStart(2,'0')}:00–${String(p.hour+1).padStart(2,'0')}:00</span><strong>${esc(p.purpose==='unknown'?'其他应用使用':p.purpose_label)}</strong><span>累计 ${timeLabel(p.seconds)}</span></li>`).join('')}</ol><p class="fine-print">列出有使用依据的常见时段，类别仅作为应用线索；同一类别的同时段已合并；不同类别仍可能重叠。这是记录规律，不是专注度或效率评分。</p>`:empty('还不足以形成规律','先积累有记录支持的活动，缺失日期不按0计入。')}`;
      const apps=new Map();for(const d of [state.data,state.data.computer])for(const a of d?.apps||[])apps.set(a.app,a.label);
      for(const r of ruleSet.rules)apps.set(r.app,r.label||r.app);
      $('purpose-app').innerHTML=[...apps].map(([id,name])=>`<option value="${esc(id)}">${esc(name)}</option>`).join('')||'<option value="">暂无应用记录</option>';
      $('purpose-category').innerHTML=options();
      $('purpose-rules').innerHTML=ruleSet.rules.map(r=>`<div class="saved-rule"><span>${esc(r.label||r.app)} → ${esc(purposes[r.purpose])}</span><button class="text-button" data-rule="${esc(r.app)}">移除</button></div>`).join('');
      $('purpose-rules').querySelectorAll('[data-rule]').forEach(b=>b.onclick=async()=>{b.disabled=true;try{await api('/api/v1/behavior/app-rules/'+encodeURIComponent(b.dataset.rule),{method:'DELETE'});await load({quiet:true});await insights(true);}catch(e){toast(e.message);b.disabled=false;}});
      $('activity-labels').innerHTML=labels.map(l=>`<div class="saved-rule"><span>${clock(l.start)}–${clock(l.end)} · ${esc(l.label||purposes[l.purpose])}</span><button class="text-button" data-label="${esc(l.id)}">删除标注</button></div>`).join('')||'<p class="muted">未添加补充说明，正在使用自动整理结果。</p>';
      $('activity-labels').querySelectorAll('[data-label]').forEach(b=>b.onclick=async()=>{b.disabled=true;try{await api('/api/v1/behavior/labels/'+b.dataset.label,{method:'DELETE'});await load({quiet:true});await insights(true);}catch(e){toast(e.message);b.disabled=false;}});
    }catch(e){if(request===insightRequest)$('weekly-behavior').textContent=e.message;}
    finally{if(request===insightRequest)insightLoading=false;}
  }
  function render(view){
    if(view==='overview'){if(typeof SelfViewDiary!=='undefined')SelfViewDiary.render();}
    if(view==='insights'){
      renderNetwork();insights();
      for(const format of ['json','jsonl']){$('ai-'+format).href=appUrl(`/api/v1/ai/export?date=${encodeURIComponent(state.data.date)}&format=${format}`);$('ai-'+format).hidden=state.demo;}
      $('app-purpose-form').hidden=state.demo;
    }
  }
  function openEditor(row){
    if(state.demo||!state.behavior)return;
    state.activityEditDate=state.data.date;
    state.activityEditDevice=row?.device||'';
    $('activity-date').textContent=state.activityEditDate+' · 北京时间';
    const now=Math.min(Date.now()/1000,state.data.end-60),start=row?.start??Math.max(state.data.start,now-1800),end=row?.end??now;
    $('activity-start').value=clock(start);$('activity-end').value=clock(end===state.data.end?end-1:end);
    state.activityOriginal=row?{start,end,from:$('activity-start').value,to:$('activity-end').value}:null;
    $('activity-purpose').innerHTML=options();$('activity-purpose').value=row?.purpose||'unknown';
    $('activity-note').value=row?.user_label||'';$('activity-error').textContent='';$('activity-dialog').showModal();
  }
  $('new-activity-label').onclick=()=>openEditor();
  $('activity-form').onsubmit=async event=>{
    event.preventDefault();const controls=[...event.target.elements];controls.forEach(c=>c.disabled=true);
    const date=state.activityEditDate,seconds=value=>{const [h,m]=value.split(':').map(Number);return h*3600+m*60;};
    const original=state.activityOriginal;
    const start=original&&$('activity-start').value===original.from?original.start:state.data.start+seconds($('activity-start').value),end=original&&$('activity-end').value===original.to?original.end:state.data.start+seconds($('activity-end').value);
    try{
      if(end<=start)throw new Error('结束时间应晚于开始时间；跨午夜请分两天补充。');
      await api('/api/v1/behavior/labels',{method:'POST',body:JSON.stringify({date,start,end,device:state.activityEditDevice,purpose:$('activity-purpose').value,label:$('activity-note').value})});
      $('activity-dialog').close();insightDate='';await load({quiet:true});toast('已保存你的解释，原始证据保留');
    }catch(e){$('activity-error').textContent=e.message;}finally{controls.forEach(c=>c.disabled=false);}
  };
  $('app-purpose-form').onsubmit=async event=>{
    event.preventDefault();const b=event.submitter;b.disabled=true;$('purpose-error').textContent='';
    try{const selected=$('purpose-app').selectedOptions[0];await api('/api/v1/behavior/app-rules',{method:'PUT',body:JSON.stringify({app:$('purpose-app').value,label:selected?.textContent||'',purpose:$('purpose-category').value})});insightDate='';await load({quiet:true});await insights(true);toast('应用规则已保存');}catch(e){$('purpose-error').textContent=e.message;}finally{b.disabled=false;}
  };
  window.SelfViewBehavior={render,edit:openEditor,received(doc,changedDate){if(changedDate||doc?.revision!==state.lastBehaviorRevision||doc?.policy_revision!==state.lastBehaviorPolicy)insightDate='';state.lastBehaviorRevision=doc?.revision;state.lastBehaviorPolicy=doc?.policy_revision;}};
})();
