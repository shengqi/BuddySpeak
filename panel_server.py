#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
BuddySpeak · 控制面板
- 纯本地 HTTP 服务（只监听 127.0.0.1，随机端口），不开公网。
- 装了 websockets 时额外开一个 WebSocket 做实时推送；没装也能用（前端自动改为每 2 秒轮询）。
- 启动：python panel_server.py（或双击 panel.vbs / panel.bat），会用 Edge/Chrome 的应用模式
  （类似独立 App 的窗口）打开面板；找不到就退回系统默认浏览器。
- 功能：选音色（试听）、各客户端分开关、任务标签列表单独开关、排队状态与播报历史、测试播报。
"""
import os
import sys
import io
import json
import time
import threading
import subprocess
import shutil
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

try:
    import asyncio
    import websockets
    HAS_WS = True
except Exception:  # 没装 websockets 也能跑，只是没有实时推送
    HAS_WS = False

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(HERE, "panel")
sys.path.insert(0, HERE)
import speak  # noqa: E402

VOICES = [
    # 普通话
    {"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓", "gender": "女", "style": "温暖自然", "desc": "播报稿、闲聊，最通用", "group": "普通话"},
    {"id": "zh-CN-XiaoyiNeural", "name": "晓伊", "gender": "女", "style": "活泼元气", "desc": "轻松、带点俏皮", "group": "普通话"},
    {"id": "zh-CN-YunxiNeural", "name": "云希", "gender": "男", "style": "阳光沉稳", "desc": "旁白感，年轻", "group": "普通话"},
    {"id": "zh-CN-YunyangNeural", "name": "云扬", "gender": "男", "style": "专业可靠", "desc": "新闻播报感，最正经", "group": "普通话"},
    {"id": "zh-CN-YunjianNeural", "name": "云健", "gender": "男", "style": "激情解说", "desc": "体育解说风，有劲", "group": "普通话"},
    {"id": "zh-CN-YunxiaNeural", "name": "云夏", "gender": "男", "style": "可爱", "desc": "偏低龄、奶声奶气", "group": "普通话"},
    # 方言
    {"id": "zh-CN-liaoning-XiaobeiNeural", "name": "晓北", "gender": "女", "style": "东北话", "desc": "幽默接地气", "group": "方言"},
    {"id": "zh-CN-shaanxi-XiaoniNeural", "name": "晓妮", "gender": "女", "style": "陕西话", "desc": "爽朗明亮", "group": "方言"},
    # 港澳台
    {"id": "zh-HK-HiuGaaiNeural", "name": "曉佳", "gender": "女", "style": "粤语腔普通话", "desc": "港味口音", "group": "港澳台"},
    {"id": "zh-HK-HiuMaanNeural", "name": "曉曼", "gender": "女", "style": "粤语腔普通话", "desc": "港味口音", "group": "港澳台"},
    {"id": "zh-HK-WanLungNeural", "name": "雲龍", "gender": "男", "style": "粤语腔普通话", "desc": "港味口音", "group": "港澳台"},
    {"id": "zh-TW-HsiaoChenNeural", "name": "曉臻", "gender": "女", "style": "台湾腔", "desc": "台湾口音", "group": "港澳台"},
    {"id": "zh-TW-HsiaoYuNeural", "name": "曉雨", "gender": "女", "style": "台湾腔", "desc": "台湾口音", "group": "港澳台"},
    {"id": "zh-TW-YunJheNeural", "name": "雲哲", "gender": "男", "style": "台湾腔", "desc": "台湾口音", "group": "港澳台"},
]
VOICE_IDS = {v["id"] for v in VOICES}
ZH = {v["id"]: v["name"] for v in VOICES}


# ---------------------------------------------------------------- 配置读写
def read_cfg():
    return speak.load_cfg()


def write_cfg(cfg):
    data = dict(speak.DEFAULT_CFG)
    data.update(cfg)
    tmp = speak.CFG_PATH + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, speak.CFG_PATH)
    return data


# ---------------------------------------------------------------- 任务标签扫描
_scan_cache = {"ts": 0.0, "data": None}


def _client_of(path, roots):
    """根据路径判断属于哪个客户端。"""
    low = path.lower()
    for client, root in roots:
        if low.startswith(root.lower()):
            return client
    return "CodeBuddy"


def _session_roots():
    """按配置里的 clients，列出 (客户端 key, projects 目录)。"""
    cfg = read_cfg()
    out = []
    for c in cfg.get("clients") or speak.DEFAULT_CLIENTS:
        if not isinstance(c, dict):
            continue
        key = str(c.get("key") or c.get("name") or "CodeBuddy")
        if c.get("projects_dir"):
            d = os.path.expanduser(str(c["projects_dir"]))
        else:
            d = os.path.join(os.path.expanduser("~"), "." + key.lower(), "projects")
        out.append((key, d))
    return out


def scan_tasks(force=False):
    """扫描各客户端的 projects 目录，取最近 400 个会话，解析标题。"""
    now = time.time()
    if not force and _scan_cache["data"] and now - _scan_cache["ts"] < 8:
        return _scan_cache["data"]
    d = _scan_once(now)
    _scan_cache.update({"ts": now, "data": d})
    return d


def _scan_once(now):
    """扫描各客户端的 projects 目录，取最近 400 个会话，解析标题。"""
    roots = _session_roots()
    cfg = read_cfg()
    tasks = []
    for client, root in roots:
        if not os.path.isdir(root):
            continue
        try:
            proj_dirs = os.listdir(root)
        except Exception:
            continue
        for proj in proj_dirs:
            pdir = os.path.join(root, proj)
            try:
                for fn in os.listdir(pdir):
                    if not fn.endswith(".jsonl"):
                        continue
                    fp = os.path.join(pdir, fn)
                    try:
                        st = os.stat(fp)
                    except Exception:
                        continue
                    tasks.append((st.st_mtime, fp, client, fn[:-6], proj))
            except Exception:
                continue
    tasks.sort(key=lambda x: x[0], reverse=True)
    tasks = tasks[:400]
    items = []
    for mtime, fp, client, sid, proj in tasks:
        custom, ai = speak._read_tail_jsonl(fp)
        title = (custom or ai or "").strip()
        src = "custom" if custom else ("ai" if ai else "")
        items.append({"mtime": mtime, "fp": fp, "client": client, "sid": sid, "proj": proj,
                      "title": title, "src": src})
    # 没标题的才去读首句提问（较慢），最多 60 个
    need = [it for it in items if not it["title"]][:60]
    for it in need:
        try:
            fb, fsrc = speak.fallback_title_from_file(it["fp"])
        except Exception:
            fb, fsrc = "", ""
        if fb:
            it["title"], it["src"] = fb, fsrc
    out = []
    for it in items:
        if not it["title"]:
            it["title"] = it["proj"].split("-")[-1] if it["proj"] else it["sid"][:8]
            it["src"] = "proj"
        out.append({"session_id": it["sid"], "client": it["client"], "title": it["title"],
                    "title_source": it["src"], "mtime": int(it["mtime"])})
    data = {
        "voice_names": ZH,
        "tasks": out,
        "task_blacklist": list(cfg.get("task_blacklist") or []),
        "task_whitelist_mode": bool(cfg.get("task_whitelist_mode")),
        "task_whitelist": list(cfg.get("task_whitelist") or []),
        "ts": int(now),
    }
    _scan_cache.update({"ts": now, "data": data})
    return data


def read_history(n=60):
    out = []
    try:
        with io.open(speak.LOG_PATH, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-n:]
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    except Exception:
        pass
    out.reverse()
    return out


def queue_state():
    try:
        inbox = sorted(f for f in os.listdir(speak.INBOX_DIR) if f.endswith(".json"))
    except Exception:
        inbox = []
    titles = []
    for fn in inbox[:10]:
        try:
            with io.open(os.path.join(speak.INBOX_DIR, fn), "r", encoding="utf-8") as f:
                j = json.load(f)
            titles.append(j.get("title") or "（未命名任务）")
        except Exception:
            pass
    return {
        "worker_alive": speak.is_worker_alive(),
        "pending": len(inbox),
        "pending_titles": titles,
    }


# ---------------------------------------------------------------- 业务动作
_writing = threading.Lock()


def apply_action(action, payload):
    """面板发来的写操作；返回 (result_dict, broadcast_dict|None)。"""
    with _writing:
        cfg = read_cfg()
        bc = None
        if action == "set_config":
            p = payload or {}
            for k in ("voice", "rate", "volume", "enabled", "announce_title", "play_ding",
                      "task_whitelist_mode", "max_chars", "title_max_chars", "title_announce_prefix",
                      "silent", "cwd_blacklist", "title_blacklist", "title_whitelist"):
                if k in p:
                    cfg[k] = p[k]
            if cfg.get("voice") and cfg["voice"] not in VOICE_IDS:
                cfg["voice"] = speak.DEFAULT_CFG["voice"]
            if not (-50 <= int(cfg.get("max_chars") or 200) <= 600):
                cfg["max_chars"] = 200
        elif action == "set_client":
            p = payload or {}
            cen = dict(cfg.get("client_enabled") or {})
            known = [c.get("key") for c in (cfg.get("clients") or speak.DEFAULT_CLIENTS)
                     if isinstance(c, dict) and c.get("key")]
            if p.get("client") in known:
                cen[p["client"]] = bool(p.get("enabled", True))
            cfg["client_enabled"] = cen
        elif action == "toggle_task":
            sid = (payload or {}).get("session_id")
            if sid:
                mode = cfg.get("task_whitelist_mode")
                if mode:
                    wl = list(cfg.get("task_whitelist") or [])
                    if sid in wl:
                        wl.remove(sid)
                    else:
                        wl.append(sid)
                    cfg["task_whitelist"] = wl
                else:
                    bl = list(cfg.get("task_blacklist") or [])
                    if sid in bl:
                        bl.remove(sid)
                    else:
                        bl.append(sid)
                    cfg["task_blacklist"] = bl
        elif action == "set_blacklist":
            p = payload or {}
            if isinstance(p.get("task_blacklist"), list):
                cfg["task_blacklist"] = [str(x) for x in p["task_blacklist"]]
            if isinstance(p.get("task_whitelist"), list):
                cfg["task_whitelist"] = [str(x) for x in p["task_whitelist"]]
            if "task_whitelist_mode" in p:
                cfg["task_whitelist_mode"] = bool(p["task_whitelist_mode"])
        elif action in ("preview", "test"):
            p = payload or {}
            voice = p.get("voice") or cfg.get("voice") or speak.DEFAULT_CFG["voice"]
            if voice not in VOICE_IDS:
                voice = speak.DEFAULT_CFG["voice"]
            if action == "preview":
                text = "你好，我是%s。任务跑完了，这里是结果简报。" % next(
                    (v["name"] for v in VOICES if v["id"] == voice), voice)
            else:
                text = p.get("text") or "测试播报，这是一条测试，如果你能听到，说明配置没有问题。"
            speak.enqueue({
                "id": "panel_%s_%d" % (action, int(time.time() * 1000)),
                "ts": time.time(), "client": "Panel", "title": "试听", "title_source": "panel",
                "sentence": text, "speak_text": text, "silent": False,
                "voice": voice,
                "rate": p.get("rate") or cfg.get("rate"),
                "volume": p.get("volume") or cfg.get("volume"),
            })
            speak.ensure_worker()
            bc = {"type": "queue", "state": queue_state()}
        elif action == "clear_history":
            try:
                open(speak.LOG_PATH, "w", encoding="utf-8").close()
            except Exception:
                pass
        else:
            return {"ok": False, "error": "unknown action"}, None

        cfg = write_cfg(cfg)
        if bc is None:
            bc = {"type": "config", "config": public_cfg(cfg)}
        return {"ok": True, "config": public_cfg(cfg)}, bc


def public_cfg(cfg):
    keys = ("enabled", "silent", "client_enabled", "voice", "rate", "volume", "max_chars", "play_ding",
            "announce_title", "title_max_chars", "title_announce_prefix", "task_blacklist",
            "task_whitelist_mode", "task_whitelist", "title_blacklist", "title_whitelist",
            "cwd_blacklist")
    out = {k: cfg.get(k) for k in keys}
    out["silent"] = bool(cfg.get("silent", False))
    return out


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        u = urlparse(self.path)
        path = u.path
        if path in ("/", "/index.html"):
            fp = os.path.join(STATIC_DIR, "index.html")
            try:
                with open(fp, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except Exception:
                self._send(500, "panel missing", "text/plain; charset=utf-8")
            return
        if path == "/state":
            cfg = read_cfg()
            tasks = scan_tasks()
            self._json({
                "config": public_cfg(cfg),
                "voices": VOICES,
                "voice_names": ZH,
                "tasks": tasks["tasks"],
                "task_blacklist": tasks["task_blacklist"],
                "task_whitelist_mode": tasks["task_whitelist_mode"],
                "task_whitelist": tasks["task_whitelist"],
                "queue": queue_state(),
                "history": read_history(60),
                "clients": cfg.get("clients") or speak.DEFAULT_CLIENTS,
                "ws_port": WS_PORT,
                "version": 2,
            })
            return
        if path == "/config":
            self._json(public_cfg(read_cfg()))
            return
        if path == "/tasks":
            data = scan_tasks(force=True)
            data["clients"] = read_cfg().get("clients") or speak.DEFAULT_CLIENTS
            self._json(data)
            return
        if path == "/history":
            self._json({"history": read_history(60)})
            return
        self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self):
        u = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            payload = {}
        action = u.path.lstrip("/")
        res, bc = apply_action(action, payload)
        self._json(res, 200 if res.get("ok") else 400)
        if bc:
            BROADCAST.push(bc)


# ---------------------------------------------------------------- WebSocket 广播
class Broadcaster:
    def __init__(self):
        self.loop = None
        self.clients = set()
        self.lock = threading.Lock()

    def push(self, msg):
        if not self.loop:
            return
        txt = json.dumps(msg, ensure_ascii=False)

        async def _send():
            with self.lock:
                targets = list(self.clients)
            for ws in targets:
                try:
                    await ws.send(txt)
                except Exception:
                    pass
        try:
            asyncio.run_coroutine_threadsafe(_send(), self.loop)
        except Exception:
            pass


BROADCAST = Broadcaster()
WS_PORT = 0


async def _ws_handler(ws, path=None):
    with BROADCAST.lock:
        BROADCAST.clients.add(ws)
    try:
        await ws.send(json.dumps({"type": "hello", "config": public_cfg(read_cfg()), "ws_port": WS_PORT},
                                 ensure_ascii=False))
        async for raw in ws:
            try:
                msg = json.loads(raw) if isinstance(raw, str) else json.loads(raw.decode("utf-8", "replace"))
            except Exception:
                continue
            if isinstance(msg, dict) and msg.get("type") == "reload_tasks":
                data = scan_tasks(force=True)
                data["clients"] = read_cfg().get("clients") or speak.DEFAULT_CLIENTS
                await ws.send(json.dumps({"type": "tasks", "data": data},
                                         ensure_ascii=False))
    except Exception:
        pass
    finally:
        with BROADCAST.lock:
            BROADCAST.clients.discard(ws)


def _ws_thread():
    global WS_PORT
    if not HAS_WS:
        return
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    BROADCAST.loop = loop

    async def start():
        global WS_PORT
        server = await websockets.serve(_ws_handler, "127.0.0.1", 0, ping_interval=None)
        WS_PORT = server.sockets[0].getsockname()[1]
        return server

    try:
        server = loop.run_until_complete(start())
        loop.run_forever()
        server.close()
    except Exception:
        pass


def _watchdog():
    """后台监视：队列/日志变化时推送给面板；每 20 秒同步一次。"""
    last_hist = None
    last_q = None
    while True:
        time.sleep(1.2)
        try:
            q = queue_state()
            if q != last_q:
                last_q = q
                BROADCAST.push({"type": "queue", "state": q})
            hist = read_history(1)
            key = json.dumps(hist, ensure_ascii=False)
            if key != last_hist:
                last_hist = key
                if hist:
                    BROADCAST.push({"type": "history", "history": read_history(60),
                                    "queue": queue_state()})
        except Exception:
            pass


PORT_FILE = os.path.join(speak.DATA_DIR, "panel_url.txt")
ERR_LOG = os.path.join(speak.DATA_DIR, "panel_error.log")


def _is_alive_url(url):
    """探测端口文件里的旧面板是否还活着。"""
    try:
        import urllib.request
        with urllib.request.urlopen(url.rstrip("/") + "/config", timeout=1.0) as r:
            return r.status == 200
    except Exception:
        return False


def _find_browser():
    """找本机可用的 Chromium 系浏览器（Edge / Chrome / Chromium）。"""
    cands = []
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        for base in (pf86, pf, local):
            if not base:
                continue
            cands += [
                os.path.join(base, r"Microsoft\Edge\Application\msedge.exe"),
                os.path.join(base, r"Google\Chrome\Application\chrome.exe"),
                os.path.join(base, r"Chromium\Application\chrome.exe"),
            ]
    else:
        cands += [shutil.which("google-chrome"), shutil.which("chromium"),
                  shutil.which("chromium-browser"), shutil.which("microsoft-edge")]
        cands += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    for exe in cands:
        if exe and os.path.exists(exe):
            return exe
    return None


def open_panel(url):
    """用浏览器应用模式打开面板窗口（像独立 App）；找不到浏览器就退回默认浏览器。"""
    exe = _find_browser()
    if exe:
        try:
            subprocess.Popen([
                exe, "--app=" + url, "--window-size=1000,780",
                "--user-data-dir=" + os.path.join(speak.DATA_DIR, "browser-profile"),
                "--no-first-run", "--no-default-browser-check",
                "--disable-extensions", "--disable-features=msEdgeSidebarV2",
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except Exception:
            pass
    try:
        webbrowser.open(url)
    except Exception:
        pass
    return False


def main():
    global WS_PORT
    # 如果已经有一个面板在跑（端口文件里的地址还能连上），再双击就只把已有面板调到前台
    if "--no-open" not in sys.argv and "--new" not in sys.argv:
        try:
            old = io.open(PORT_FILE, "r", encoding="utf-8").read().strip()
            if old and _is_alive_url(old):
                open_panel(old)
                return
        except Exception:
            pass
    t = threading.Thread(target=_ws_thread, daemon=True)
    t.start()
    if HAS_WS:
        deadline = time.time() + 5
        while WS_PORT == 0 and time.time() < deadline:
            time.sleep(0.05)
    threading.Thread(target=_watchdog, daemon=True).start()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    url = "http://127.0.0.1:%d/" % port
    try:
        with io.open(PORT_FILE, "w", encoding="utf-8") as f:
            f.write(url)
    except Exception:
        pass
    if "--no-open" in sys.argv:
        print(url, flush=True)
        httpd.serve_forever()
    else:
        open_panel(url)
        httpd.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # 无窗口运行时（pythonw）崩溃时什么都看不到，把错误写进日志便于排查
        try:
            import traceback
            with io.open(ERR_LOG, "a", encoding="utf-8") as f:
                f.write("\n[%s]\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
                f.write(traceback.format_exc())
        except Exception:
            pass
        raise
