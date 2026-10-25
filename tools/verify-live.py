"""Readback counts only. Never print app names, coordinates, or credentials."""
from pathlib import Path
import json
import os
import sys
import time

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from collectors.windows import Queue,protect
import httpx

directory=Path(os.environ["LOCALAPPDATA"])/"SelfView"
config=json.loads((directory/"config.json").read_text(encoding="utf-8"))
config["token"]=protect(config["token_dpapi"],decrypt=True)
queue=Queue(directory/"outbox.db")
rows=[json.loads(r[0]) for r in queue.c.execute("SELECT payload FROM outbox")]
if rows:
    queue.upload(config,{"usage_collected_until":max(r["end"] for r in rows),"queue_size":len(rows),"collector":"Windows 原生采集","error":""})
with httpx.Client(base_url=config["url"],proxy=os.environ.get("HTTPS_PROXY"),trust_env=False,timeout=30) as client:
    client.post("/api/v1/login",json={"password":(ROOT/".local/owner-password.txt").read_text(encoding="utf-8").strip()}).raise_for_status()
    devices=client.get("/api/v1/devices");devices.raise_for_status()
    day=time.strftime("%Y-%m-%d",time.localtime(time.time()))
    response=client.get("/api/v1/day",params={"date":day});response.raise_for_status()
    result=response.json()
    print(json.dumps({"https":True,"devices":len(devices.json()),"sessions":len(result["sessions"]),"apps":len(result["apps"]),
                      "seconds_recorded":round(result["screen_seconds"]),"demo":result["demo"],"pending":queue.count()},ensure_ascii=False))
