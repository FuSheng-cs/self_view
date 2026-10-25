"""ADB helpers for this app only. No credentials, coordinates, or UI input values in output.

Installation is deliberately a separate human-authorized step; this tool never installs,
changes system security settings, unlocks a device, or retries a rejected installation.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from contextlib import contextmanager

import httpx

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "top.tiantaishiju.selfview"
URL = "https://selfview.tiantaishiju.top"
SERIAL = os.environ.get("SELFVIEW_ANDROID_SERIAL", "")


def adb(*args, check=True):
    # Never let a test aimed at an emulator operate on the connected personal phone.
    if not SERIAL:
        raise RuntimeError("Set --device or SELFVIEW_ANDROID_SERIAL to the exact ADB serial")
    r = subprocess.run(["adb", "-s", SERIAL, *args], capture_output=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        raise RuntimeError("ADB command did not complete: " + " ".join(args[:3]))
    return r.stdout.strip()


def hierarchy():
    filename = "/data/local/tmp/selfview-ui.xml"
    adb("shell", "uiautomator", "dump", "--compressed", filename)
    raw = adb("shell", "cat", filename)
    adb("shell", "rm", "-f", filename)
    return ET.fromstring(raw)


def click(text):
    tree = hierarchy()
    for node in tree.iter("node"):
        if node.attrib.get("text") != text:
            continue
        x1, y1, x2, y2 = map(int, re.findall(r"\d+", node.attrib["bounds"]))
        if x2 > x1 and y2 > y1:
            adb("shell", "input", "tap", str((x1+x2)//2), str((y1+y2)//2))
            print("Clicked app control:", text)
            return
    raise RuntimeError("Requested app control is not in the current UI: " + text)


@contextmanager
def client():
    with httpx.Client(base_url=URL, proxy=os.environ.get("HTTPS_PROXY"), trust_env=False, timeout=30) as c:
        password = (ROOT / ".local/owner-password.txt").read_text(encoding="utf-8").strip()
        c.post("/api/v1/login", json={"password": password}).raise_for_status()
        yield c


def main():
    global SERIAL
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["ui", "pair", "click", "readback"])
    p.add_argument("--text")
    p.add_argument("--device", default=SERIAL)
    args = p.parse_args()
    SERIAL = args.device
    if args.action == "readback":
        with client() as c:
            devices = c.get("/api/v1/devices"); devices.raise_for_status()
            rows = []
            for d in devices.json():
                if d["platform"] == "android":
                    s = d["status"]
                    rows.append({"name": d["name"], "received": d["received"], "status": s})
            print(json.dumps(rows, ensure_ascii=False))
        return
    if adb("shell", "am", "get-current-user") != "0":
        raise RuntimeError("Main user 0 is not active; no user switching will be attempted")
    if args.action == "ui":
        root = hierarchy()
        result = []
        for node in root.iter("node"):
            a = node.attrib
            if a.get("package") not in {PACKAGE, "com.android.permissioncontroller", "com.android.settings", "com.vivo.permissionmanager", "com.iqoo.powersaving"}:
                continue
            text = "<input redacted>" if "EditText" in a.get("class", "") else a.get("text", "")
            if text or a.get("clickable") == "true":
                result.append({"package": a.get("package"), "text": text, "class": a.get("class"),
                               "clickable": a.get("clickable"), "bounds": a.get("bounds"),
                               "checked": a.get("checked"), "enabled": a.get("enabled"),
                               "resource": a.get("resource-id")})
        print(json.dumps(result, ensure_ascii=False))
    elif args.action == "click":
        if not args.text:
            raise RuntimeError("Missing --text")
        click(args.text)
    elif args.action == "pair":
        installed = adb("shell", "pm", "path", "--user", "0", PACKAGE, check=False)
        if "package:" not in installed:
            raise RuntimeError("Self View is not installed; install approval is a separate required step")
        with client() as c:
            r = c.post("/api/v1/pairing", json={"name": "vivo X100", "platform": "android"})
            r.raise_for_status()
            code = r.json()["code"]
            # Only prefill. Enrollment still requires the app's explicit connect control.
            adb("shell", "am", "start", "-S", "-W", "-n", PACKAGE + "/.MainActivity",
                "--es", "server_url", URL, "--es", "pair_code", code)
            print("Opened Self View with a one-use pairing code; code and password were not printed")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(type(e).__name__ + ": " + str(e), file=sys.stderr)
        sys.exit(1)
