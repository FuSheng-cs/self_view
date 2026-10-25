import json
import time

from server import analytics, db, report_data


def test_same_timestamp_end_events_cannot_leave_a_phantom_active_app():
    def event(ts,kind,identity):
        return dict(ts=ts,kind=kind,id=identity,app='a',label='A',instance='one')
    # Hash/ID order is unrelated to the OS event meaning.
    rows=[event(10,'lock','a'),event(10,'pause','b'),event(10,'resume','z')]
    assert analytics.reconstruct(rows,0,100,100)==[]
    rows=[event(0,'resume','initial'),event(10,'lock','a'),event(10,'resume','z')]
    spans=analytics.reconstruct(rows,0,100,100)
    assert analytics.duration((s['start'],s['end']) for s in spans)==10


def test_day_report_is_one_snapshot_while_new_locations_arrive(tmp_path,monkeypatch):
    monkeypatch.setenv('SELFVIEW_DB',str(tmp_path/'report.db'));db.initialize()
    device=db.create_device('phone','android');start,_=analytics.day_bounds('2026-10-17')
    original=db.connect;injected=False
    from contextlib import contextmanager
    class Reader:
        def __init__(self,connection):self.connection=connection
        def execute(self,sql,args=()):
            nonlocal injected
            if sql.startswith('SELECT * FROM positions') and not injected:
                injected=True
                with original() as writer:
                    writer.execute('INSERT INTO positions VALUES(?,?,?,?,?,?,?,?)',
                        (device['device_id'],'arrived-after-first-query',start+60,36,117,20,None,'test'))
                    writer.execute('UPDATE devices SET status=? WHERE id=?',
                        (json.dumps({'location_collected_until':start+60}),device['device_id']))
            return self.connection.execute(sql,args)
    @contextmanager
    def connection():
        with original() as c:yield Reader(c)
    monkeypatch.setattr(db,'connect',connection)
    report=report_data.build_day_report('2026-10-17')
    assert injected
    assert report['tracks'][0]['points']==0
    assert report['devices'][0]['status'].get('location_collected_until',0)==0
    newer=report_data.build_day_report('2026-10-17')
    assert newer['tracks'][0]['points']==1
    assert newer['devices'][0]['status']['location_collected_until']==start+60


def test_windows_upload_can_block_without_blocking_sampling(tmp_path,monkeypatch):
    import threading
    from collectors import windows
    started=threading.Event();sampled=threading.Event();samples=[]
    class Clock:
        now=1000
        def time(self):return self.now
        def sleep(self,seconds):self.now+=seconds;time.sleep(.01)
    clock=Clock()
    class Native:
        def sample(self):
            samples.append(clock.time())
            if started.is_set() and len(samples)>=4:sampled.set()
            return ('code.exe','Code'),0
    def http(url,data,token):
        started.set()
        assert sampled.wait(3),'sampling stopped while HTTP was in progress'
        return {'ok':True,'batch_id':data['id']}
    monkeypatch.setattr(windows,'Native',Native);monkeypatch.setattr(windows,'http_json',http)
    windows.run({'url':'https://example.com','token':'test-only'},tmp_path,prefer_aw=False,stop=lambda:len(samples)>=8,clock=clock)
    assert sampled.is_set() and len(samples)==8
    q=windows.Queue(tmp_path/'outbox.db')
    assert q.count()>0  # The tail collected during HTTP still awaits acknowledgement.
    q.c.close()


def test_stale_activitywatch_data_and_malformed_urls_are_rejected():
    import pytest
    from collectors.windows import aw_fresh,validate_url
    assert not aw_fresh([{'metric':'foreground','end':10}],1000)
    assert aw_fresh([{'metric':'foreground','end':995}],1000)
    for address in ('https://','https://example.com:bad','https://exa mple.com','https:///missing'):
        with pytest.raises(ValueError):validate_url(address)


def test_verified_backup_can_be_restored_and_rotates_only_managed_files(tmp_path,monkeypatch):
    import sqlite3
    from tools.backup import backup
    monkeypatch.setenv('SELFVIEW_DB',str(tmp_path/'live.db'));db.initialize()
    phone=db.create_device('phone','android')
    directory=tmp_path/'backups';directory.mkdir();manual=directory/'manual-keep.db';manual.write_text('keep')
    for i in range(3):backup(tmp_path/'live.db',directory,keep=2)
    copies=sorted(directory.glob('selfview-*.db'));assert len(copies)==2 and manual.read_text()=='keep'
    with sqlite3.connect(copies[-1]) as restored:
        assert restored.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        assert restored.execute('SELECT id FROM devices').fetchone()[0]==phone['device_id']
    assert not list(directory.glob('*.tmp'))
