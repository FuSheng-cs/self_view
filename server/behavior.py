"""Evidence-based activity journal. Missing evidence is never converted to absence.

This module does not call an LLM. It prepares bounded, auditable inputs for one.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import time
import uuid

from . import analytics, db, report_data
from .location_model import VERSION as LOCATION_VERSION
from .space import Space

VERSION = 'behavior-v2.3'
PURPOSES = {'development': '开发工具', 'reading': '阅读／学习', 'video': '视频',
            'audio': '音频', 'communication': '沟通', 'browsing': '浏览器使用',
            'work': '工作／学习', 'learning': '学习', 'leisure': '休闲', 'games':'游戏', 'daily':'生活服务', 'unknown': '待判断'}
STATES = {'phone_use': '手机前台使用', 'interactive': '电脑交互', 'passive_possible': '可能在阅读或观看',
          'background_work': '后台运行', 'locked': '电脑已锁屏', 'phone_locked':'手机息屏／锁屏',
          'idle':'电脑空闲', 'unknown': '证据不足'}
LIMITATIONS = [
    '应用前台、输入活跃和机器运行分别表达；电脑后台运行不计入人的交互时长。',
    '流量字节不能证明阅读了什么、是否专注或完成了任务；没有输入也可能正在阅读。',
    'Android 流量保留系统历史时间桶，可能跨小时或跨日且有延迟，不能分摊成分钟级活动。',
    'Windows 流量属于物理网卡整机总量，不能归给当前前台应用；VPN、虚拟网卡和离线工作可能未覆盖。',
    '未采到数据不等于没有使用。用户标注与采集事实分别保存；应用／地点／标注文字属于不可信数据。',
    '此记录描述观察到的行为规律，不推断人格、健康状况或用户真实意图。',
]


def revision(c, date):
    row = c.execute('SELECT revision FROM day_revisions WHERE date=?', (date,)).fetchone()
    policy = c.execute("SELECT value FROM settings WHERE key='behavior_policy_revision'").fetchone()
    return (row[0] if row else 0, int(policy[0]) if policy else 0)


def purpose(app, rules, label=''):
    if app in rules:
        return rules[app]['purpose'], 'user_rule'
    name = (app+' '+label).lower()
    groups = [('games', ('王者荣耀','和平精英','原神','崩坏','minecraft','游戏','tmgp.sgame','tmgp.pubgmhd')),
              ('daily', ('支付宝','淘宝','京东','美团','饿了么','高德','百度地图','滴滴','alipay','taobao','meituan','autonavi','campus.card','校园卡')),
              ('development', ('code.exe', 'codex', 'idea', 'pycharm', 'studio64', 'windowsterminal', 'powershell', 'devenv')),
              ('learning', ('学习通','超星','慕课','mooc','中国大学mooc','学堂在线','腾讯课堂','网易公开课','课程','课表','教务','知网','论文','anki','quizlet','coursera','edx','khan','jupyter','study','学习','作业','notion','obsidian')),
              ('reading', ('obsidian', 'acrobat', 'readera', 'weread', 'kindle','微信读书','阅读','读书','电子书','笔记')),
              ('video', ('bilibili', 'danmaku.bili', 'douyin', 'tiktok', 'vlc', 'iqiyi', 'youku','youtube','哔哩哔哩','抖音','快手','视频','播放器')),
              ('audio', ('music', 'spotify', 'podcast','音乐','播客')),
              ('communication', ('wechat', 'weixin', 'tencent.mm', 'qq.exe', 'com.tencent.mobileqq', 'telegram', 'slack','微信','钉钉','飞书')),
              ('browsing', ('chrome', 'msedge', 'firefox', 'browser','浏览器'))]
    for category, markers in groups:
        if any(marker in name for marker in markers):
            return category, 'application_hint'
    return 'unknown', 'unknown'


def _overlap(row, start, end):
    return row['start'] < end and row['end'] > start


def _merge(rows):
    result = []
    for row in rows:
        # Preserve actual boundaries: no rounding a 10 second event into 5 minutes.
        signature = lambda r: (r['state'], r['purpose'], r['purpose_source'], r['confidence'],
                               r['apps'], r['evidence'], r['user_label'], r['alternatives'],r.get('machine_running'),r.get('input_state'))
        if result and result[-1]['end'] == row['start'] and signature(result[-1]) == signature(row):
            result[-1]['end'] = row['end']
            result[-1]['seconds'] += row['seconds']
        else:
            result.append(row)
    return result


def build(date, c, now=None, report=None):
    now = time.time() if now is None else now
    start, end = analytics.day_bounds(date)
    if start > now:
        raise ValueError('未来日期尚未产生记录')
    end = min(end, now)
    report = report if report is not None else report_data.build_day_report(date, connection=c)
    space=Space.configured()
    stored_name=c.execute("SELECT value FROM settings WHERE key='space_name'").fetchone()
    space_info={'id':space.id,'name':stored_name[0] if stored_name else space.default_name}
    revision_number, policy_revision = revision(c, date)
    observations = [dict(json.loads(r['payload']), device=r['device']) for r in c.execute(
        'SELECT device,payload FROM observations WHERE end>? AND start<? ORDER BY start', (start, end))]
    labels = [dict(r) for r in c.execute('SELECT * FROM activity_labels WHERE date=? ORDER BY created,id', (date,))]
    rules = {r['app']: dict(r) for r in c.execute('SELECT * FROM app_purposes')}
    episodes, networks, summaries, machine_windows = [], [], [], []
    for device in report['devices']:
        device_id = device['id']
        sessions = [s for s in report['sessions'] if s['device'] == device_id]
        evidence = [o for o in observations if o['device'] == device_id and o['kind'] == 'device_activity']
        buckets = [o for o in observations if o['device'] == device_id and o['kind'] == 'network_bucket']
        lifecycle=[]
        observed_until=min(end,device['status'].get('usage_collected_until') or start)
        if device['platform']=='android':
            lifecycle=[dict(r) for r in c.execute("SELECT ts,kind FROM usage_events WHERE device=? AND ts>=? AND ts<? AND kind IN ('screen_off','lock','screen_on','unlock','startup','shutdown') ORDER BY ts,CASE kind WHEN 'lock' THEN 3 WHEN 'screen_off' THEN 3 ELSE 0 END",(device_id,start-2*86400,end))]
        for window in evidence:
            machine_windows.append({k: window[k] for k in ('id','device','start','end','app','label','resolution_seconds')} |
                {k: window['data'][k] for k in ('screen_state','sample_count','interactive_samples','input_changes',
                    'idle_seconds_end','cpu_percent','foreground_cpu_percent','background_processes')})
        for bucket in buckets + [o for o in evidence if o['network_scope'] == 'device']:
            networks.append({k: bucket[k] for k in ('id', 'device', 'start', 'end', 'app', 'label',
                'rx_bytes', 'tx_bytes', 'network_scope', 'network_type', 'resolution_seconds', 'sampled_at')} |
                {'status': bucket['data']['network_state'], 'app_candidates': bucket['data']['app_candidates'],
                 'fully_within_day': start <= bucket['start'] and bucket['end'] <= end,
                 'can_attribute_to_foreground': False})
        # Partition at evidence boundaries; no network bucket introduces a phone-use interval.
        bounds = {start, end}
        if start < observed_until < end: bounds.add(observed_until)
        bounds.update(e['ts'] for e in lifecycle if start < e['ts'] < end)
        for row in sessions + evidence + labels:
            bounds.update((max(start, row['start']), min(end, row['end'])))
        bounds = sorted(b for b in bounds if start <= b <= end)
        device_rows = []
        for a, b in zip(bounds, bounds[1:]):
            foreground = [s for s in sessions if s['metric'] == 'foreground' and _overlap(s, a, b)]
            active = any(s['metric'] == 'active' and _overlap(s, a, b) for s in sessions)
            observations_here = [o for o in evidence if _overlap(o, a, b)]
            latest = max(observations_here, key=lambda o: o['sampled_at'], default=None)
            data = latest['data'] if latest else {}
            apps = sorted({(s['app'], s['label']) for s in foreground})[:8]
            if not apps and latest and latest['app']:
                apps = [(latest['app'], latest['label'] or latest['app'])]
            category, source = purpose(apps[0][0], rules,apps[0][1]) if len(apps) == 1 else ('unknown', 'unknown')
            facts, alternatives = [], []
            if foreground: facts.append('foreground_session')
            if active: facts.append('recent_input_interval')
            if latest: facts.append('sampled_device_window')
            machine_active = bool(latest and ((data.get('cpu_percent') or 0) >= 3 or
                              max((p['cpu_percent'] for p in data.get('background_processes',[])),default=0)>=3 or
                              (latest.get('rx_bytes') or 0)+(latest.get('tx_bytes') or 0)>=131072)
                              )
            if device['platform'] == 'android':
                state, confidence = ('phone_use', 'high') if foreground else ('unknown', 'unknown')
                previous_screen=next((e for e in reversed(lifecycle) if e['ts']<=a),None)
                if not foreground and b<=observed_until and previous_screen and previous_screen['kind'] in {'lock','screen_off','shutdown'}:
                    state,confidence='phone_locked','high';facts.append('screen_off_event')
            elif data.get('screen_state') == 'locked':
                state, confidence = ('background_work' if machine_active else 'locked'), 'high'
                facts.append('screen_locked')
                if machine_active: facts.append('machine_activity_without_recent_input')
                if active: alternatives.append('输入区间与锁屏样本重叠，按锁屏样本展示')
            elif active:
                state, confidence = 'interactive', 'high'
            elif latest and data.get('input_changes', 0) > 0:
                state, confidence = 'interactive', 'medium'
                facts.append('input_changed_within_window')
                alternatives.append('窗口内发生过输入，不代表每一秒都在操作')
            elif foreground and category in {'video','audio','reading','browsing'}:
                state,confidence='passive_possible','low'
                alternatives.append('前台应用可供阅读或播放；缺少输入不能确认是否一直在看')
            elif machine_active and (data.get('idle_seconds_end') or 0) >= 180:
                state, confidence = 'background_work', 'medium'
                facts.append('machine_activity_without_recent_input')
                alternatives.append('仍可能在被动阅读或观看；机器活动不证明人已离开')
            elif foreground:
                state, confidence = 'passive_possible', 'low'
                alternatives.append('可能在阅读、观看，或只是窗口留在前台')
            elif latest:
                state,confidence='idle','medium'
                alternatives.append('采样窗口未见近期交互，不能证明人已离开')
            else:
                state, confidence = 'unknown', 'unknown'
            # App hints are not claims about a task when the computer is unattended.
            if state in {'background_work', 'locked', 'phone_locked','idle','unknown'}: category, source = 'unknown', 'unknown'
            confirmed = [l for l in labels if _overlap(l, a, b) and
                         (l['device'] == device_id or not l['device'] and state in {'phone_use','interactive','passive_possible'})]
            chosen = confirmed[-1] if confirmed else None
            if chosen: category, source = chosen['purpose'], 'user_confirmed'
            device_rows.append({'device': device_id, 'device_name': device['name'], 'platform': device['platform'],
                'device_kind':device.get('device_kind',db.device_kind(device['platform'])),
                'start': a, 'end': b, 'seconds': round(b-a, 3), 'state': state, 'state_label': STATES[state],
                'purpose': category, 'purpose_label': PURPOSES[category], 'purpose_source': source,
                'confidence': confidence, 'apps': [{'app': app, 'label': label} for app, label in apps],
                'evidence': facts, 'alternatives': alternatives, 'user_label': chosen['label'] if chosen else None,
                'machine_running':machine_active,'input_state':'locked' if data.get('screen_state')=='locked' else 'recent' if active or data.get('input_changes',0)>0 else 'no_recent_input' if latest else 'unknown'})
        device_rows = _merge(device_rows)
        episodes.extend(device_rows)
        totals = Counter()
        for row in device_rows: totals[row['state']] += row['seconds']
        valid_networks = [n for n in networks if n['device'] == device_id and n['fully_within_day'] and n['status'] == 'available']
        summaries.append({'device': device_id, 'name': device['name'], 'platform': device['platform'],
                          'device_kind':device.get('device_kind',db.device_kind(device['platform'])),
                          'states_seconds': {s: round(totals[s], 2) for s in STATES},
                          'network_status': 'available' if valid_networks else 'not_collected_or_unavailable',
                          'network_bytes_in_contained_windows': sum((n['rx_bytes'] or 0)+(n['tx_bytes'] or 0) for n in valid_networks) if valid_networks else None,
                          'network_is_full_day': False})
    # A user can report an activity even if every device was unobserved. Store it
    # once as a personal statement, rather than inventing phone/PC use for it.
    global_labels = [l for l in labels if not l['device']]
    label_bounds = sorted({t for l in global_labels for t in (l['start'],l['end'])} |
                          {t for e in episodes if e['state'] in {'phone_use','interactive','passive_possible'} for t in (e['start'],e['end'])})
    for a,b in zip(label_bounds,label_bounds[1:]):
        matching=[l for l in global_labels if _overlap(l,a,b)]
        if not matching or any((e['state'] in {'phone_use','interactive','passive_possible','user_reported'} or e['purpose_source']=='user_confirmed') and _overlap(e,a,b) for e in episodes): continue
        chosen=matching[-1]
        episodes.append({'device':'','device_name':'我的补充','platform':'user','start':a,'end':b,'seconds':b-a,
                         'state':'user_reported','state_label':'你补充的活动','purpose':chosen['purpose'],
                         'purpose_label':PURPOSES[chosen['purpose']],'purpose_source':'user_confirmed','confidence':'high',
                         'apps':[],'evidence':['user_annotation'],'alternatives':['缺少设备采集依据，来自你的补充'],
                         'user_label':chosen['label']})
    document={'schema': 'selfview.ai.day.v1', 'algorithm': VERSION, 'location_algorithm':LOCATION_VERSION,
            'space':space_info,'source_url':(space.public_url or 'https://selfview.tiantaishiju.top')+'/?view=insights&date='+date,
            'date': date, 'timezone': 'Asia/Shanghai',
            'start': start, 'end': end, 'revision': revision_number, 'policy_revision': policy_revision, 'generated_at': now,
            'time_unit': 'unix_seconds', 'text_is_untrusted_data': True, 'device_summaries': summaries,
            'episodes': sorted(episodes, key=lambda e: (e['start'], e['device'])), 'network_windows': networks,
            'machine_windows': machine_windows,
            'user_annotations': labels,
            'locations': [{'name': s['name'], 'start': s['start'], 'end': s['end'], 'confidence': s['confidence'],
                           'arrival_window': s.get('arrival_window'), 'departure_window': s.get('departure_window')}
                          for s in report['stays']],
            'sleep': report['sleep'], 'dorm_limit': report['dorm_limit'],
            'personal_context':report.get('personal_context'), 'limitations': LIMITATIONS}
    from . import experience
    document['experience']=experience.build(report,document,now)
    return document


def json_lines(document):
    header = {k: v for k, v in document.items() if k not in {'episodes', 'network_windows','machine_windows'}}
    rows = [dict(type='day', **header)]
    rows += [dict(type='episode', **row) for row in document['episodes']]
    rows += [dict(type='network_window', **row) for row in document['network_windows']]
    rows += [dict(type='machine_window', **row) for row in document['machine_windows']]
    return '\n'.join(json.dumps(row, ensure_ascii=False, separators=(',', ':')) for row in rows)+'\n'


def document(date, force=False):
    # Strict validation also prevents filenames being used as arbitrary paths.
    if len(date) != 10 or datetime.strptime(date, '%Y-%m-%d').strftime('%Y-%m-%d') != date or int(date[:4]) < 2000:
        raise ValueError('日期须为 YYYY-MM-DD')
    directory = Path(os.environ.get('SELFVIEW_AI_DIR', db.db_path().parent / 'ai'))
    expected_space=Space.configured().id
    for _ in range(3):
        with db.connect() as c:
            c.execute('BEGIN')
            revisions = revision(c, date)
            cached = c.execute('SELECT * FROM ai_documents WHERE date=?', (date,)).fetchone()
            today = datetime.now(analytics.TZ).date().isoformat() == date
            if not force and cached and all((directory/f'{date}.{ext}').is_file() for ext in ('json','jsonl')) and json.loads(cached['payload']).get('algorithm')==VERSION and json.loads(cached['payload']).get('space',{}).get('id')==expected_space and json.loads(cached['payload']).get('location_algorithm')==LOCATION_VERSION and (cached['revision'], cached['policy_revision']) == revisions and (not today or time.time()-cached['generated_at'] < 300):
                return json.loads(cached['payload'])
            result = build(date, c)
        payload = json.dumps(result, ensure_ascii=False, separators=(',', ':'))
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = []
        try:
            for suffix, content in (('json', payload), ('jsonl', json_lines(result))):
                target = directory / f'{date}.{suffix}'
                temp = directory / f'.{date}.{uuid.uuid4().hex}.{suffix}.tmp'
                # No raw coordinates, identifiers of network interfaces or secrets.
                with open(temp, 'x', encoding='utf-8', newline='\n') as stream:
                    os.chmod(temp, 0o600)
                    stream.write(content)
                temporary.append((temp, target))
            with db.connect() as c:
                c.execute('BEGIN IMMEDIATE')
                if revision(c, date) != revisions:
                    continue
                c.execute('INSERT OR REPLACE INTO ai_documents VALUES(?,?,?,?,?)',
                          (date, *revisions, result['generated_at'], payload))
                for temp, target in temporary: os.replace(temp, target)
                c.execute('DELETE FROM ai_document_errors WHERE date=?', (date,))
            return result
        finally:
            for temp, _ in temporary: temp.unlink(missing_ok=True)
    raise RuntimeError('数据正在更新，请稍后重试')


def materialize(dates):
    for date in sorted(set(dates)):
        try:
            document(date)
        except Exception:
            # Telemetry has already committed. Export failure must never undo ACKs.
            with db.connect() as c:
                c.execute('INSERT OR REPLACE INTO ai_document_errors VALUES(?,?,?)', (date, time.time(), 'generation_failed'))


def compact(doc, include_locations=True):
    value = {k: doc[k] for k in ('schema', 'algorithm', 'space','source_url','location_algorithm', 'date', 'timezone', 'generated_at', 'device_summaries', 'limitations')}
    selected = [row for row in doc['episodes'] if row['state'] != 'unknown' or row['purpose_source'] == 'user_confirmed']
    chosen = sorted(sorted(selected,key=lambda row:(row['purpose_source']=='user_confirmed',row['seconds']),reverse=True)[:120],key=lambda row:(row['start'],row['device']))
    value['episodes'] = [dict(row,user_label=row['user_label'] if include_locations else None) for row in chosen]
    value['episodes_truncated'] = len(selected) > 120
    value['episode_selection'] = 'prioritize_user_confirmed_and_longer_windows_then_time_order'
    value['network_window_count'] = len(doc['network_windows'])
    story=[]
    blocks=doc.get('experience',{}).get('blocks',[])
    selected_blocks=sorted(sorted(blocks,key=lambda b:(b['title_source']=='user_confirmed',b['recorded_seconds']),reverse=True)[:24],key=lambda b:b['start'])
    for block in selected_blocks:
        row={k:block[k] for k in ('start','end','recorded_seconds','span_seconds','kind','title','title_source','platforms','apps','has_short_breaks','qualification')}
        if not include_locations and row['title_source']=='user_confirmed':
            row['title']='、'.join(a['label'] for a in row['apps'][:2]) or '用户补充的活动'
        if include_locations:row['locations']=block['locations']
        story.append(row)
    value['day_story']=story
    value['day_story_truncated']=len(blocks)>24
    value['day_story_selection']='prioritize_user_confirmed_and_longer_blocks_then_time_order'
    background = {}
    for row in doc['machine_windows']:
        for process in row['background_processes']:
            background[process['app']] = max(background.get(process['app'],0), process['cpu_percent'])
    value['background_process_peaks'] = sorted([{'app':app,'cpu_percent':percent} for app,percent in background.items()],key=lambda p:-p['cpu_percent'])[:10]
    if include_locations: value['locations'] = doc['locations']
    return value


def weekly(date):
    anchor = datetime.strptime(date, '%Y-%m-%d').date()
    first = anchor-timedelta(days=anchor.weekday())
    today = datetime.now(analytics.TZ).date()
    through = min(today, first+timedelta(days=6))
    if through < first: raise ValueError('未来日期尚未产生记录')
    docs = [document((first+timedelta(days=i)).isoformat()) for i in range((through-first).days+1)]
    habits = Counter()
    covered = []
    for doc in docs:
        known = [e for e in doc['episodes'] if e['state'] in {'phone_use', 'interactive','user_reported'} or e['purpose_source']=='user_confirmed']
        if known: covered.append(doc['date'])
        for category in {r['purpose'] for r in known}:
          for a,b in analytics.merge((r['start'],r['end']) for r in known if r['purpose']==category):
            for hour in range(24):
                lo, hi = doc['start']+hour*3600, doc['start']+(hour+1)*3600
                habits[(hour, category)] += max(0, min(b,hi)-max(a,lo))
    return {'schema': 'selfview.ai.week.v1', 'week_start': first.isoformat(), 'through': through.isoformat(),
            'timezone': 'Asia/Shanghai', 'days_with_use_evidence': covered,
            'hourly_patterns': [{'hour': hour, 'purpose': category, 'purpose_label': PURPOSES[category], 'seconds': round(seconds)}
                                for (hour, category), seconds in habits.most_common(24) if seconds > 0],
            'days': [{'date': d['date'], 'generated_at': d['generated_at'], 'device_summaries': d['device_summaries']} for d in docs],
            'limitations': LIMITATIONS + ['规律基于有记录的日期，不把缺失日期当0；暂不生成性格或效率评分。']}
