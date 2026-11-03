"""A quiet reading model built from existing evidence, without extra collection.

Blocks are reading groups. Their span may include short breaks; recorded seconds
and original episode indexes remain explicit, never invented continuous activity.
"""
from collections import Counter
import time
from . import analytics

VERSION='daybook-v1'
HUMAN={'phone_use','interactive','user_reported'}


def seconds(rows):
    return analytics.duration((r['start'],r['end']) for r in rows)


def health(devices,now):
    devices=[d for d in devices if not d.get('revoked')]
    issues=[];waiting=[];received=[]
    for device in devices:
        s=device.get('status') or {};stamp=device.get('received') or 0
        received.append(stamp)
        fresh=stamp and now-stamp<3600
        if s.get('enabled') is False:
            waiting.append('记录已暂停');continue
        if not fresh:
            waiting.append('设备暂未同步，联网后会补传已保存的记录');continue
        if s.get('permission_usage') is False:
            issues.append({'kind':'usage_permission','message':'应用记录需要一次系统授权','device':device['id']})
        if device.get('device_kind')=='tablet':
            pass  # Tablet application statistics do not require location permission.
        elif s.get('permission_location')=='denied' or s.get('location_health')=='permission_denied':
            issues.append({'kind':'location_permission','message':'位置记录需要一次系统授权','device':device['id']})
        elif s.get('location_enabled') is False or s.get('location_health')=='system_off':
            issues.append({'kind':'location_off','message':'位置记录等待系统定位开启','device':device['id']})
        if s.get('sync_blocked') or '凭据' in (s.get('error') or ''):
            issues.append({'kind':'credentials','message':'设备连接需要修复，已有记录保留','device':device['id']})
    if not devices:return {'state':'new','title':'连接一次，之后自动记录','detail':'在设备上完成安装和系统授权后，记录会自动汇集到这里。','needs_action':True,'issues':[],'last_received':None}
    if issues:return {'state':'attention','title':'一项系统设置需要留意','detail':issues[0]['message'],'needs_action':True,'issues':issues,'last_received':max(received,default=0) or None}
    if waiting:
        paused=all((d.get('status') or {}).get('enabled') is False for d in devices)
        return {'state':'waiting','title':'记录已暂停' if paused else '等待设备同步',
                'detail':'已有记录保留，恢复记录后会继续汇集。' if paused else waiting[0],
                'needs_action':False,'issues':[],'last_received':max(received,default=0) or None}
    return {'state':'normal','title':'正在自动记录','detail':'采集、补传和整理会在后台完成。','needs_action':False,'issues':[],'last_received':max(received,default=0) or None}


def _blocks(indexed,kind,stays):
    groups=[]
    for index,row in sorted(indexed,key=lambda item:(item[1]['start'],item[1]['end'])):
        previous=groups[-1] if groups else None
        # A brief break may share a reading block, while exact evidence stays intact.
        if previous and row['start']<=previous['end']+60 and max(previous['end'],row['end'])-previous['start']<=2700:
            previous['rows'].append((index,row));previous['end']=max(previous['end'],row['end'])
        else:groups.append({'start':row['start'],'end':row['end'],'rows':[(index,row)]})
    result=[]
    for group in groups:
        rows=[r for _,r in group['rows']];apps={}
        for row in rows:
            for app in row.get('apps',[]):
                value=apps.setdefault(app['app'],{'app':app['app'],'label':app['label'] or app['app'],'rows':[]})
                value['rows'].append(row)
        ranked=sorted([{'app':key,'label':v['label'],'seconds':round(seconds(v['rows']),2)} for key,v in apps.items()],key=lambda r:-r['seconds'])
        platforms=sorted({r['platform'] for r in rows});duration=seconds(rows)
        manual=[r for r in rows if r.get('user_label') and r.get('purpose_source')=='user_confirmed']
        labels=[a['label'] for a in ranked[:2]]
        if manual:title=max(manual,key=lambda r:r['seconds'])['user_label']
        elif kind=='machine':title='电脑在运行任务'
        elif kind=='possible':title='前台停留在'+('、'.join(labels) if labels else '应用窗口')
        elif labels:title='、'.join(labels)+(' 等' if len(ranked)>2 else '')
        else:title='你补充的活动' if 'user' in platforms else '手机与电脑使用'
        context=[]
        for stay in stays:
            if not stay.get('place_id'):continue
            # A phone's position does not locate an unattended computer or a
            # different phone. Keep the device origin when adding context.
            located=[r for r in rows if r['platform']=='android' and r.get('device')==stay.get('device')]
            overlap=analytics.duration(analytics.intersect([(r['start'],r['end']) for r in located],[(stay['start'],stay['end'])]))
            if duration and overlap>=duration*.5:
                context.append({'name':stay['name'],'confidence':stay.get('confidence','approximate'),'seconds':round(overlap)})
        context=sorted(context,key=lambda s:-s['seconds'])[:1]
        result.append({'start':group['start'],'end':group['end'],'recorded_seconds':round(duration,2),
                       'span_seconds':round(group['end']-group['start'],2),'kind':kind,'title':title,
                       'title_source':'user_confirmed' if manual else 'automatic',
                       'platforms':platforms,'apps':ranked[:6],'episode_indexes':[i for i,_ in group['rows']],
                       'has_short_breaks':duration<group['end']-group['start'],'locations':context,
                       'qualification':'有前台窗口，但不能确认是否一直在看' if kind=='possible' else '机器活动，未计入人的交互' if kind=='machine' else ''})
    return result


def mobile_blocks(episodes,stays,device_id):
    """Per-device reading groups retaining original episode indexes."""
    return _blocks([(i,e) for i,e in enumerate(episodes) if e.get('device')==device_id and e['platform']=='android'
                    and (e['state']=='phone_use' or e.get('purpose_source')=='user_confirmed')],'activity',stays)


def build(report,document,now=None):
    now=time.time() if now is None else now
    episodes=document.get('episodes',[])
    human=[(i,r) for i,r in enumerate(episodes) if r['state'] in HUMAN or r.get('purpose_source')=='user_confirmed']
    possible=[(i,r) for i,r in enumerate(episodes) if r['state']=='passive_possible' and r.get('purpose_source')!='user_confirmed']
    machine=[(i,r) for i,r in enumerate(episodes) if r['state']=='background_work' or r.get('machine_running') and r.get('input_state') in {'locked','no_recent_input'}]
    # A media window may carry machine evidence too. It remains a possible human
    # activity rather than being silently recategorised as unattended work.
    blocks=_blocks(human,'activity',report.get('stays',[]))
    blocks+=_blocks(possible,'possible',report.get('stays',[]))
    blocks.sort(key=lambda r:(r['start'],r['end']))
    machine_blocks=_blocks(machine,'machine',[])
    known=[(r['start'],r['end']) for r in episodes if r['state']!='unknown']
    through=min(report['end'],now)
    gaps=[];cursor=report['start']
    for a,b in analytics.merge(known):
        a,b=max(a,report['start']),min(b,through)
        if b<=a:continue
        if a-cursor>=900:gaps.append({'start':cursor,'end':a,'seconds':a-cursor})
        cursor=max(cursor,b)
    if through-cursor>=900:gaps.append({'start':cursor,'end':through,'seconds':through-cursor})
    phone_rows=[r for r in episodes if r['platform']=='android' and r['state']=='phone_use']
    pc_rows=[r for r in episodes if r['platform'] not in {'android','user'} and r['state']=='interactive']
    computer_known=any(r['platform'] not in {'android','user'} and r['state']!='unknown' for r in episodes)
    phone_known=any(r['platform']=='android' and r['state']!='unknown' for r in episodes)
    metrics={
        'phone_seconds':report.get('screen_seconds') if phone_known else None,
        'computer_interactive_seconds':seconds(pc_rows) if computer_known else None,
        'machine_seconds':seconds([r for _,r in machine]) if document.get('machine_windows') else None,
        'observed_human_seconds':seconds([r for _,r in human]),
        'possible_seconds':seconds([r for _,r in possible]),
    }
    service=health(report.get('devices',[]),now)
    if not report.get('devices'):brief='连接设备后，这里会自动整理一天的活动。'
    elif not blocks:brief='还没有可显示的用机片段，收到记录后会自动补齐。'
    else:
        primary=Counter()
        for block in blocks:
            if block['kind']=='activity':
                for app in block['apps']:primary[app['label']]+=app['seconds']
        names='、'.join(name for name,_ in primary.most_common(2))
        brief=('主要记录到 '+names+' 的使用。' if names else '已按时间整理记录到的活动。')
        if machine_blocks:brief+='电脑运行的任务单独保留。'
    return {'schema':'selfview.experience.day.v1','algorithm':VERSION,'date':report['date'],
            'brief':brief,'metrics':metrics,'service':service,'blocks':blocks,'machine_blocks':machine_blocks,
            'gaps':gaps,'onboarding':not bool(report.get('devices')),
            'presentation_note':'片段是阅读分组，记录时长按原始区间合并；分组内短间隔不算使用。'}


def preview(report):
    """Synthetic demo only; no private database or saved labels are consulted."""
    episodes=[]
    for row in report.get('sessions',[]):
        if row.get('metric')!='foreground':continue
        episodes.append({**row,'state':'phone_use' if row['platform']=='android' else 'passive_possible',
                         'purpose':'unknown','purpose_source':'unknown','confidence':'low','apps':[{'app':row['app'],'label':row['label']}],
                         'evidence':['foreground_session'],'alternatives':[],'user_label':None})
    doc={'episodes':episodes,'machine_windows':[],'network_windows':[]}
    return doc,build(report,doc,report['end'])
