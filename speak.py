#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
任务完成语音播报 —— 挂在 CodeBuddy / WorkBuddy 的 Stop / FinalStop hook 上。

v2（2026-12-20 重写）
- 不再往 stdout 打印任何东西（旧版 print('{}') 会让 IDE 误以为 hook 要续跑，
  报 "Harness turn is still running after the stop request"）。调试信息只写日志文件。
- 每次任务完成 = 往「队列」里放一个任务（jobs/inbox 下的 JSON 文件），
  由后台单例 worker 依次合成 + 播放，因此多个任务陆续完成时会自动排队，不会打架。
- 播报前先念会话标题（IDE 标签页名：custom-title 优先，其次 ai-title）。
- 支持：按客户端开关（CodeBuddy / WorkBuddy 各自独立）、按会话/任务标题开关、
  按目录黑名单、音色/语速可调。

用法：
  python speak.py            # hook 入口：从 stdin 读 hook JSON，入队后立刻返回
  python speak.py --worker   # 内部：队列 worker（自动拉起，无需手动）
  python speak.py --test     # 立刻来一条测试播报
"""
import sys
import os
import io
import json
import time
import re
import shutil
import socket
import subprocess
import threading

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))


def _base_dir():
    """数据目录（配置 / 队列 / 日志）：默认 ~/.buddyspeak，可用 BUDDYSPEAK_HOME 覆盖。"""
    base = os.environ.get("BUDDYSPEAK_HOME") or os.path.join(os.path.expanduser("~"), ".buddyspeak")
    base = os.path.abspath(os.path.expanduser(base))
    try:
        os.makedirs(base, exist_ok=True)
    except Exception:
        pass
    return base


DATA_DIR = _base_dir()
CFG_PATH = os.path.join(DATA_DIR, "config.json")
LOG_PATH = os.path.join(DATA_DIR, "done.log")
WORKER_LOG = os.path.join(DATA_DIR, "worker.log")
JOBS_DIR = os.path.join(DATA_DIR, "jobs")
INBOX_DIR = os.path.join(JOBS_DIR, "inbox")
DONE_DIR = os.path.join(JOBS_DIR, "done")
WORKER_LOCK = os.path.join(JOBS_DIR, "worker.lock")
WORKER_PORT = int(os.environ.get("BUDDYSPEAK_PORT") or 8737)
PYTHON = sys.executable

os.makedirs(INBOX_DIR, exist_ok=True)
os.makedirs(DONE_DIR, exist_ok=True)

DEFAULT_CFG = {
    "enabled": True,
    "client_enabled": {"CodeBuddy": True, "WorkBuddy": True},
    "voice": "zh-CN-XiaoxiaoNeural",
    "rate": "-10%",
    "volume": "-5%",
    "max_chars": 200,
    "play_ding": True,
    "ding": "C:\\Windows\\Media\\Windows Notify System Generic.wav",
    "announce_title": True,
    "title_max_chars": 30,
    "title_announce_prefix": "",
    "log": True,
    "silent": False,
    "timeout_sec": 55,
    "cwd_blacklist": [],
    "task_blacklist": [],          # 会话 id 黑名单（面板里关掉标签 = 加到这里）
    "task_whitelist_mode": False,  # True 时只播 task_whitelist 里的会话
    "task_whitelist": [],
    "title_blacklist": [],         # 标题关键词黑名单
    "title_whitelist": [],
}

DEFAULT_CLIENTS = [
    {"key": "CodeBuddy", "name": "CodeBuddy", "icon": "C",
     "desc": "CodeBuddy IDE / 命令行里的对话", "projects_dir": "~/.codebuddy/projects"},
    {"key": "WorkBuddy", "name": "WorkBuddy", "icon": "W",
     "desc": "WorkBuddy 里的任务", "projects_dir": "~/.workbuddy/projects"},
]

DEFAULT_CFG["clients"] = DEFAULT_CLIENTS
DEFAULT_CFG["ding"] = ("C:\\Windows\\Media\\Windows Notify System Generic.wav"
                       if os.name == "nt" else "")
DEFAULT_CFG["title_announce_prefix"] = "任务完成，"


# ---------------------------------------------------------------- 配置
def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        with io.open(CFG_PATH, "r", encoding="utf-8") as f:
            user = json.load(f)
            if isinstance(user, dict):
                base = dict(cfg.get("client_enabled") or {})
                base.update(user.get("client_enabled") or {})
                cfg.update(user)
                cfg["client_enabled"] = base
    except Exception:
        pass
    if not isinstance(cfg.get("clients"), list) or not cfg["clients"]:
        cfg["clients"] = DEFAULT_CLIENTS
    return cfg


# ---------------------------------------------------------------- 文本清洗
def clean_text(text):
    if not text:
        return ""
    text = re.sub(r"```.*?```", " 代码略 ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.M)
    text = re.sub(r"^\s*>\s?", "", text, flags=re.M)
    text = re.sub(r"^\s*\|?[\s:\-\|]+\|[\s:\-\|]*$", "", text, flags=re.M)
    text = text.replace("|", " ")
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.M)
    text = re.sub(r"(\*\*|__)(.*?)\1", r"\2", text)
    text = re.sub(r"(?<!\*)\*(?!\*)(.*?)(?<!\*)\*(?!\*)", r"\1", text)
    text = re.sub(r"~~(.*?)~~", r"\1", text)
    text = re.sub(r"^\s*[-*_]{3,}\s*$", "", text, flags=re.M)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


def truncate(text, limit, ellipsis="……"):
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    head = text[:limit]
    for sep in ("。", "！", "？", ".", "!", "?", "\n"):
        idx = head.rfind(sep)
        if idx >= limit * 0.5:
            return head[: idx + 1]
    return head.rstrip() + ellipsis


def normalize_speech(text):
    """把适合看的内容改成适合听的：去掉 emoji，换行并成停顿。"""
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]", "", text)
    text = text.replace("\n", "，")
    text = re.sub(r"[，,]{2,}", "，", text)
    text = re.sub(r"[，,。！？；：、]{2,}", lambda m: m.group(0)[0], text)
    return text.strip("，, ")


# ---------------------------------------------------------------- 标题解析
def _parse_title_line(raw):
    """从一行里抠 customTitle / aiTitle（先按字节粗筛，再解析这一行）。"""
    try:
        o = json.loads(raw)
    except Exception:
        return None, None
    t = o.get("type")
    if t == "custom-title" and o.get("customTitle"):
        return "custom", o["customTitle"]
    if t == "ai-title" and o.get("aiTitle"):
        return "ai", o["aiTitle"]
    return None, None


def _read_tail_jsonl(path, max_bytes=400000):
    """找 custom-title / ai-title。
    记录位置不固定（用户改标题可能发生在很早以前，文件后期又变大），
    所以不解析整份 JSON，直接对全文做字节子串定位，只解析命中的那几行。"""
    custom = None
    ai = None
    try:
        with io.open(path, "rb") as fh:
            buf = fh.read()
    except Exception:
        return None, None
    try:
        for key, kind in ((b'"customTitle"', "custom"), (b'"aiTitle"', "ai")):
            idx = 0
            while True:
                idx = buf.find(key, idx)
                if idx < 0:
                    break
                # 只出现一个，往后找行尾，解析整行
                ls = buf.rfind(b"\n", 0, idx) + 1
                le = buf.find(b"\n", idx)
                if le < 0:
                    le = len(buf)
                line = buf[ls:le]
                if b'"custom-title"' in line or b'"ai-title"' in line:
                    try:
                        o = json.loads(line)
                    except Exception:
                        o = None
                    if o:
                        val = o.get("customTitle") if kind == "custom" else o.get("aiTitle")
                        if val:
                            if kind == "custom":
                                custom = val
                            else:
                                ai = val
                idx = le
    except Exception:
        pass
    return custom, ai


def find_session_file(session_id):
    """在 ~/.codebuddy/projects 和 ~/.workbuddy/projects 里找会话 jsonl。"""
    if not session_id:
        return None
    home = os.path.expanduser("~")
    for root in (os.path.join(home, ".codebuddy", "projects"), os.path.join(home, ".workbuddy", "projects")):
        if not os.path.isdir(root):
            continue
        try:
            for proj in os.listdir(root):
                p = os.path.join(root, proj, session_id + ".jsonl")
                if os.path.exists(p):
                    return p
        except Exception:
            continue
    return None


_LEAD_PATTERNS = [
    r"^@\S+\s*",                                  # @skill:xx 前缀
    r"^(你好|您好|嗨|hi|hello|在吗|在不在)[\s，,。！!？?~]*",
    r"^(这是|请|帮我|帮忙|麻烦|能不能|可以|给我|我想|我要|我需要|你)[\s，,：:]*",
]


def _clean_fallback_title(s):
    """把第一句用户消息收拾成像标题的短句：去 markdown、去寒暄/指令头、按标点截断。"""
    s = re.sub(r"<system-reminder.*?</system-reminder>", "", s, flags=re.S)
    s = re.sub(r"<[^>]+>", "", s)
    s = s.replace("**", "").replace("__", "").replace("`", "").replace("#", " ")
    s = re.sub(r"\s+", " ", s).strip()
    for _ in range(4):
        before = s
        s = re.sub(r"^@\S+\s*", "", s)
        s = re.sub(r"^(?:你好|您好|嗨|hi|hello|在吗|在不在)[\s，,。！!？?~]+", "", s, flags=re.I)
        s = re.sub(r"^(?:这是|请|帮我|帮忙|麻烦|能不能|可以|给我|我想|我要|我需要|你)(?=[\s，,：:])[\s，,：:]*", "", s)
        s = re.sub(r"^(?:这是|请|帮我|帮忙)(?=[\u4e00-\u9fff])", "", s)
        s = re.sub(r"^(?:你好|您好|嗨|hi|hello)[\s，,。！!？?~]*$", "", s, flags=re.I)
        s = s.strip(" ，,：:。！!？?~")
        if s == before:
            break
    if s.lower() in ("你好", "您好", "hi", "hello", ""):
        return ""
    # 取第一句（遇到问号/逗号/句号就截），太短再往后补
    m = re.match(r"(.{6,}?)(?:[。！？!?，,；;\n]|$)", s)
    cut = m.group(1) if m else s
    cut = cut.strip("，,：: ")
    if len(cut) < 4:
        cut = s
    return cut


def fallback_title_from_file(path, cwd_hint=""):
    """会话里没有标题记录时：用第一句用户消息兜底，再不行用目录名。"""
    first_user = ""
    try:
        with io.open(path, "r", encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f):
                if i > 60:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                role = str(o.get("role") or (o.get("message") or {}).get("role") or "").lower()
                if role != "user":
                    continue
                content = o.get("content")
                if content is None:
                    content = (o.get("message") or {}).get("content")
                if isinstance(content, list):
                    parts = []
                    for c in content:
                        if isinstance(c, dict) and c.get("type") in ("input_text", "text", None):
                            parts.append(str(c.get("text") or ""))
                    raw = " ".join(parts)
                else:
                    raw = str(content or "")
                s = _clean_fallback_title(raw)
                if len(s) >= 4 and not s.startswith("http"):
                    first_user = s
                    break
    except Exception:
        pass
    if first_user:
        return truncate(first_user, 24, ellipsis=""), "msg"
    cwd = cwd_hint
    if cwd:
        base = os.path.basename(cwd.rstrip("\\/"))
        if base:
            return base, "cwd"
    return "", "none"


def get_session_title(payload):
    """返回 (title, source)。优先级：自定义标题 > AI 标题 > 首句提问 > 工作目录名。"""
    tp = payload.get("transcript_path")
    custom = ai = None
    if tp and os.path.exists(tp):
        custom, ai = _read_tail_jsonl(tp)
    if not custom and not ai:
        f = find_session_file(payload.get("session_id"))
        if f:
            custom, ai = _read_tail_jsonl(f)
            tp = tp or f
    if custom:
        return custom.strip(), "custom"
    if ai:
        return ai.strip(), "ai"
    if tp and os.path.exists(tp):
        t, src = fallback_title_from_file(tp, str(payload.get("cwd") or ""))
        if t:
            return t, src
    cwd = str(payload.get("cwd") or "")
    if cwd:
        base = os.path.basename(cwd.rstrip("\\/"))
        if base:
            return base, "cwd"
    return "", "none"


def get_last_reply(payload):
    for key in ("last_assistant_message", "lastAssistantMessage", "message", "last_message", "summary", "text"):
        v = payload.get(key)
        if isinstance(v, str) and v.strip():
            return v
    tp = payload.get("transcript_path")
    if tp and os.path.exists(tp):
        try:
            last = ""
            with io.open(tp, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    msg = obj.get("message") or {}
                    role = msg.get("role") or obj.get("role") or obj.get("type")
                    if str(role).lower() in ("assistant", "ai"):
                        content = msg.get("content")
                        if isinstance(content, list):
                            parts = []
                            for c in content:
                                if isinstance(c, dict) and c.get("type") in ("text", None):
                                    parts.append(str(c.get("text") or ""))
                            s = "\n".join(parts)
                        else:
                            s = str(content or "")
                        if s.strip():
                            last = s
            return last
        except Exception:
            return ""
    return ""


# ---------------------------------------------------------------- 播放
def find_ffplay():
    cand = shutil.which("ffplay")
    if cand:
        return cand
    for p in (
        os.path.expanduser(r"~\AppData\Local\Microsoft\WinGet\Links\ffplay.exe"),
        r"C:\ProgramData\chocolatey\bin\ffplay.exe",
        r"C:\ffmpeg\bin\ffplay.exe",
        r"C:\Program Files\ffmpeg\bin\ffplay.exe",
        "/opt/homebrew/bin/ffplay",
        "/usr/local/bin/ffplay",
        "/usr/bin/ffplay",
    ):
        if os.path.exists(p):
            return p
    return None


def synthesize(text, voice, rate, volume, out_path):
    import edge_tts
    comm = edge_tts.Communicate(text, voice=voice, rate=rate, volume=volume)
    comm.save_sync(out_path)
    return os.path.getsize(out_path)


def ffplay_file(path, volume=80, timeout=60):
    ffplay = find_ffplay()
    if not ffplay:
        try:
            os.startfile(path)  # type: ignore
            return True
        except Exception:
            return False
    try:
        subprocess.run(
            [ffplay, "-nodisp", "-autoexit", "-loglevel", "error", "-volume", str(volume), path],
            timeout=timeout,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except Exception:
        return False


def log(path, entry):
    try:
        with io.open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _lock_pid():
    try:
        with io.open(WORKER_LOCK, "r", encoding="utf-8") as f:
            txt = f.read().strip()
        if not txt:
            return -1   # 空文件 = 刚创建、还没写入 pid 的瞬时状态
        return int(json.loads(txt).get("pid", 0))
    except Exception:
        return -1


def is_worker_alive():
    try:
        pid = _lock_pid()
        if pid <= 0:
            return False
        if os.name == "nt":
            out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"], capture_output=True, timeout=5)
            return str(pid) in out.stdout.decode("utf-8", errors="ignore")
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _ping_worker(timeout=4.0):
    """钩子入队后不用忙等：问 worker「活着吗」，活着就一定能取到队列。"""
    return _ping_worker_port(WORKER_PORT, timeout)


def _ping_pid_list(timeout=1.0):
    """执行中的 worker 在 jobs/workers/<pid> 留痕，列出活着的 worker pid。"""
    d = os.path.join(JOBS_DIR, "workers")
    out = []
    try:
        for fn in os.listdir(d):
            if fn.endswith(".pid"):
                try:
                    pid = int(fn[:-4])
                except Exception:
                    continue
                if _proc_alive(pid):
                    out.append(pid)
    except Exception:
        pass
    return out


def _proc_alive(pid):
    try:
        if os.name == "nt":
            out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"], capture_output=True, timeout=5)
            return str(pid) in out.stdout.decode("utf-8", errors="ignore")
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _ping_worker_port(port, timeout=4.0):
    try:
        if port <= 0:
            return False
        sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        sock.sendall(b"ping\n")
        data = sock.recv(2)
        sock.close()
        return data == b"ok"
    except Exception:
        return False


def _mk_worker_lock():
    """原子创建 worker 锁（防止两个任务同时把 worker 拉起来）。"""
    try:
        fd = os.open(WORKER_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        return True
    except Exception:
        return False


def ensure_worker(start=True):
    """确保有 worker 在跑；返回 True 表示已确认 worker 就绪（会等最多几秒）。"""
    try:
        if _ping_worker(1.0):
            return True
    except Exception:
        pass
    if not start:
        return False
    try:
        # Windows 上 CREATE_NO_WINDOW|DETACHED 启动的 worker 会「跟人走」：
        # 调用方进程/控制台消失时它会收到控制台关闭信号一起死。所以用 DETACHED +
        # 禁 Ctrl-C，不带 CREATE_NO_WINDOW，也不重定向 stdio（由 worker 自己 dup2 到 NUL）。
        flags = 0
        if os.name == "nt":
            flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        if _lock_pid() > 0 and is_worker_alive():
            # 锁主人还活着，说明它正在启动中，只需等它就绪，别重复拉起
            pass
        elif not _mk_worker_lock():
            # 别人正在拉起，等它就绪
            pass
        else:
            flags = 0
            if os.name == "nt":
                flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED | NEW_PROCESS_GROUP | CREATE_NO_WINDOW
            subprocess.Popen(
                [PYTHON, os.path.abspath(__file__), "--worker"],
                stdin=subprocess.DEVNULL,
                creationflags=flags if os.name == "nt" else 0,
                close_fds=True,
            )
    except Exception:
        pass
    try:
        subprocess.run(["ping", "-n", "1", "-w", "800", "127.0.0.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
    except Exception:
        pass
    # 等 worker 就绪（最多 12 秒；hook 超时 60 秒足够）
    deadline = time.time() + 20.0
    while time.time() < deadline:
        if _ping_worker(0.4):
            return True
        time.sleep(0.08)
    return False


def enqueue(job):
    name = "%020d_%s.json" % (int(time.time() * 1000), str(job.get("id", "job"))[:12])
    tmp = os.path.join(INBOX_DIR, name + ".tmp")
    final = os.path.join(INBOX_DIR, name)
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(job, f, ensure_ascii=False)
    os.replace(tmp, final)
    return final


# ---------------------------------------------------------------- 规则判断
def _norm_client(payload, cfg):
    """把 hook payload 里的 client 对到配置里的客户端 key。
    未注册的客户端（CLI 等）按第一个客户端（默认 CodeBuddy）算。"""
    clients = cfg.get("clients") or DEFAULT_CLIENTS
    known = [str(c.get("key")) for c in clients if isinstance(c, dict) and c.get("key")]
    raw = str(payload.get("client") or "").strip()
    if raw:
        for k in known:
            if raw.lower() == k.lower():
                return k
    return known[0] if known else "CodeBuddy"


def should_speak(cfg, payload, title):
    """按配置判断要不要播。返回 (ok, reason)。"""
    if not cfg.get("enabled", True):
        return False, "总开关关闭"
    client = _norm_client(payload, cfg)
    cen = cfg.get("client_enabled") or {}
    if not cen.get(client, True):
        return False, "%s 播报已关闭" % client

    cwd = str(payload.get("cwd") or "")
    for bad in cfg.get("cwd_blacklist") or []:
        if bad and bad.lower() in cwd.lower():
            return False, "目录黑名单"
    for bad in cfg.get("title_blacklist") or []:
        if bad and title and bad.lower() in title.lower():
            return False, "标题黑名单关键词"
    if cfg.get("task_whitelist_mode"):
        if payload.get("session_id") not in set(cfg.get("task_whitelist") or []):
            return False, "不在白名单"
    if payload.get("session_id") in set(cfg.get("task_blacklist") or []):
        return False, "该任务已关闭播报"
    if title and (cfg.get("title_whitelist") or []):
        if not any(k and k.lower() in title.lower() for k in cfg.get("title_whitelist") or []):
            return False, "标题不在白名单关键词"
    return True, "ok"


# ---------------------------------------------------------------- hook 处理
def handle_hook(cfg):
    raw = ""
    try:
        if not sys.stdin.isatty():
            raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    except Exception:
        raw = ""
    payload = {}
    if raw.strip():
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"_raw": raw[:500]}
    if not isinstance(payload, dict):
        payload = {}

    text = get_last_reply(payload)
    if not text.strip():
        return 0

    title, title_src = get_session_title(payload)
    sentence = truncate(clean_text(text), int(cfg.get("max_chars") or 200))
    sentence = normalize_speech(sentence)
    if not sentence:
        return 0

    ok, reason = should_speak(cfg, payload, title)
    if not ok:
        if cfg.get("log", True):
            log(LOG_PATH, {
                "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                "session_id": payload.get("session_id"), "event": payload.get("hook_event_name"),
                "client": payload.get("client"), "title": title, "skipped": reason,
            })
        return 0

    if title and cfg.get("announce_title", True):
        t = normalize_speech(truncate(clean_text(title), int(cfg.get("title_max_chars") or 30)))
        prefix = cfg.get("title_announce_prefix") or ""
        body = sentence
        if t and body.startswith(t):
            body = body[len(t):].lstrip("，。 ")
        speak_text = "%s%s。%s" % (prefix, t, body)
    else:
        speak_text = sentence

    job = {
        "id": "%s_%d" % (str(payload.get("session_id") or "s")[:8], int(time.time() * 1000)),
        "ts": time.time(),
        "session_id": payload.get("session_id"),
        "event": payload.get("hook_event_name"),
        "client": _norm_client(payload, cfg),
        "cwd": payload.get("cwd"),
        "reason": payload.get("final_stop_reason") or payload.get("stop_reason"),
        "title": title,
        "title_source": title_src,
        "sentence": sentence,
        "speak_text": speak_text,
        "silent": bool(cfg.get("silent", False)),
    }
    enqueue(job)
    ensure_worker()
    return 0


# ---------------------------------------------------------------- worker
def process_job(job):
    if not job:
        return
    cfg = load_cfg()
    text = job.get("speak_text") or job.get("sentence") or ""
    if not text:
        return
    started = time.time()
    entry = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "session_id": job.get("session_id"),
        "event": job.get("event"), "client": job.get("client"), "cwd": job.get("cwd"),
        "title": job.get("title"), "title_source": job.get("title_source"),
        "emitted": time.strftime("%H:%M:%S", time.localtime(job.get("ts") or time.time())),
    }

    if job.get("silent") or cfg.get("silent", False):
        entry.update({"ok": True, "msg": "silent", "chars": len(text), "preview": text[:80]})
        entry["elapsed"] = round(time.time() - started, 1)
        entry["waited"] = round(started - (job.get("ts") or started), 1)
        if cfg.get("log", True):
            log(LOG_PATH, entry)
        return

    if cfg.get("play_ding", True) and cfg.get("ding") and os.path.exists(cfg["ding"]):
        try:
            ffplay_file(cfg["ding"], volume=70, timeout=10)
        except Exception:
            pass

    voice = job.get("voice") or cfg.get("voice") or DEFAULT_CFG["voice"]
    rate = job.get("rate") or cfg.get("rate") or DEFAULT_CFG["rate"]
    volume = job.get("volume") or cfg.get("volume") or DEFAULT_CFG["volume"]
    out_mp3 = os.path.join(JOBS_DIR, "_play_%d.mp3" % int(time.time() * 1000))
    try:
        synthesize(text, voice, rate, volume, out_mp3)
        entry["chars"] = len(text)
        entry["voice"] = voice
        entry["preview"] = text[:80]
        ok = ffplay_file(out_mp3, volume=80, timeout=int(cfg.get("timeout_sec") or 55))
        entry.update({"ok": ok, "msg": "ok" if ok else "播放器不可用"})
    except Exception as e:
        entry.update({"ok": False, "msg": "TTS/播放失败: %s" % e})
    finally:
        try:
            if os.path.exists(out_mp3):
                os.remove(out_mp3)
        except Exception:
            pass
    entry["elapsed"] = round(time.time() - started, 1)
    entry["waited"] = round(started - (job.get("ts") or started), 1)
    if cfg.get("log", True):
        log(LOG_PATH, entry)


_READY = {"sock": None}


def _serve_ready_once(sock):
    """accept 一个连接并回 ok；没有连接就立即返回 False。"""
    if sock is None:
        return False
    try:
        srv, _ = sock.accept()
    except Exception:
        return False
    try:
        srv.settimeout(1.0)
        try:
            srv.recv(16)
            srv.sendall(b"ok")
        except Exception:
            pass
    finally:
        try:
            srv.close()
        except Exception:
            pass
    return True


def _bind_worker_port():
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", WORKER_PORT))
        sock.listen(16)
        sock.setblocking(False)
        return sock
    except Exception:
        return None


def _detach_stdio():
    try:
        if os.name == "nt":
            dn = open(os.devnull, "rb", 0)
            dnw = open(os.devnull, "wb", 0)
            for fd, src in ((0, dn), (1, dnw), (2, dnw)):
                try:
                    os.dup2(src.fileno(), fd)
                except Exception:
                    pass
    except Exception:
        pass


def run_worker():
    _detach_stdio()
    try:
        if os.path.exists(WORKER_LOCK) and _lock_pid() not in (0, os.getpid()) and is_worker_alive():
            return 0
    except Exception:
        pass
    # 抢占锁：确保同一时刻只有一个 worker 在跑
    acquired = False
    for _ in range(50):
        try:
            fd = os.open(WORKER_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            acquired = True
            break
        except FileExistsError:
            # 锁存在：如果持有者还活着就退出，是僵尸就清掉
            pid0 = _lock_pid()
            if pid0 > 0 and pid0 != os.getpid() and is_worker_alive():
                return 0
            try:
                os.remove(WORKER_LOCK)
            except Exception:
                pass
            time.sleep(0.05)
    if not acquired:
        return 0
    with io.open(WORKER_LOCK, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "ts": time.time()}, f)

    ping_sock = _bind_worker_port()
    _READY["sock"] = ping_sock
    log(WORKER_LOG, {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "dbg": "ping_sock=%s" % bool(ping_sock), "pid": os.getpid()})
    tbody = threading.Thread(target=_run_worker_body, daemon=True)
    tbody.start()
    # 主线程：专责应答 ping，直到 body 结束
    try:
        while tbody.is_alive():
            if ping_sock is not None:
                _serve_ready_once(ping_sock)
            else:
                time.sleep(0.05)
    finally:
        try:
            if ping_sock is not None:
                ping_sock.close()
        except Exception:
            pass
        try:
            if _lock_pid() == os.getpid():
                os.remove(WORKER_LOCK)
        except Exception:
            pass
    return 0


def _run_worker_body():
    import edge_tts  # noqa: F401  预热重型依赖
    last_activity = time.time()
    try:
        while True:
            try:
                files = sorted(f for f in os.listdir(INBOX_DIR) if f.endswith(".json"))
            except Exception:
                files = []
            if not files:
                if time.time() - last_activity > 8:
                    break
                time.sleep(0.15)
                continue
            last_activity = time.time()
            f = os.path.join(INBOX_DIR, files[0])
            job = None
            try:
                with io.open(f, "r", encoding="utf-8") as fh:
                    job = json.load(fh)
            except Exception:
                job = None
            try:
                process_job(job)
            except Exception as e:
                log(WORKER_LOG, {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "err": str(e)})
            try:
                shutil.move(f, os.path.join(DONE_DIR, files[0]))
            except Exception:
                try:
                    os.remove(f)
                except Exception:
                    pass
            try:
                done = sorted(os.listdir(DONE_DIR))
                for old in done[:-200]:
                    try:
                        os.remove(os.path.join(DONE_DIR, old))
                    except Exception:
                        pass
            except Exception:
                pass
    finally:
        pass


if __name__ == "__main__":
    args = sys.argv[1:]
    try:
        if args and args[0] == "--worker":
            sys.exit(run_worker())
        if args and args[0] == "--test":
            enqueue({
                "id": "test_%d" % int(time.time()), "ts": time.time(), "client": "Test",
                "title": "测试播报", "title_source": "test",
                "sentence": "这是一条测试播报，如果你能听到，说明配置没有问题。",
                "speak_text": "测试播报，这是一条测试播报，如果你能听到，说明配置没有问题。",
                "silent": False,
            })
            ensure_worker()
            sys.exit(0)
        rv = handle_hook(load_cfg())
        # 用 os._exit 跳过解释器清理：detached worker（继承不了管道）
        # 若还挂在同组里，正常退出会让 IDE 的管道等 worker 自己 8 秒空闲退出才收到 EOF。
        os._exit(rv)
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)
