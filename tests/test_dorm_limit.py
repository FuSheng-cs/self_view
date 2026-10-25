"""Daily limit behavior, uncertainty, settings persistence and shared reporting."""
from datetime import date as Date
import json

from fastapi.testclient import TestClient
import pytest

from server import analytics, db, dorm_limit, mcp_reports, report_data
from server.app import create_app, failures

DAY = '2026-10-20'
START, END = analytics.day_bounds(DAY)
PLACES = [dict(id='dorm', name='宿舍', lat=36.18, lon=117.06, radius=40),
          dict(id='lib', name='图书馆', lat=36.185, lon=117.06, radius=40)]


def stay(a,b,**kw):
    return dict(start=START+a*3600,end=START+b*3600,place_id='dorm',device='phone',confidence='supported',nearby_places=['宿舍'],**kw)


def summary(rows,**kw):
    return dorm_limit.summarize(DAY,START,END,rows,PLACES,{'phone','phone2'},now=END,**kw)


@pytest.mark.parametrize('a,b,hours,excluded',[(0,8,0,8),(22,24,0,2),(12,14,0,2),(7.5,8.5,.5,.5),
                                             (11.5,14.5,1,2),(21.5,22.5,.5,.5),(0,24,12,12)])
def test_sleep_lunch_and_partial_boundaries(a,b,hours,excluded):
    s=summary([stay(a,b)])
    assert s['eligible_seconds']==hours*3600
    assert s['excluded_seconds']==excluded*3600
    assert s['exceeded']==(hours>2)


def test_daily_accumulation_and_exact_limit():
    rows=[stay(7.5,8.5),stay(11.5,14.5),stay(21.5,22.5)]
    s=summary(rows)
    assert s['eligible_seconds']==7200 and s['status']=='at_limit' and not s['exceeded']
    s=summary(rows+[stay(15,15+1/60)])
    assert s['exceeded'] and s['exceeded_seconds']==60 and s['remaining_seconds']==0


def test_multiple_devices_and_duplicate_stays_are_counted_once():
    a,b=stay(8,10),stay(9,11)
    b['device']='phone2'
    s=summary([a,a,b])
    assert s['eligible_seconds']==10800 and s['exceeded_seconds']==3600


def test_clips_cross_date_stays_and_ignores_computers_and_other_places():
    pc=stay(9,20);pc['device']='computer'
    lib=stay(9,20);lib.update(place_id='lib',nearby_places=['图书馆'])
    s=summary([stay(-2,9),stay(21,27),pc,lib])
    assert s['eligible_seconds']==7200 and s['excluded_seconds']==10*3600


def test_no_location_data_does_not_claim_zero_or_unused_two_hours():
    s=summary([])
    assert s['status']=='insufficient_data' and s['eligible_seconds'] is None and s['remaining_seconds'] is None
    assert not s['exceeded']


def test_samples_elsewhere_only_prove_an_observed_zero():
    s=summary([],tracks=[dict(device='phone',points=4,usable_points=4,gaps=[])])
    assert s['status']=='within_observed_limit' and s['eligible_seconds']==0
    assert '不能证明' in s['data_note']


def test_no_dorm_configured_is_explicit():
    s=dorm_limit.summarize(DAY,START,END,[],[PLACES[1]],{'phone'},now=END)
    assert s['status']=='unconfigured' and s['eligible_seconds'] is None


def test_uncertain_nearby_dorm_is_reported_without_false_exceeded():
    s1=stay(8,11);s1.update(place_id='lib',confidence='approximate',nearby_places=['宿舍','图书馆'])
    s=summary([s1])
    assert s['eligible_seconds']==0 and s['uncertain_seconds']==10800 and s['possibly_exceeded']
    assert not s['exceeded']


def test_uncertainty_cannot_double_count_supported_stay():
    uncertain=stay(8,11);uncertain['confidence']='approximate'
    s=summary([stay(8,10),uncertain])
    assert s['eligible_seconds']==7200 and s['uncertain_seconds']==3600


def test_custom_midday_window_and_explicit_place_survive_rename():
    rows=[stay(12,14)]
    policy=dict(lunch_start='12:30',lunch_end='13:30',place_ids=['dorm'])
    renamed=[{**PLACES[0],'name':'6号楼'},{**PLACES[1]}]
    rows[0]['nearby_places']=['6号楼']
    s=dorm_limit.summarize(DAY,START,END,rows,renamed,{'phone'},policy=policy,now=END)
    assert s['eligible_seconds']==3600 and s['excluded_windows']['lunch']=='12:30–13:30'


def test_counting_stops_at_current_time_and_flags_location_gaps():
    rows=[stay(8,20)]
    s=dorm_limit.summarize(DAY,START,END,rows,PLACES,{'phone'},now=START+9*3600,
        tracks=[dict(device='phone',points=4,usable_points=4,latest={'ts':START+8*3600},gaps=[dict(start=START+8*3600,end=START+10*3600)])])
    assert s['eligible_seconds']==3600 and s['location_gap_count']==1 and s['location_stale']


@pytest.fixture
def setup(tmp_path,monkeypatch):
    monkeypatch.setenv('SELFVIEW_DB',str(tmp_path/'dorm.db'))
    monkeypatch.setattr(mcp_reports,'today',lambda:Date(2026,10,24))
    failures.clear();db.set_password('dorm-test-password')
    dev=db.create_device('Phone','android')
    with db.connect() as c:
        for p in PLACES:
            c.execute('INSERT INTO places(id,name,lat,lon,radius) VALUES(?,?,?,?,?)',(p['id'],p['name'],p['lat'],p['lon'],p['radius']))
        for i in range(25):
            c.execute('INSERT INTO positions VALUES(?,?,?,?,?,?,?,?)',(dev['device_id'],str(i),START+(8+i/6)*3600,36.18,117.06,10,None,'test'))
    with TestClient(create_app()) as client:
        client.post('/api/v1/login',json={'password':'dorm-test-password'}).raise_for_status()
        yield client,dev


def test_site_daily_weekly_and_export_share_results_and_do_not_leak_locations_when_omitted(setup):
    client,_=setup
    data=client.get('/api/v1/day',params={'date':DAY}).json()
    assert data['dorm_limit']['eligible_seconds']==14400 and data['dorm_limit']['exceeded']
    assert client.get('/api/v1/export',params={'date':DAY}).json()['dorm_limit']==data['dorm_limit']
    daily=mcp_reports.daily(DAY,include_locations=False)
    assert daily['dorm_limit']['eligible_seconds']==14400
    assert 'place_names' not in daily['dorm_limit'] and 'place_ids' not in daily['dorm_limit']['policy']
    week=mcp_reports.weekly(DAY,include_locations=False)
    assert week['dorm_limit']['days_exceeded']==[DAY]
    assert week['dorm_limit']['total_eligible_seconds']==14400
    assert week['dorm_limit']['days_with_location_records']==1
    assert len(week['dorm_limit']['missing_location_record_dates'])==5
    assert week['days'][1]['dorm_limit']==daily['dorm_limit']


def test_policy_is_persistent_and_recalculates_history_without_touching_positions(setup):
    client,_=setup
    with db.connect() as c:before=c.execute('SELECT COUNT(*) FROM positions').fetchone()[0]
    p=dict(lunch_start='09:00',lunch_end='11:00',place_ids=['dorm'])
    assert client.put('/api/v1/dorm-policy',json=p).status_code==200
    with TestClient(create_app()) as restarted:
        restarted.post('/api/v1/login',json={'password':'dorm-test-password'}).raise_for_status()
        s=restarted.get('/api/v1/day',params={'date':DAY}).json()['dorm_limit']
        assert s['policy']==p and s['eligible_seconds']==7200 and s['status']=='at_limit'
    with db.connect() as c:assert c.execute('SELECT COUNT(*) FROM positions').fetchone()[0]==before


@pytest.mark.parametrize('p',[dict(lunch_start='14:00',lunch_end='12:00'),dict(lunch_start='07:00',lunch_end='13:00'),
                               dict(lunch_start='12:00',lunch_end='12:00'),dict(lunch_start='bad',lunch_end='14:00'),
                               dict(lunch_start='12:00',lunch_end='14:00',place_ids=['missing']),
                               dict(lunch_start='12:00',lunch_end='14:00',place_ids=[])])
def test_invalid_policy_does_not_overwrite_saved_rule(setup,p):
    client,_=setup
    assert client.put('/api/v1/dorm-policy',json=p).status_code==422
    with db.connect() as c:assert dorm_limit.load_policy(c)==dorm_limit.DEFAULT_POLICY


def test_policy_requires_owner_and_rejects_cross_origin(setup):
    client,dev=setup
    p=dict(lunch_start='12:00',lunch_end='14:00')
    assert client.put('/api/v1/dorm-policy',json=p,headers={'Origin':'https://wrong.example'}).status_code==403
    client.cookies.clear()
    assert client.put('/api/v1/dorm-policy',json=p).status_code==401
    assert client.put('/api/v1/dorm-policy',json=p,headers={'Authorization':'Bearer '+dev['token']}).status_code==401
