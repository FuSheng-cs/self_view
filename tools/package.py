from pathlib import Path
import hashlib
import json
import shutil
import zipfile

ROOT=Path(__file__).resolve().parent.parent
dist=ROOT/"dist"
dist.mkdir(exist_ok=True)
apk=ROOT/"android/app/build/outputs/apk/release/app-release.apk"
if apk.exists():
    shutil.copy2(apk,dist/"selfview-android.apk")
with zipfile.ZipFile(dist/"selfview-windows.zip","w",zipfile.ZIP_DEFLATED) as z:
    z.write(ROOT/"collectors/windows.py","windows.py")
    z.write(ROOT/"collectors/windows_metrics.py","windows_metrics.py")
    z.write(ROOT/"tools/Install-Windows.ps1","Install-Windows.ps1")
    z.writestr("使用说明.txt", """Self View Windows 客户端 0.4.1（支持独立空间，需要服务端0.6.0或更新版本）

需要 Python 3.11 或更高版本。解压后，用 PowerShell 运行：
powershell -ExecutionPolicy Bypass -File .\\Install-Windows.ps1

打开 https://selfview.tiantaishiju.top ，登录后到“设备”生成一次性配对码。
另一空间的设备须使用那个空间显示的完整服务器地址和配对码，地址可能包含 /s/partner；配对后不会随网页切换空间而改变归属。
客户端约5秒检查前台和输入状态，30秒读取CPU/物理网卡计数；行为证据合并为1–5分钟窗口，约5分钟上传。
采集进程名称、CPU占用、整机物理网卡收发字节和空闲／锁屏状态，不读取窗口标题、网络内容、IP、URL、截图或键盘内容。
整机流量不能归属到前台应用；服务器需要先升级为0.6.0。旧服务器不支持时，新证据保留在本机，不会误当已上传。
任务计划程序的 SelfView Collector 负责登录启动、异常恢复及每5分钟运行检查；已有实例运行时忽略重复启动。
断网时保留本机队列，凭据使用当前 Windows 用户的 DPAPI 加密。默认目录为 %LOCALAPPDATA%\\SelfView，实际以安装脚本输出和任务参数为准。
可用 -InstallDirectory '绝对路径' 选择目录。迁移时保留原 config.json 和 SQLite 队列，不同时运行两个目录。
支持自动读取已运行的 ActivityWatch；否则采用 Windows 原生采集。电脑记录独立展示，不计入手机总时长。

修复失效凭据：先在任务计划程序中停止 SelfView Collector，在网站原设备生成修复配对码，然后运行：
.\\Install-Windows.ps1 -InstallDirectory '原安装目录绝对路径' -PairCode '一次性修复码'
有待传记录时会校验原服务器和设备身份，修复失败保留原配置与队列。

停用：在任务计划程序中停止并禁用 SelfView Collector。
卸载：移除该任务与旧启动项。先确认是否仍有待传数据，再决定是否删除本机目录。
强制结束或关机可能丢失尚未落盘的短尾部；采集进程未运行的时间无法回补。
""")
checksums={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in dist.iterdir() if p.suffix in {".apk",".zip"}}
(dist/"SHA256SUMS.json").write_text(json.dumps(checksums,indent=2),encoding="utf-8")
for p in dist.iterdir():
    if p.is_file(): print(p.name,p.stat().st_size)
