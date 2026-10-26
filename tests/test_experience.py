import time
from copy import deepcopy
import pytest
from server import analytics,behavior,db,experience,report_data
from tests.test_system import client,login
from tests.test_behavior import device,window,post,START,DATE


def episode(a,b,platform='android',state='phone_use',app='a',label='示例应用',**extra):
    return dict(start=START+a,end=START+b,seconds=b-a,platform=platform,device=platform,state=state,
                purpose='unknown',purpose_source='unknown',confidence='high',apps=[{'app':app,'label':label}],
                user_label=None,machine_running=False,input_state='unknown',evidence=[],alternatives=[],**extra)


def report(episodes):
    return dict(date=DATE,start=START,end=START+86400,devices=[dict(id='android',platform='android',status={'enabled':True},received=START+86400)],
                stays=[],screen_seconds=analytics.duration((e['start'],e['end']) for e in episodes if e['platform']=='android'))


def test_reading_groups_preserve_exact_usage_and_overlap_union():
    rows=[episode(0,60),episode(70,130,app='b'),episode(30,110,'windows','interactive',app='c')]
    original=deepcopy(rows)
    result=experience.build(report(rows),{'episodes':rows,'machine_windows':[]},START+86400)
    assert len(result['blocks'])==1
    block=result['blocks'][0]
    assert block['recorded_seconds']==130 and block['span_seconds']==130
    # Separate phone-only blocks keep their ten-second break explicit.
    result=experience.build(report(rows[:2]),{'episodes':rows[:2],'machine_windows':[]},START+86400)
    block=result['blocks'][0]
    assert block['recorded_seconds']==120 and block['span_seconds']==130 and block['has_short_breaks']
    assert rows==original


def test_unknown_app_uses_its_identity_without_requesting_classification():
    rows=[episode(0,120,label='校园卡')]
    result=experience.build(report(rows),{'episodes':rows},START+600)
    assert result['blocks'][0]['title']=='校园卡'
    assert '待判断' not in result['brief'] and '确认' not in result['brief']


def test_big_gaps_are_not_merged_or_presented_as_use():
    rows=[episode(0,60),episode(1800,1860)]
    x=experience.build(report(rows),{'episodes':rows},START+1860)
    assert len(x['blocks'])==2 and x['metrics']['observed_human_seconds']==120
    assert x['gaps']==[{'start':START+60,'end':START+1800,'seconds':1740}]


@pytest.mark.parametrize('platform,device_id,expected',[('windows','pc',False),('android','other-phone',False),('android','phone',True)])
def test_place_context_keeps_its_phone_origin(platform,device_id,expected):
    row=episode(0,600,platform=platform,state='interactive' if platform=='windows' else 'phone_use')
    row['device']=device_id
    data=report([row]);data['stays']=[dict(start=START,end=START+600,place_id='library',name='图书馆',confidence='supported',device='phone')]
    x=experience.build(data,{'episodes':[row]},START+600)
    assert bool(x['blocks'][0]['locations']) is expected


def test_known_phone_lock_is_not_a_missing_record_warning():
    rows=[episode(0,3600,state='phone_locked')]
    x=experience.build(report(rows),{'episodes':rows},START+3600)
    assert x['gaps']==[] and x['blocks']==[]


def test_machine_work_does_not_become_human_activity_or_phone_total():
    row=episode(0,3600,'windows','background_work',app='python.exe')
    row.update(machine_running=True,input_state='no_recent_input')
    x=experience.build(report([row]),{'episodes':[row],'machine_windows':[{}]},START+3600)
    assert x['blocks']==[] and len(x['machine_blocks'])==1
    assert x['metrics']['observed_human_seconds']==0 and x['metrics']['machine_seconds']==3600


@pytest.mark.parametrize('app,label,expected',[('x.reader','微信读书','reading'),('x.music','QQ音乐','audio'),('x.web','浏览器','browsing'),('com.google.android.youtube','YouTube','video')])
def test_application_label_supplies_automatic_genre(app,label,expected):
    assert behavior.purpose(app,{},label)==(expected,'application_hint')


def test_foreground_video_with_no_input_and_traffic_remains_possible_viewing(client):
    d,h=device()
    video=window(app='vlc.exe',label='VLC',data={'sample_count':2,'idle_seconds_end':600,'cpu_percent':20,'network_state':'available'})
    assert post(client,h,observations=[video],sessions=[dict(id='video',start=START+60,end=START+120,app='vlc.exe')]).status_code==200
    doc=behavior.document(DATE)
    row=next(e for e in doc['episodes'] if e['apps'])
    assert row['state']=='passive_possible' and row['machine_running']
    assert doc['experience']['blocks'][0]['kind']=='possible'
    assert doc['experience']['metrics']['observed_human_seconds']==0


def test_background_process_cpu_can_supply_machine_evidence_when_total_is_missing(client):
    d,h=device()
    data={'sample_count':2,'idle_seconds_end':600,'background_processes':[{'app':'python.exe','cpu_percent':8}]}
    post(client,h,observations=[window(rx_bytes=None,tx_bytes=None,data=data)])
    assert any(e['state']=='background_work' for e in behavior.document(DATE)['episodes'])


def test_normal_offline_and_deliberate_pause_require_no_user_action():
    dev=dict(id='phone',status={'enabled':True,'location_health':'fresh'},received=1000)
    assert experience.health([dev],1010)['needs_action'] is False
    assert experience.health([dev],9000)['state']=='waiting'
    assert experience.health([dev],9000)['needs_action'] is False
    paused=experience.health([dict(dev,status={'enabled':False})],1010)
    assert paused['needs_action'] is False and paused['title']=='记录已暂停'
    assert experience.health([dict(dev,status={'enabled':True,'error':None})],1010)['needs_action'] is False
    assert experience.health([dict(dev,status={'enabled':True,'permission_usage':False})],1010)['needs_action'] is True


def test_single_day_endpoint_auth_and_snapshot_consistency(client,monkeypatch):
    assert client.get('/api/v1/experience/day?date='+DATE).status_code==401
    d,h=device('android');login(client)
    post(client,h,sessions=[dict(id='old',start=START+60,end=START+120,app='old')])
    original=report_data.build_day_report;injected=False
    def build(*args,**kwargs):
        nonlocal injected
        result=original(*args,**kwargs)
        if not injected:
            injected=True
            with db.connect() as c:
                c.execute('INSERT INTO usage_sessions VALUES(?,?,?,?,?,?,?)',(d['device_id'],'arrived-later',START+600,START+700,'later','Later','foreground'))
        return result
    monkeypatch.setattr(report_data,'build_day_report',build)
    response=client.get('/api/v1/experience/day?date='+DATE);assert response.status_code==200
    data=response.json()
    assert {a['app'] for a in data['apps']}=={'old'}
    assert {a['app'] for e in data['behavior']['episodes'] for a in e['apps']}=={'old'}
    assert data['experience']==data['behavior']['experience']


def test_experience_rejects_future_day_as_input_error(client):
    login(client)
    assert client.get('/api/v1/experience/day?date=2099-01-01').status_code==422
    assert client.get('/api/v1/experience/day?date=not-a-date').status_code==422


def test_mcp_story_truncation_is_explicit_and_keeps_long_late_activity(client):
    d,h=device('android');login(client)
    rows=[dict(id=str(i),start=START+i*1800,end=START+i*1800+60+i,app='a') for i in range(30)]
    post(client,h,sessions=rows)
    data=behavior.compact(behavior.document(DATE))
    assert len(data['day_story'])==24 and data['day_story_truncated']
    assert data['day_story'][-1]['start']==rows[-1]['start']
    assert 'time_order' in data['day_story_selection']


def test_mcp_day_story_does_not_leak_manual_location_text_when_disabled(client):
    from server import mcp_reports
    d,h=device('android');login(client)
    post(client,h,sessions=[dict(id='a',start=START+60,end=START+120,app='test')])
    client.post('/api/v1/behavior/labels',json={'date':DATE,'start':START+60,'end':START+120,'purpose':'reading','label':'在秘密地点读书'})
    day=mcp_reports.daily(DATE,1,False)
    assert '秘密地点' not in str(day['behavior'])
    assert day['behavior']['day_story']
