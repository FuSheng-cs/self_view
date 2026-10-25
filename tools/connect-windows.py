"""Provision this user's Windows collector without printing credentials."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from collectors.windows import protect
import httpx

url="https://selfview.tiantaishiju.top"
directory=Path(os.environ["LOCALAPPDATA"])/"SelfView"
directory.mkdir(parents=True,exist_ok=True)
config=directory/"config.json"
if not config.exists():
    with httpx.Client(base_url=url,proxy=os.environ.get("HTTPS_PROXY"),trust_env=False,timeout=30) as client:
        response=client.post("/api/v1/login",json={"password":(ROOT/".local/owner-password.txt").read_text(encoding="utf-8").strip()})
        response.raise_for_status()
        response=client.post("/api/v1/pairing",json={"name":"Windows 电脑","platform":"windows"})
        response.raise_for_status()
        code=response.json()["code"]
        response=client.post("/api/v1/enroll",json={"code":code})
        response.raise_for_status()
        data=response.json()
        data["token_dpapi"]=protect(data.pop("token"))
        data["url"]=url
        config.write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")
shutil.copy2(ROOT/"collectors/windows.py",directory/"windows.py")
shutil.copy2(ROOT/"collectors/windows_metrics.py",directory/"windows_metrics.py")
print("Windows 设备已配对；凭据已使用当前用户 DPAPI 加密。")
