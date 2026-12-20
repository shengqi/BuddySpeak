# 更新日志

记录每一次**行为变化**：改了什么、为什么改、有什么取舍。纯样式微调不记。

日期为提交日期（北京时间）。倒序排列，最新在上。

---

## 2026-12-20 · 首个公开版本

### 新增：排队播报、任务标题、控制面板、通用安装器

**为什么**

多个任务同时跑，希望任务结束后有提示音 + 中文语音简报；希望自己选音色、按客户端开关、按任务标签开关；多个任务陆续完成时不能互相打架，最好先念任务标题。

**改了什么**

- `speak.py`
  - 队列化：hook 只负责把播报任务写进 `jobs/inbox/`，立即退出；后台单实例 worker 依次消费。
  - worker 抽成独立线程：主线程只应答本地 ping 端口（8737），合成与播放放到子线程，启动后再拉起不会卡住 hook。
  - worker 用 `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` 启动，不再被调用方控制台带走。
  - 任务标题解析：`customTitle` > `aiTitle` > 首句用户消息 > 目录名；按全文子串定位，避免转义/结构差异漏读。
  - 配置目录从脚本路径改为 `~/.buddyspeak`（`BUDDYSPEAK_HOME` 可覆盖），端口 `BUDDYSPEAK_PORT` 可覆盖。
  - 新增 `clients` 配置（CodeBuddy / WorkBuddy 默认两组），未知客户端也放行、原样显示。
  - 默认前缀改为「任务完成，」；非 Windows 不再强依赖 Windows 提示音。
- `panel_server.py`
  - 纯标准库 HTTP 服务（127.0.0.1 随机端口）+ 可选 websockets 实时推送；没装 websockets 时前端自动降级为轮询。
  - 单实例：端口文件 `panel_url.txt` 还活着就只把已有面板调到前台。
  - 用 Edge/Chrome 的 `--app=` 应用模式打开独立窗口；找不到浏览器退回默认浏览器。
  - 新增 `/state` 的 `clients`、任务标签按 `clients[].projects_dir` 扫描。
  - 无窗口运行时崩溃会把堆栈写进 `panel_error.log`。
- `panel/index.html`
  - 四标签：音色（含试听）、客户端开关、任务标签（逐任务开关）、播报记录；队列条显示待播标题。
  - 没有 WebSocket 时每 2 秒轮询 `/history`、`/state`。
  - 刷新任务扫描时先提示「正在重新扫描…」。
- `setup.py`（新）
  - 通用安装器：写 `Stop` / `FinalStop` 钩子、检查 `edge-tts`/`ffplay`、`--status`、`--uninstall`。
- `panel.vbs`（新，Windows）
  - UTF-16 + BOM，自动找 `.venv` → 常见 `%LOCALAPPDATA%` 安装目录 → PATH；找不到 Python 或启动失败会弹窗并写 `panel_launcher.log`。
- `panel.bat`（新，Windows 备选）
  - 带窗口的前台排错入口。
- `speak.sh`（新）
  - 通用 hook 入口：默认 `python`，可传 python 路径；优先用项目 `.venv`。

**取舍**

- hook 不能往 stdout 输出任何东西，否则 IDE 会认为回合还没结束；所以 `speak.py` 入队后 `os._exit(0)`，日志只落盘。
- 数据目录和代码分离（`~/.buddyspeak`），方便升级代码不丢配置；
- 项目只监听本机回环地址，不做公网接口。
