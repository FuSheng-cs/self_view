import json
from server import analytics,behavior,db,phone_view
from tests.test_system import client,login
from tests.test_behavior import DATE,START,device,post,window


def mixed(client):
    phone,ph=device('android');pc,ch=device('windows');login(client)
    assert post(client,ph,sessions=[dict(id='phone',start=START+60,end=START+180,app='com.tencent.mm',label='微信')],
                # Leave the usage watermark absent so the surrounding blank
                # dates remain genuinely unknown in the weekly projection.
                status={'enabled':True,'permission_usage':True}).status_code==200
    assert post(client,ch,sessions=[dict(id='pc',start=START+60,end=START+180,app='code.exe',label='Private desktop app')],
                observations=[window()],status={'enabled':True,'permission_usage':False}).status_code==200
    with db.connect() as c:
        c.execute('INSERT INTO app_purposes VALUES(?,?,?)',('code.exe','development','Desktop custom rule'))
        c.execute('INSERT INTO activity_labels VALUES(?,?,?,?,?,?,?,?)',('desktop-note',DATE,START+60,START+180,'development','Desktop custom note',START,pc['device_id']))
    return phone,pc


def test_website_daily_and_download_are_phone_only_but_ai_retains_computer(client):
    phone,pc=mixed(client)
    for path in ['/api/v1/experience/day?date='+DATE,'/api/v1/export?scope=phone&date='+DATE]:
        response=client.get(path);assert response.status_code==200
        data=response.json();serialized=json.dumps(data)
        assert data['screen_seconds']==120 and data['summary_scope']=='android_only'
        assert {d['id'] for d in data['devices']}=={phone['device_id']}
        assert pc['device_id'] not in serialized and 'Private desktop app' not in serialized
        assert 'Desktop custom' not in serialized and 'computer' not in data
        assert set(data['experience']['metrics'])=={'phone_seconds'}
        assert data['phone']['categories'][0]['purpose']=='communication'
        assert 'learning' in data['phone']['category_options']
        assert [a['app'] for a in data['phone']['app_categories']]==['com.tencent.mm']
        assert all(e['platform']=='android' for e in data['behavior']['episodes'])
        assert not data['experience']['service']['needs_action']
    # An old/full report and AI export intentionally preserve the separate data.
    full=client.get('/api/v1/ai/export?date='+DATE).json()
    assert {d['platform'] for d in full['device_summaries']}=={'android','windows'}
    assert any(w['app']=='codex.exe' for w in full['machine_windows'])
    assert any(e['platform']=='windows' for e in full['episodes'])
    assert 'code.exe' in json.dumps(client.get('/api/v1/export?date='+DATE).json())


def test_phone_week_is_scoped_and_missing_dates_do_not_dilute_average(client):
    _,pc=mixed(client)
    result=client.get('/api/v1/experience/week?date='+DATE)
    assert result.status_code==200
    value=result.json()
    assert value['scope']=='android_only' and value['days_with_records']==1
    assert value['phone_seconds']==value['daily_average_seconds']==120
    assert any(d['phone_seconds'] is None for d in value['days'])
    assert pc['device_id'] not in result.text and 'development' not in result.text
    assert client.get('/api/v1/experience/week?date=2099-01-01').status_code==422
    assert client.get('/api/v1/experience/week?date=bad').status_code==422


def test_demo_uses_phone_projection_and_stays_without_exposing_desktop(client):
    value=client.get('/api/v1/demo?date='+DATE).json()
    assert 'computer' not in value and {d['platform'] for d in value['devices']}=={'android'}
    assert value['phone']['categories'] and value['phone']['common_places']
    assert all(s['device']=='phone' for s in value['stays'])


def test_category_durations_deduplicate_within_category_but_keep_cross_category_overlap():
    def row(a,b,app,label):return dict(start=a,end=b,app=app,label=label,platform='android',metric='foreground')
    sessions=[row(0,100,'com.tencent.mm','微信'),row(50,150,'com.tencent.mm','微信'),row(100,200,'com.tencent.weread','微信读书')]
    result={r['purpose']:r for r in phone_view.categories(sessions,{})}
    assert result['communication']['seconds']==150 and result['reading']['seconds']==100
    assert analytics.duration((r['start'],r['end']) for r in sessions)==200
    assert phone_view.categories(sessions,{'com.tencent.mm':{'purpose':'work'}})[0]['purpose']=='work'


def test_named_place_totals_union_overlapping_phones_and_do_not_assign_ambiguous_stays():
    data={'places':[{'id':'library','name':'图书馆'},{'id':'dorm','name':'宿舍'}],
          'stays':[dict(place_id='library',start=0,end=200,evidence=[dict(start=0,end=150,confidence='supported',place_ids=['library'])]),
                   dict(place_id='library',start=100,end=300,evidence=[dict(start=100,end=250,confidence='supported',place_ids=['library'])]),
                   dict(place_id=None,start=300,end=900,candidate_place_ids=['library','dorm'])]}
    rows={r['id']:r for r in phone_view.common_places(data)}
    assert rows['library']['seconds']==300 and rows['library']['confirmed_seconds']==250
    assert rows['library']['uncertain_seconds']==50 and rows['library']['visits']==1
    assert rows['dorm']['seconds'] is None and rows['dorm']['visits']==0


def test_games_and_daily_services_are_classified_without_manual_rules():
    assert behavior.purpose('com.tencent.tmgp.sgame',{},'王者荣耀')[0]=='games'
    assert behavior.purpose('com.eg.android.AlipayGphone',{},'支付宝')[0]=='daily'
    assert behavior.purpose('cn.xuexi.portal',{},'学习通课程')[0]=='learning'
    assert behavior.purpose('notion.app',{},'Notion')[0]=='learning'
    assert behavior.purpose('opaque.app',{},'陌生应用')[0]=='unknown'


def test_app_detail_rule_reclassifies_history_week_and_ai_without_changing_usage(client):
    d,h=device('android');login(client)
    app='cn.example.words';label='单词练习'
    for key,start in [('today',START+100),('previous',START-86400+100)]:
        assert post(client,h,sessions=[dict(id=key,start=start,end=start+120,app=app,label=label)]).status_code==200
    def read(date=DATE):
        response=client.get('/api/v1/experience/day?date='+date);assert response.status_code==200;return response.json()
    before=read();ai_before=behavior.document(DATE)
    assert before['phone']['app_categories'][0]['purpose']=='unknown'
    with db.connect() as c:
        facts=[dict(r) for r in c.execute('SELECT * FROM usage_sessions')]
    assert client.put('/api/v1/behavior/app-rules',json={'app':app,'label':label,'purpose':'learning'}).status_code==200
    from datetime import datetime,timedelta
    previous=(datetime.fromisoformat(DATE)-timedelta(days=1)).date().isoformat()
    for date in (DATE,previous):
        value=read(date);meta=value['phone']['app_categories'][0]
        assert (meta['purpose'],meta['source'],meta['automatic_purpose'])==('learning','user_rule','unknown')
        assert value['phone']['categories']==[dict(purpose='learning',label='学习',seconds=120,apps=[app])]
        assert value['screen_seconds']==120
    week=client.get('/api/v1/experience/week?date='+DATE).json()
    assert week['categories'][0]['purpose']=='learning' and week['categories'][0]['seconds']==240
    ai_after=behavior.document(DATE)
    assert ai_after['policy_revision']>ai_before['policy_revision']
    assert any(e['purpose']=='learning' and e['purpose_source']=='user_rule' for e in ai_after['episodes'])
    assert client.put('/api/v1/behavior/app-rules',json={'app':app,'purpose':'invalid-choice'}).status_code==422
    assert read()['phone']['app_categories'][0]['purpose']=='learning'
    assert client.delete('/api/v1/behavior/app-rules/'+app).status_code==200
    restored=read()
    assert restored['phone']['app_categories'][0]['purpose']=='unknown' and not restored['phone']['rules']
    assert all(e['purpose_source']!='user_rule' for e in behavior.document(DATE)['episodes'])
    with db.connect() as c:assert facts==[dict(r) for r in c.execute('SELECT * FROM usage_sessions')]
