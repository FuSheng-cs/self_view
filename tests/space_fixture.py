"""Disposable loopback deployment for cross-process isolation tests, never production."""
import asyncio
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    import uvicorn
    if os.environ.get('TEST_GATEWAY')=='1':
        import httpx
        from starlette.applications import Starlette
        from starlette.requests import Request
        from starlette.responses import Response
        from starlette.routing import Route
        async def forward(request:Request):
            path=request.url.path
            aliases={'/.well-known/oauth-protected-resource/s/partner/mcp':'/.well-known/oauth-protected-resource',
                     '/.well-known/oauth-authorization-server/s/partner':'/.well-known/oauth-authorization-server'}
            partner=path.startswith('/s/partner/') or path in aliases
            if path in aliases:path=aliases[path]
            elif partner:path=path[len('/s/partner'):]
            if request.url.query: path+='?'+request.url.query
            port=os.environ['TEST_PARTNER_PORT'] if partner else os.environ['TEST_OWNER_PORT']
            headers={k:v for k,v in request.headers.items() if k.lower() not in {'connection','content-length'}}
            async with httpx.AsyncClient(trust_env=False,timeout=40,follow_redirects=False) as client:
                response=await client.request(request.method,f'http://127.0.0.1:{port}'+path,headers=headers,content=await request.body())
            result=Response(response.content,status_code=response.status_code)
            excluded={'connection','transfer-encoding','content-length','content-encoding'}
            result.raw_headers=[(k,v) for k,v in response.headers.raw if k.decode().lower() not in excluded]
            return result
        app=Starlette(routes=[Route('/{path:path}',forward,methods=['GET','POST','PUT','PATCH','DELETE'])])
    else:
        from server import db
        db.initialize()
        if not os.environ.get('TEST_KEEP_DB'):
            db.set_password(os.environ['TEST_PASSWORD'])
            if os.environ.get('TEST_REQUIRE_CHANGE')=='1':
                with db.connect() as c:c.execute("INSERT OR REPLACE INTO settings VALUES('password_change_required','1')")
        from server.app import create_app
        app=create_app()
    from urllib.parse import urlsplit
    prefix=urlsplit(os.environ.get('SELFVIEW_URL','')).path.rstrip('/')
    uvicorn.run(app,host='127.0.0.1',port=int(os.environ['TEST_PORT']),root_path=prefix,log_level='warning',access_log=False)


if __name__=='__main__':main()
