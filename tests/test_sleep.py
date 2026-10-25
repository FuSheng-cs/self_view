import json
from datetime import date as Date

import pytest

from server import analytics, db, mcp_reports, report_data, sleep

DAY = '2026-10-18'
START, _ = analytics.day_bounds(DAY)


def at(hour):
    return START + hour * 3600


def event(hour, kind):
    return dict(ts=at(hour), kind=kind, app='reader', label='Reader', instance='one')


def phone(events, sessions=None, status=None):
    status = {'usage_collected_until': at(13), **(status or {})}
    return {'events': events, 'sessions': sessions if sessions is not None else analytics.reconstruct(events, at(-6), at(12), status['usage_collected_until']), 'status': status}


def estimate(events, **kw):
    return sleep.estimate_day(DAY, [phone(events)], now=at(13), **kw)


def test_overnight_interval_uses_last_end_not_last_app_open():
    result = estimate([event(-1, 'resume'), event(-1/3, 'pause'), event(7+1/6, 'resume')])
    assert result['status'] == 'estimated'
    assert result['last_phone_use_end'] == at(-1/3)  # 23:40
    assert result['first_phone_use_start'] == at(7+1/6)  # 07:10
    assert result['estimated_seconds'] == 7.5 * 3600


def test_unlock_lock_captures_use_without_foreground_app_and_ignores_notification():
    result = estimate([event(-1, 'unlock'), event(-.5, 'screen_off'), event(5, 'screen_on'), event(7, 'unlock')])
    assert result['last_phone_use_end'] == at(-.5)
    assert result['first_phone_use_start'] == at(7)
    assert result['estimated_seconds'] == 7.5 * 3600


def test_post_midnight_use_and_night_interruption_reset_the_last_use():
    result = estimate([event(-1, 'unlock'), event(-.5, 'lock'), event(2, 'unlock'), event(2.25, 'lock'), event(7, 'unlock')])
    assert result['last_phone_use_end'] == at(2.25)
    assert result['estimated_seconds'] == 4.75 * 3600


def test_notification_foreground_activity_behind_lock_does_not_change_bedtime():
    result = estimate([event(-1, 'unlock'), event(-.5, 'lock'), event(5, 'screen_on'),
                       event(5, 'resume'), event(5.1, 'pause'), event(7, 'unlock')])
    assert result['last_phone_use_end'] == at(-.5)
    assert result['first_phone_use_start'] == at(7)


def test_first_morning_use_wins_even_when_phone_is_used_later():
    result = estimate([event(-1, 'resume'), event(-.5, 'pause'), event(5, 'resume'), event(5.1, 'pause'), event(9, 'resume')])
    assert result['first_phone_use_start'] == at(5)


@pytest.mark.parametrize('morning,expected', [(4, 'estimated'), (12, 'insufficient_data')])
def test_morning_window_boundaries(morning, expected):
    result = estimate([event(-1, 'resume'), event(-.5, 'pause'), event(morning, 'resume')])
    assert result['status'] == expected


def test_no_morning_record_waits_without_counting_elapsed_time():
    rows = [phone([event(-1, 'resume'), event(-.5, 'pause')])]
    early = sleep.estimate_day(DAY, rows, now=at(8))
    late = sleep.estimate_day(DAY, rows, now=at(13))
    assert early['status'] == 'pending' and early['estimated_seconds'] is None
    assert late['status'] == 'insufficient_data' and late['estimated_seconds'] is None


def test_missing_previous_night_cannot_be_treated_as_midnight_bedtime():
    result = estimate([event(7, 'resume')])
    assert result['status'] == 'insufficient_data'
    assert result['estimated_seconds'] is None and result['last_phone_use_end'] is None


def test_open_night_activity_cannot_be_mistaken_for_sleep():
    result = estimate([event(-1, 'unlock'), event(7, 'resume')])
    assert result['status'] == 'insufficient_data' and result['estimated_seconds'] is None


@pytest.mark.parametrize('bed,wake', [(3.5, 4.5), (-5.5, 11)])
def test_unusually_short_or_long_intervals_are_explicitly_flagged(bed, wake):
    result = estimate([event(bed-.2, 'resume'), event(bed, 'pause'), event(wake, 'resume')])
    assert result['status'] == 'estimated' and result['warnings']
    assert result['estimated_seconds'] == (wake-bed) * 3600


def test_another_phone_use_is_included_and_duplicate_samples_do_not_change_result():
    a = phone([event(-1, 'resume'), event(-.5, 'pause'), event(8, 'resume')])
    b = phone([event(1, 'resume'), event(1.25, 'pause'), event(7, 'resume')])
    result = sleep.estimate_day(DAY, [a, b, b], now=at(13))
    assert result['last_phone_use_end'] == at(1.25)
    assert result['first_phone_use_start'] == at(7)


def test_delayed_upload_does_not_use_events_beyond_confirmed_collection():
    p = phone([event(-1, 'resume'), event(-.5, 'pause'), event(7, 'resume')], status={'usage_collected_until': at(3)})
    assert sleep.estimate_day(DAY, [p], now=at(8))['status'] == 'pending'


def test_a_stale_other_phone_cannot_turn_its_collection_watermark_into_bedtime():
    stale = phone([event(-1, 'resume'), event(-.5, 'pause'), event(3, 'resume')], status={'usage_collected_until': at(3.1)})
    morning = phone([event(7, 'resume')])
    result = sleep.estimate_day(DAY, [stale, morning], now=at(13))
    assert result['status'] == 'insufficient_data' and result['estimated_seconds'] is None


def test_imported_phone_sessions_can_supply_the_boundaries_without_heartbeat():
    spans = [dict(start=at(-1), end=at(-.5), metric='foreground'), dict(start=at(7), end=at(7.1), metric='foreground')]
    p = dict(events=[], sessions=spans, status={})
    assert sleep.estimate_day(DAY, [p], now=at(13))['estimated_seconds'] == 7.5 * 3600


def test_daily_and_weekly_share_sleep_without_computer_or_missing_day_zeroes(tmp_path, monkeypatch):
    monkeypatch.setenv('SELFVIEW_DB', str(tmp_path/'sleep.db'))
    monkeypatch.setattr(mcp_reports, 'today', lambda: Date(2026, 10, 18))
    db.initialize()
    ph, pc = db.create_device('phone', 'android'), db.create_device('computer', 'windows')
    with db.connect() as c:
        c.execute('UPDATE devices SET status=? WHERE id=?', (json.dumps({'usage_collected_until': at(13)}), ph['device_id']))
        for i, e in enumerate([event(-1, 'resume'), event(-.5, 'pause'), event(7, 'resume'), event(8, 'pause')]):
            c.execute('INSERT INTO usage_events VALUES(?,?,?,?,?,?,?)', (ph['device_id'], str(i), e['ts'], e['app'], e['label'], e['kind'], e['instance']))
        c.execute('INSERT INTO usage_sessions VALUES(?,?,?,?,?,?,?)', (pc['device_id'], 'pc', at(-5), at(12), 'codex', 'Codex', 'foreground'))
    site = report_data.build_day_report(DAY)
    daily, weekly = mcp_reports.daily(DAY, include_locations=False), mcp_reports.weekly(DAY, include_locations=False)
    assert site['sleep']['estimated_seconds'] == daily['sleep']['estimated_seconds'] == 7.5 * 3600
    assert daily['sleep']['last_phone_use_end'].startswith('2026-10-17T23:30:00+08:00')
    assert daily['computer']['excluded_from_phone_total'] is True
    assert weekly['sleep']['estimated_nights'] == 1
    assert weekly['sleep']['average_seconds'] == 7.5 * 3600
    assert weekly['days'][-1]['sleep'] == daily['sleep']
    assert len(weekly['sleep']['missing_dates']) == 6
    pc_only = report_data.build_day_report(DAY, pc['device_id'])
    assert pc_only['sleep']['status'] == 'insufficient_data'


def test_week_with_no_phone_has_no_sleep_average(tmp_path, monkeypatch):
    monkeypatch.setenv('SELFVIEW_DB', str(tmp_path/'empty.db'))
    monkeypatch.setattr(mcp_reports, 'today', lambda: Date(2026, 10, 18))
    db.initialize()
    week = mcp_reports.weekly(DAY, include_locations=False)
    assert week['sleep']['estimated_nights'] == 0 and week['sleep']['average_seconds'] is None
