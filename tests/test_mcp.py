import base64
from datetime import date as Date
import hashlib
import json
import re
import secrets
import time
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
import pytest

from server import db, mcp_reports
from server.app import create_app, failures

BASE = "https://selfview.tiantaishiju.top"
RESOURCE = BASE + "/mcp"
CALLBACK = "https://chatgpt.com/connector/oauth/test-callback-123456"
PASSWORD = "mcp-unit-test-only-password"
HEADERS = {"Accept":"application/json, text/event-stream", "MCP-Protocol-Version":"2025-11-25"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("SELFVIEW_DB", str(tmp_path / "mcp-test.db"))
    failures.clear()
    db.set_password(PASSWORD)
    monkeypatch.setattr(mcp_reports, "today", lambda: Date(2026,10,17))
    with TestClient(create_app(), base_url=BASE) as c:
        yield c


def login(c):
    r=c.post('/api/v1/login',json={'password':PASSWORD});assert r.status_code==200


def begin(c, *, challenge=None, redirect=CALLBACK):
    verifier=secrets.token_urlsafe(48)
    challenge=challenge or base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    registration=c.post('/register',json={'client_name':'ChatGPT Test','redirect_uris':[redirect],
        'token_endpoint_auth_method':'none','grant_types':['authorization_code','refresh_token'],
        'response_types':['code'],'scope':'selfview.read'})
    assert registration.status_code==201, registration.text
    info=registration.json()
    r=c.get('/authorize',params={'client_id':info['client_id'],'redirect_uri':redirect,'response_type':'code',
        'scope':'selfview.read','code_challenge':challenge,'code_challenge_method':'S256','resource':RESOURCE,'state':'unit-test-state'},follow_redirects=False)
    assert r.status_code==302,r.text
    page=c.get(r.headers['location']);assert page.status_code==200,page.text
    request_id=re.search(r'name="request" value="([^"]+)"',page.text)[1]
    csrf=re.search(r'name="csrf" value="([^"]+)"',page.text)[1]
    return info,verifier,request_id,csrf


def authorize(c):
    info,verifier,request_id,csrf=begin(c)
    r=c.post('/oauth/consent',data={'request':request_id,'csrf':csrf,'decision':'allow','password':PASSWORD},follow_redirects=False)
    assert r.status_code==303,r.text
    values=parse_qs(urlparse(r.headers['location']).query)
    assert values['state']==['unit-test-state'] and values['iss']==[BASE]
    data={'client_id':info['client_id'],'grant_type':'authorization_code','code':values['code'][0],
          'redirect_uri':CALLBACK,'code_verifier':verifier,'resource':RESOURCE}
    r=c.post('/token',data=data);assert r.status_code==200,r.text
    return info,data,r.json()


def rpc(c,token,method,params=None):
    return c.post('/mcp',headers={**HEADERS,'Authorization':'Bearer '+token},
                  json={'jsonrpc':'2.0','id':1,'method':method,**({'params':params} if params is not None else {})})


def test_mcp_discovery_requires_independent_oauth_not_website_cookie(client):
    r=client.post('/mcp',headers=HEADERS,json={'jsonrpc':'2.0','id':1,'method':'tools/list'})
    assert r.status_code==401 and 'resource_metadata=' in r.headers['www-authenticate']
    meta=client.get('/.well-known/oauth-protected-resource/mcp').json()
    assert meta['resource']==RESOURCE and meta['authorization_servers']==[BASE]
    auth=client.get('/.well-known/oauth-authorization-server').json()
    assert auth['issuer']==BASE
    assert auth['token_endpoint_auth_methods_supported']==['none'] and auth['code_challenge_methods_supported']==['S256']
    login(client)
    assert client.post('/mcp',headers=HEADERS,json={'jsonrpc':'2.0','id':1,'method':'tools/list'}).status_code==401
    assert client.get('/api/v1/mcp/connections').json()==[]


def test_oauth_consent_pkce_code_replay_and_read_only_tools(client):
    info,data,tokens=authorize(client)
    assert tokens['scope']=='selfview.read' and tokens.get('refresh_token')
    assert client.post('/token',data=data).status_code==400
    r=rpc(client,tokens['access_token'],'initialize',{'protocolVersion':'2025-11-25','capabilities':{},'clientInfo':{'name':'unit','version':'1'}})
    assert r.status_code==200,r.text
    r=rpc(client,tokens['access_token'],'tools/list');assert r.status_code==200,r.text
    tools=r.json()['result']['tools']
    assert {t['name'] for t in tools}=={'get_daily_summary','get_weekly_summary','get_sync_status','search','fetch'}
    assert all(t['annotations']['readOnlyHint'] and not t['annotations']['destructiveHint'] for t in tools)
    report=rpc(client,tokens['access_token'],'tools/call',{'name':'get_daily_summary','arguments':{'date':'2026-10-16'}})
    assert report.status_code==200,report.text
    result=report.json()['result'];assert not result.get('isError'),result
    assert '2026-10-16' in json.dumps(result) and 'raw_coordinates_included' in json.dumps(result)
    assert client.get('/api/v1/day?date=2026-10-16',headers={'Authorization':'Bearer '+tokens['access_token']}).status_code==401
    # None of the raw tokens/code are stored in the database payloads.
    with db.connect() as c:
        saved=''.join(r[0] for r in c.execute('SELECT payload FROM mcp_tokens'))
        assert tokens['access_token'] not in saved and tokens['refresh_token'] not in saved


def test_wrong_pkce_and_wrong_resource_do_not_consume_code(client):
    info,verifier,request_id,csrf=begin(client)
    r=client.post('/oauth/consent',data={'request':request_id,'csrf':csrf,'decision':'allow','password':PASSWORD},follow_redirects=False)
    code=parse_qs(urlparse(r.headers['location']).query)['code'][0]
    data={'client_id':info['client_id'],'grant_type':'authorization_code','code':code,
          'redirect_uri':CALLBACK,'code_verifier':verifier,'resource':RESOURCE}
    assert client.post('/token',data={**data,'code_verifier':'incorrect'}).status_code==400
    assert client.post('/token',data={**data,'resource':BASE+'/different'}).status_code==400
    assert client.post('/token',data=data).status_code==200


def test_consent_needs_owner_and_csrf_and_deny_does_not_grant(client):
    info,verifier,request_id,csrf=begin(client)
    form={'request':request_id,'csrf':csrf,'decision':'allow','password':PASSWORD}
    assert client.post('/oauth/consent',data={**form,'csrf':'bad'}).status_code==403
    assert client.post('/oauth/consent',data={**form,'password':'wrong'}).status_code==401
    r=client.post('/oauth/consent',data={**form,'decision':'deny'},follow_redirects=False)
    assert 'error=access_denied' in r.headers['location']
    with db.connect() as c:assert c.execute('SELECT COUNT(*) FROM mcp_grants').fetchone()[0]==0


def test_html_consent_preserves_browser_origin_without_leaking_request_queries(client):
    _,_,request_id,csrf=begin(client)
    page=client.get('/oauth/consent',params={'request':request_id})
    assert page.headers['referrer-policy']=='strict-origin'
    wrong=client.post('/oauth/consent',headers={'Origin':BASE},data={'request':request_id,'csrf':csrf,'decision':'allow','password':'wrong'})
    assert wrong.status_code==401 and wrong.headers['referrer-policy']=='strict-origin'
    denied=client.post('/oauth/consent',headers={'Origin':'null'},data={'request':request_id,'csrf':csrf,'decision':'allow','password':PASSWORD})
    assert denied.status_code==403
    accepted=client.post('/oauth/consent',headers={'Origin':BASE},data={'request':request_id,'csrf':csrf,'decision':'allow','password':PASSWORD},follow_redirects=False)
    assert accepted.status_code==303 and accepted.headers['referrer-policy']=='no-referrer'


def test_refresh_rotation_revocation_and_owner_password_reset(client):
    info,data,tokens=authorize(client)
    refresh={'client_id':info['client_id'],'grant_type':'refresh_token','refresh_token':tokens['refresh_token'],'resource':RESOURCE}
    r=client.post('/token',data=refresh);assert r.status_code==200,r.text
    renewed=r.json()
    assert renewed['refresh_token']!=tokens['refresh_token']
    assert client.post('/token',data=refresh).status_code==400
    assert rpc(client,tokens['access_token'],'tools/list').status_code==401
    assert rpc(client,renewed['access_token'],'tools/list').status_code==200
    login(client);grants=client.get('/api/v1/mcp/connections').json();assert len(grants)==1
    assert client.delete('/api/v1/mcp/connections/'+grants[0]['id']).status_code==200
    assert rpc(client,renewed['access_token'],'tools/list').status_code==401
    _,_,again=authorize(client)
    db.set_password('another-test-password')
    assert rpc(client,again['access_token'],'tools/list').status_code==401


def test_registration_cannot_redirect_or_request_write_scopes(client):
    for uri in ['https://evil.example/callback','https://chatgpt.com.evil.example/connector/oauth/abcdefghi',
                'http://127.0.0.1:8000/callback','https://chatgpt.com/connector/oauth/abcdefghi?to=evil']:
        r=client.post('/register',json={'redirect_uris':[uri],'token_endpoint_auth_method':'none'})
        assert r.status_code==400
    assert client.post('/register',json={'redirect_uris':[CALLBACK],'token_endpoint_auth_method':'none','scope':'selfview.write'}).status_code==400


def test_daily_weekly_match_site_and_do_not_export_coordinates(client):
    device=db.create_device('phone','android');pc=db.create_device('pc','windows')
    start,_=mcp_reports.analytics.day_bounds('2026-10-12')
    with db.connect() as c:
        for identity,app,lo,hi,metric in [(device['device_id'],'reader',100,700,'foreground'),(pc['device_id'],'codex',0,28800,'foreground'),(pc['device_id'],'__active__',200,500,'active')]:
            c.execute('INSERT INTO usage_sessions VALUES(?,?,?,?,?,?,?)',(identity,app,start+lo,start+hi,app,app,metric))
        c.execute("INSERT INTO places(id,name,lat,lon,radius) VALUES('library','图书馆',36.18,117.06,50)")
        for i in range(3):
            c.execute('INSERT INTO positions VALUES(?,?,?,?,?,?,?,?)',(device['device_id'],str(i),start+i*600,36.18,117.06,10,None,'test'))
    daily=mcp_reports.daily('2026-10-12')
    assert daily['phone']['screen_seconds']==600 and daily['computer']['foreground_seconds']==28800
    assert daily['computer']['active_seconds']==300 and daily['locations']['visits'][0]['place']=='图书馆'
    assert daily['locations']['estimated_stay_seconds']==1200
    encoded=json.dumps(daily)
    assert '36.18' not in encoded and '117.06' not in encoded
    assert 'token' not in encoded
    week=mcp_reports.weekly('2026-10-17')
    assert week['week_start']=='2026-10-12' and week['week_end']=='2026-10-18'
    assert week['data_through']=='2026-10-17' and len(week['days'])==6
    assert week['phone']['screen_seconds']==600 and week['phone']['average_per_day_with_records_seconds']==600
    assert week['days_with_phone_records']==1 and len(week['missing_phone_record_dates'])==5
    assert mcp_reports.daily('2026-10-12',include_locations=False).get('locations') is None
    login(client)
    site=client.get('/api/v1/day?date=2026-10-12').json()
    assert site['screen_seconds']==daily['phone']['screen_seconds']


def test_mcp_input_limits_and_fetch_are_bounded(client):
    assert mcp_reports.weekly('2026-10-17')['phone']['average_per_day_with_records_seconds'] is None
    _,_,tokens=authorize(client)
    for method,args in [('get_daily_summary',{'date':'2026-10-18'}),('get_weekly_summary',{'top_apps':1000}),
                        ('fetch',{'id':'https://evil.example/private'}),('fetch',{'id':'../../data/selfview.db'})]:
        r=rpc(client,tokens['access_token'],'tools/call',{'name':method,'arguments':args})
        assert r.status_code==200 and r.json()['result'].get('isError'),r.text
    r=rpc(client,tokens['access_token'],'tools/call',{'name':'search','arguments':{'query':'上周'}})
    assert not r.json()['result'].get('isError')


def test_consent_and_refresh_survive_new_testclient_lifespan(client):
    _,_,tokens=authorize(client)
    with TestClient(create_app(),base_url=BASE) as restarted:
        assert rpc(restarted,tokens['access_token'],'tools/list').status_code==200


def test_code_redemption_is_atomic_even_when_requests_race(client):
    from concurrent.futures import ThreadPoolExecutor
    info,verifier,request_id,csrf=begin(client)
    r=client.post('/oauth/consent',data={'request':request_id,'csrf':csrf,'decision':'allow','password':PASSWORD},follow_redirects=False)
    data={'client_id':info['client_id'],'grant_type':'authorization_code',
          'code':parse_qs(urlparse(r.headers['location']).query)['code'][0],
          'redirect_uri':CALLBACK,'code_verifier':verifier,'resource':RESOURCE}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:client.post('/token',data=data).status_code,range(2)))
    assert sorted(results)==[200,400]
    with db.connect() as c:assert c.execute('SELECT COUNT(*) FROM mcp_tokens').fetchone()[0]==2


def test_expiry_and_wrong_origin_cannot_authorize_or_read(client):
    _,_,tokens=authorize(client)
    result=rpc(client,tokens['access_token'],'tools/list');assert result.status_code==200
    assert client.post('/mcp',headers={**HEADERS,'Origin':'https://evil.example','Authorization':'Bearer '+tokens['access_token']},
                       json={'jsonrpc':'2.0','id':1,'method':'tools/list'}).status_code in (403,421)
    with db.connect() as c:c.execute("UPDATE mcp_tokens SET expires=0 WHERE kind='access'")
    assert rpc(client,tokens['access_token'],'tools/list').status_code==401
    info,verifier,request_id,csrf=begin(client)
    form={'request':request_id,'csrf':csrf,'decision':'allow','password':PASSWORD}
    assert client.post('/oauth/consent',headers={'Origin':'https://evil.example'},data=form).status_code==403
    with db.connect() as c:c.execute('UPDATE mcp_requests SET expires=0')
    assert client.post('/oauth/consent',data=form).status_code==400


def test_weekly_merges_the_full_app_list_not_only_daily_top_n(client):
    d=db.create_device('phone','android')
    monday,_=mcp_reports.analytics.day_bounds('2026-10-12')
    with db.connect() as c:
        # B is runner-up on both days but wins the week.
        for identity,offset,app,duration in [('a',0,'a',1000),('b',1100,'b',900),('c',86400,'c',1000),('d',87500,'b',900)]:
            c.execute('INSERT INTO usage_sessions VALUES(?,?,?,?,?,?,?)',
                      (d['device_id'],identity,monday+offset,monday+offset+duration,app,app,'foreground'))
    report=mcp_reports.weekly('2026-10-17',top_apps=1)
    assert report['phone']['apps'][0]['app']=='b' and report['phone']['apps'][0]['seconds']==1800


def test_official_sdk_client_negotiates_and_calls_new_protocol(client):
    import asyncio
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client
    _,_,tokens=authorize(client)
    async def run():
        application=create_app();requests=[]
        async def record(request):
            if request.method=='POST':
                raw=await request.aread()
                requests.append(json.loads(raw).get('method'))
        async with application.router.lifespan_context(application):
            async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=application),
                headers={'Authorization':'Bearer '+tokens['access_token']},event_hooks={'request':[record]},trust_env=False) as http:
                async with Client(streamable_http_client(RESOURCE,http_client=http)) as sdk:
                    listed=await sdk.list_tools()
                    assert len(listed.tools)==5
                    report=await sdk.call_tool('get_weekly_summary',{'date_in_week':'2026-10-17'})
                    assert not report.is_error and report.structured_content['week_start']=='2026-10-12'
        assert 'server/discover' in requests
    asyncio.run(run())
