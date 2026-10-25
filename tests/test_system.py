import os
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from server import db
from server.app import create_app, failures
from server.analytics import day_bounds, duration, reconstruct, derive_track, device_summaries, track_quality


def test_place_hide_restore_preserves_saved_data(client):
    login(client)
    p=client.post('/api/v1/places',json={'name':'Library','lat':36.18,'lon':117.06,'radius':45}).json()
    assert client.delete('/api/v1/places/'+p['id']).status_code==200
    assert client.get('/api/v1/places').json()==[]
    archived=client.get('/api/v1/places?include_archived=true').json()
    assert archived[0]['archived']==1 and archived[0]['name']=='Library'
    assert client.post('/api/v1/places/'+p['id']+'/restore').status_code==200
    assert client.get('/api/v1/places').json()[0]['id']==p['id']
    assert client.delete('/api/v1/places/missing').status_code==404


def test_uncertain_neighbouring_buildings_do_not_create_false_visits():
    places=[dict(id='a',name='Dorm',lat=36.18,lon=117.06,radius=45),dict(id='b',name='Building',lat=36.18015,lon=117.06,radius=45)]
    points=[dict(ts=i*600,lat=36.18+(i%2)*.00015,lon=117.06,accuracy=100) for i in range(4)]
    segments,stays=derive_track(points,places)
    assert len(stays)==1 and stays[0]['duration']==1800
    assert stays[0]['confidence']=='approximate'
    assert len(stays[0]['nearby_places'])==2
    poor=dict(ts=4000,lat=36.19,lon=117.06,accuracy=800)
    quality=track_quality(points+[poor],segments)
    assert quality['omitted_points']==1 and quality['latest']['accuracy']==800


def test_accurate_distinct_buildings_still_split_stays():
    places=[dict(id='a',name='A',lat=36.18,lon=117.06,radius=40),dict(id='b',name='B',lat=36.181,lon=117.06,radius=40)]
    points=[dict(ts=t,lat=lat,lon=117.06,accuracy=10) for t,lat in [(0,36.18),(600,36.18),(900,36.181),(1500,36.181)]]
    _,stays=derive_track(points,places)
    assert [s['place_id'] for s in stays]==['a','b']


def test_unattended_computer_is_separate_from_phone():
    def span(platform, a, b, metric="foreground"):
        return dict(platform=platform, device=platform, app=platform, label=platform,
                    start=a, end=b, metric=metric)
    data = device_summaries([span("windows",0,8*3600), span("android",3600,4200),
                             span("windows",600,900,"active")],0,86400)
    assert data["screen_seconds"] == 600
    assert data["hourly"][0] == 0
    assert data["computer"]["screen_seconds"] == 8*3600
    assert data["computer"]["active_seconds"] == 300
    assert [a["app"] for a in data["apps"]] == ["android"]


def test_map_configuration_and_proxy_boundary(client, monkeypatch):
    assert client.get("/api/v1/map-config").status_code == 401
    assert client.get("/_AMapService/v3/vectormap").status_code == 401
    login(client)
    monkeypatch.delenv("AMAP_JS_KEY", raising=False)
    assert client.get("/api/v1/map-config").json()["enabled"] is False
    monkeypatch.setenv("AMAP_JS_KEY", "test-key")
    monkeypatch.setenv("AMAP_SECURITY_CODE", "test-private-code")
    config = client.get("/api/v1/map-config")
    assert config.json()["enabled"] is True
    assert "test-private-code" not in config.text
    assert client.get("/_AMapService/v3/weather/weatherInfo").status_code == 404


def test_map_jsonp_mime_and_isolated_script_policy(client, monkeypatch):
    import httpx
    login(client)
    monkeypatch.setenv("AMAP_SECURITY_CODE", "private-test-code")
    original = httpx.AsyncClient

    def upstream(request):
        assert request.url.params["jscode"] == "private-test-code"
        return httpx.Response(200, text='jsonp_test({"status":"1"})',
                              headers={"Content-Type":"application/json;charset=UTF-8"})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(
        transport=httpx.MockTransport(upstream), trust_env=False, **kw))
    result = client.get("/_AMapService/v3/log/init?callback=jsonp_test")
    assert result.status_code == 200
    assert result.headers["content-type"].startswith("application/javascript")
    assert result.headers["x-content-type-options"] == "nosniff"
    assert "private-test-code" not in result.text
    assert "unsafe-eval" not in client.get("/").headers["content-security-policy"]
    assert "unsafe-eval" in client.get("/map-frame").headers["content-security-policy"]
from collectors.windows import Queue


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("SELFVIEW_DB", str(tmp_path / "test.db"))
    monkeypatch.delenv("SELFVIEW_URL", raising=False)
    failures.clear()
    db.set_password("test-password-only-12345")
    with TestClient(create_app()) as client:
        yield client


def login(client):
    assert client.post("/api/v1/login", json={"password":"test-password-only-12345"}).status_code == 200


def auth():
    d = db.create_device("测试设备", "android")
    return {"Authorization": "Bearer " + d["token"]}


def test_same_batch_identifier_cannot_ack_changed_content(client):
    headers=auth(); t=time.time()-60
    body={"id":"immutable", "events":[dict(id="e",ts=t,kind="resume",app="a")]}
    assert client.post('/ingest/v1/batch',json=body,headers=headers).status_code==200
    body['events'][0]['app']='different'
    assert client.post('/ingest/v1/batch',json=body,headers=headers).status_code==409
    with db.connect() as c:
        assert c.execute('SELECT app FROM usage_events').fetchone()[0]=='a'


def test_out_of_order_snapshots_and_session_tails_do_not_regress(client):
    headers=auth();now=time.time()
    session=dict(id='tail',app='code',start=now-500,end=now-50)
    new={"id":"new","sessions":[session],"status":{"status_sampled_at":now-10,"usage_collected_until":now-10,"queue_size":0,"enabled":False}}
    old={"id":"old","sessions":[{**session,'end':now-200}],"status":{"status_sampled_at":now-100,"usage_collected_until":now-100,"queue_size":20,"enabled":True}}
    assert client.post('/ingest/v1/batch',json=new,headers=headers).status_code==200
    assert client.post('/ingest/v1/batch',json=old,headers=headers).status_code==200
    with db.connect() as c:
        import json
        state=json.loads(c.execute('SELECT status FROM devices').fetchone()[0])
        assert state['enabled'] is False and state['queue_size']==0
        assert state['usage_collected_until']==now-10
        assert c.execute('SELECT end FROM usage_sessions').fetchone()[0]==now-50


def test_position_progress_requires_received_position_evidence(client):
    headers=auth();now=time.time()
    body={'id':'before-position','status':{'location_collected_until':now-10}}
    assert client.post('/ingest/v1/batch',json=body,headers=headers).status_code==200
    login(client)
    s=client.get('/api/v1/devices').json()[0]['status']
    assert s['location_collected_until']==0 and s['location_observed_until']==now-10
    assert client.post('/ingest/v1/batch',json={'id':'with-position','positions':[dict(id='p',ts=now-100,lat=36,lon=117,accuracy=20)]},headers=headers).status_code==200
    assert client.get('/api/v1/devices').json()[0]['status']['location_collected_until']==now-100


def test_concurrent_retries_commit_one_batch_and_one_event(client):
    from concurrent.futures import ThreadPoolExecutor
    headers=auth();ts=time.time()-10
    body={'id':'concurrent-retry','events':[dict(id='one-event',ts=ts,kind='resume',app='a')]}
    def send(_):
        with TestClient(create_app()) as other:
            return other.post('/ingest/v1/batch',json=body,headers=headers)
    with ThreadPoolExecutor(max_workers=6) as pool:
        replies=list(pool.map(send,range(12)))
    assert all(r.status_code==200 for r in replies)
    assert sum(not r.json().get('duplicate',False) for r in replies)==1
    with db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM batches').fetchone()[0]==1
        assert c.execute('SELECT COUNT(*) FROM usage_events').fetchone()[0]==1


def test_concurrent_snapshots_keep_newest_state_and_all_events(client):
    from concurrent.futures import ThreadPoolExecutor
    import json
    headers=auth();now=time.time()-10
    def send(i):
        body={'id':str(i),'events':[dict(id=str(i),ts=now-i,kind='pause',app='a')],
              'status':{'status_sampled_at':now-i,'queue_size':i,'enabled':i!=0,'usage_collected_until':now-i}}
        with TestClient(create_app()) as other:
            return other.post('/ingest/v1/batch',json=body,headers=headers).status_code
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(send,[0,9,1,8,2,7,3,6,4,5]))==[200]*10
    with db.connect() as c:
        state=json.loads(c.execute('SELECT status FROM devices').fetchone()[0])
        assert state['status_sampled_at']==now and state['queue_size']==0 and state['enabled'] is False
        assert c.execute('SELECT COUNT(*) FROM usage_events').fetchone()[0]==10


def test_repair_pairing_rotates_token_and_keeps_identity_and_data(client):
    login(client);d=db.create_device('phone','android');headers={'Authorization':'Bearer '+d['token']}
    body={'id':'pending-ack','events':[dict(id='old',ts=time.time()-5,kind='resume',app='a')]}
    assert client.post('/ingest/v1/batch',json=body,headers=headers).status_code==200
    client.delete('/api/v1/devices/'+d['device_id'])
    code=client.post('/api/v1/pairing',json={'name':'phone','platform':'android','device_id':d['device_id']}).json()['code']
    repaired=client.post('/api/v1/enroll',json={'code':code}).json()
    assert repaired['device_id']==d['device_id'] and repaired['token']!=d['token']
    assert client.post('/ingest/v1/batch',json=body,headers=headers).status_code==401
    result=client.post('/ingest/v1/batch',json=body,headers={'Authorization':'Bearer '+repaired['token']})
    assert result.json()['duplicate'] is True
    with db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM devices').fetchone()[0]==1
        assert c.execute('SELECT COUNT(*) FROM usage_events').fetchone()[0]==1


@pytest.mark.parametrize('status',[{'status_sampled_at':True},{'usage_observed_until':-1},{'queue_size':-1},{'enabled':'true'},
    {'location_requested_at':True},{'location_last_callback_at':-1},{'location_last_saved_at':1e15},
    {'location_last_recovery_at':'yesterday'},{'location_recovery_count':-1},{'location_interval_seconds':True},
    {'location_health':'subscribed-means-healthy'}])
def test_invalid_sync_status_never_commits_partial_data(client,status):
    headers=auth()
    r=client.post('/ingest/v1/batch',json={'id':'bad','events':[dict(id='e',ts=time.time()-1,kind='resume')],'status':status},headers=headers)
    assert r.status_code==422
    with db.connect() as c:assert c.execute('SELECT COUNT(*) FROM usage_events').fetchone()[0]==0


def test_late_positions_preserve_history_and_newest_location_diagnostics(client):
    headers=auth();now=time.time()-10
    status={'status_sampled_at':now,'location_health':'stale','location_last_source':'android-network',
            'location_last_callback_at':now-10,'location_last_saved_at':now-10,'location_requested_at':now-30,
            'location_last_recovery_at':now-15,'location_recovery_count':3,'location_interval_seconds':300}
    latest=dict(id='latest',ts=now-600,lat=36,lon=117,accuracy=20)
    late=dict(id='late',ts=now-1800,lat=36,lon=117,accuracy=30)
    assert client.post('/ingest/v1/batch',headers=headers,json={'id':'latest','positions':[latest],'status':status}).status_code==200
    old={**status,'status_sampled_at':now-100,'location_health':'fresh','location_recovery_count':1}
    assert client.post('/ingest/v1/batch',headers=headers,json={'id':'late','positions':[late],'status':old}).status_code==200
    login(client)
    state=client.get('/api/v1/devices').json()[0]['status']
    assert state['location_collected_until']==latest['ts'] and state['location_health']=='stale'
    assert state['location_recovery_count']==3
    with db.connect() as c:assert c.execute('SELECT COUNT(*) FROM positions').fetchone()[0]==2
    from server.mcp_reports import devices
    projected=devices(client.get('/api/v1/devices').json())[0]
    assert projected['location_health']=='stale' and projected['location_source']=='android-network'
    assert projected['location_recovery_count']==3 and projected['location_last_saved_at']
    assert 'lat' not in projected and 'lon' not in projected


def test_private_boundary_and_csrf(client):
    assert client.get("/api/v1/day?date=2026-10-17").status_code == 401
    assert client.get("/api/v1/devices").status_code == 401
    assert client.post("/api/v1/login", json={"password":"test-password-only-12345"}, headers={"Origin":"https://evil.example"}).status_code == 403
    assert client.get("/api/v1/demo?date=2026-10-17").json()["demo"] is True
    assert client.get("/assets/../data/selfview.db").status_code != 200


def test_export_demo_and_logout_preserve_device_data(client):
    headers=auth();ts=time.time()-10
    assert client.post('/ingest/v1/batch',json={'id':'private','events':[dict(id='event',ts=ts,kind='resume',app='private-app')]},headers=headers).status_code==200
    assert client.get('/api/v1/export?date=2026-10-17').status_code==401
    login(client)
    result=client.get('/api/v1/export?date=2026-10-17')
    assert result.status_code==200 and 'attachment;' in result.headers['content-disposition']
    assert result.json()['schema_version']==3 and result.json()['demo'] is False
    demo=client.get('/api/v1/demo?date=2026-10-17')
    assert demo.json()['demo'] is True and 'private-app' not in demo.text
    assert client.post('/api/v1/logout').status_code==200
    assert client.get('/api/v1/me').status_code==401
    assert client.post('/ingest/v1/batch',json={'id':'still-authorized'},headers=headers).status_code==200
    login(client)
    with db.connect() as c:assert c.execute('SELECT COUNT(*) FROM usage_events').fetchone()[0]==1


def test_password_change_preserves_remembered_session_when_requested(client):
    login(client)
    db.set_password("new-pass9", invalidate_sessions=False)
    assert client.get("/api/v1/me").status_code == 200
    with TestClient(create_app()) as another:
        assert another.post("/api/v1/login", json={"password":"test-password-only-12345"}).status_code == 401
        result = another.post("/api/v1/login", json={"password":"new-pass9"})
        assert result.status_code == 200
        cookie = result.headers["set-cookie"].lower()
        assert "max-age=2592000" in cookie and "httponly" in cookie


def test_password_reset_invalidates_sessions_by_default(client):
    login(client)
    db.set_password("other-pass9")
    assert client.get("/api/v1/me").status_code == 401


def test_pairing_is_single_use_and_revoke(client):
    login(client)
    code = client.post("/api/v1/pairing", json={"name":"X100", "platform":"android"}).json()["code"]
    device = client.post("/api/v1/enroll", json={"code":code}).json()
    assert client.post("/api/v1/enroll", json={"code":code}).status_code == 400
    headers={"Authorization":"Bearer "+device["token"]}
    assert client.post("/ingest/v1/batch", json={"id":"a"},headers=headers).status_code == 200
    client.delete("/api/v1/devices/"+device["device_id"])
    assert client.post("/ingest/v1/batch", json={"id":"b"},headers=headers).status_code == 401


@pytest.mark.parametrize('platform,wrong',[('android','windows'),('windows','android')])
def test_wrong_platform_pair_code_is_rejected_before_it_is_consumed(client,platform,wrong):
    login(client)
    code=client.post('/api/v1/pairing',json={'name':'test-device','platform':platform}).json()['code']
    assert client.post('/api/v1/enroll',json={'code':code,'expected_platform':wrong}).status_code==409
    assert client.get('/api/v1/devices').json()==[]
    result=client.post('/api/v1/enroll',json={'code':code,'expected_platform':platform})
    assert result.status_code==200 and result.json()['platform']==platform


def test_replay_upsert_and_late_data(client):
    login(client)
    headers = auth()
    start,end=day_bounds("2026-10-16")
    session={"id":"tail", "start":start+3600, "end":start+3700,"app":"code.exe", "label":"Code"}
    payload={"id":"batch1", "sessions":[session]}
    assert client.post("/ingest/v1/batch",json=payload,headers=headers).status_code==200
    assert client.post("/ingest/v1/batch",json=payload,headers=headers).json()["duplicate"] is True
    session["end"]+=100
    assert client.post("/ingest/v1/batch",json={"id":"batch2","sessions":[session]},headers=headers).status_code==200
    result=client.get("/api/v1/day?date=2026-10-16").json()
    assert result["screen_seconds"]==200
    assert len(result["sessions"])==1


def test_position_stays_and_long_gap(client):
    headers=auth()
    start,_=day_bounds("2026-10-16")
    points=[dict(id=str(i),ts=start+t,lat=39.9,lon=116.3,accuracy=20) for i,t in enumerate([0,900,1800,30000,30900])]
    assert client.post("/ingest/v1/batch",json={"id":"p","positions":points},headers=headers).status_code==200
    login(client)
    result=client.get("/api/v1/day?date=2026-10-16").json()
    assert len(result["tracks"][0]["segments"])==2
    assert sum(s["duration"] for s in result["stays"])==2700


def test_lock_multiwindow_and_midnight():
    start,end=day_bounds("2026-10-16")
    def e(t,kind,app="a",instance="1"):
        return dict(ts=start+t,kind=kind,app=app,label=app,instance=instance)
    events=[e(-100,"resume"),e(50,"resume","b"),e(100,"pause"),e(150,"lock"),e(200,"resume"),e(220,"shutdown")]
    spans=reconstruct(events,start,end,start+300)
    assert duration((s["start"],s["end"]) for s in spans)==170
    assert all(s["end"]<=start+220 for s in spans)
    assert spans[0]["start"]==start


def test_atomic_validation_and_device_auth(client):
    headers=auth()
    now=time.time()
    assert client.post("/ingest/v1/batch",json={"id":"a","positions":[{"id":"p","ts":now,"lat":91,"lon":0,"accuracy":1}]},headers=headers).status_code==422
    assert client.post("/ingest/v1/batch",json={"id":"a","status":{"usage_collected_until":now+3600}},headers=headers).status_code==422
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM batches").fetchone()[0]==0


def test_owntracks_compatibility_and_identity(client):
    import base64
    d=db.create_device("OwnTracks", "android")
    headers={"Authorization":"Basic "+base64.b64encode(("any-name:"+d["token"]).encode()).decode()}
    payload={"_type":"location", "tst":time.time()-60,"lat":39.9,"lon":116.3,"acc":20,"device":"spoofed"}
    assert client.post("/ingest/v1/owntracks",json=payload,headers=headers).json()==[]
    assert client.post("/ingest/v1/owntracks",json=payload,headers=headers).json()==[]
    assert client.post("/ingest/v1/owntracks",json=payload).status_code==401
    with db.connect() as c:
        row=c.execute("SELECT device FROM positions").fetchall()
        assert len(row)==1 and row[0]["device"]==d["device_id"]


def test_outbox_ack_loss_and_mutating_tail(tmp_path, monkeypatch):
    q=Queue(tmp_path/"outbox.db")
    original={"id":"a","start":1,"end":2,"app":"code","metric":"foreground"}
    q.put(original)
    seen=[]
    def fail(url,data,token):
        seen.append(data["id"])
        raise OSError("network")
    monkeypatch.setattr("collectors.windows.http_json",fail)
    with pytest.raises(OSError):
        q.upload({"url":"https://example.com","token":"test-only"},{})
    q.put({**original,"end":3})
    def success(url,data,token):
        seen.append(data["id"])
        return {"ok":True,"batch_id":data["id"]}
    monkeypatch.setattr("collectors.windows.http_json",success)
    q.upload({"url":"https://example.com","token":"test-only"},{})
    assert seen[0]==seen[1]
    assert q.count()==1  # The newer tail must remain queued.
    q.upload({"url":"https://example.com","token":"test-only"},{})
    assert q.count()==0


def test_windows_progress_stays_behind_unsent_sessions(tmp_path,monkeypatch):
    q=Queue(tmp_path/'outbox.db')
    for i in range(501):q.put(dict(id=str(i),start=i+1,end=i+2,app='code',metric='foreground'))
    received=[]
    def ack(url,data,token):
        received.append(data)
        return {'ok':True,'batch_id':data['id']}
    monkeypatch.setattr('collectors.windows.http_json',ack)
    q.upload({'url':'https://example.com','token':'test-only'},{'usage_collected_until':1000,'queue_size':501})
    assert received[0]['status']['usage_collected_until']==501
    assert received[0]['status']['usage_observed_until']==1000
    assert received[0]['status']['queue_size']==1 and q.count()==1
    q.upload({'url':'https://example.com','token':'test-only'},{'usage_collected_until':1001})
    assert received[1]['status']['usage_collected_until']==1001 and q.count()==0


def test_repair_expected_identity_rejects_without_consuming_code(client):
    login(client)
    code=client.post('/api/v1/pairing',json={'name':'other','platform':'windows'}).json()['code']
    assert client.post('/api/v1/enroll',json={'code':code,'expected_device_id':'original'}).status_code==409
    assert client.post('/api/v1/enroll',json={'code':code}).status_code==200


def test_windows_failed_repair_preserves_encrypted_config_and_queue(tmp_path,monkeypatch):
    import json
    from collectors.windows import pair_config
    path=tmp_path/'config.json';original=dict(url='https://example.com',device_id='original',token_dpapi='old-encrypted')
    path.write_text(json.dumps(original))
    q=Queue(tmp_path/'outbox.db');q.put(dict(id='e',start=1,end=2,app='a'));q.c.close()
    seen=[]
    def wrong(url,data):
        seen.append(data)
        return dict(device_id='wrong',token='new',name='wrong',platform='windows')
    monkeypatch.setattr('collectors.windows.http_json',wrong)
    with pytest.raises(ValueError):pair_config(path,'https://example.com','test-only')
    assert seen[0]['expected_device_id']=='original'
    assert json.loads(path.read_text())==original
    assert Queue(tmp_path/'outbox.db').count()==1
    with pytest.raises(ValueError):pair_config(path,'https://another.example','test-only')
    assert len(seen)==1
