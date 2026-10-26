# Self View 的 ChatGPT MCP 接入

更新：2026-10-26。本地0.8.2还增加手机优先的分类与地点摘要 `day_story`，按真实区间计时；关闭地点时同时去除人工活动标题。待部署后供现有授权直接读取，详见[透明体验迭代](透明体验迭代-0.8.0.md)。当前生产服务端0.8.1，本地0.8.2待部署，原5个只读工具保持兼容，增加行为依据、独立电脑后台活动、空间身份与不确定性。地点为stay-v2.1，生产行为为behavior-v2.1。正式SDK及当前聊天日报／周报均已验证；原授权保留。X1000.4.1的真实应用流量已入库，可在后续日报／周报作为带时间分辨率说明的行为证据读取。

我的空间使用`https://selfview.tiantaishiju.top/mcp`，她的空间使用`https://selfview.tiantaishiju.top/s/partner/mcp`。每个地址分别授权，网页登录切换不会切换已有聊天连接；她首次需在网页修改临时密码后再授权。详细范围见[第二轮](第二轮迭代与独立空间-0.7.1.md)。

include_locations=false同时移除地点及活动自由文本；日报最多120段、周报每天最多24段，截断显式标记。优先保留已确认和较长的活动后按时间排列，完整数据可在各自空间下载AI日志。下面的账号安装记录是原空间的历史验证。

接口已部署，并已通过真实HTTPS、OAuth和官方MCP客户端调用。当前Robert Brown（Plus）账号的[Self View私有插件](https://chatgpt.com/plugins/plugin_asdk_app_6ad3abaf1ffc81919b7d99c2bb4eb7be)已创建、安装并完成本人确认的只读授权，网站设置页可见有效授权与访问时间。10月18日已在当前聊天直接调用全部5个工具并收到有效结果：日报2026-10-18、周报2026-10-12至18、同步状态和日报检索／读取；电脑时长和后台证据保持独立，并继续提供给 AI。旧试用页“无法加载此回复”只保留为当时的显示异常。

ChatGPT页面显示的插件包装版本1.0.0由平台管理，与Self View网站／服务端0.7.1、Android和Windows版本分别计数。

## 连接信息

| 项目 | 填写内容 |
| --- | --- |
| 名称 | Self View |
| MCP URL | `https://selfview.tiantaishiju.top/mcp` |
| 连接方式 | 远程 Streamable HTTP |
| 认证 | OAuth，支持动态客户端注册 DCR |
| 权限 | `selfview.read`，只读 |
| 接入说明 | [网站接入说明](https://selfview.tiantaishiju.top/mcp-info) |
| 授权管理 | [设备 → ChatGPT 只读连接](https://selfview.tiantaishiju.top/?view=devices) |

## 在 ChatGPT 中完成一次连接

1. 打开 ChatGPT 的插件／应用管理，选择添加自定义 MCP 服务器。可参照[官方接入步骤](https://developers.openai.com/plugins/deploy/connect-chatgpt)；具体界面以账号实际显示为准。
2. 填写名称、完整 MCP URL，认证选择 OAuth。使用自动发现和动态注册时，不需要手填 Client ID、Client Secret，也不要在 ChatGPT 的配置中填写网站访问密码。
3. 按 ChatGPT 当前界面完成自定义服务器的创建／安装。此功能受账号和工作区策略影响；入口不可用时，检查自定义 MCP 权限。
4. 浏览器跳到 `selfview.tiantaishiju.top` 的只读授权页面。在自己的网站中登录，确认允许读取应用时长、电脑独立时长、地点停留／顺序和同步状态。
5. 返回 ChatGPT，检查能发现下列工具。新建聊天，用 `@` 选择 Self View 后提问。

不要把“用浏览器直接打开 `/mcp` 得到401”误认为故障：它是协议接口，未认证访问应返回 OAuth challenge；给人阅读的页面是 `/mcp-info`。

## 提问示例

- 我昨天手机用了多久？哪些应用占用时间最多？
- 查看2026年10月16日的使用情况，手机和电脑分别列出。
- 汇总本周每天的手机时长，指出缺少记录的日期。
- 上周在图书馆、二号教学楼和6号学生公寓分别停留了多久？哪些停留定位不够确定？
- 电脑前台运行时间和检测到键鼠交互的时间差多少？
- 手机最近一次同步是什么时候？现在的数据可能滞后吗？
- 昨晚预估睡了多久，使用结束和早上首次使用分别是什么时间？
- 本周每天的预估睡眠间隔和平均值是多少？哪些日期缺记录？
- 今天排除夜间和午休后，在寝室待了多久，还剩多少参考额度？
- 本周哪些天寝室白天停留超过2小时？哪些日期定位不足或可能超限？

## 可用工具

| 工具 | 输入与返回 |
| --- | --- |
| `get_daily_summary` | `date` 为 `YYYY-MM-DD`，留空为今天；返回手机总时长、小时分布、应用排行、电脑独立统计、预估睡眠、停留和同步状态 |
| `get_weekly_summary` | `date_in_week` 为该周已经到来的任一天，留空为本周；按北京时间周一至周日汇总，列出每天、预估睡眠平均值及缺少记录的日期 |
| `get_sync_status` | 设备最近收到数据、应用采集边界、已接收位置、后台任务和队列快照 |
| `search` | 支持日期及今天／昨天／本周／上周，返回日报或周报标识；不是全历史全文搜索 |
| `fetch` | 读取 `search` 返回的 `day:YYYY-MM-DD` 或 `week:YYYY-MM-DD` 标识，不接受 URL、文件路径或 SQL |

日报和周报的 `top_apps` 范围为1至50，默认20；`include_locations=false` 可省略地点内容。日期按 Asia/Shanghai 计算，不查询未来日期。周报最多读取7天，本周不纳入尚未到来的日期。

手机总量按 Android 前台时段的并集计算；电脑不加入手机总量。电脑同时提供前台窗口与交互活跃时长，不能把无人值守前台运行全部当作本人使用。

周平均只按有手机前台记录的日期计算，无记录时为 null；缺失日期不当作0稀释均值。有记录不代表全天完整。停留、地点顺序属于位置样本的派生结果，带精度与缺样说明；不返回原始经纬度，也不补造出行路线。

`sleep`是独立统计：夜间最后一次使用结束到早上首次使用的手机间隔，按早上日期归属。日报返回估算时长、两端时间、状态、默认窗口、规则与提示；周报仅按成功估算的夜数计算平均，另外列出缺失和等待日期，每天的结果也会保留。缺少一端为null，不等于0小时或没有睡眠。睡眠估算不依赖地点内容，`include_locations=false`时仍会返回。

0.4.4的`wake_at`表示有效起床时间；网站手动修正后`wake_source=manual`，`interruptions`列出中途醒来，`awake_seconds`是扣除的已记录用机时长。`first_phone_use_start`仍是原始首次使用，不能把它覆盖手动起床。修正只能在网站使用所有者登录完成；MCP没有写入工具。

0.4.5新增`dorm_limit`：每天定位支持的寝室停留扣除22:00–08:00和配置午休，累计最多7200秒。日报给出已记录、剩余、超出、模糊量和缺失说明；周报给出每天及超限／可能超限／缺记录日期。`include_locations=false`保留数字和规则摘要，省略地点名称及ID。规则修改只在网站所有者登录下进行，工具仍只读。

## 认证和撤销

- 使用官方 Python MCP SDK 2.3.0 的协议、OAuth 请求校验和 S256 PKCE；授权服务与 MCP Bearer 校验分别配置。
- OAuth 资源固定为本接口，权限仅 `selfview.read`。网站 Cookie、采集端上传凭据和 MCP 凭据分别使用；MCP Bearer 不能调用网站管理接口或修改采集设备。
- 公共 OAuth 客户端使用 `none` + PKCE；生产动态注册只接受当前 ChatGPT 的 HTTPS 回调地址，逐个精确绑定注册的回调。
- 授权码有效2分钟且只能兑换一次；访问凭据最长1小时；刷新凭据最长30天并轮换；一次授权最长90天。
- 授权、授权码和凭据摘要持久化在现有 SQLite 的独立表中。服务重启不清除授权，数据库不保存原始访问／刷新凭据。
- 在网站“设置 → ChatGPT 只读连接”撤销后，访问和刷新立即失效；手机上传、Windows 采集及网站登录保留。
- 默认重设网站密码会撤销网站会话和 MCP 授权；显式 `--keep-sessions` 会保留它们。

授权会允许 ChatGPT 在调用工具时获得相应摘要。请在确实准备分享这些数据的 ChatGPT 账号中连接。授权页面不会自动创建外部账户，也不会改变网站现有的30天记住登录功能。

## 实现与维护

| 文件 | 职责 |
| --- | --- |
| `server/report_data.py` | 从原网页统计中提取的共享实现，网站和 MCP 使用同一口径 |
| `server/mcp_reports.py` | 只读 SQLite 快照、日报／周报汇总、位置摘要与输出过滤 |
| `server/mcp_auth.py` | 本人授权、持久化授权码／凭据、刷新和撤销 |
| `server/mcp_interface.py` | 官方 SDK 工具、OAuth 发现与处理器、网站授权管理接口 |
| `tests/test_mcp.py` | 认证、重放、刷新、撤销、日期／统计、官方 SDK 的新协议回归 |
| `tools/verify-mcp.py` | 正式 HTTPS 和真实数据的5工具验收；测试授权在 finally 中撤销 |

```powershell
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe tools/verify-mcp.py
```

验收脚本从本机私有密码文件读取网站密码，只输出结果和计数，不打印授权码、令牌、个人应用或位置。它在本机检查回调中的测试码，不向 ChatGPT 发送测试码，不能代替 ChatGPT 账号中的真实连接验收。

继续复用现有 systemd 服务与 SQLite WAL，不增加单独守护进程或定时预计算。Nginx `/mcp` 单独关闭代理缓冲；工具请求读取最多7天，空闲时不持续扫描数据。上线后的服务内存快照约72MiB，属于单次运行快照，不是长期性能保证。

0.4.0升级前通过 SQLite 备份接口保留 `~/selfview/data/pre-mcp-20261017.db`。MCP 新增表只存客户端和授权状态，不修改原设备身份、原应用／位置记录或4个保存地点。该轮采集端维持0.3.1；后续定位与重试修复包已更新至0.3.3。

## 已完成的验证

- 0.4.0的 **43项 Python 测试通过**，包含上一版30项回归及13项 MCP 测试；0.4.1完整回归为51项。
- OAuth发现、未授权401、CSRF、受限回调、错误资源、错误PKCE、授权码过期／并发兑换／重放、访问过期、刷新轮换、撤销与密码重设已覆盖。
- 单独验证了官方SDK客户端使用 `server/discover` 协商并读取周报，同时保留2025版协议初始化兼容测试。
- 正式 HTTPS 的5个工具均已用服务器真实数据调用；独立测试授权已撤销，撤销后401已读回。
- 0.4.2实际完成ChatGPT私有插件安装、OAuth跳转与有效授权读回；真实接入发现并修复HTML `no-referrer`导致表单`Origin:null`被拒绝的问题。HTML使用`strict-origin`，跳转仍为`no-referrer`，保留来源／CSRF／PKCE。
- 0.4.2完整回归59项Python通过，正式SDK五工具、刷新与撤销通过。
- 10月18日在当前聊天真实调用 `get_daily_summary`、`get_weekly_summary`、`get_sync_status`、`search`、`fetch`，全部返回成功；验证日报日期、周一至周日边界、2台设备、非空报告和电脑不计入手机总量。日报／周报验收设置 `include_locations=false`、`top_apps=1`；本机证据仅保存成功状态、日期与计数，不保存应用明细或位置。记录位于 `.local/review-20261018/connector-live-20261018.json`。旧试用对话的显示问题没有作为成功依据。
- 0.4.3完整回归77项Python通过；正式SDK的5个工具、新增睡眠字段、刷新和撤销通过。当前聊天日报／周报也已真实返回`sleep`，核对每日两端时间差、周平均仅含有效估算夜、电脑独立口径。证据为 `.local/sleep-iteration/mcp-sdk.log` 和 `mcp-chat.json`。
- 0.4.4完整回归93项Python通过，正式SDK的5工具、起床修正字段、刷新和撤销通过；当前聊天日报和周报均已返回`wake_at`、`wake_source`和`interruptions`，手机／电脑口径保留。持久化修改、补传、周均值与恢复使用独立测试数据验证，未改动生产个人睡眠；证据为 `.local/sleep-wake-20261020/`。
- 0.4.5完整回归119项Python通过；官方SDK正式HTTPS的5工具、寝室日报／周报字段、刷新和撤销通过。本轮未使用当前聊天直调。`include_locations=false`省略地点名及ID的行为已测试；超限、午休保存与历史重算使用独立合成数据。证据为`.local/dorm-limit-20261024/`。

官方依据：[连接和测试 MCP](https://developers.openai.com/plugins/deploy/connect-chatgpt)、[OAuth认证要求](https://developers.openai.com/plugins/build/auth)、[官方 Python SDK](https://github.com/modelcontextprotocol/python-sdk)。
