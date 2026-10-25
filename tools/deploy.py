"""Deploy only this app, without copying credentials or changing unrelated sites."""
from datetime import datetime, timezone
from pathlib import Path
import argparse
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--host", default="tiantai-new")
    args=parser.parse_args()
    stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    archive=ROOT/".local"/f"release-{stamp}.tar.gz"
    archive.parent.mkdir(exist_ok=True)
    with tarfile.open(archive,"w:gz") as out:
        for folder in ("server","web","tools","dist"):
            for path in (ROOT/folder).rglob("*"):
                if path.is_file() and "__pycache__" not in path.parts:
                    out.add(path,arcname=path.relative_to(ROOT))
        out.add(ROOT/"requirements.lock",arcname="requirements.lock")
    remote=f"/tmp/selfview-{stamp}.tar.gz"
    subprocess.run(["scp","-q",str(archive),f"{args.host}:{remote}"],check=True)
    script=(ROOT/"tools"/"deploy-server.sh").read_bytes().replace(b"\r\n",b"\n")
    subprocess.run(["ssh",args.host,"bash","-s","--",stamp,remote],input=script,check=True)


if __name__=="__main__":
    main()
