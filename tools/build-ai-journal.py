"""Generate local/server AI journals without uploading them to another service."""
import argparse
from datetime import date, timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import behavior, db

parser = argparse.ArgumentParser()
parser.add_argument('--start', required=True, type=date.fromisoformat)
parser.add_argument('--end', required=True, type=date.fromisoformat)
args = parser.parse_args()
count = (args.end-args.start).days+1
if not 1 <= count <= 366: parser.error('一次生成1至366天')
db.initialize()
for offset in range(count):
    day = (args.start+timedelta(days=offset)).isoformat()
    behavior.document(day, force=True)
print(f'已生成 {count} 天 AI 记录；数据保存在数据库旁的 ai 目录。')
