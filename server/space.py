"""One isolated process/database per space. The request cannot choose a database."""
from dataclasses import dataclass
import html
import json
import os
import re
from urllib.parse import urlsplit

from . import db

VERSION = '0.8.0'


@dataclass(frozen=True)
class Space:
    public_url: str
    prefix: str
    id: str
    default_name: str

    @classmethod
    def configured(cls):
        public = os.environ.get('SELFVIEW_URL', '').rstrip('/')
        prefix = urlsplit(public).path.rstrip('/') if public else os.environ.get('SELFVIEW_PATH_PREFIX', '')
        if not re.fullmatch(r'(?:/s/[a-z][a-z0-9-]{0,31})?', prefix):
            raise ValueError('Space path must be empty or /s/<slug>')
        identity = prefix.rsplit('/', 1)[-1] if prefix else 'owner'
        return cls(public, prefix, identity, os.environ.get('SELFVIEW_SPACE_NAME', '她的空间' if prefix else '我的空间'))

    @property
    def origin(self):
        parsed = urlsplit(self.public_url)
        return f'{parsed.scheme}://{parsed.netloc}' if parsed.netloc else ''

    @property
    def cookie(self):
        return 'selfview_session'+('_'+self.id if self.prefix else '')

    @property
    def csrf_cookie(self):
        return 'selfview_oauth_csrf'+('_'+self.id if self.prefix else '')

    @property
    def cookie_path(self):
        return self.prefix+'/'

    def path(self, path):
        return self.prefix+path

    def local_path(self, request):
        path = request.scope['path']
        return path[len(self.prefix):] if self.prefix and path.startswith(self.prefix+'/') else path

    def name(self):
        with db.connect() as c:
            row = c.execute("SELECT value FROM settings WHERE key='space_name'").fetchone()
        return row[0] if row else self.default_name

    def must_change_password(self, c=None):
        if c is None:
            with db.connect() as connection: return self.must_change_password(connection)
        row = c.execute("SELECT value FROM settings WHERE key='password_change_required'").fetchone()
        return bool(row and row[0]=='1')

    def metadata(self, request=None):
        base = self.public_url or (str(request.base_url).rstrip('/') if request else 'https://selfview.tiantaishiju.top')
        origin = self.origin or (f'{request.url.scheme}://{request.url.netloc}' if request else base)
        return {'id':self.id, 'name':self.name(), 'prefix':self.prefix, 'base_url':base, 'mcp_url':base+'/mcp',
                'spaces':[{'id':'owner','name':'我的空间','url':origin+'/'},
                          {'id':'partner','name':'她的空间','url':origin+'/s/partner/'}]}

    def render(self, source, request=None):
        metadata = self.metadata(request)
        encoded = json.dumps(metadata, ensure_ascii=False).replace('<','\\u003c').replace('&','\\u0026')
        source = source.replace('__SELFVIEW_SPACE__', encoded)
        source = source.replace('__SELFVIEW_SPACE_NAME__',html.escape(metadata['name'],quote=True))
        # Rewrite first-party HTML URLs only. External SDK URLs remain intact.
        if self.prefix:
            source = re.sub(r'((?:href|src|action)=\")/(?!/)', lambda m:m[1]+self.prefix+'/', source)
        source = source.replace('https://selfview.tiantaishiju.top/mcp', html.escape(metadata['mcp_url'],quote=True))
        return source
