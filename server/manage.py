import argparse
import json
import secrets
import sys
from pathlib import Path

from . import db


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["init", "password", "device", "backup"])
    p.add_argument("--output", required=True)
    p.add_argument("--name", default="Windows 电脑")
    p.add_argument("--platform", default="windows")
    p.add_argument("--password-stdin", action="store_true", help="从标准输入读取新密码，不在命令参数中传递")
    p.add_argument("--keep-sessions", action="store_true", help="保留已记住的登录会话")
    p.add_argument('--require-change',action='store_true',help='初始临时密码须在首次登录后修改')
    args = p.parse_args()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    db.initialize()
    if args.action == "init":
        if output.exists():
            raise SystemExit("凭据文件已存在；不会覆盖。")
        password = secrets.token_urlsafe(21)
        db.set_password(password)
        if args.require_change:
            with db.connect() as c:c.execute("INSERT OR REPLACE INTO settings VALUES('password_change_required','1')")
        output.write_text(password + "\n", encoding="utf-8")
    elif args.action == "password":
        if not args.password_stdin:
            raise SystemExit("修改密码需要 --password-stdin")
        password = sys.stdin.read().rstrip("\r\n")
        db.set_password(password, invalidate_sessions=not args.keep_sessions)
        with db.connect() as c:
            c.execute("INSERT OR REPLACE INTO settings VALUES('password_change_required',?)",('1' if args.require_change else '0',))
        output.write_text(password + "\n", encoding="utf-8")
    elif args.action == "device":
        output.write_text(json.dumps(db.create_device(args.name, args.platform), ensure_ascii=False), encoding="utf-8")
    else:
        import sqlite3
        with db.connect() as source:
            with sqlite3.connect(output) as dest:
                source.backup(dest)
    try:
        output.chmod(0o600)
    except OSError:
        pass
    print(f"已写入：{output.resolve()}（内容未输出）")


if __name__ == "__main__":
    main()
