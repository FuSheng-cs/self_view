"""Behavioral checks for durable wake-time corrections and read-only reports."""
from datetime import date as Date, datetime, timedelta
import json
import time

from fastapi.testclient import TestClient
import pytest

from server import analytics, db, mcp_reports, report_data, sleep_edits
from server.app import create_app, failures

DAY = '2026-10-18'
START, _ = analytics.day_bounds(DAY)
URL = '/api/v1/sleep/'+DAY+'/wake'


def at(hour):
    return START + hour*3600


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv('SELFVIEW_DB', str(tmp_path/'wake-edits.db'))
    monkeypatch.setattr(mcp_reports, 'today', lambda: Date(2026, 10, 18))
    failures.clear(); db.set_password('sleep-edit-test-only')
    device = db.create_device('Phone', 'android')
    with db.connect() as c:
        c.execute('UPDATE devices SET status=? WHERE id=?', (json.dumps({'usage_collected_until': at(23)}), device['device_id']))
        for i, (t, kind) in enumerate([(-1,'unlock'), (-.5,'lock'), (6,'unlock'), (6+5/60,'lock')]):
            c.execute('INSERT INTO usage_events VALUES(?,?,?,?,?,?,?)',
                      (device['device_id'], str(i), at(t), '', '', kind, ''))
    with TestClient(create_app()) as client:
        client.post('/api/v1/login', json={'password':'sleep-edit-test-only'}).raise_for_status()
        yield client, device


def save(client, hour):
    response = client.put(URL, json={'wake_at': at(hour)})
    assert response.status_code == 200, response.text
    return response.json()


def test_edit_keeps_original_bedtime_and_marks_earlier_wake_as_interruption(setup):
    client, _ = setup
    s = save(client, 8)
    assert s['last_phone_use_end'] == at(-.5)
    assert s['first_phone_use_start'] == at(6)  # factual first use remains intact
    assert s['wake_at'] == at(8) and s['wake_source'] == 'manual'
    assert s['interruptions'] == [dict(start=at(6), end=at(6+5/60), seconds=300,
                                        end_confirmed=True, source='phone_usage')]
    assert s['awake_seconds'] == 300 and s['sleep_window_seconds'] == 8.5*3600
    assert s['estimated_seconds'] == 8.5*3600-300


def test_repeated_request_is_idempotent_and_later_edits_keep_previous_wakes(setup):
    client, _ = setup
    first = save(client, 8)
    assert save(client, 8) == first
    second = save(client, 9)
    assert [s['start'] for s in second['interruptions']] == [at(6), at(8)]
    assert second['last_phone_use_end'] == at(-.5)
    earlier = save(client, 7)
    assert earlier['wake_at'] == at(7)
    assert [s['start'] for s in earlier['interruptions']] == [at(6)]


def test_save_survives_a_new_server_instance_and_restore_returns_original_result(setup):
    client, _ = setup
    before = client.get('/api/v1/day', params={'date':DAY}).json()['sleep']
    save(client, 8)
    with TestClient(create_app()) as restarted:
        restarted.post('/api/v1/login', json={'password':'sleep-edit-test-only'}).raise_for_status()
        s = restarted.get('/api/v1/day', params={'date':DAY}).json()['sleep']
        assert s['wake_at'] == at(8) and s['wake_source'] == 'manual'
        assert restarted.delete(URL).status_code == 200
        assert restarted.delete(URL).status_code == 200
    assert client.get('/api/v1/day', params={'date':DAY}).json()['sleep'] == before


def test_web_export_and_mcp_daily_weekly_read_the_same_saved_correction(setup):
    client, _ = setup
    edited = save(client, 8)
    exported = client.get('/api/v1/export', params={'date':DAY}).json()['sleep']
    assert exported == edited
    daily, weekly = mcp_reports.daily(DAY, include_locations=False), mcp_reports.weekly(DAY, include_locations=False)
    assert daily['sleep']['estimated_seconds'] == edited['estimated_seconds']
    assert daily['sleep']['wake_at'] == '2026-10-18T08:00:00+08:00'
    assert daily['sleep']['interruptions'][0]['start'] == '2026-10-18T06:00:00+08:00'
    assert weekly['days'][-1]['sleep'] == daily['sleep']
    assert weekly['sleep']['average_seconds'] == edited['estimated_seconds']


def test_late_phone_upload_updates_awake_time_without_overwriting_manual_wake(setup):
    client, device = setup
    save(client, 8)
    with db.connect() as c:
        for i, (t, kind) in enumerate([(7,'unlock'),(7.25,'lock')]):
            c.execute('INSERT INTO usage_events VALUES(?,?,?,?,?,?,?)', (device['device_id'], 'late-'+str(i), at(t), '', '', kind, ''))
    s = client.get('/api/v1/day', params={'date':DAY}).json()['sleep']
    assert s['wake_at'] == at(8) and s['last_phone_use_end'] == at(-.5)
    assert len(s['interruptions']) == 2 and s['awake_seconds'] == 1200


def test_wake_after_noon_includes_afternoon_phone_activity(setup):
    client, device = setup
    with db.connect() as c:
        for i, (t, kind) in enumerate([(13,'unlock'),(13.25,'lock')]):
            c.execute('INSERT INTO usage_events VALUES(?,?,?,?,?,?,?)', (device['device_id'], 'pm-'+str(i), at(t), '', '', kind, ''))
    s = save(client, 15)
    assert s['wake_at'] == at(15) and s['awake_seconds'] == 1200
    assert any(x['start'] == at(13) for x in s['interruptions'])


def test_unknown_bedtime_saves_wake_but_does_not_invent_sleep(setup):
    client, _ = setup
    with db.connect() as c:
        c.execute('DELETE FROM usage_events WHERE ts<?', (START,))
    s = save(client, 8)
    assert s['wake_at'] == at(8) and s['wake_source'] == 'manual'
    assert s['status'] == 'insufficient_data' and s['estimated_seconds'] is None


def test_pending_morning_can_be_manually_confirmed_without_phone_use(setup):
    client, _ = setup
    with db.connect() as c:
        c.execute('DELETE FROM usage_events WHERE ts>=?', (START,))
    s = save(client, 8)
    assert s['status'] == 'estimated' and s['estimated_seconds'] == 8.5*3600
    assert s['interruptions'] == []


def test_wake_edit_does_not_change_app_usage_records_or_other_dates(setup):
    client, device = setup
    before = client.get('/api/v1/day', params={'date':DAY}).json()
    save(client, 8)
    after = client.get('/api/v1/day', params={'date':DAY}).json()
    assert after['sessions'] == before['sessions'] and after['screen_seconds'] == before['screen_seconds']
    assert report_data.build_day_report('2026-10-17')['sleep']['wake_source'] == 'automatic'
    assert report_data.build_day_report(DAY, device['device_id'])['sleep']['wake_source'] == 'automatic'


@pytest.mark.parametrize('date,hour', [('2026-10-18', -1), ('2026-10-18',24), ('bad-date',8), ('2026-02-30',8), ('2099-10-18',8)])
def test_invalid_date_or_cross_date_wake_is_rejected_without_saving(setup,date,hour):
    client, _ = setup
    assert client.put('/api/v1/sleep/'+date+'/wake', json={'wake_at':at(hour)}).status_code == 422
    with db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM sleep_overrides').fetchone()[0] == 0


def test_future_and_before_bedtime_are_rejected(setup):
    client, _ = setup
    now = datetime.now(analytics.TZ)
    if now.hour < 23:
        future = now+timedelta(minutes=30)
        if future.date() == now.date():
            assert client.put('/api/v1/sleep/'+now.date().isoformat()+'/wake', json={'wake_at':future.timestamp()}).status_code == 422
    with db.connect() as c:
        c.execute('UPDATE usage_events SET ts=? WHERE kind=? AND ts<?', (at(3), 'lock', START))
    assert client.put(URL,json={'wake_at':at(2)}).status_code == 422


def test_only_owner_cookie_can_write_and_cross_origin_cannot_write(setup):
    client, device = setup
    assert client.put(URL, json={'wake_at':at(8)}, headers={'Origin':'https://unrelated.example'}).status_code == 403
    client.cookies.clear()
    assert client.put(URL, json={'wake_at':at(8)}).status_code == 401
    assert client.delete(URL).status_code == 401
    assert client.put(URL, json={'wake_at':at(8)}, headers={'Authorization':'Bearer '+device['token']}).status_code == 401
