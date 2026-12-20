# BuddySpeak

**任务跑完了，让 AI 用真人语音告诉你结果 —— CodeBuddy / WorkBuddy 的任务完成语音播报。**

你开了三四个任务，正低头看书，哪个先跑完？谁在等你拍板？不用盯屏幕：任务一结束，BuddySpeak 会先响一声提示音，再用自然中文把**任务标题 + 结论简报**念出来。多个任务陆续完成时排队播报，一个说完再下一个，绝不打架。

支持 **CodeBuddy IDE / 命令行** 和 **WorkBuddy**，音色、客户端开关、任务标签开关、播报记录全部收在一个本地控制面板里。

> 本项目只在本机运行：面板服务只监听 `127.0.0.1`，音频合成走微软 Edge 的免费在线语音接口（edge-tts），不涉及任何账号令牌或云端存储。

---

## 功能一览

- **任务完成播报**：挂在 CodeBuddy / WorkBuddy 的 `Stop` / `FinalStop` 钩子上，任务一结束自动触发。
- **先说标题，再说结论**：从会话记录里找任务标题（自定义标题 > AI 生成的标题 > 首句提问 > 项目目录名），念成「任务完成，<标题>。<结论简报>」。
- **排队不打架**：所有播报进同一个队列，单个后台 worker 依次消费；多个任务同时完成时按到达顺序逐个播报。
- **音色自选**：14 个中文音色（普通话 / 方言 / 港澳台），带性别与风格说明，面板里点「试听」立刻听。
- **分客户端开关**：只想听 CodeBuddy 的、不想听 WorkBuddy 的，单独关掉即可。
- **任务标签开关**：面板列出最近的任务（标签 + 所属客户端），每个任务可单独开关播报；还支持按标题关键词 / 目录 / 任务 ID 的黑白名单。
- **控制面板**：一个本地网页（用 Edge/Chrome 的应用模式打开，像独立小 App）：音色 & 试听、客户端开关、任务标签、排队状态、播报记录、测试播报、清空记录。

## 接口

- 控制面板：`panel/index.html`（由 `panel_server.py` 提供，只监听 `127.0.0.1`）
- HTTP 接口：`GET /state`、`GET /tasks`、`GET /history`、`GET /config`、`POST /set_config`、`POST /set_client`、`POST /toggle_task`、`POST /preview`、`POST /test`、`POST /clear_history`

---

## 环境要求

| 依赖 | 说明 |
| --- | --- |
| Python 3.10+ | Windows / macOS / Linux 都行，建议装 64 位 |
| `edge-tts` | 免费的微软神经语音，`pip install edge-tts` |
| `ffplay` | 来自 FFmpeg，用来播放合成好的音频。Windows：`winget install Gyan.FFmpeg` 或去 ffmpeg.org 下载；macOS：`brew install ffmpeg`；Linux：`apt install ffmpeg` |
| `websockets`（可选） | 装了面板实时推送；没装面板会自动改成每 2 秒轮询，一样能用 |

> Windows 的钩子命令用 Git Bash 执行，所以需要本机装了 Git for Windows（一般都有）。macOS / Linux 用系统 `sh`。

## 安装

```bash
git clone https://github.com/<你的 GitHub 用户名>/BuddySpeak.git
cd BuddySpeak
python -m pip install -r requirements.txt
python setup.py
```

`setup.py` 会做三件事：

1. 在 `~/.workbuddy/settings.json`、`~/.codebuddy/settings.json`（存在哪个挂哪个）里写入 `Stop` / `FinalStop` 钩子；
2. 打印钩子命令，方便你核对；
3. 检查 `edge-tts`、`ffplay` 是否就绪，并显示数据目录位置。

**装完要重启 CodeBuddy / WorkBuddy** 才会加载新钩子；部分版本还会在 `/hooks` 面板里等你点一下「确认」。

### 其他命令

```bash
python setup.py --status     # 只看当前钩子状态，不改文件
python setup.py --uninstall  # 只摘掉 BuddySpeak 自己那条钩子
python speak.py --test       # 来一条测试播报
```

### 打开控制面板

- **Windows**：双击 `panel.vbs`（无窗口，后台起服务并打开面板；启动日志在 `~/.buddyspeak/panel_launcher.log`）。双击第二次不会开新窗口，而是把已经开着的面板调到前台。
- **Windows 备选**：双击 `panel.bat`（会带一个黑窗口，排错时用）。
- **任意系统**：`python panel_server.py`，或者 `python panel_server.py --no-open` 只打印地址不自动开浏览器。

---

## 配置

配置文件在 **`~/.buddyspeak/config.json`**（首次运行自动生成；可用环境变量 `BUDDYSPEAK_HOME` 换目录）。面板里改的就是这个文件，也可以手动编辑。

| 字段 | 默认值 | 作用 |
| --- | --- | --- |
| `enabled` | `true` | 总开关 |
| `client_enabled` | `{"CodeBuddy": true, "WorkBuddy": true}` | 每个客户端单独开关 |
| `voice` | `zh-CN-XiaoxiaoNeural` | 音色 ID（面板里 14 个可选） |
| `rate` | `-10%` | 语速（`+20%` / `-10%` 这样写） |
| `volume` | `-5%` | 音量 |
| `max_chars` | `200` | 简报最多念多少字，超出截断 |
| `play_ding` | `true` | 播报前先响提示音 |
| `announce_title` | `true` | 播报时先念任务标题 |
| `title_max_chars` | `30` | 标题最多念多少字 |
| `title_announce_prefix` | `"任务完成，"` | 标题前的固定前缀 |
| `silent` | `false` | 静音模式：只进队列记录、不出声 |
| `cwd_blacklist` | `[]` | 路径包含这些片段的项目不播 |
| `title_blacklist` / `title_whitelist` | `[]` | 标题关键词黑/白名单 |
| `task_blacklist` / `task_whitelist` | `[]` | 按 session_id 关掉 / 只看这些任务 |
| `task_whitelist_mode` | `false` | 打开后只播白名单里的任务 |
| `timeout_sec` | `55` | 单次播报超时 |
| `clients` | 见下 | 面板里显示的客户端列表 |

`clients` 默认是：

```json
[
  {"key": "CodeBuddy", "name": "CodeBuddy", "icon": "C", "desc": "CodeBuddy IDE / 命令行里的对话", "projects_dir": "~/.codebuddy/projects"},
  {"key": "WorkBuddy", "name": "WorkBuddy", "icon": "W", "desc": "WorkBuddy 里的任务", "projects_dir": "~/.workbuddy/projects"}
]
```

面板的「任务标签」页就是扫这些 `projects_dir` 找最近的会话和它们的标题。想加别的客户端，往这个数组里加一行即可。

## 命令行里的环境变量

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `BUDDYSPEAK_HOME` | `~/.buddyspeak` | 数据目录（配置、队列、日志都在这里） |
| `BUDDYSPEAK_PORT` | `8737` | worker 的本地 ping 端口（只在 `127.0.0.1`） |

---

## 它是怎么工作的

```
任务结束
   │
   ▼
CodeBuddy / WorkBuddy  →  执行 Stop / FinalStop 钩子（bash speak.sh <python>）
   │                        stdin = JSON（session_id / cwd / 最后一条回复 / transcript_path）
   ▼
speak.py
   ├─ 读配置、判断该不该播（总开关/客户端开关/黑白名单/标题）
   ├─ 解析任务标题（customTitle > aiTitle > 首句提问 > 目录名）
   ├─ 把播报任务写成 jobs/inbox/xxx.json（原子写入）
   └─ 若 worker 没在跑，就后台拉起（不抢走控制台、不弹窗），然后立刻退出
                              │
                              ▼
                     worker（单实例，锁文件 + 本地 ping 端口）
                       依次取队列 → edge-tts 合成 mp3 → ffplay 播放
                       空闲 8 秒自动退出
```

要点：

- **hook 必须秒退**：IDE 等 hook 返回才开始下一轮，所以 `speak.py` 入队后立即 `os._exit`，播报全在后台 worker 里做。
- **队列靠文件**：所有任务写进同一个 `jobs/inbox`，worker 用 `worker.lock`（`O_CREAT|O_EXCL`）保证全机只有一个，播完写 `done.log`。
- **面板**：`panel_server.py` 只监听 `127.0.0.1` 随机端口，负责改配置、扫描任务标签、读队列/历史；有 `websockets` 就推，没有就轮询。

### 数据目录里有什么

```
~/.buddyspeak/
├── config.json          # 配置（面板读写）
├── done.log             # 每条播报的结果记录
├── worker.log           # worker 启动/异常日志
├── panel_url.txt        # 当前面板地址（单实例用）
├── panel_error.log      # 面板崩溃时的堆栈（无窗口运行时排查用）
├── panel_launcher.log   # panel.vbs 启动记录
├── jobs/
│   ├── inbox/           # 待播队列
│   ├── done/            # 已播任务存档
│   └── worker.lock      # worker 运行时的锁
└── browser-profile/     # 面板窗口的独立浏览器资料目录
```

## 常见问题

- **双击 `panel.vbs` 没反应？** 先看 `~/.buddyspeak/panel_launcher.log`（没这个文件说明 vbs 没跑起来，可能被安全软件拦了）；再看 `panel_error.log`。也可以在仓库目录里执行 `python panel_server.py` 看真实报错。
- **装完钩子没声音？** 重启 IDE；检查 `python setup.py --status`；用 `python speak.py --test` 单测播报链路；再看 `~/.buddyspeak/done.log` 和 `worker.log`。
- **接不到数据 / 显示 `GET /tasks` 报错？** 确认 `clients` 里的 `projects_dir` 指向真实存在的会话目录。
- **多个任务同时结束会不会乱？** 不会，全部进同一个队列排队。

## 许可

[MIT](LICENSE)。欢迎 Issue、PR，或者直接 fork 改成你自己的播报风格。
