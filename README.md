# Self View

私人应用使用和位置记录。网站：[selfview.tiantaishiju.top](https://selfview.tiantaishiju.top/)，真实数据需登录。

**服务端／网页0.9.0已发布，手机／平板统计支持已就绪。MagicPad 2真机尚未接入。** 已准备手机／平板区分、去重总量和应用页按设备筛选；MagicPad 2实际安装与配对留待下个会话，见[接入准备](MagicPad2接入-0.9.0.md)。 本轮新增应用详情分类保存／恢复、最新片段优先，以及定位不确定性说明，见[0.8.3交互迭代](应用分类与时序交互-0.8.3.md)。 本轮将用户界面收敛为手机优先：手机总时长、应用分类、常去地点停留和手机周回顾；电脑继续作为 AI 的完整证据来源，但不显示在网站界面。日报单快照、自动恢复和详细边界见[透明体验迭代](透明体验迭代-0.8.0.md)。生产0.8.2包含原0.5.0地点改进和0.6.0行为／流量及AI日志。Windows实际运行0.4.1，Android正式下载0.4.1/code10。原两台设备、5个有效地点和聊天授权保留；X100已沿用原签名覆盖更新至0.4.1/code10，原配对和权限保留，真实流量与下一轮自然后台上传已验证。详见[项目状态](项目状态.md)。

新增[她的空间](https://selfview.tiantaishiju.top/s/partner/)，独立服务、数据库、密码、设备、规则、备份和AI日志。首次登录需本人修改临时密码；Android使用同一个安装包，在自己的空间生成配对码。完整范围及验证见[第二轮迭代](第二轮迭代与独立空间-0.7.1.md)。源码位于[私有GitHub仓库](https://github.com/FuSheng-cs/self_view)，私人数据、凭据和签名文件不提交。

## 文档入口

| 文档 | 用途 |
| --- | --- |
| [0.8.3交互迭代](应用分类与时序交互-0.8.3.md) | 最新优先、应用详情分类、地点不确定性解释 |
| [MagicPad 2 接入](MagicPad2接入-0.9.0.md) | 手机／平板统计、个人位置来源和待完成的真机配对 |
| [项目状态](项目状态.md) | 当前版本与已知边界，唯一状态入口 |
| [透明体验迭代](透明体验迭代-0.8.0.md) | 本地0.8.2：手机优先界面、分类／地点汇总、AI保留电脑证据与读取恢复 |
| [第二轮与独立空间](第二轮迭代与独立空间-0.7.1.md) | 已发布0.7.1：上线、两空间隔离、真实周回放及手机验收边界 |
| [行为识别与AI日志](行为识别与AI日志-0.6.0.md) | 本地0.6.0：流量／CPU证据、分类纠正、隐私边界与升级顺序 |
| [全项目审查与优化](全项目审查与优化.md) | 0.4.2全模块审查、MCP账号接入、备份和回退 |
| [方案设计](方案设计.md) | 实际架构、统计口径、同步与恢复约束 |
| [验收记录](验收记录.md) | 当前与历史测试索引 |
| [稳定性审查与验收](稳定性审查与验收.md) | 本轮代码问题、修复和故障实测 |
| [定位连续性迭代](定位连续性迭代.md) | 0.3.2–0.3.3采样缺口修复、重试机制与实机边界 |
| [高德地图接入](高德地图接入.md) | 已有 Key 的维护、代理与坐标约定 |
| [ChatGPT 接入](ChatGPT接入.md) | 日报／周报 MCP、OAuth 授权与撤销、正式接口验证 |
| [睡眠估算说明](睡眠估算说明.md) | 夜间手机间隔、跨午夜规则、首页和MCP、缺失与估算边界 |
| [寝室停留限额](寝室停留限额.md) | 每日2小时、夜间及午休免计、规则设置、模糊定位及超限提示 |
| [V2 迭代说明](V2迭代说明.md)／[V2 验收](V2验收记录.md) | 0.2.0 界面迭代的历史快照 |

## 日常使用

0.8.2网页有“概览、应用、行迹、设置”四个入口，本周回顾从概览进入。概览首先显示手机总时长、应用分类和常去地点停留；应用页支持按分类筛选，行迹页显示手机位置样本与停留。电脑采集继续运行，完整数据只进入 AI 日志和 MCP，不出现在网站的用户界面中。空间菜单可切换入口、修改名称和本空间密码。

“今天／这一天”页还显示预估睡眠：夜间最后一次手机使用结束至早上首次使用的间隔，归到早上日期。默认早上04:00–12:00，支持跨午夜；缺失显示原因，不当作0小时。这里只估算手机使用间隔，不测量实际入睡和睡眠质量，详见[计算规则](睡眠估算说明.md)。

ChatGPT 可通过 `https://selfview.tiantaishiju.top/mcp` 查询日报、周报和同步状态，使用 OAuth 只读授权。添加服务器和授权步骤见[网站说明](https://selfview.tiantaishiju.top/mcp-info)，网站“设置 → 聊天连接与授权”可复制地址、查看授权并撤销；ChatGPT 读取的日报和周报会保留手机与电脑两类证据。

行迹来自实际位置样本，停留按采样支持估计。定位较模糊、过旧或长时间缺样本时会给出说明，不补造路线。常去地点可编辑、隐藏和恢复；隐藏不删除原始记录。

Android 客户端完成一次配对、权限授权并开始记录后，应用采集与常规同步约15分钟；有新位置积压时目标约5分钟批量上传，上传前补读应用事件。X100 0.4.1已验证覆盖更新后自行恢复，真实Wi-Fi／移动流量入库，以及约5分钟的下一轮自然采样与自动上传；短时结果不能替代全天定位连续性。WorkManager 会受系统省电、网络与后台限制影响，不承诺精确到某一分钟执行。“最近收到数据”“应用采集截至”和“已收到的位置样本”分别表示不同的进度。

用户主动暂停与系统强行停止不同。主动暂停应停止新采集，已有待传数据保留；系统“强行停止”后通常需要重新打开应用，不能承诺绕过系统限制自行唤醒。

## 客户端

- [Android 安装包](https://selfview.tiantaishiju.top/downloads/selfview-android.apk)：更新优先覆盖安装，保留原签名、配对和本地队列；不要先卸载。USB 安装被拒绝时由本人确认安装，不关闭系统安全检查。
- [Windows 客户端](https://selfview.tiantaishiju.top/downloads/selfview-windows.zip)：需要 Python 3.11+，运行包内 `Install-Windows.ps1`。任务计划程序登录启动、异常恢复并每 5 分钟检查运行，已有实例运行时忽略重复启动。凭据用当前用户 DPAPI 加密。

OriginOS 中检查 Self View 的自启动、后台活动和电池优化设置。位置与通知授权会在系统中变化，客户端必须重新检查；撤回授权后只停止对应能力。全天存活和额外耗电需要真实日常使用验证。

0.4.1客户端还采集系统流量字节；Windows附加CPU／后台进程名称和输入状态计数。默认使用应用级证据，不读取通信内容、屏幕或键盘内容。Android使用Keystore保存设备凭据，离线数据进入本地队列。应用类型和流量不能确定具体任务内容；自动结果可直接供模型使用，也支持按需补充说明。

## 实际代码结构

```text
android/       Java 原生 Android 客户端
collectors/    Windows 采集器
server/        FastAPI、SQLite 和统计
web/           原生网页、高德嵌入页
tests/         服务端与同步逻辑测试
tools/         构建分发、部署和设备检查
.local/        本机密钥、测试库、临时证据；不提交、不部署
dist/          分发 APK、Windows ZIP、校验和
```

0.3.2定位采用 GMS 平衡功耗与系统网络／被动定位，静止目标约5分钟、移动约1分钟，不额外批处理。按真实样本时间检查停滞，必要时启用最长30秒、有冷却间隔的 GPS 恢复。定位服务每分钟检查，不持有常驻唤醒锁；实际回调、检查与同步仍可能被系统推迟。短时成功与配置选择不能替代全天耗电测量。

## 连接异常时恢复

手机提示凭据失效时，先暂停记录，在网站原设备的“设备管理 → 为原设备重新配对”生成修复码，再在客户端连接设置中输入。离线队列保留，不能改用新设备码或直接换服务器归属。

Windows 在任务计划程序中停止 `SelfView Collector` 后，用原设备修复码重新运行安装脚本：`./Install-Windows.ps1 -InstallDirectory '原安装目录的绝对路径' -PairCode '一次性修复码'`。存在积压时，客户端会校验原服务器及设备身份；配对未成功不会覆盖原配置。

本机 Windows 运行目录已迁移到 `.local/windows-runtime/`，原 `%LOCALAPPDATA%/SelfView` 保留作恢复副本；实际路径以任务计划程序参数为准。若另选目录，可用 `-InstallDirectory '绝对路径'`；新目录应先安全迁移原配置和 SQLite 队列，避免建立重复设备。

## 本地开发

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.lock pytest
$env:SELFVIEW_DB='D:\IT\program\self_view\.local\dev.db'
.venv/Scripts/python.exe -m server.manage init --output .local/dev-password.txt
.venv/Scripts/python.exe -m uvicorn server.app:app --host 127.0.0.1 --port 47867
.venv/Scripts/python.exe -m pytest -q
```

开发／故障测试使用独立数据库和测试设备；不把测试位置写入生产库。现有密码文件不会由 `init` 覆盖。

Android 构建需要 JDK17+、SDK36 和项目 Gradle Wrapper：

```powershell
android/gradlew.bat -p android assembleDebug assembleRelease lintVitalRelease
```

签名配置在被忽略的 `android/signing.properties`；保留原签名才能覆盖更新。Debug 包名附加 `.debug`，仅测试包允许限定的本地回环 HTTP；正式包使用 HTTPS。

## 部署和维护

```powershell
.venv/Scripts/python.exe tools/package.py
.venv/Scripts/python.exe tools/deploy.py --host tiantai-new
```

部署使用独立 release，保留服务器数据库和凭据。Nginx 只维护 Self View 自己的站点。生产服务仅监听 `127.0.0.1:47865`，外部通过 HTTPS 访问。

```bash
systemctl --user status selfview.service
journalctl --user -u selfview.service -n 50 --no-pager
cd ~/selfview/current
SELFVIEW_DB=~/selfview/data/selfview.db ../.venv/bin/python -m server.manage backup --output ~/selfview/data/backup.db
```

运行中的 SQLite 必须用备份接口备份，不直接复制单个数据库文件。当前部署前会自动备份，日常由 `selfview-backup.timer` 在北京时间约04:30–04:40执行，使用 `tools/backup.py` 校验完整性并保留最近14份工具生成的备份；手动备份不参与轮换。备份目录为 `~/selfview/backups/`，尚无异地副本，详见 [全项目审查与优化](全项目审查与优化.md)。

访问密码的本机副本在 `.local/owner-password.txt`，服务器副本在 `~/selfview/secrets/owner-password.txt`。不要打印、提交或分享这些文件。登录使用 30 天 HttpOnly Cookie；重设密码可用 `server.manage password --password-stdin --keep-sessions` 保留已有会话。高德安全密钥留在服务器受限文件中，不写入网页。
