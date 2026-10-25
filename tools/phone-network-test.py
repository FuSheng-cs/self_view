"""Controlled mobile outbox test: briefly return 503 for this site's Android uploads.

Does not change the phone's Wi-Fi, mobile data, credentials, or other applications.
Restores the site's Nginx configuration in finally before waiting for retry.
"""
import json
from pathlib import Path
import re
import subprocess
import time

from phone import adb, hierarchy, click, client, PACKAGE

ROOT=Path(__file__).resolve().parent.parent
HOLD=r'''
from pathlib import Path
import subprocess
p=Path('/etc/nginx/sites-available/selfview')
b=Path('/etc/nginx/sites-available/selfview.phone-test-backup')
s=p.read_text()
assert '# Managed by Self View' in s
assert not b.exists(), 'A previous test backup exists; restore it before a new test'
needle='  location / {\n    proxy_pass http://127.0.0.1:47865;'
assert s.count(needle)==1
b.write_text(s);b.chmod(0o600)
extra='''+repr('''  # Temporary Self View mobile outbox test
  location = /ingest/v1/batch {
    if ($http_user_agent ~* "Dalvik|okhttp") { return 503; }
    proxy_pass http://127.0.0.1:47865;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-For $remote_addr;
  }
''')+r'''
try:
 p.write_text(s.replace(needle,extra+needle))
 subprocess.run(['nginx','-t'],check=True,capture_output=True)
 subprocess.run(['systemctl','reload','nginx'],check=True)
 print('Temporary 503 enabled for Android uploads to Self View')
except BaseException:
 p.write_text(s);subprocess.run(['systemctl','reload','nginx']);b.unlink();raise
'''
RESTORE=r'''
from pathlib import Path
import subprocess
p=Path('/etc/nginx/sites-available/selfview')
b=Path('/etc/nginx/sites-available/selfview.phone-test-backup')
if b.exists():
 p.write_text(b.read_text())
 subprocess.run(['nginx','-t'],check=True,capture_output=True)
 subprocess.run(['systemctl','reload','nginx'],check=True)
 b.unlink()
print('Nginx restored; Android ingestion enabled')
'''


def remote(source):
    r=subprocess.run(['ssh','tiantai-new','sudo -n python3 -'],input=source,text=True,capture_output=True)
    if r.returncode:
        raise RuntimeError(r.stderr[-1200:])
    print(r.stdout.strip(),flush=True)


def phone_status():
    texts=[n.attrib.get('text','') for n in hierarchy().iter('node') if n.attrib.get('package')==PACKAGE and n.attrib.get('text') and 'EditText' not in n.attrib.get('class','')]
    if '本机待上传' in texts:
        value=texts[texts.index('本机待上传')+1]
        match=re.search(r'(\d+)\s*条',value)
        if match:return {'queued':int(match.group(1)),'http_503':any('503' in t for t in texts)}
    raise RuntimeError('Self View status is not visible')


def main():
    if 'deviceLocked=1' in adb('shell','dumpsys','trust').split('(current):')[-1].splitlines()[0]:
        raise RuntimeError('Phone is locked; no UI interaction attempted')
    adb('shell','am','start','-W','-n',PACKAGE+'/.MainActivity')
    adb('shell','input','swipe','630','2370','630','1020','450')
    report={}
    with client() as c:
        devices=c.get('/api/v1/devices');devices.raise_for_status()
        mobile=next(d for d in devices.json() if d['platform']=='android' and not d['revoked'])
        before=mobile['received'] or 0
        try:
            remote(HOLD)
            click('现在同步')
            for attempt in range(3):
                time.sleep(2)
                report['held']=phone_status()
                if report['held']['http_503'] and report['held']['queued']>0:
                    break
            if not report['held']['http_503'] or report['held']['queued']<=0:
                raise RuntimeError('The phone did not confirm the intended 503 with retained data')
            print(json.dumps(report),flush=True)
        finally:
            remote(RESTORE)
        deadline=time.time()+100
        while time.time()<deadline:
            time.sleep(8)
            devices=c.get('/api/v1/devices');devices.raise_for_status()
            now=next(d for d in devices.json() if d['id']==mobile['id'])
            if (now['received'] or 0)>before and now['status'].get('queue_size')==0:
                report['recovered']=phone_status()
                report['server_confirmed']=True
                break
        if not report.get('server_confirmed'):
            raise RuntimeError('No automatic retry confirmation within the observation window')
    (ROOT/'.local/phone-network-test.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':
    main()
