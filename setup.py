#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
BuddySpeak 安装器（Windows / macOS / Linux 的 CodeBuddy / WorkBuddy 通用）

做两件事：
  1. 在 CodeBuddy / WorkBuddy 的 settings.json 里挂 Stop / FinalStop 钩子；
  2. 检查基础环境（edge-tts、ffplay），缺什么告诉你缺什么。

用法：
  python setup.py              # 安装 / 更新钩子
  python setup.py --status     # 只看当前状态，不改任何文件
  python setup.py --uninstall  # 卸载钩子（只摘掉 BuddySpeak 自己那条）
"""
import io
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

CLIENTS = {
    "workbuddy": os.path.join(os.path.expanduser("~"), ".workbuddy", "settings.json"),
    "codebuddy": os.path.join(os.path.expanduser("~"), ".codebuddy", "settings.json"),
    "claude": os.path.join(os.path.expanduser("~"), ".claude", "settings.json"),
}


def _shell_quote(s):
    if os.name == "nt":
        return '"%s"' % s
    return "'" + s.replace("'", "'\"'\"'") + "'"


def hook_command():
    """挂在 settings.json 里的命令。Windows 用 Git Bash（bash），其它系统用 sh。"""
    speak = os.path.join(HERE, "speak.py").replace("\\", "/")
    py = sys.executable.replace("\\", "/")
    shell = "bash" if os.name == "nt" else "sh"
    return "%s %s %s" % (shell, _shell_quote(speak), _shell_quote(py))


def _is_ours(hook):
    """旧安装方式留下的 task-voice 钩子也认作我们自己的，升级时顺手替换掉。"""
    if not isinstance(hook, dict):
        return False
    cmd = str(hook.get("command") or "").replace("\\", "/")
    return ("speak.py" in cmd) or ("speak.sh" in cmd and "task-voice" in cmd)


def _is_our_entry(entry):
    """hook 事件里的一条登记（{"matcher": "", "hooks": [...]}）是不是我们的。"""
    if not isinstance(entry, dict):
        return False
    hooks = entry.get("hooks") or []
    if not hooks:
        return False
    return all(_is_ours(h) for h in hooks)


def load_settings(path):
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _entries_for(cmd):
    hook = {"type": "command", "command": cmd}
    return {"Stop": [{"matcher": "", "hooks": [dict(hook)]}],
            "FinalStop": [{"matcher": "", "hooks": [dict(hook)]}]}


def install_one(name, path, cmd, uninstall=False):
    data = load_settings(path)
    if not isinstance(data, dict):
        data = {}
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks
    changed = False
    for event in ("Stop", "FinalStop"):
        arr = hooks.get(event) or []
        if not isinstance(arr, list):
            arr = []
        cleaned = [e for e in arr if not _is_our_entry(e)]
        if len(cleaned) != len(arr):
            changed = True
        if uninstall:
            arr = cleaned
        else:
            new_entries = _entries_for(cmd)[event]
            arr = cleaned + [e for e in new_entries if not any(_is_our_entry(x) and x == e for x in cleaned)]
            if arr != (hooks.get(event) or []):
                changed = True
        if arr:
            hooks[event] = arr
        else:
            hooks.pop(event, None)
    if changed:
        save_settings(path, data)
    return changed


def status_one(name, path):
    data = load_settings(path)
    hooks = data.get("hooks") or {}
    hit = []
    for event in ("Stop", "FinalStop"):
        for e in hooks.get(event) or []:
            if _is_our_entry(e):
                hit.append(event)
    return hit


def check_env():
    print()
    print("== 环境检查 ==")
    ok = True
    try:
        import edge_tts  # noqa: F401
        print("  [√] edge-tts 已安装")
    except Exception:
        ok = False
        print("  [×] 缺 edge-tts，请运行：%s -m pip install edge-tts websockets" % sys.executable)
    ff = shutil.which("ffplay")
    if not ff:
        for p in (r"C:\Program Files\ffmpeg\bin\ffplay.exe", r"C:\ffmpeg\bin\ffplay.exe",
                  os.path.expanduser(r"~\AppData\Local\Microsoft\WinGet\Links\ffplay.exe"),
                  "/opt/homebrew/bin/ffplay", "/usr/local/bin/ffplay", "/usr/bin/ffplay"):
            if os.path.exists(p):
                ff = p
                break
    if ff:
        print("  [√] ffplay 已找到：%s" % ff)
    else:
        ok = False
        print("  [×] 缺 ffplay（ffmpeg 的一部分），请先安装 ffmpeg 并确认 ffplay 在 PATH 里")
    print("  [i] 数据目录：%s" % (os.environ.get("BUDDYSPEAK_HOME") or os.path.join(os.path.expanduser("~"), ".buddyspeak")))
    return ok


def main():
    args = sys.argv[1:]
    only_status = "--status" in args
    uninstall = "--uninstall" in args
    cmd = hook_command()

    if uninstall:
        for name, path in CLIENTS.items():
            if os.path.exists(path):
                if install_one(name, path, cmd, uninstall=True):
                    print("已卸载钩子：%s" % path)
        print("完成。")
        return 0

    print("BuddySpeak 安装器")
    if only_status:
        for name, path in CLIENTS.items():
            if os.path.exists(path):
                ev = status_one(name, path)
                print("  %-10s %-60s %s" % (name, path, ("已挂载 " + ",".join(ev)) if ev else "未挂载"))
        return 0

    for name, path in CLIENTS.items():
        if not os.path.exists(os.path.dirname(path)):
            continue
        changed = install_one(name, path, cmd)
        ev = status_one(name, path)
        print("  %-10s %s  %s" % (name, path, "已更新" if changed else "已是最新") + ("  (" + ",".join(ev) + ")" if ev else ""))
    print()
    print("钩子命令：%s" % cmd)
    print("提示：改完 settings.json 后，重启 CodeBuddy / WorkBuddy 才会加载新钩子（部分版本需在 /hooks 面板点确认）。")
    is_ok = check_env()
    print()
    print("装好了！可以这样验证：")
    print("  %s %s --test          # 来一条测试播报" % (sys.executable, os.path.join(HERE, "speak.py")))
    print("  %s %s                 # 打开控制面板" % (sys.executable, os.path.join(HERE, "panel_server.py")))
    return 0 if is_ok else 1


if __name__ == "__main__":
    sys.exit(main())
