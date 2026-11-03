"""Android phone/tablet website projection. Computers remain AI-only."""
from collections import defaultdict
from datetime import datetime,timedelta
from . import analytics,behavior,experience,report_data

LABELS=dict(behavior.PURPOSES,communication='社交沟通',reading='阅读学习',browsing='浏览搜索',unknown='其他应用')


def categories(sessions,rules):
    grouped=defaultdict(list)
    for row in sessions:
        if row['platform']=='android' and row['metric']=='foreground':
            key,_=behavior.purpose(row['app'],rules,row.get('label') or '')
            grouped[key].append(row)
    return sorted([{'purpose':key,'label':LABELS[key],
                    'seconds':analytics.duration((r['start'],r['end']) for r in rows),
                    'apps':sorted({r['app'] for r in rows})} for key,rows in grouped.items()],key=lambda r:-r['seconds'])


def common_places(data):
    result=[]
    for place in data['places']:
        rows=[s for s in data['stays'] if s.get('place_id')==place['id']]
        spans=[(s['start'],s['end']) for s in rows]
        confirmed=[(e['start'],e['end']) for s in rows for e in s.get('evidence',[])
                   if e['confidence']=='supported' and place['id'] in e.get('place_ids',[])]
        # Old/demo stays without detailed edges keep their original qualification.
        confirmed += [(s['start'],s['end']) for s in rows if not s.get('evidence') and s.get('confidence')=='supported']
        total=analytics.duration(spans);supported=analytics.duration(analytics.intersect(confirmed,spans))
        result.append({'id':place['id'],'name':place['name'],'seconds':total if rows else None,
                       'confirmed_seconds':supported if rows else None,'uncertain_seconds':max(0,total-supported) if rows else None,
                       'visits':len(analytics.merge(spans)),'last_seen':max((s['end'] for s in rows),default=None)})
    return sorted(result,key=lambda r:-(r['seconds'] or 0))


def project(data,document,rules=None):
    """Also scopes synthetic demos; never mutates a full AI document."""
    phones=[d for d in data['devices'] if d['platform']=='android'];ids={d['id'] for d in phones}
    sessions=[r for r in data['sessions'] if r['device'] in ids and r['platform']=='android']
    stays=[s for s in data['stays'] if s.get('device') in ids]
    value={**data,'devices':phones,'sessions':sessions,'stays':stays,
           'tracks':[t for t in data['tracks'] if t['device'] in ids],
           **analytics.device_summaries(sessions,data['start'],data['end'])}
    value.pop('computer',None)
    doc={k:document.get(k) for k in ('date','revision','policy_revision','generated_at','algorithm')}
    doc.update(episodes=[e for e in document['episodes'] if e['platform']=='android'],
               network_windows=[w for w in document.get('network_windows',[]) if w['device'] in ids],machine_windows=[])
    reading=experience.build(value,doc)
    reading.pop('machine_blocks',None)
    reading['metrics']={'phone_seconds':reading['metrics']['phone_seconds']}
    reading['scope']='android_only'
    doc['experience']=reading
    # Only phone-associated optional notes/rules are exposed to the website.
    notes=[dict(r) for r in document.get('user_annotations',[]) if r.get('device') in ids]
    apps={s['app'] for s in sessions}
    device_views=[]
    for device in phones:
        rows=[s for s in sessions if s['device']==device['id']]
        device_views.append({'id':device['id'],'name':device['name'],
                             'device_kind':device.get('device_kind','phone'),
                             **analytics.summarize(rows,data['start'],data['end']),
                             'categories':categories(rows,rules or {}),
                             'blocks':experience.mobile_blocks(doc['episodes'],stays,device['id'])})
    app_categories=[]
    for app in sorted(apps):
        label=next((s.get('label') or app for s in reversed(sessions) if s['app']==app),app)
        automatic,_=behavior.purpose(app,{},label)
        selected,source=behavior.purpose(app,rules or {},label)
        app_categories.append({'app':app,'label':label,'purpose':selected,'source':source,
                               'automatic_purpose':automatic,'automatic_label':LABELS[automatic]})
    value['phone']={'categories':categories(sessions,rules or {}),'common_places':common_places(value),
                    'device_views':device_views,
                    'usage_label':('手机与平板' if any(d.get('device_kind')!='tablet' for d in phones) else '平板') if any(d.get('device_kind')=='tablet' for d in phones) else '手机',
                    'usage_scope':'android_phone_and_tablet_union',
                    'category_options':LABELS,'app_categories':app_categories,
                    'category_note':'分类按应用时段合并；不同类别可能重叠，不同于具体任务或专注程度。',
                    'rules':[dict(r) for app,r in (rules or {}).items() if app in apps],'annotations':notes}
    return {**value,'behavior':doc,'experience':reading}


def day(date,c):
    data=report_data.build_day_report(date,connection=c,platform='android')
    document=behavior.build(date,c,report=data)
    rules={r['app']:dict(r) for r in c.execute('SELECT * FROM app_purposes')}
    return project(data,document,rules)


def week(date,c):
    anchor=datetime.strptime(date,'%Y-%m-%d').date();first=anchor-timedelta(days=anchor.weekday())
    through=min(datetime.now(analytics.TZ).date(),first+timedelta(days=6))
    if through<first:raise ValueError('未来日期尚未产生记录')
    rules={r['app']:dict(r) for r in c.execute('SELECT * FROM app_purposes')}
    days=[];reports=[]
    for offset in range((through-first).days+1):
        report=report_data.build_day_report((first+timedelta(days=offset)).isoformat(),connection=c,platform='android')
        reports.append(report)
        # A received watermark alone cannot prove that a historic blank day was covered.
        # A watermark at or beyond the end of the day means the phone collector
        # covered that day, even when no foreground session was recorded. A
        # missing watermark leaves the day unknown so it does not dilute the
        # average with a fabricated zero.
        known=bool(report['sessions']) or any(r.get('created',report['start'])<=report['start'] and (r['status'].get('usage_collected_until') or 0)>=report['end'] for r in report['devices'])
        days.append({'date':report['date'],'phone_seconds':report['screen_seconds'] if known else None})
    combined={'sessions':[s for d in reports for s in d['sessions']],
              'stays':[s for d in reports for s in d['stays']],'places':reports[-1]['places']}
    known=[d for d in days if d['phone_seconds'] is not None]
    return {'scope':'android_only','week_start':first.isoformat(),'through':through.isoformat(),
            'days':days,'days_with_records':len(known),'phone_seconds':sum(d['phone_seconds'] for d in known),
            'daily_average_seconds':sum(d['phone_seconds'] for d in known)/len(known) if known else None,
            'categories':categories(combined['sessions'],rules),'common_places':common_places(combined)}
