"""Real HTTPS OAuth and official SDK smoke test. Never print credentials or personal records."""
import asyncio
import base64
from datetime import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sys
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
BASE="https://selfview.tiantaishiju.top"
RESOURCE=BASE+"/mcp"
CALLBACK="https://chatgpt.com/connector/oauth/selfview-verification"
logging.basicConfig(level=logging.WARNING)
for name in ('httpx','httpx2','httpcore','httpcore2'):
    logging.getLogger(name).setLevel(logging.WARNING)


def safe_keys(value):
    if isinstance(value,dict):
        assert not {'lat','lon','latitude','longitude','password','token','token_hash','device_token'}&set(value)
        for v in value.values():safe_keys(v)
    elif isinstance(value,list):
        for v in value:safe_keys(v)


async def exercise(token, day):
    async with httpx2.AsyncClient(headers={'Authorization':'Bearer '+token},
            proxy=os.environ.get('HTTPS_PROXY'),trust_env=False,timeout=35) as http:
        async with Client(streamable_http_client(RESOURCE,http_client=http)) as sdk:
            tools=await sdk.list_tools()
            assert len(tools.tools)==5
            for t in tools.tools:
                assert t.annotations.model_dump(by_alias=True)['readOnlyHint'] is True
            daily=await sdk.call_tool('get_daily_summary',{'date':day})
            week=await sdk.call_tool('get_weekly_summary',{'date_in_week':day})
            sync=await sdk.call_tool('get_sync_status')
            search=await sdk.call_tool('search',{'query':day})
            assert all(not r.is_error for r in (daily,week,sync,search))
            identity=search.structured_content['results'][0]['id']
            fetched=await sdk.call_tool('fetch',{'id':identity})
            assert not fetched.is_error
            for r in (daily,week,sync,search,fetched):safe_keys(r.structured_content)
            assert daily.structured_content['date']==day
            assert week.structured_content['data_through']<=day
            assert 'average_per_day_with_records_seconds' in week.structured_content['phone']
            assert daily.structured_content['sleep']['method']=='night_phone_inactivity'
            assert daily.structured_content['sleep']['date']==day
            assert daily.structured_content['sleep']['wake_source'] in ('automatic','manual')
            assert 'wake_at' in daily.structured_content['sleep'] and 'interruptions' in daily.structured_content['sleep']
            assert 'average_seconds' in week.structured_content['sleep']
            assert all('sleep' in d for d in week.structured_content['days'])
            assert daily.structured_content['dorm_limit']['limit_seconds']==7200
            assert 'possible_upper_seconds' in daily.structured_content['dorm_limit']
            from server.location_model import VERSION as LOCATION_VERSION
            assert daily.structured_content['data_quality']['location_algorithm']==LOCATION_VERSION
            assert week.structured_content['dorm_limit']['limit_seconds_per_day']==7200
            assert all('dorm_limit' in d for d in week.structured_content['days'])
            return {'sdk_tools':len(tools.tools),'daily':True,'weekly':True,'sync_status':True,'search_fetch':True,
                    'devices':len(sync.structured_content['devices']),'raw_coordinates':False,'sleep_daily_weekly':True,'dorm_limit_daily_weekly':True}


def main():
    run=secrets.token_hex(4)
    label='Self View 验收连接（自动撤销） '+run
    report={};grant=None;access=None
    with httpx.Client(base_url=BASE,proxy=os.environ.get('HTTPS_PROXY'),trust_env=False,timeout=35,follow_redirects=False) as c:
        from server.space import VERSION
        r=c.get('/healthz');r.raise_for_status();report['version']=r.json()['version'];assert report['version']==VERSION
        r=c.post('/mcp',headers={'Accept':'application/json, text/event-stream'},json={'jsonrpc':'2.0','id':1,'method':'tools/list'})
        assert r.status_code==401 and 'resource_metadata=' in r.headers.get('www-authenticate','')
        report['unauthenticated_blocked']=True
        metadata=c.get('/.well-known/oauth-authorization-server');metadata.raise_for_status()
        assert metadata.json()['issuer']==BASE and metadata.json()['token_endpoint_auth_methods_supported']==['none']
        c.post('/api/v1/login',json={'password':(ROOT/'.local/owner-password.txt').read_text(encoding='utf-8').strip()}).raise_for_status()
        info=c.post('/register',json={'client_name':label,'redirect_uris':[CALLBACK],'token_endpoint_auth_method':'none',
            'grant_types':['authorization_code','refresh_token'],'response_types':['code'],'scope':'selfview.read'})
        info.raise_for_status();info=info.json()
        verifier=secrets.token_urlsafe(48)
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        response=c.get('/authorize',params={'client_id':info['client_id'],'redirect_uri':CALLBACK,'response_type':'code',
            'scope':'selfview.read','code_challenge':challenge,'code_challenge_method':'S256','resource':RESOURCE,'state':run})
        assert response.status_code==302
        page=c.get(response.headers['location']);page.raise_for_status()
        request_id=re.search(r'name="request" value="([^"]+)"',page.text)[1]
        csrf=re.search(r'name="csrf" value="([^"]+)"',page.text)[1]
        try:
            response=c.post('/oauth/consent',data={'request':request_id,'csrf':csrf,'decision':'allow'},headers={'Origin':BASE})
            assert response.status_code==303
            # Inspect the redirect locally; never send the test code to ChatGPT.
            query=parse_qs(urlparse(response.headers['location']).query)
            assert query['state']==[run] and query['iss']==[BASE]
            grants=c.get('/api/v1/mcp/connections');grants.raise_for_status()
            grant=next(r['id'] for r in grants.json() if r['name']==label)
            data={'grant_type':'authorization_code','client_id':info['client_id'],'redirect_uri':CALLBACK,
                  'code_verifier':verifier,'code':query['code'][0],'resource':RESOURCE}
            response=c.post('/token',data=data);response.raise_for_status();tokens=response.json();access=tokens['access_token']
            assert c.post('/token',data=data).status_code==400
            day=datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
            report.update(asyncio.run(exercise(access,day)))
            response=c.post('/token',data={'grant_type':'refresh_token','client_id':info['client_id'],
                                          'refresh_token':tokens['refresh_token'],'resource':RESOURCE})
            response.raise_for_status();access=response.json()['access_token'];report['refresh_rotation']=True
        finally:
            if grant is None:
                rows=c.get('/api/v1/mcp/connections')
                if rows.status_code==200:grant=next((r['id'] for r in rows.json() if r['name']==label),None)
            if grant:
                c.delete('/api/v1/mcp/connections/'+grant,headers={'Origin':BASE}).raise_for_status()
        if access:
            r=c.post('/mcp',headers={'Authorization':'Bearer '+access,'Accept':'application/json, text/event-stream'},
                     json={'jsonrpc':'2.0','id':1,'method':'tools/list'})
            assert r.status_code==401
            report['test_access_revoked']=True
    destination=ROOT/'.local/mcp-live-verification.json'
    destination.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:main()
    except Exception as error:
        # Avoid exception reprs with OAuth URLs, codes, headers, or response bodies.
        print('MCP verification did not complete: '+type(error).__name__,file=sys.stderr)
        raise SystemExit(1)
