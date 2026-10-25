import hashlib
import json
import time
from pathlib import Path

import pytest
from server import analytics, behavior, db, observations
from tests.test_system import client, login

DATE='2026-10-20'
START,_=analytics.day_bounds(DATE)


def device(platform='windows'):
    d=db.create_device('Test '+platform,platform)
    return d, {'Authorization':'Bearer '+d['token']}


def window(**kwargs):
    return dict(id='window',kind='device_activity',start=START+60,end=START+120,sampled_at=START+120,
        app='codex.exe',label='Codex',source='windows_native',rx_bytes=200000,tx_bytes=1000,
        network_scope='device',network_type='physical',resolution_seconds=60,
        data=dict(sample_count=2,input_changes=0,idle_seconds_end=600,cpu_percent=10,network_state='available',
                  background_processes=[dict(app='python.exe',cpu_percent=9)]))|kwargs


def post(client, headers, **kwargs):
    return client.post('/ingest/v1/batch',json=dict(id=str(time.time_ns()),**kwargs),headers=headers)


def test_unattended_cpu_is_not_personal_active_time_and_files_are_written(client):
    d,h=device();login(client)
    response=post(client,h,observations=[window()]);assert response.status_code==200 and response.json()['observations']==1
    doc=client.get('/api/v1/behavior/day?date='+DATE).json()
    rows=[e for e in doc['episodes'] if e['state']!='unknown']
    assert [(r['state'],r['seconds'],r['purpose']) for r in rows]==[('background_work',60,'unknown')]
    assert doc['machine_windows'][0]['background_processes'][0]['app']=='python.exe'
    assert doc['device_summaries'][0]['states_seconds']['interactive']==0
    saved=db.db_path().parent/'ai'/f'{DATE}.json';assert saved.exists()
    assert json.loads(saved.read_text(encoding='utf-8'))['schema']=='selfview.ai.day.v1'
    lines=(saved.with_suffix('.jsonl')).read_text(encoding='utf-8').splitlines()
    assert {json.loads(line)['type'] for line in lines}=={'day','episode','network_window','machine_window'}
    assert 'lat' not in json.loads(saved.read_text(encoding='utf-8'))


def test_passive_foreground_is_not_automatically_absent(client):
    d,h=device();login(client)
    post(client,h,sessions=[dict(id='foreground',start=START+100,end=START+220,app='chrome.exe')])
    doc=behavior.document(DATE)
    row=next(r for r in doc['episodes'] if r['state']=='passive_possible')
    assert row['seconds']==120 and row['confidence']=='low' and row['purpose']=='browsing'
    assert doc['device_summaries'][0]['network_bytes_in_contained_windows'] is None


def test_android_network_buckets_do_not_create_phone_use_or_prorated_bytes(client):
    d,h=device('android')
    row=window(kind='network_bucket',source='android_networkstats',start=START-3600,end=START+3600,
        sampled_at=START+7200,network_scope='uid',network_type='wifi',resolution_seconds=7200,
        data={'subject_key':'wifi:10101','uid':10101,'network_state':'available'})
    assert post(client,h,observations=[row]).status_code==200
    doc=behavior.document(DATE)
    assert all(r['state']=='unknown' for r in doc['episodes'])
    assert doc['network_windows'][0]['fully_within_day'] is False
    assert doc['device_summaries'][0]['network_bytes_in_contained_windows'] is None


def test_retries_and_late_bucket_snapshots_replace_instead_of_sum(client):
    d,h=device('android')
    row=window(kind='network_bucket',source='android_networkstats',network_scope='uid',network_type='wifi',
        data={'subject_key':'wifi:10101','uid':10101,'network_state':'available'})
    body={'id':'same','observations':[row]}
    assert client.post('/ingest/v1/batch',json=body,headers=h).status_code==200
    assert client.post('/ingest/v1/batch',json=body,headers=h).json()['observations']==1
    newer=row|{'sampled_at':START+180,'rx_bytes':300000}
    assert post(client,h,observations=[newer]).status_code==200
    assert post(client,h,observations=[row]).status_code==200
    doc=behavior.document(DATE)
    assert len(doc['network_windows'])==1 and doc['network_windows'][0]['rx_bytes']==300000


def test_original_batch_hash_remains_compatible(client):
    d,h=device()
    body=dict(id='old',events=[],sessions=[],positions=[],status={})
    old_hash=db.digest(json.dumps(body,sort_keys=True,separators=(',',':')))
    with db.connect() as c:c.execute('INSERT INTO batches VALUES(?,?,?,?)',(d['device_id'],'old',time.time(),old_hash))
    response=client.post('/ingest/v1/batch',json=body,headers=h)
    assert response.status_code==200 and response.json()['duplicate']


def test_user_labels_and_rules_do_not_rewrite_facts_and_can_be_removed(client):
    d,h=device();login(client)
    post(client,h,sessions=[dict(id='use',start=START+100,end=START+200,app='chrome.exe')])
    before=behavior.document(DATE)
    assert client.put('/api/v1/behavior/app-rules',json={'app':'chrome.exe','purpose':'reading'}).status_code==200
    by_rule=behavior.document(DATE);assert by_rule['policy_revision']>before['policy_revision']
    assert next(r for r in by_rule['episodes'] if r['apps'])['purpose_source']=='user_rule'
    saved=client.post('/api/v1/behavior/labels',json={'date':DATE,'start':START+120,'end':START+180,'purpose':'work','label':'Test task'}).json()
    doc=behavior.document(DATE);marked=next(r for r in doc['episodes'] if r['purpose_source']=='user_confirmed')
    assert marked['seconds']==60 and marked['state']=='passive_possible'
    with db.connect() as c:assert c.execute('SELECT start,end FROM usage_sessions').fetchone()['end']==START+200
    assert client.delete('/api/v1/behavior/labels/'+saved['id']).status_code==200
    assert all(r['purpose_source']!='user_confirmed' for r in behavior.document(DATE)['episodes'])


def test_lock_sample_wins_without_claiming_no_background_work(client):
    d,h=device()
    post(client,h,sessions=[dict(id='active',start=START+60,end=START+120,app='__active__',metric='active')],
         observations=[window(rx_bytes=0,tx_bytes=0,data={'screen_state':'locked','cpu_percent':0,'sample_count':2})])
    row=next(r for r in behavior.document(DATE)['episodes'] if r['state']=='locked')
    assert row['alternatives'] and row['seconds']==60


def test_api_auth_export_and_date_boundaries(client):
    assert client.get('/api/v1/ai/export?date='+DATE).status_code==401
    login(client)
    assert client.get('/api/v1/ai/export?date=../file').status_code==422
    assert client.get('/api/v1/behavior/day?date=2999-01-01').status_code==422
    response=client.get('/api/v1/ai/export?date='+DATE+'&format=jsonl')
    assert response.status_code==200 and json.loads(response.text.splitlines()[0])['type']=='day'
    assert 'no-store' in response.headers['cache-control']
    assert client.post('/api/v1/behavior/labels',json={'date':DATE,'start':START-10,'end':START+10,'purpose':'work'}).status_code==422


def test_failed_ai_file_write_does_not_lose_ingest_ack(client,monkeypatch,tmp_path):
    bad=tmp_path/'not-a-directory';bad.write_text('file');monkeypatch.setenv('SELFVIEW_AI_DIR',str(bad))
    d,h=device();response=post(client,h,observations=[window()]);assert response.status_code==200
    with db.connect() as c:
        assert c.execute('SELECT count(*) FROM observations').fetchone()[0]==1
        assert c.execute('SELECT error FROM ai_document_errors').fetchone()[0]=='generation_failed'


def test_windows_observation_queue_requires_capability_and_exact_ack(tmp_path,monkeypatch):
    from collectors import windows
    q=windows.Queue(tmp_path/'queue.db');q.put(window())
    def old(url,data,token):return {}
    monkeypatch.setattr(windows,'http_json',old)
    with pytest.raises(RuntimeError):q.upload({'url':'https://example.com','token':'test'}, {})
    assert q.count()==1
    def wrong(url,data,token):return {'observation_schema':1} if url.endswith('capabilities') else {'ok':True,'batch_id':data['id']}
    monkeypatch.setattr(windows,'http_json',wrong)
    with pytest.raises(RuntimeError):q.upload({'url':'https://example.com','token':'test'}, {})
    assert q.count()==1
    def ack(url,data,token):return {'observation_schema':1} if url.endswith('capabilities') else {'ok':True,'batch_id':data['id'],'observations':len(data['observations'])}
    monkeypatch.setattr(windows,'http_json',ack);q.upload({'url':'https://example.com','token':'test'}, {})
    assert q.count()==0;q.c.close()


def test_windows_counter_reset_and_suspend_are_not_zero_traffic():
    from collectors.windows_metrics import Metrics,delta_network
    assert delta_network({1:(100,20)},{1:(50,25)})==(None,None,'counter_reset')
    assert delta_network({1:(100,20)},{2:(150,25)})==(None,None,'counter_reset')
    class Reader:
        def network(self):return {1:(100000,100000)}
        def cpu(self):return None
        def processes(self):return {}
        def screen(self):return 'unlocked'
    metrics=Metrics(Reader())
    assert metrics.sample(1000,('code.exe','Code'),0)==[]
    assert metrics.sample(1030,('code.exe','Code'),0)==[]
    assert metrics.sample(1060,('code.exe','Code'),0)[0]['end']==1060
    assert metrics.sample(2000,('code.exe','Code'),0)==[]
    assert metrics.flush() is None


def test_weekly_hour_slices_and_location_opt_out(client):
    from server import mcp_reports
    d,h=device('android')
    post(client,h,sessions=[dict(id='use',start=START+3590,end=START+3610,app='test.app')])
    week=behavior.weekly(DATE)
    assert {(r['hour'],r['seconds']) for r in week['hourly_patterns']}=={(0,10),(1,10)}
    report=mcp_reports.daily(DATE,1,False)
    assert 'locations' not in report['behavior']


def test_phone_screen_off_is_known_idle_only_through_collection_watermark(client):
    d,h=device('android')
    post(client,h,events=[dict(id='lock',ts=START+60,kind='screen_off')],status={'usage_collected_until':START+3600})
    doc=behavior.document(DATE)
    locked=[r for r in doc['episodes'] if r['state']=='phone_locked']
    assert len(locked)==1 and locked[0]['start']==START+60 and locked[0]['end']==START+3600
    assert any(r['state']=='unknown' and r['start']==START+3600 for r in doc['episodes'])


def test_scoped_correction_does_not_change_another_device(client):
    pc,hpc=device();phone,hphone=device('android');login(client)
    for h in (hpc,hphone):post(client,h,sessions=[dict(id='use',start=START+60,end=START+120,app='test.app')])
    client.post('/api/v1/behavior/labels',json={'date':DATE,'start':START+60,'end':START+120,'purpose':'reading','device':pc['device_id']})
    doc=behavior.document(DATE)
    assert next(e for e in doc['episodes'] if e['device']==pc['device_id'] and e['apps'])['purpose']=='reading'
    assert next(e for e in doc['episodes'] if e['device']==phone['device_id'] and e['apps'])['purpose']=='unknown'


def test_personal_activity_without_device_evidence_is_stored_once(client):
    device();device('android');login(client)
    client.post('/api/v1/behavior/labels',json={'date':DATE,'start':START+60,'end':START+120,'purpose':'work'})
    rows=[r for r in behavior.document(DATE)['episodes'] if r['purpose_source']=='user_confirmed']
    assert len(rows)==1 and rows[0]['state']=='user_reported'


def test_ai_files_regenerate_after_restoring_only_sqlite(client):
    behavior.document(DATE)
    path=db.db_path().parent/'ai'/f'{DATE}.jsonl';path.unlink()
    behavior.document(DATE)
    assert path.is_file()


def test_ai_cache_with_wrong_space_identity_is_rebuilt(client):
    doc=behavior.document(DATE)
    doc['space']['id']='partner'
    with db.connect() as c:c.execute('UPDATE ai_documents SET payload=? WHERE date=?',(json.dumps(doc),DATE))
    assert behavior.document(DATE)['space']['id']=='owner'


def test_confirmed_passive_activity_counts_as_user_reported_weekly_pattern(client):
    d,h=device();login(client)
    post(client,h,sessions=[dict(id='read',start=START+3600,end=START+4200,app='chrome.exe')])
    client.post('/api/v1/behavior/labels',json={'date':DATE,'start':START+3600,'end':START+4200,'purpose':'reading','device':d['device_id']})
    assert next(r for r in behavior.weekly(DATE)['hourly_patterns'] if r['purpose']=='reading')['seconds']==600
