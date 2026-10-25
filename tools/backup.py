"""Verified online SQLite backups; only rotate files created by this utility."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import tempfile
from contextlib import closing


def backup(source, directory, keep=14):
    source,directory=Path(source).resolve(),Path(directory).resolve()
    if not source.is_file():raise ValueError("Source database does not exist")
    if not 1<=keep<=365:raise ValueError("Backup retention must be 1 to 365")
    directory.mkdir(parents=True,exist_ok=True)
    try:directory.chmod(0o700)
    except OSError:pass
    fd,temporary=tempfile.mkstemp(prefix='.selfview-backup-',suffix='.tmp',dir=directory)
    os.close(fd);temporary=Path(temporary)
    destination=directory/('selfview-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.db')
    try:
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True,timeout=30)) as live,closing(sqlite3.connect(temporary)) as copy:
            live.backup(copy,pages=256,sleep=.05)
            if copy.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]:raise ValueError("Backup integrity check failed")
        try:temporary.chmod(0o600)
        except OSError:pass
        os.replace(temporary,destination)
        # Names have a fixed UTC timestamp; never rotate unrelated/manual backups.
        import re
        managed=sorted(p for p in directory.glob('selfview-*.db') if re.fullmatch(r'selfview-\d{8}T\d{12}Z\.db',p.name))
        for old in managed[:-keep]:
            if old.resolve()!=source:old.unlink()
        return destination
    finally:
        temporary.unlink(missing_ok=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',required=True);p.add_argument('--directory',required=True);p.add_argument('--keep',type=int,default=14);a=p.parse_args()
    result=backup(a.source,a.directory,a.keep)
    print('Verified backup: '+str(result))
