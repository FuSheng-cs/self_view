"""Isolation is verified with independent processes, like the actual deployment."""
import base64
from datetime import datetime,timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import time
from urllib.parse import parse_qs,urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from server import analytics,db
from server.app import create_app,failures

ROOT=Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]


@pytest.fixture
def spaces(tmp_path):
    owner_port,partner_port,port=free_port(),free_port(),free_port()
    base=f'http://127.0.0.1:{port}'
    processes=[];logs=[]
    try:
        for name,selected,prefix in [('owner',owner_port,''),('partner',partner_port,'/s/partner'),('gateway',port,'')]:
            env=dict(os.environ,SELFVIEW_DB=str(tmp_path/name/'selfview.db'),SELFVIEW_URL=base+prefix,
                     TEST_PORT=str(selected),TEST_PASSWORD=name+'-temporary-test-password',
                     TEST_REQUIRE_CHANGE='1' if name=='partner' else '0',TEST_GATEWAY='1' if name=='gateway' else '0',
                     TEST_OWNER_PORT=str(owner_port),TEST_PARTNER_PORT=str(partner_port))
            env.pop('SELFVIEW_AI_DIR',None)
            log=open(tmp_path/f'{name}.log','w',encoding='utf-8');logs.append(log)
            processes.append(subprocess.Popen([sys.executable,str(ROOT/'tests/space_fixture.py')],cwd=ROOT,env=env,stdout=log,stderr=log))
        with httpx.Client(base_url=base,trust_env=False,timeout=25,follow_redirects=False) as client:
            deadline=time.monotonic()+30
            while True:
                if any(p.poll() is not None for p in processes):pytest.fail('isolated service exited before verification')
                try:
                    if client.get('/healthz').status_code==200 and client.get('/s/partner/healthz').status_code==200:break
                except httpx.HTTPError:pass
                if time.monotonic()>deadline:pytest.fail('isolated services did not become ready')
                time.sleep(.1)
            yield client,tmp_path
    finally:
        for p in processes:
            if p.poll() is None:p.terminate()
        for p in processes:
            try:p.wait(timeout=6)
            except subprocess.TimeoutExpired:p.kill();p.wait(timeout=6)
        for log in logs:log.close()


def test_partner_path_cookie_origin_and_bootstrap(tmp_path,monkeypatch):
    monkeypatch.setenv('SELFVIEW_DB',str(tmp_path/'partner.db'))
    monkeypatch.setenv('SELFVIEW_URL','https://selfview.test/s/partner')
    db.set_password('partner-unit-test-password');failures.clear()
    with TestClient(create_app(),base_url='https://selfview.test') as c:
        page=c.get('/s/partner/');assert page.status_code==200
        assert 'src="/s/partner/assets/space.js' in page.text
        config=json.loads(re.search(r'<script id="space-config"[^>]*>(.*?)</script>',page.text)[1])
        assert config['id']=='partner' and config['base_url']=='https://selfview.test/s/partner'
        response=c.post('/s/partner/api/v1/login',json={'password':'partner-unit-test-password'},headers={'Origin':'https://selfview.test'})
        assert response.status_code==200
        cookie=response.headers['set-cookie'];assert 'selfview_session_partner=' in cookie and 'Path=/s/partner/' in cookie
        assert c.get('/s/partner/api/v1/me').status_code==200
        assert c.get('/s/partner/api/v1/map-config').json()['service_host']=='/s/partner/_AMapService'
        assert c.get('/s/partner/map-frame').headers['x-frame-options']=='SAMEORIGIN'
        assert c.post('/s/partner/api/v1/logout',headers={'Origin':'https://evil.test'}).status_code==403
        assert c.get('/s/partner/mcp-info').text.count('https://selfview.test/s/partner/mcp')==1


def test_first_login_requires_change_and_escaping_names(tmp_path,monkeypatch):
    monkeypatch.setenv('SELFVIEW_DB',str(tmp_path/'partner.db'));monkeypatch.setenv('SELFVIEW_URL','https://selfview.test/s/partner')
    db.set_password('partner-unit-test-password');failures.clear()
    with db.connect() as c:c.execute("INSERT INTO settings VALUES('password_change_required','1')")
    with TestClient(create_app(),base_url='https://selfview.test') as c:
        response=c.post('/s/partner/api/v1/login',json={'password':'partner-unit-test-password'})
        assert response.json()['password_change_required'] is True
        assert c.get('/s/partner/api/v1/devices').status_code==403
        assert c.put('/s/partner/api/v1/password',json={'current_password':'wrong','new_password':'new-test-password'}).status_code==401
        response=c.put('/s/partner/api/v1/password',json={'current_password':'partner-unit-test-password','new_password':'new-test-password'})
        assert response.status_code==200 and response.json()['password_change_required'] is False
        assert c.get('/s/partner/api/v1/devices').status_code==200
        assert c.post('/s/partner/api/v1/login',json={'password':'partner-unit-test-password'}).status_code==401
        assert c.put('/s/partner/api/v1/space/name',json={'name':'</script><script>x</script>'}).status_code==200
        page=c.get('/s/partner/').text
        assert '\\u003c/script>' in page and '<script>x</script>' not in page


def test_separate_processes_reject_cross_space_credentials_and_preserve_data(spaces):
    c,folder=spaces;prefix='/s/partner'
    assert c.get(prefix+'/assets/space.js').status_code==200
    assert c.get(prefix+'/assets/vendor/leaflet.css').status_code==200
    assert c.post('/api/v1/login',json={'password':'owner-temporary-test-password'}).status_code==200
    owner_session=c.cookies.get('selfview_session')
    assert c.post(prefix+'/api/v1/login',json={'password':'owner-temporary-test-password'}).status_code==401
    assert c.post(prefix+'/api/v1/login',json={'password':'partner-temporary-test-password'}).status_code==200
    assert c.put(prefix+'/api/v1/password',json={'current_password':'partner-temporary-test-password','new_password':'partner-new-test-password'}).status_code==200
    assert c.get('/api/v1/me').status_code==200 # owner stays signed in in the same cookie jar
    assert c.get(prefix+'/api/v1/me').json()['space']['id']=='partner'
    foreign=httpx.get(str(c.base_url)+prefix+'/api/v1/devices',headers={'Cookie':'selfview_session_partner='+owner_session},trust_env=False)
    assert foreign.status_code==401
    date=(datetime.now(analytics.TZ).date()-timedelta(days=1)).isoformat();start,_=analytics.day_bounds(date)
    tokens={};identities={}
    for path,marker in [('', 'owner-marker'),(prefix,'partner-marker')]:
        code=c.post(path+'/api/v1/pairing',json={'name':marker,'platform':'android'}).json()['code']
        enrolled=c.post(path+'/api/v1/enroll',json={'code':code,'expected_platform':'android'}).json()
        tokens[path]=enrolled['token'];identities[path]=enrolled['device_id']
        body={'id':'same-batch-id','sessions':[{'id':'same-row-id','start':start+3600,'end':start+4200,'app':marker}],
              'status':{'usage_collected_until':start+4200}}
        response=c.post(path+'/ingest/v1/batch',json=body,headers={'Authorization':'Bearer '+tokens[path]})
        assert response.status_code==200
        c.post(path+'/api/v1/places',json={'name':marker,'lat':36,'lon':117,'radius':40})
        c.put(path+'/api/v1/behavior/app-rules',json={'app':marker,'purpose':'reading'})
    for path,other,marker in [('',prefix,'owner-marker'),(prefix,'','partner-marker')]:
        assert c.post(path+'/ingest/v1/batch',json={'id':'foreign'},headers={'Authorization':'Bearer '+tokens[other]}).status_code==401
        data=c.get(path+'/api/v1/day',params={'date':date,'space':'owner'}).json()
        assert {a['app'] for a in data['apps']}=={marker}
        assert {p['name'] for p in c.get(path+'/api/v1/places').json()}=={marker}
        assert {r['app'] for r in c.get(path+'/api/v1/behavior/app-rules').json()['rules']}=={marker}
        exported=c.get(path+'/api/v1/ai/export',params={'date':date}).json()
        assert exported['space']['id']==('owner' if not path else 'partner')
        assert {a['app'] for e in exported['episodes'] for a in e['apps']}=={marker}
        assert (folder/('owner' if not path else 'partner')/'ai'/f'{date}.json').is_file()
    assert c.put(prefix+'/api/v1/space/name',json={'name':'Partner renamed'}).status_code==200
    assert c.get(prefix+'/api/v1/ai/export',params={'date':date}).json()['space']['name']=='Partner renamed'
    assert c.get('/api/v1/me').json()['space']['name']=='我的空间'
    assert c.post(prefix+'/api/v1/logout').status_code==200
    assert c.get('/api/v1/me').status_code==200 and c.get(prefix+'/api/v1/me').status_code==401


def test_partner_oauth_issuer_paths_and_cross_space_tokens(spaces):
    c,_=spaces;p='/s/partner';base=str(c.base_url).rstrip('/')+p;resource=base+'/mcp'
    discovery=c.post(p+'/mcp',headers={'Accept':'application/json, text/event-stream'},json={'jsonrpc':'2.0','id':1,'method':'tools/list'})
    assert discovery.status_code==401
    metadata_url=re.search(r'resource_metadata="([^"]+)"',discovery.headers['www-authenticate'])[1]
    assert c.get(metadata_url).json()['resource']==resource
    issuer_metadata=c.get('/.well-known/oauth-authorization-server/s/partner').json()
    assert issuer_metadata['issuer']==base and issuer_metadata['token_endpoint']==base+'/token'
    c.post(p+'/api/v1/login',json={'password':'partner-temporary-test-password'})
    c.put(p+'/api/v1/password',json={'current_password':'partner-temporary-test-password','new_password':'partner-new-test-password'})
    verifier=secrets.token_urlsafe(48);challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    callback='https://chatgpt.com/connector/oauth/test-space-123456'
    client=c.post(p+'/register',json={'client_name':'Partner test','redirect_uris':[callback],'token_endpoint_auth_method':'none','grant_types':['authorization_code','refresh_token'],'response_types':['code'],'scope':'selfview.read'}).json()
    response=c.get(p+'/authorize',params={'client_id':client['client_id'],'redirect_uri':callback,'response_type':'code','scope':'selfview.read','code_challenge':challenge,'code_challenge_method':'S256','resource':resource,'state':'test'})
    assert response.status_code==302
    page=c.get(response.headers['location']);assert page.status_code==200
    assert 'action="/s/partner/oauth/consent"' in page.text
    request_id=re.search(r'name="request" value="([^"]+)"',page.text)[1];csrf=re.search(r'name="csrf" value="([^"]+)"',page.text)[1]
    response=c.post(p+'/oauth/consent',data={'request':request_id,'csrf':csrf,'decision':'allow'},headers={'Origin':str(c.base_url).rstrip('/')})
    assert response.status_code==303
    code=parse_qs(urlparse(response.headers['location']).query)['code'][0]
    token=c.post(p+'/token',data={'client_id':client['client_id'],'grant_type':'authorization_code','code':code,'redirect_uri':callback,'code_verifier':verifier,'resource':resource}).json()['access_token']
    headers={'Accept':'application/json, text/event-stream','MCP-Protocol-Version':'2025-11-25','Authorization':'Bearer '+token}
    body={'jsonrpc':'2.0','id':1,'method':'tools/list'}
    assert c.post(p+'/mcp',headers=headers,json=body).status_code==200
    assert c.post('/mcp',headers=headers,json=body).status_code==401
    meta=c.get(p+'/.well-known/oauth-authorization-server').json();assert meta['issuer']==base
    assert c.get(p+'/.well-known/oauth-protected-resource').json()['resource']==resource
