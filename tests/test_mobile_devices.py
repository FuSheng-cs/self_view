import json,sqlite3,time
import pytest
from server import analytics,behavior,db,mcp_reports,report_data
from tests.test_system import client,login
from tests.test_behavior import DATE,START,post


def enroll_tablet(client):
    login(client)
    response=client.post('/api/v1/pairing',json={'name':'MagicPad 2','platform':'android','device_kind':'tablet'})
    assert response.status_code==200
    response=client.post('/api/v1/enroll',json={'code':response.json()['code'],'expected_platform':'android'})
    assert response.status_code==200
    return response.json()


def upload(client,d,rows,**extra):
    return post(client,{'Authorization':'Bearer '+d['token']},sessions=rows,**extra)


def session(key,a,b,app='words',label='学习应用'):
    return dict(id=key,start=START+a*3600,end=START+b*3600,app=app,label=label)


def test_tablet_pairing_does_not_change_android_protocol_and_repair_preserves_kind(client):
    d=enroll_tablet(client)
    assert d['platform']=='android' and d['device_kind']=='tablet'
    wrong=client.post('/api/v1/pairing',json={'name':'Wrong repair','platform':'android','device_kind':'phone','device_id':d['device_id']})
    assert wrong.status_code==422
    code=client.post('/api/v1/pairing',json={'name':'MagicPad 2','platform':'android','device_id':d['device_id']}).json()['code']
    repaired=client.post('/api/v1/enroll',json={'code':code,'expected_device_id':d['device_id'],'expected_platform':'android'}).json()
    assert repaired['device_id']==d['device_id'] and repaired['device_kind']=='tablet'
    assert repaired['token']!=d['token']
    assert client.post('/api/v1/pairing',json={'name':'PC','platform':'windows','device_kind':'tablet'}).status_code==422


def test_phone_and_tablet_union_and_individual_statistics_match_web_and_mcp(client):
    ph=db.create_device('X100','android');pad=enroll_tablet(client);pc=db.create_device('PC','windows')
    assert upload(client,ph,[session('phone',8,9,'phone.words')]).status_code==200
    assert upload(client,pad,[session('tablet',8.5,10,'tablet.words')]).status_code==200
    assert upload(client,pc,[session('computer',8,12,'code.exe')]).status_code==200
    value=client.get('/api/v1/experience/day?date='+DATE).json()
    assert value['screen_seconds']==7200 and 'computer' not in value
    assert value['phone']['usage_label']=='手机与平板'
    assert value['phone']['usage_scope']=='android_phone_and_tablet_union'
    views={d['id']:d for d in value['phone']['device_views']}
    assert views[ph['device_id']]['screen_seconds']==3600
    assert views[pad['device_id']]['screen_seconds']==5400
    assert sum(value['hourly'])==7200 and sum(views[pad['device_id']]['hourly'])==5400
    assert value['phone']['categories'][0]['seconds']==7200
    for device_id,view in views.items():
        for block in view['blocks']:
            assert all(value['behavior']['episodes'][i]['device']==device_id for i in block['episode_indexes'])
        assert {app['app'] for app in view['apps']}=={'phone.words' if device_id==ph['device_id'] else 'tablet.words'}
    day=mcp_reports.daily(DATE)
    assert day['phone']['screen_seconds']==7200 and day['computer']['foreground_seconds']==14400
    assert {d['device_kind'] for d in day['phone']['devices']}=={'phone','tablet'}
    week=mcp_reports.weekly(DATE)
    assert week['phone']['screen_seconds']==7200
    assert sorted(d['screen_seconds'] for d in week['phone']['devices'])==[3600,5400]
    ai=behavior.document(DATE)
    assert {d['device_kind'] for d in ai['device_summaries']}=={'phone','tablet','computer'}


def test_older_tablet_never_becomes_sleep_or_personal_location_source(client):
    pad=db.create_device('Tablet','android','tablet');ph=db.create_device('X100','android');login(client)
    upload(client,ph,[session('night',-1,-.5),session('morning',7,7.1)])
    upload(client,pad,[session('tablet-night',1,3),session('tablet-morning',6,6.5)])
    with db.connect() as c:
        c.execute('INSERT INTO places(id,name,lat,lon,radius) VALUES(?,?,?,?,?)',('dorm','宿舍',36.18,117.06,40))
        c.execute('INSERT INTO places(id,name,lat,lon,radius) VALUES(?,?,?,?,?)',('library','图书馆',36.19,117.07,40))
        for d,prefix,lat,lon in [(pad,'pad',36.18,117.06),(ph,'phone',36.19,117.07)]:
            for i in range(4):
                c.execute('INSERT INTO positions VALUES(?,?,?,?,?,?,?,?)',(d['device_id'],prefix+str(i),START+8*3600+i*600,lat,lon,10,None,'synthetic'))
    value=report_data.build_day_report(DATE)
    assert value['personal_context']['device_id']==ph['device_id']
    assert value['sleep']['estimated_seconds']==7.5*3600
    assert {t['device'] for t in value['tracks']}=={ph['device_id']}
    assert value['stays'] and {s['place_id'] for s in value['stays']}=={'library'}
    assert value['dorm_limit']['eligible_seconds']==0
    assert all('Tablet' not in str(s) for s in mcp_reports.daily(DATE)['locations']['visits'])
    with db.connect() as c:assert c.execute('SELECT COUNT(*) FROM positions WHERE device=?',(pad['device_id'],)).fetchone()[0]==4


def test_tablet_only_cannot_supply_sleep_or_personal_location_and_telemetry_cannot_change_kind(client):
    pad=enroll_tablet(client)
    assert upload(client,pad,[session('p',1,3),session('m',7,8)],status={'enabled':True,'device_kind':'phone','permission_location':'denied'},
                  positions=[dict(id=str(i),ts=START+8*3600+i*600,lat=36.18,lon=117.06,accuracy=10) for i in range(3)]).status_code==200
    data=client.get('/api/v1/experience/day?date='+DATE).json()
    assert data['devices'][0]['device_kind']=='tablet'
    assert data['screen_seconds']==3*3600 and data['phone']['device_views'][0]['screen_seconds']==3*3600
    assert data['personal_context']['device_id'] is None
    assert data['sleep']['estimated_seconds'] is None and not data['tracks'] and not data['stays']
    assert not data['experience']['service']['needs_action'],'tablet usage does not require location permission'


def test_offline_primary_phone_does_not_fall_back_to_tablet(client):
    ph=db.create_device('X100','android');pad=enroll_tablet(client)
    upload(client,pad,[session('night',-1,-.5),session('morning',7,7.1)],
           positions=[dict(id=str(i),ts=START+8*3600+i*600,lat=36.18,lon=117.06,accuracy=10) for i in range(3)])
    data=report_data.build_day_report(DATE)
    assert data['personal_context']['device_id']==ph['device_id']
    assert data['sleep']['estimated_seconds'] is None and not data['stays']
    assert all(t['device']==ph['device_id'] and t['points']==0 for t in data['tracks'])


def test_legacy_database_migration_preserves_ids_tokens_and_pairing(tmp_path,monkeypatch):
    path=tmp_path/'legacy.db';monkeypatch.setenv('SELFVIEW_DB',str(path))
    with sqlite3.connect(path) as c:
        c.executescript("""CREATE TABLE devices(id TEXT PRIMARY KEY,name TEXT NOT NULL,platform TEXT NOT NULL,
          token_hash TEXT UNIQUE NOT NULL,created REAL NOT NULL,received REAL,status TEXT NOT NULL DEFAULT '{}',revoked INTEGER DEFAULT 0);
          CREATE TABLE pairing(code_hash TEXT PRIMARY KEY,name TEXT NOT NULL,platform TEXT NOT NULL,expires REAL NOT NULL);
          INSERT INTO devices VALUES('original','Original phone','android','synthetic-token-hash',1,2,'{}',0);
          INSERT INTO pairing VALUES('synthetic-code-hash','Old tablet name','android',12345678900);""")
    db.initialize();db.initialize()
    with db.connect() as c:
        row=dict(c.execute('SELECT * FROM devices').fetchone())
        assert row['id']=='original' and row['token_hash']=='synthetic-token-hash' and not row['revoked']
        assert db.device_kind(row['platform'],row['device_kind'])=='phone'
        assert c.execute('SELECT COUNT(*) FROM pairing').fetchone()[0]==1
    assert report_data.build_day_report(DATE)['personal_context']['device_id']=='original'


def test_new_tablet_watermark_does_not_turn_pre_enrollment_dates_into_zero_days(client):
    pad=enroll_tablet(client)
    upload(client,pad,[],status={'enabled':True,'usage_collected_until':START+5*86400})
    value=client.get('/api/v1/experience/week?date='+DATE).json()
    assert value['days_with_records']==0 and value['daily_average_seconds'] is None
    assert all(d['phone_seconds'] is None for d in value['days'])


def test_filtering_to_one_device_does_not_bridge_breaks_filled_by_other_device(client):
    ph=db.create_device('X100','android');pad=enroll_tablet(client)
    upload(client,ph,[session('p1',8,8.1),session('p2',8.4,8.5)])
    upload(client,pad,[session('t',8,8.6)])
    data=client.get('/api/v1/experience/day?date='+DATE).json()
    view=next(d for d in data['phone']['device_views'] if d['id']==ph['device_id'])
    assert len(view['blocks'])==2 and view['screen_seconds']==pytest.approx(720)
    assert sum(b['recorded_seconds'] for b in view['blocks'])==pytest.approx(720)
