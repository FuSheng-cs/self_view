"""Location evidence invariants; synthetic ground truth, no personal data."""
from copy import deepcopy
import random

import pytest

from server import analytics, dorm_limit, location_model

START, END = analytics.day_bounds('2026-10-20')
# Exact synthetic centers roughly thirty meters apart.
PLACES = [dict(id='dorm', name='宿舍', lat=36.18, lon=117.06, radius=30),
          dict(id='food', name='食堂', lat=36.18027, lon=117.06, radius=35)]


def point(t, place=0, accuracy=2):
    p=PLACES[place]
    return dict(ts=START+t, lat=p['lat'], lon=p['lon'], accuracy=accuracy)


def test_nearby_places_split_without_sixty_meter_gate():
    points=[point(0),point(300),point(600,1),point(900,1)]
    _,stays=analytics.derive_track(points,PLACES)
    assert [s['place_id'] for s in stays]==['dorm','food']
    assert all(s['confidence']=='supported' for s in stays)
    assert stays[0]['departure_window']==dict(earliest=START+300,latest=START+600)
    assert stays[1]['arrival_window']==dict(earliest=START+300,latest=START+600)
    assert sum(s['duration'] for s in stays)==600  # transition is not assigned to either place


def test_one_poor_point_only_downgrades_its_local_edges():
    points=[point(t,accuracy=10) for t in range(0,3601,300)]
    points[6]['accuracy']=100
    _,stays=analytics.derive_track(points,PLACES)
    assert len(stays)==1
    s=stays[0]
    assert s['duration']==3600 and s['confirmed_seconds']==3000 and s['uncertain_seconds']==600
    assert s['confidence']=='supported' and s['max_uncertainty']==100
    assert s['uncertainty']==10
    assert sum(e['end']-e['start'] for e in s['evidence'])==s['duration']


def test_all_inaccurate_points_remain_ambiguous_even_when_repeated():
    _,stays=analytics.derive_track([point(t,accuracy=100) for t in range(0,3601,300)],PLACES)
    assert stays and all(s['confirmed_seconds']==0 and s['confidence']=='approximate' for s in stays)
    assert all(set(s['candidate_place_ids'])=={'dorm','food'} for s in stays)


def test_nearest_building_jitter_does_not_split_one_ambiguous_dwell():
    points=[point(t,(i%2),100) for i,t in enumerate(range(0,3601,60))]
    _,stays=analytics.derive_track(points,PLACES)
    assert len(stays)==1 and stays[0]['duration']==3600
    assert stays[0]['place_id'] is None and stays[0]['confirmed_seconds']==0


def test_bridged_uncertainty_does_not_hide_a_later_confirmed_departure():
    points=[point(0,0,2),point(300,0,2),point(600,0,100),point(900,1,100),point(1200,1,2),point(1500,1,2)]
    _,stays=analytics.derive_track(points,PLACES)
    assert [s['place_id'] for s in stays]==['dorm','food']
    assert stays[0]['end']<=START+1200 and stays[1]['start']>=START+1200
    assert sum(s['confirmed_seconds'] for s in stays)==600


def test_single_accurate_excursion_does_not_become_a_false_food_visit():
    points=[point(t,accuracy=10) for t in range(0,3601,300)]
    points[6]=point(1800,1,2)
    _,stays=analytics.derive_track(points,PLACES)
    assert not any(s['place_id']=='food' and s['confirmed_seconds'] for s in stays)
    assert sum(s['confirmed_seconds'] for s in stays)<3600


def test_low_accuracy_overlap_is_not_confidently_assigned_from_nearest_alone():
    points=[{**point(t,accuracy=30),'lat':36.18013} for t in range(0,1201,300)]
    _,stays=analytics.derive_track(points,PLACES)
    assert sum(s['confirmed_seconds'] for s in stays)==0


def test_twenty_minute_gap_is_never_filled_into_a_stay():
    points=[point(0),point(300),point(1501),point(1801)]
    segments,stays=analytics.derive_track(points,PLACES)
    assert len(segments)==2 and len(stays)==2
    assert sum(s['duration'] for s in stays)==600
    assert analytics.track_quality(points,segments)['gaps'][0]['duration']==1201


def test_short_real_visit_is_retained_without_creating_single_point_stays():
    _,stays=analytics.derive_track([point(0),point(180)],PLACES)
    assert len(stays)==1 and stays[0]['short_visit'] and stays[0]['duration']==180
    assert analytics.derive_track([point(0)],PLACES)[1]==[]


def test_duplicate_callback_burst_is_not_independent_evidence():
    points=[point(t) for t in range(0,10)]
    segments,stays=analytics.derive_track(points,PLACES)
    assert sum(map(len,segments))==10  # raw route samples are preserved
    assert stays==[]


def test_order_and_duplicates_cannot_inflate_stay_duration():
    points=[point(t) for t in range(0,1801,300)]
    shuffled=points+deepcopy(points);random.Random(17).shuffle(shuffled)
    _,a=analytics.derive_track(points,PLACES)
    _,b=analytics.derive_track(shuffled,PLACES)
    assert sum(s['duration'] for s in a)==sum(s['duration'] for s in b)==1800
    assert sum(s['confirmed_seconds'] for s in a)==sum(s['confirmed_seconds'] for s in b)


def test_bounds_with_no_prior_or_following_witness_are_open():
    s=analytics.derive_track([point(0),point(300)],PLACES)[1][0]
    assert s['arrival_window']==dict(earliest=None,latest=START)
    assert s['departure_window']==dict(earliest=START+300,latest=None)


def test_place_overlap_warning_does_not_move_the_saved_centers():
    original=deepcopy(PLACES)
    warnings=location_model.place_diagnostics(PLACES)
    assert len(warnings)==1 and warnings[0]['distance_meters']<31
    assert PLACES==original
    assert not {'lat','lon'}&warnings[0].keys()


def test_quality_includes_leading_trailing_and_empty_day_unknown_time():
    points=[point(8*3600),point(9*3600)]
    seg,_=analytics.derive_track(points,PLACES)
    quality=analytics.track_quality(points,seg,start=START,end=END)
    assert len(quality['unobserved_intervals'])==3
    empty=analytics.track_quality([],[],start=START,end=END)
    assert empty['gaps']==[dict(start=START,end=END,duration=86400)]


def test_dorm_limit_uses_local_evidence_not_the_whole_stay_flag():
    points=[point(8*3600+t,accuracy=10) for t in range(0,3601,300)]
    points[6]['accuracy']=100
    segments,stays=analytics.derive_track(points,PLACES)
    s=dorm_limit.summarize('2026-10-20',START,END,[dict(x,device='phone') for x in stays],PLACES,{'phone'},
        tracks=[dict(device='phone',**analytics.track_quality(points,segments))],now=END)
    assert s['eligible_seconds']==3000 and s['uncertain_seconds']==600
    assert s['possible_upper_seconds']==3600 and s['unknown_seconds']==0


def test_unknown_daytime_prevents_a_false_all_day_pass():
    points=[point(21*3600),point(21*3600+300)]
    segments,stays=analytics.derive_track(points,PLACES)
    quality=analytics.track_quality(points,segments,start=START,end=END)
    s=dorm_limit.summarize('2026-10-20',START,END,[dict(x,device='phone') for x in stays],PLACES,{'phone'},
        tracks=[dict(device='phone',**quality)],now=END)
    assert s['eligible_seconds']==300 and s['unknown_seconds']>7200 and s['possibly_exceeded']


def test_two_devices_unknown_is_the_intersection_not_the_union():
    a=dict(device='phone',points=2,usable_points=2,gaps=[],unobserved_intervals=[dict(start=START+8*3600,end=START+10*3600)])
    b=dict(device='other',points=2,usable_points=2,gaps=[],unobserved_intervals=[])
    s=dorm_limit.summarize('2026-10-20',START,END,[],PLACES,{'phone','other'},tracks=[a,b],now=END)
    assert s['unknown_seconds']==0


def test_tiny_route_fragment_is_unknown_instead_of_assumed_away_from_dorm():
    points=[point(8*3600),point(8*3600+60)]
    segments,stays=analytics.derive_track(points,PLACES)
    quality=analytics.track_quality(points,segments,start=START,end=START+9*3600)
    s=dorm_limit.summarize('2026-10-20',START,END,[dict(x,device='phone') for x in stays],PLACES,{'phone'},
        tracks=[dict(device='phone',**quality)],now=START+9*3600)
    assert s['eligible_seconds']==0 and s['unknown_seconds']==3600
    assert s['unclassified_seconds']==60 and s['unobserved_seconds']==3540


@pytest.mark.parametrize('accuracy',[2,10,30,100])
def test_derived_evidence_is_bounded_nonoverlapping_and_conservative(accuracy):
    points=[point(t,(t//1200)%2,accuracy) for t in range(0,4801,60)]
    _,stays=analytics.derive_track(points,PLACES)
    previous=START
    for s in stays:
        assert START<=s['start']<s['end']<=START+4800
        assert s['start']>=previous;previous=s['end']
        assert 0<=s['confirmed_seconds']<=s['duration']
        assert abs(s['confirmed_seconds']+s['uncertain_seconds']-s['duration'])<.01
        assert all(s['start']<=e['start']<e['end']<=s['end'] for e in s['evidence'])


def test_inputs_are_not_modified_and_day_mcp_share_bounded_safe_evidence(tmp_path,monkeypatch):
    from server import db, mcp_reports, report_data
    monkeypatch.setenv('SELFVIEW_DB',str(tmp_path/'location-integration.db'));db.initialize()
    ph=db.create_device('Test phone','android')
    points=[point(8*3600),point(8*3600+300),point(8*3600+600,1),point(8*3600+900,1)]
    original=deepcopy(points);analytics.derive_track(points,PLACES);assert points==original
    with db.connect() as c:
        for p in PLACES:
            c.execute('INSERT INTO places(id,name,lat,lon,radius) VALUES(?,?,?,?,?)',(p['id'],p['name'],p['lat'],p['lon'],p['radius']))
        for i,p in enumerate(points):
            c.execute('INSERT INTO positions VALUES(?,?,?,?,?,?,?,?)',(ph['device_id'],str(i),p['ts'],p['lat'],p['lon'],p['accuracy'],None,'test'))
    site=report_data.build_day_report('2026-10-20')
    daily=mcp_reports.daily('2026-10-20')
    assert site['location_algorithm']==daily['data_quality']['location_algorithm']==location_model.VERSION
    assert site['schema_version']==3 and len(site['place_diagnostics'])==1
    assert daily['locations']['visits'][0]['departure_window']['latest']=='2026-10-20T08:10:00+08:00'
    assert daily['locations']['visits'][1]['short_visit'] is True
    assert daily['dorm_limit']['eligible_seconds']==site['dorm_limit']['eligible_seconds']==300
    assert daily['dorm_limit']['unknown_seconds']>0
    week=mcp_reports.weekly('2026-10-20')
    assert sum(p['confirmed_seconds'] for p in week['locations'])==600
    assert sum(p['approximate_seconds'] for p in week['locations'])==0
    def safe(value):
        if isinstance(value,dict):
            assert not {'lat','lon','latitude','longitude'}&value.keys()
            for v in value.values():safe(v)
        elif isinstance(value,list):
            for v in value:safe(v)
    safe(daily)
    omitted=mcp_reports.daily('2026-10-20',include_locations=False)
    assert 'locations' not in omitted and 'place_names' not in omitted['dorm_limit']
