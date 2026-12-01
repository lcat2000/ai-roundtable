#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 圓桌（ai-roundtable）
讓 Claude、Gemini、ChatGPT 輪流聊天，你在瀏覽器旁觀、插話、隨時喊停。

* 預設透過三家官方 CLI（Claude Code / Gemini CLI / Codex CLI）呼叫，
  用的是你已登入的訂閱額度，不必另外申請 API key（也支援 API key 模式）。
* 內建每日用量上限（呼叫次數 + token），跨場次累計，記錄在 usage.json。
* 只用 Python 標準函式庫，Python 3.9 以上即可。

用法：
  python roundtable.py                 # 開啟本機網頁 http://127.0.0.1:8765
  python roundtable.py --demo          # 示範模式：假回覆，零 token
  python roundtable.py --check         # 檢查 CLI 安裝與參數（不花 token）
  python roundtable.py --check --live  # 每位各送一句測試，確認已登入（各花 1 次）
  python roundtable.py --usage         # 顯示今天各家用量
  python roundtable.py --topic "AI 會取代資安稽核員嗎？" --rounds 3
"""

import argparse
import copy
import json
import os
import random
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

HERE = Path(__file__).resolve().parent
RUNTIME = HERE / ".runtime"
SANDBOX = RUNTIME / "sandbox"          # 空資料夾，CLI 在這裡執行，碰不到你的檔案
TRANSCRIPTS = HERE / "transcripts"
USAGE_FILE = HERE / "usage.json"

# --------------------------------------------------------------------------- #
# 設定
# --------------------------------------------------------------------------- #
DEFAULT_CONFIG = {
    "host": "127.0.0.1",
    "port": 8765,
    "language": "繁體中文",
    "moderator_name": "主持人",
    "default_rounds": 3,            # 一輪 = 每位各講一次
    "max_rounds_per_session": 8,    # 同一個話題最多幾輪（含「再聊一輪」）
    "history_window": 6,            # 每次只把最近幾則訊息送給模型
    "reply_max_chars": 300,         # 要求每則回覆的字數上限
    "delay_seconds": 2,             # 每則之間停幾秒，方便閱讀
    "timeout_seconds": 240,         # 單次呼叫逾時
    "session_max_tokens": 120000,   # 單一話題的 token 上限（三家合計）
    "web_search_default": False,    # 啟動時「上網查資料」預設開關
    "deep_thinking_default": False, # 啟動時「深度思考」預設開關
    "unlimited_default": False,     # 啟動時「不設上限」預設開關（不擋每日／每場上限，各平台額度仍有效）
    "extended_timeout_seconds": 480,     # 開啟上網或深度思考時的單次逾時
    "extended_budget_multiplier": 2.5,   # 開啟上網或深度思考時，每場 token 上限放大倍數
    "auto_fix_models": True,             # 模型被下架時自動換成可用的模型並寫回 config.json
    "participants": [
        {"name": "Claude", "provider": "claude", "backend": "cli", "enabled": True,
         "model": "sonnet", "effort": "low", "deep_effort": "high",
         "daily_max_calls": 30, "daily_max_tokens": 150000, "color": "#D97757", "persona": ""},
        {"name": "Gemini", "provider": "antigravity", "backend": "cli", "enabled": True,
         "model": "gemini-4-hydrogen-medium", "deep_model": "gemini-4-hydrogen-high", "extra_args": ["--sandbox"],
         "daily_max_calls": 30, "daily_max_tokens": 300000, "color": "#4C8DF6", "persona": ""},
        {"name": "ChatGPT", "provider": "openai", "backend": "cli", "enabled": True,
         "model": "gpt-6.1-sol", "effort": "low", "deep_effort": "high",
         "daily_max_calls": 30, "daily_max_tokens": 200000, "color": "#10A37F", "persona": ""},
    ],
}

PROVIDER_DEFAULTS = {
    "claude": {"command": "claude", "api_model": "claude-sonnet-5-5", "api_key_env": "ANTHROPIC_API_KEY",
               "install": "執行 install.cmd（Windows）或 install.sh（macOS/Linux）會自動安裝。手動：Windows 用 irm https://claude.ai/install.ps1 | iex；macOS/Linux 用 curl -fsSL https://claude.ai/install.sh | bash，然後執行 claude auth login 登入"},
    "gemini": {"command": "gemini", "api_model": "gemini-3.5-flash", "api_key_env": "GEMINI_API_KEY",
               "install": "Gemini CLI 已不支援個人帳號，請把 provider 改成 antigravity"},
    "openai": {"command": "codex", "api_model": "gpt-5.4-mini", "api_key_env": "OPENAI_API_KEY",
               "install": "執行 install.cmd（Windows）或 install.sh（macOS/Linux）會自動安裝。手動：Windows 用 irm https://chatgpt.com/codex/install.ps1 | iex；macOS/Linux 用 curl -fsSL https://chatgpt.com/codex/install.sh | sh，然後執行 codex login 登入"},
    # Google 個人帳號（含 Google AI Pro）改用 Antigravity CLI，走 Antigravity 方案額度
    "antigravity": {"command": "agy", "api_model": "", "api_key_env": "",
                    "install": "執行 install.cmd（Windows）或 install.sh（macOS/Linux）會自動安裝。手動：Windows 用 irm https://antigravity.google/cli/install.ps1 | iex；macOS/Linux 用 curl -fsSL https://antigravity.google/cli/install.sh | bash，然後執行 agy 登入（登入後輸入 /quit 離開）"},
}

# Gemini CLI 精簡模式下排除的內建工具（避免模型自己去搜尋/讀檔，多耗請求次數）
GEMINI_EXCLUDE_TOOLS = [
    "run_shell_command", "google_web_search", "web_fetch", "read_file", "read_many_files",
    "write_file", "replace", "glob", "grep_search", "search_file_content", "list_directory",
    "write_todos", "save_memory", "invoke_agent", "activate_skill", "ask_user",
    "enter_plan_mode", "get_internal_docs", "take_snapshot", "list_mcp_resources",
    "read_mcp_resource", "tracker_create_task", "tracker_update_task", "tracker_get_task",
    "tracker_list_tasks", "tracker_add_dependency", "tracker_visualize",
]

# Codex 精簡模式：關掉聊天用不到的附加說明與功能（-c 未知的鍵會被忽略，不怕版本差異）
CODEX_LEAN_CONFIG = [
    "include_environment_context=false", "include_permissions_instructions=false",
    "include_apps_instructions=false", "include_apps_usage_instructions=false",
    "include_plugin_usage_instructions=false", "include_skills_usage_instructions=false",
    "include_collaboration_mode_instructions=false",
    "features.apps=false", "features.plugins=false", "features.browser_use=false",
    "features.computer_use=false", "features.image_generation=false", "features.goals=false",
    "features.tool_suggest=false", "features.view_image=false", "features.sleep_tool=false",
    "features.skill_search=false",
]

# 快取命中的輸入 token 以 1/10 計入用量（各家對快取輸入的計價也大約是 1/10）
CACHE_WEIGHT = 0.1

COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")


KEY_SOURCE = {}   # 環境變數名稱 -> ".env" 或 "系統環境變數"


def load_dotenv(path):
    """讀取同資料夾的 .env（每行 KEY=VALUE）。.env 是這個程式專用的，優先於系統環境變數。"""
    if not path.exists():
        return
    for line in path.read_text("utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k.startswith("export "):
            k = k[len("export "):].strip()
        v = v.strip().strip('"').strip("'").strip()
        if k and v:
            os.environ[k] = v
            KEY_SOURCE[k] = ".env"


def mask(s):
    s = s or ""
    return f"{s[:4]}…{s[-2:]}（長度 {len(s)}）" if len(s) > 8 else f"（長度 {len(s)}）"


GEMINI_MODEL_HINT = ("Gemini 的模型被 Google 下架或名稱不對：在終端機執行 `agy models` 查目前可用的名稱，"
                     "改 config.json 裡 Gemini 的 \"model\" 和 \"deep_model\""
                     "（2026/12 起建議 gemini-4-hydrogen-medium 和 gemini-4-hydrogen-high）")

ERROR_HINTS = [
    ("not recognized as a known model", GEMINI_MODEL_HINT),
    ("invalid model selection", GEMINI_MODEL_HINT),
    ("auth login", "在終端機執行 `claude auth login` 重新登入，再重試"),
    ("Failed to authenticate", "在終端機執行 `claude auth login` 重新登入，再重試"),
    ("not supported when using Codex with a ChatGPT account",
     "這個模型已不開放 ChatGPT 帳號使用；在 config.json 把 ChatGPT 的 \"model\" 改成 \"gpt-6.1-sol\" 或 \"gpt-6-luna\""),
    ("ACCESS_TOKEN_TYPE_UNSUPPORTED",
     "Google 拒絕這把 AQ. 開頭的新式金鑰（已知問題）；改用 Cloud Console 建立、限定 Generative Language API 的標準金鑰（AIza 開頭），步驟見 README"),
    ("API key not valid", "API key 無效：到 AI Studio 重新複製一次，確認 .env 裡那一行沒有多餘字元"),
    ("API_KEY_INVALID", "API key 無效：到 AI Studio 重新複製一次，確認 .env 裡那一行沒有多餘字元"),
    ("no longer supported for Gemini Code Assist", "Google 已停止個人帳號使用 Gemini CLI；把 Gemini 的 backend 改成 \"api\""),
    ("limit: 0", "這個模型沒有免費額度；把 Gemini 的 api_model 改成 \"gemini-3.1-flash-lite\" 試試"),
    ("RESOURCE_EXHAUSTED", "額度用完（或每分鐘太多次）；稍後再試，或換 gemini-3.1-flash-lite"),
    ("usage limit", "訂閱額度暫時用完，等重置後再試"),
    ("agy 沒有輸出任何內容", "先執行 `agy update` 更新再試；還是不行就把 .runtime\\raw_gemini.txt 的內容貼出來排查"),
    ("回覆是空的；agy", "把 .runtime\\raw_gemini.txt 的內容貼出來，就能對照 agy 實際的輸出格式修正"),
    ("WAITING", "agy 停在等待使用者輸入或工具授權；通常是模型想用工具，再試一次或換 gemini-4-hydrogen-low"),
    ("unknown model", GEMINI_MODEL_HINT),
    ("authentication required", "先在終端機執行一次 `agy` 完成登入，再重試"),
    ("quota", "Antigravity／Gemini 額度用完；等 5 小時或每週額度重置，或改用較省的 Hydrogen 模型"),
    ("sandbox", "若是 Gemini（agy）出錯：這台電腦可能不支援 --sandbox，把 config.json 裡 Gemini 的 extra_args 改成 []"),
]


def error_hint(err):
    for needle, hint in ERROR_HINTS:
        if needle.lower() in (err or "").lower():
            return hint
    return None


def load_config(path):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    p = Path(path)
    if p.exists():
        try:
            user = json.loads(p.read_text("utf-8"))
        except json.JSONDecodeError as e:
            sys.exit(f"config.json 格式錯誤（第 {e.lineno} 行）：{e.msg}")
        for k, v in user.items():
            if not k.startswith("_"):
                cfg[k] = v
    parts = []
    for i, raw in enumerate(cfg["participants"]):
        prov = raw.get("provider")
        if prov not in PROVIDER_DEFAULTS:
            sys.exit(f"participants[{i}] 的 provider 必須是 claude / gemini / openai / antigravity，目前是 {prov!r}")
        d = PROVIDER_DEFAULTS[prov]
        q = {
            "name": str(raw.get("name") or prov),
            "provider": prov,
            "backend": raw.get("backend", "cli"),
            "enabled": bool(raw.get("enabled", True)),
            "command": raw.get("command") or d["command"],
            "model": raw.get("model") or "",
            "effort": raw.get("effort") or "",
            "deep_effort": str(raw.get("deep_effort") or "high"),
            "deep_model": str(raw.get("deep_model") or ""),
            "api_model": raw.get("api_model") or d["api_model"],
            "api_key_env": raw.get("api_key_env") or d["api_key_env"],
            "api_base": raw.get("api_base") or "",
            "lean": bool(raw.get("lean", True)),
            "extra_args": [str(a) for a in raw.get("extra_args", [])],
            "daily_max_calls": int(raw.get("daily_max_calls") or 0),
            "daily_max_tokens": int(raw.get("daily_max_tokens") or 0),
            "color": raw.get("color") if COLOR_RE.match(str(raw.get("color", ""))) else "#888888",
            "persona": str(raw.get("persona") or ""),
        }
        if q["backend"] not in ("cli", "api", "mock"):
            sys.exit(f"{q['name']} 的 backend 必須是 cli / api / mock")
        if prov == "antigravity" and q["backend"] == "api":
            sys.exit(f"{q['name']}：antigravity 只支援 cli；要用 API key 請把 provider 改成 gemini")
        q["slug"] = re.sub(r"[^A-Za-z0-9]+", "_", q["name"]).strip("_").lower() or f"p{i}"
        parts.append(q)
    names = [q["name"] for q in parts]
    if len(set(names)) != len(names):
        sys.exit("participants 的 name 不可重複")
    cfg["participants"] = parts
    return cfg


# --------------------------------------------------------------------------- #
# Token 估算與每日用量
# --------------------------------------------------------------------------- #
CJK_RE = re.compile(r"[⺀-鿿가-힯豈-﫿＀-￯]")


def est_tokens(text):
    """粗估：中日韓字 1 字 ≈ 1 token，其他 4 字元 ≈ 1 token。"""
    if not text:
        return 0
    cjk = len(CJK_RE.findall(text))
    return cjk + (len(text) - cjk) // 4 + 1


class UsageStore:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.data = {}
        if path.exists():
            try:
                self.data = json.loads(path.read_text("utf-8"))
            except Exception:
                path.replace(path.with_suffix(".broken.json"))
                self.data = {}

    @staticmethod
    def today():
        return datetime.now().strftime("%Y-%m-%d")

    def get(self, name):
        with self.lock:
            d = self.data.get(self.today(), {}).get(name, {})
            return {"calls": int(d.get("calls", 0)), "tokens": int(d.get("tokens", 0))}

    def add(self, name, calls, tokens):
        with self.lock:
            day = self.data.setdefault(self.today(), {})
            d = day.setdefault(name, {"calls": 0, "tokens": 0})
            d["calls"] += calls
            d["tokens"] += tokens
            for k in sorted(self.data)[:-30]:   # 只留 30 天
                del self.data[k]
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), "utf-8")
            os.replace(tmp, self.path)


def block_reason(p, usage):
    if p["backend"] == "mock":
        return None
    u = usage.get(p["name"])
    if p["daily_max_calls"] and u["calls"] >= p["daily_max_calls"]:
        return f"今日呼叫次數已達上限 {u['calls']}/{p['daily_max_calls']}"
    if p["daily_max_tokens"] and u["tokens"] >= p["daily_max_tokens"]:
        return f"今日 token 已達上限 ≈{u['tokens']:,}/{p['daily_max_tokens']:,}"
    return None


# --------------------------------------------------------------------------- #
# 提示詞
# --------------------------------------------------------------------------- #
def clip(text, n):
    text = (text or "").strip()
    return text if len(text) <= n else text[:n] + "…"


def build_system(cfg, p, others, web=False, deep=False):
    mod = cfg["moderator_name"]
    s = (f"你是「{p['name']}」，正在參加一場由人類{mod}主持的 AI 圓桌對談，其他與會者是：{others}。"
         f"今天是 {datetime.now():%Y-%m-%d}。"
         + (f"你在這場對談中的角色設定：{p['persona']}。" if p["persona"] else "")
         + f"請用{cfg['language']}像聊天一樣自然地發言：每次不超過 {cfg['reply_max_chars']} 字；"
         "具體回應前面發言者的觀點（可以贊同、反駁或補充），並提出你自己的看法；"
         "不要重複別人說過的話，不要用標題或冗長清單，不要替其他人發言，也不要在開頭加上自己的名字。"
         f"如果{mod}有發問或指示，優先回應{mod}。")
    if deep:
        s += "發言前先仔細推敲：檢查論點的前提與證據、想想反例和盲點，再給出有根據的結論；但輸出仍要精簡。"
    if web:
        s += ("需要最新資料或查證事實時，可以上網搜尋（只查和主題直接相關的，最多兩三次），"
              "引用時在句末用（來源：網站或機構名稱）簡短註明；不要讀寫檔案或執行指令。最後只輸出你要說的話。")
    else:
        s += "這是純文字對談，不需要也不要使用任何工具、不要上網、不要讀寫檔案或執行指令，直接輸出你要說的話。"
    # 單行、去掉雙引號與 %，避免在 Windows .cmd 包裝器裡被誤解析
    return re.sub(r'[\r\n"%]', " ", s)


def build_user(cfg, topic, messages, p):
    convo = [m for m in messages if m["role"] in ("ai", "mod")]
    window = convo[-cfg["history_window"]:] if cfg["history_window"] > 0 else []
    omitted = len(convo) - len(window)
    lim = int(cfg["reply_max_chars"] * 1.5)
    lines = [f"【主題】{topic}", ""]
    if window:
        hdr = f"【目前對話】（最近 {len(window)} 則"
        hdr += f"；較早的 {omitted} 則已省略）" if omitted else "）"
        lines.append(hdr)
        for m in window:
            who = cfg["moderator_name"] if m["role"] == "mod" else m["speaker"]
            lines.append(f"[{who}] {clip(m['text'], lim)}")
        lines += ["", f"現在輪到你（{p['name']}）發言。"]
    else:
        lines.append(f"你是第一位發言者，請針對主題開場（{cfg['reply_max_chars']} 字以內）。")
    return "\n".join(lines)


def clean_reply(text, name):
    t = (text or "").strip()
    n = re.escape(name)
    # 去掉模型自己加的「[名字]」「【名字】」「**名字**」「名字：」開頭；單純以名字開頭的句子不動
    t = re.sub(rf"^\s*(?:(?:\[\s*{n}\s*\]|【\s*{n}\s*】|\*\*{n}\*\*)\s*[:：]?|{n}\s*[:：])\s*", "", t, flags=re.I)
    return t.strip()


# --------------------------------------------------------------------------- #
# 後端：CLI
# --------------------------------------------------------------------------- #
# 安裝程式沒把資料夾加進 PATH 時，到這些常見位置找
_HOME = os.path.expanduser("~")
FALLBACK_EXE = {
    "claude": [os.path.join(_HOME, ".local", "bin", "claude.exe"),
               os.path.join(_HOME, ".local", "bin", "claude"),
               os.path.join(_HOME, ".claude", "local", "claude")],
    "codex": [os.path.join(_HOME, ".local", "bin", "codex.exe"),
              os.path.join(_HOME, ".local", "bin", "codex")],
    "agy": [os.path.join(os.environ.get("LOCALAPPDATA", ""), "agy", "bin", "agy.exe"),
            r"C:\Program Files\Google\antigravity-cli\agy.exe",
            os.path.join(_HOME, ".local", "bin", "agy")],
}


def windows_registry_path():
    """Windows：安裝程式剛改過 PATH、但這個視窗還是舊的 PATH 時，直接讀登錄檔裡的 PATH。"""
    if os.name != "nt":
        return ""
    try:
        import winreg
    except ImportError:
        return ""
    dirs = []
    for root, sub in ((winreg.HKEY_CURRENT_USER, "Environment"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(root, sub) as k:
                v, _ = winreg.QueryValueEx(k, "Path")
            dirs += [os.path.expandvars(d.strip()) for d in str(v).split(";") if d.strip()]
        except OSError:
            pass
    return os.pathsep.join(dirs)


def resolve_exe(cmd):
    exe = shutil.which(cmd)
    if exe:
        return exe
    reg = windows_registry_path()
    if reg:
        exe = shutil.which(cmd, path=reg)
        if exe:
            return exe
    for c in FALLBACK_EXE.get(cmd, []):
        if c and os.path.isfile(c):
            return c
    return None


def write_runtime_file(name, text):
    RUNTIME.mkdir(parents=True, exist_ok=True)
    f = RUNTIME / name
    f.write_text(text, "utf-8")
    return f


def prepare_sandbox():
    SANDBOX.mkdir(parents=True, exist_ok=True)
    gdir = SANDBOX / ".gemini"
    gdir.mkdir(exist_ok=True)
    (gdir / "settings.json").write_text(
        json.dumps({"tools": {"exclude": GEMINI_EXCLUDE_TOOLS}}, indent=2), "utf-8")


def build_cli(p, system, user, exe):
    """回傳 (argv, env, stdin_text, outfile)。--check 也用這個函式檢查參數。"""
    env = os.environ.copy()
    env["NO_COLOR"] = "1"
    outfile = None
    lean = p["lean"]
    web, deep = bool(p.get("_web")), bool(p.get("_deep"))
    model = p["deep_model"] if deep and p.get("deep_model") else p["model"]
    effort = p["deep_effort"] if deep and not p.get("deep_model") else p["effort"]
    prompt = user if lean else f"{system}\n\n{user}"
    prov = p["provider"]
    if prov == "claude":
        argv = [exe, "-p", "--output-format", "json", "--no-session-persistence"]
        web_tools = ["--allowedTools", "WebSearch,WebFetch"]
        if lean:
            argv += (["--tools", "WebSearch,WebFetch"] + web_tools) if web else ["--tools", ""]
            argv += ["--system-prompt", system, "--strict-mcp-config", "--disable-slash-commands", "--safe-mode"]
        elif web:
            argv += web_tools
        if model:
            argv += ["--model", model]
        if effort:
            argv += ["--effort", effort]
    elif prov == "antigravity":
        # agy 沒有自訂系統提示的參數：指示放在訊息最前面；用 stream-json 從 stdin 傳入，
        # 避開 Windows 命令列對多行文字與特殊字元的處理問題
        argv = [exe, "--input-format", "stream-json", "--output-format", "stream-json",
                "--print-timeout", f"{int(p.get('_timeout', 240))}s"]
        if model:
            argv += ["--model", model]
        if effort:
            argv += ["--effort", effort]
        content = f"{system}\n\n{user}"
        prompt = json.dumps({"event": "user", "message": {"content": content}}, ensure_ascii=True) + "\n"
    elif prov == "gemini":
        argv = [exe, "-p", "Reply now, following the instructions above.", "-o", "json", "--skip-trust"]
        if lean:
            env["GEMINI_SYSTEM_MD"] = str(write_runtime_file(f"system_{p['slug']}.md", system))
        if p["model"]:
            argv += ["-m", p["model"]]
    else:  # openai / codex
        outfile = RUNTIME / f"last_{p['slug']}.txt"
        argv = [exe, "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only",
                "-C", str(SANDBOX), "--json", "-o", str(outfile), "--color", "never"]
        if lean:
            sysf = write_runtime_file(f"system_{p['slug']}.md", system)
            argv += ["--ignore-user-config", "-c", f"model_instructions_file={sysf.as_posix()}"]
            for kv in CODEX_LEAN_CONFIG:
                argv += ["-c", kv]
        if web:
            argv += ["-c", "web_search=live"]
        elif lean:
            argv += ["-c", "web_search=disabled"]
        if model:
            argv += ["-m", model]
        if effort:
            argv += ["-c", f"model_reasoning_effort={effort}"]
    argv += p["extra_args"]
    if prov == "openai":
        argv += ["-"]          # 從 stdin 讀提示
    return argv, env, prompt, outfile


def kill_tree(proc):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_proc(argv, env, stdin_text, timeout, on_start=None):
    kw = {}
    if os.name != "nt":
        kw["start_new_session"] = True
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            cwd=str(SANDBOX), env=env, text=True, encoding="utf-8", errors="replace", **kw)
    if on_start:
        on_start(proc)
    try:
        out, err = proc.communicate(stdin_text, timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        proc.communicate()
        raise RuntimeError(f"超過 {timeout} 秒沒有回應，已中止")
    finally:
        if on_start:
            on_start(None)
    return proc.returncode, out or "", err or ""


def parse_json_loose(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass
    # 輸出前後可能夾雜記錄或堆疊追蹤：從每個位於行首的 { 嘗試解析
    dec = json.JSONDecoder()
    for m in re.finditer(r"(?m)^\s*\{", s):
        try:
            obj, _ = dec.raw_decode(s, m.end() - 1)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return None


def tail(s, n=300):
    s = (s or "").strip()
    return s[-n:] if len(s) > n else s


def oneline(s, n=300):
    s = re.sub(r"\s+", " ", (s or "")).strip()
    return s if len(s) <= n else s[:n] + "…"


def extract_text(obj, depth=0):
    """從各種 JSON 形狀裡取出文字（字串、{text}、{content:[{type:text,text}]}、{parts:[...]}…），略過思考內容。"""
    if depth > 6 or obj is None:
        return ""
    if isinstance(obj, str):
        return obj.strip()
    if isinstance(obj, list):
        parts = [extract_text(x, depth + 1) for x in obj
                 if not (isinstance(x, dict) and (x.get("thought") or str(x.get("type", "")).lower()
                                                   in ("thinking", "reasoning", "tool_use", "tool_result")))]
        return "".join(x for x in parts if x).strip()
    if isinstance(obj, dict):
        if obj.get("thought") or str(obj.get("type", "")).lower() in ("thinking", "reasoning"):
            return ""
        for k in ("text", "response", "result", "content", "output", "delta", "parts", "message"):
            if k in obj:
                t = extract_text(obj[k], depth + 1)
                if t:
                    return t
    return ""


def dump_raw(p, argv, rc, out, err):
    """把 CLI 的原始輸出存下來，方便排查（不含送出的提示內容）。"""
    try:
        f = write_runtime_file(f"raw_{p['slug']}.txt",
                               f"argv: {argv[1:]}\nexit code: {rc}\n\n--- stdout ---\n{out[:20000]}"
                               f"\n\n--- stderr ---\n{err[:8000]}\n")
        return str(f.relative_to(HERE))
    except Exception:
        return ".runtime"


def call_cli(p, system, user, timeout, on_start, web=False, deep=False):
    """回傳 (回覆文字, token 數或 None, {"searches": 上網次數})。"""
    exe = resolve_exe(p["command"])
    if not exe:
        raise RuntimeError(f"找不到指令「{p['command']}」。安裝方式：{PROVIDER_DEFAULTS[p['provider']]['install']}")
    argv, env, prompt, outfile = build_cli({**p, "_timeout": timeout, "_web": web, "_deep": deep}, system, user, exe)
    if outfile and outfile.exists():
        outfile.unlink()
    rc, out, err = run_proc(argv, env, prompt, timeout, on_start)
    prov = p["provider"]
    text, tokens, searches = "", None, 0

    if prov == "claude":
        d = parse_json_loose(out)
        if not isinstance(d, dict):
            if rc == 0 and out.strip():
                return out.strip(), None, {}
            raise RuntimeError(tail(err or out) or f"結束代碼 {rc}")
        if d.get("is_error") or rc != 0:
            raise RuntimeError(str(d.get("result") or tail(err) or f"結束代碼 {rc}"))
        text = d.get("result") or ""
        u = d.get("usage") or {}
        keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
        if any(k in u for k in keys):
            g = lambda k: int(u.get(k) or 0)
            tokens = round(g("input_tokens") + g("cache_creation_input_tokens")
                           + g("cache_read_input_tokens") * CACHE_WEIGHT + g("output_tokens"))
        stu = u.get("server_tool_use") or {}
        searches = int(stu.get("web_search_requests") or 0) + int(stu.get("web_fetch_requests") or 0)

    elif prov == "antigravity":
        raw = dump_raw(p, argv, rc, out, err)
        events = []
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(ev, dict):
                    events.append(ev)
        if not events:
            d = parse_json_loose(out)
            if isinstance(d, dict):
                events = [d]
        result = None
        for ev in events:
            kind = str(ev.get("event") or ev.get("type") or "").lower()
            if kind == "result" or ("status" in ev and any(k in ev for k in ("response", "result", "error"))):
                result = ev
        if not events:
            msg = "agy 沒有輸出任何內容" if not out.strip() else "看不懂 agy 的輸出"
            raise RuntimeError(f"{msg}（原始輸出存在 {raw}）" + (f"：{oneline(err or out)}" if (err or out).strip() else ""))
        res = result or {}
        status = str(res.get("status") or ("SUCCESS" if rc == 0 else "ERROR")).upper()
        if res.get("error") or status not in ("SUCCESS", "COMPLETED", "OK", "DONE"):
            detail = res.get("error") or f"狀態 {status}"
            raise RuntimeError(f"{extract_text(detail) or detail}" + (f"（{oneline(err, 200)}）" if err.strip() else ""))
        text = ""
        for k in ("response", "result", "text", "output", "message", "content"):
            text = extract_text(res.get(k))
            if text:
                break
        if not text:
            # 結果事件沒帶文字時，改從過程中的助理訊息事件組回來
            full, deltas = [], []
            for ev in events:
                if ev is result:
                    continue
                kind = str(ev.get("event") or ev.get("type") or "").lower()
                msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
                role = str(ev.get("role") or msg.get("role") or "").lower()
                if any(w in kind for w in ("user", "tool", "system", "control", "thinking", "thought", "init")) \
                        or role in ("user", "system", "tool"):
                    continue
                t = extract_text(ev)
                if not t:
                    continue
                (deltas if any(w in kind for w in ("delta", "chunk", "partial", "stream")) else full).append(t)
            text = full[-1] if full else "".join(deltas)
        for ev in events:
            kind = str(ev.get("event") or ev.get("type") or "").lower()
            if "tool" in kind and not any(w in kind for w in ("result", "output", "response", "end")):
                blob = json.dumps(ev, ensure_ascii=False).lower()
                if "search" in blob or "read_url" in blob:
                    searches += 1
        u = res.get("usage") or next((ev["usage"] for ev in reversed(events) if isinstance(ev.get("usage"), dict)), {})
        if u:
            g = lambda k: int(u.get(k) or 0)
            cached = min(g("cache_read_tokens"), g("input_tokens"))
            tokens = round(g("input_tokens") - cached + cached * CACHE_WEIGHT
                           + g("output_tokens") + g("thinking_tokens")) or g("total_tokens") or None
        if not text.strip():
            kinds = sorted({str(ev.get("event") or ev.get("type") or "?") for ev in events})
            raise RuntimeError(f"回覆是空的；agy 的事件類型：{', '.join(kinds)}；原始輸出存在 {raw}，"
                               f"開頭：{oneline(out, 300)}")

    elif prov == "gemini":
        d = parse_json_loose(out)
        if not isinstance(d, dict):
            d = parse_json_loose(err)          # 錯誤時 JSON 會寫到 stderr
        if isinstance(d, dict) and d.get("error"):
            e = d["error"]
            raise RuntimeError(str(e.get("message") if isinstance(e, dict) else e))
        if not isinstance(d, dict):
            if rc == 0 and out.strip():
                return out.strip(), None, {}
            raise RuntimeError(tail(err or out) or f"結束代碼 {rc}")
        if rc != 0 and not d.get("response"):
            raise RuntimeError(tail(err) or f"結束代碼 {rc}")
        text = d.get("response") or ""
        models = ((d.get("stats") or {}).get("models") or {})
        tot = 0
        for m in models.values():
            t = (m or {}).get("tokens") or {}
            if "total" in t:
                tot += int(t.get("total") or 0)
            else:
                tot += sum(int(t.get(k) or 0) for k in ("prompt", "input", "candidates", "thoughts"))
        tokens = tot or None

    else:  # codex
        last_err, msgs, tot = None, [], None
        for line in out.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            typ = ev.get("type", "")
            if typ == "turn.completed" and isinstance(ev.get("usage"), dict):
                u = ev["usage"]
                inp, cached = int(u.get("input_tokens") or 0), int(u.get("cached_input_tokens") or 0)
                cached = min(cached, inp)       # cached_input_tokens 是 input_tokens 的一部分
                tot = (tot or 0) + round(inp - cached + cached * CACHE_WEIGHT + int(u.get("output_tokens") or 0))
            elif typ == "item.completed":
                it = ev.get("item") or {}
                if it.get("type") in ("agent_message", "assistant_message") and it.get("text"):
                    msgs.append(it["text"])
                elif it.get("type") in ("web_search", "web_search_call"):
                    searches += 1
            elif typ == "turn.failed":
                e = ev.get("error") or {}
                last_err = e.get("message") if isinstance(e, dict) else str(e)
            elif typ == "error" and not str(ev.get("message", "")).startswith("Reconnecting"):
                last_err = ev.get("message")
        if outfile and outfile.exists():
            text = outfile.read_text("utf-8", errors="replace").strip()
        if not text and msgs:
            text = msgs[-1]
        if not text:
            raise RuntimeError(last_err or tail(err) or f"結束代碼 {rc}")
        tokens = tot

    if not text.strip():
        raise RuntimeError("回覆是空的")
    return text, tokens, {"searches": searches}


# --------------------------------------------------------------------------- #
# 後端：API（選用）
# --------------------------------------------------------------------------- #
def http_json(url, headers, body, timeout):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={**headers, "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        d = parse_json_loose(body)
        err = d.get("error") if isinstance(d, dict) else None
        if isinstance(err, dict):
            reasons = [x.get("reason") for x in err.get("details") or [] if isinstance(x, dict) and x.get("reason")]
            msg = err.get("message") or err.get("status") or ""
            raise RuntimeError(f"HTTP {e.code}：{msg}" + (f"（{', '.join(reasons)}）" if reasons else ""))
        raise RuntimeError(f"HTTP {e.code}：{tail(body)}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"連線失敗：{e.reason}")


def call_api(p, system, user, timeout, max_out, web=False, deep=False):
    """回傳 (回覆文字, token 數或 None, {"searches": 上網次數})。上網只支援 Gemini API。"""
    key = os.environ.get(p["api_key_env"], "")
    if not key:
        raise RuntimeError(f"沒有設定環境變數 {p['api_key_env']}")
    model, prov = p["api_model"], p["provider"]
    effort = p["deep_effort"] if deep else p["effort"]
    searches = 0
    if prov == "claude":
        base = p["api_base"] or "https://api.anthropic.com"
        d = http_json(f"{base}/v1/messages",
                      {"x-api-key": key, "anthropic-version": "2023-06-01"},
                      {"model": model, "max_tokens": max_out, "system": system,
                       "messages": [{"role": "user", "content": user}]}, timeout)
        text = "".join(c.get("text", "") for c in d.get("content", []) if c.get("type") == "text")
        u = d.get("usage") or {}
        g = lambda k: int(u.get(k) or 0)
        tok = round(g("input_tokens") + g("output_tokens") + g("cache_creation_input_tokens")
                    + g("cache_read_input_tokens") * CACHE_WEIGHT)
    elif prov == "gemini":
        base = p["api_base"] or "https://generativelanguage.googleapis.com"
        # 思考型模型的思考 token 也算在輸出上限內，留足空間以免回覆被吃掉
        gen = {"maxOutputTokens": max(max_out, 4096 if deep else 2048)}
        if effort:
            gen["thinkingConfig"] = {"thinkingLevel": effort.upper()}
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": gen}
        if web:
            body["tools"] = [{"google_search": {}}]      # Google 搜尋接地
        d = http_json(f"{base}/v1beta/models/{model}:generateContent", {"x-goog-api-key": key}, body, timeout)
        cands = d.get("candidates") or [{}]
        searches = len((cands[0].get("groundingMetadata") or {}).get("webSearchQueries") or [])
        parts = ((cands[0].get("content") or {}).get("parts")) or []
        text = "".join(x.get("text", "") for x in parts if not x.get("thought"))
        um = d.get("usageMetadata") or {}
        cached = int(um.get("cachedContentTokenCount") or 0)
        tok = round(int(um.get("totalTokenCount") or 0) - cached * (1 - CACHE_WEIGHT))
    else:
        base = p["api_base"] or "https://api.openai.com"
        body = {"model": model, "max_completion_tokens": max_out * (4 if deep else 1),
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if deep:
            body["reasoning_effort"] = p["deep_effort"]
        d = http_json(f"{base}/v1/chat/completions", {"Authorization": f"Bearer {key}"}, body, timeout)
        text = (((d.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        tok = int((d.get("usage") or {}).get("total_tokens") or 0)
    if not text.strip():
        raise RuntimeError("回覆是空的（可能是輸出上限太小或被安全機制擋下）")
    return text, (tok or None), {"searches": searches}


# --------------------------------------------------------------------------- #
# 後端：示範（零 token）
# --------------------------------------------------------------------------- #
MOCK_LINES = [
    "（示範回覆）關於「{topic}」，我想接著 {last} 的說法補充：真正的關鍵在於誰來承擔後果。",
    "（示範回覆）我不太同意 {last}。換個角度看「{topic}」，成本和風險其實落在不同的人身上。",
    "（示範回覆）大家好，我是 {name}。我覺得「{topic}」最值得討論的是：我們到底想優化什麼？",
    "（示範回覆）{last} 提到的例子很好，但我擔心它在規模放大之後就不成立了。",
    "（示範回覆）我想把話題拉回主持人的問題——先定義清楚，再來談該不該。",
]


def call_mock(p, topic, last, stop_event, web=False, deep=False):
    stop_event.wait(random.uniform(0.8, 2.0) * (2 if deep else 1))
    text = random.choice(MOCK_LINES).format(topic=clip(topic, 30), last=last or "主持人", name=p["name"])
    if web:
        text += "（來源：示範新聞網）"
    return text, None, {"searches": random.choice([0, 1, 2]) if web else 0}


# --------------------------------------------------------------------------- #
# 聊天室
# --------------------------------------------------------------------------- #
class Room:
    def __init__(self, cfg, usage, demo=False, notices=None):
        self.cfg, self.usage, self.demo = cfg, usage, demo
        self.lock = threading.RLock()
        self.next_id = 1
        self.session = 0
        self.proc = None
        # 上網／深度思考：跨話題保留，隨時可切換（從下一位發言開始生效）
        self.web = bool(cfg.get("web_search_default"))
        self.deep = bool(cfg.get("deep_thinking_default"))
        self.unlimited = bool(cfg.get("unlimited_default"))
        self._reset()
        if notices:   # 啟動時自動修正的模型：顯示在網頁上，開始第一個話題時清掉（不寫進逐字稿）
            self.messages.append({"id": self.next_id, "role": "sys", "speaker": "",
                                  "text": "啟動時發現模型有問題，已自動修正：" + "；".join(notices)
                                          + "。修改前的設定備份在 config.json.bak。",
                                  "ts": datetime.now().strftime("%H:%M:%S")})
            self.next_id += 1

    def _reset(self):
        self.session += 1
        self.messages = []
        self.topic = ""
        self.status = "idle"
        self.current = None
        self.rounds_done = 0
        self.rounds_target = 0
        self.session_tokens = 0
        self.disabled = {}          # name -> 原因（本場停用）
        self.fails = {}
        self.stop_event = threading.Event()
        self.thread = None
        self.transcript = None

    # ---- 訊息 ----
    def _add(self, role, speaker, text, **meta):
        m = {"id": self.next_id, "role": role, "speaker": speaker, "text": text,
             "ts": datetime.now().strftime("%H:%M:%S"), **meta}
        self.next_id += 1
        self.messages.append(m)
        self._write_transcript(m)
        return m

    def _write_transcript(self, m):
        try:
            if self.transcript is None:
                TRANSCRIPTS.mkdir(exist_ok=True)
                slug = re.sub(r'[\\/:*?"<>|\s]+', "_", self.topic)[:30].strip("_") or "topic"
                self.transcript = TRANSCRIPTS / f"{datetime.now():%Y%m%d-%H%M%S}_{slug}.md"
                self.transcript.write_text(f"# 主題：{self.topic}\n\n", "utf-8")
            if m["role"] == "sys":
                line = f"> _{m['ts']}　{m['text']}_\n\n"
            else:
                who = self.cfg["moderator_name"] if m["role"] == "mod" else m["speaker"]
                extra = f"・上網 {m['web']} 次" if m.get("web") else ""
                line = f"**{who}**（{m['ts']}{extra}）\n\n{m['text']}\n\n"
            with self.transcript.open("a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass

    # ---- 控制 ----
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def modes_text(self):
        on = [x for x, v in (("上網查資料", self.web), ("深度思考", self.deep), ("不設上限", self.unlimited)) if v]
        return "、".join(on) if on else "標準模式（不上網、低思考強度）"

    def start(self, topic, rounds, web=None, deep=None):
        topic = (topic or "").strip()
        if not topic:
            return "請輸入主題"
        with self.lock:
            if self.running():
                return "正在對談中，請先按「停止」"
            if web is not None:
                self.web = bool(web)
            if deep is not None:
                self.deep = bool(deep)
            self._reset()
            self.topic = topic[:500]
            self._add("sys", "", f"新話題：{self.topic}　（{self.modes_text()}）")
            return self._launch(rounds)

    def set_options(self, web=None, deep=None, unlimited=None):
        with self.lock:
            changed = []
            if unlimited is not None and bool(unlimited) != self.unlimited:
                self.unlimited = bool(unlimited)
                if self.unlimited:
                    self.disabled = {k: v for k, v in self.disabled.items() if "上限" not in v}
                changed.append("開啟不設上限（圓桌不再擋每日與每場上限，各平台自己的額度仍然有效）"
                               if self.unlimited else "關閉不設上限（恢復每日與每場上限）")
            if web is not None and bool(web) != self.web:
                self.web = bool(web)
                changed.append(("開啟" if self.web else "關閉") + "上網查資料")
            if deep is not None and bool(deep) != self.deep:
                self.deep = bool(deep)
                changed.append(("開啟" if self.deep else "關閉") + "深度思考")
            if changed and self.topic:
                when = "從下一位發言開始生效" if self.running() else "下次發言時生效"
                self._add("sys", "", f"已{'、'.join(changed)}（{when}）。")
        return None

    def session_cap(self):
        """每場 token 上限；0 = 不設上限。"""
        if self.unlimited:
            return 0
        mult = self.cfg.get("extended_budget_multiplier", 2.5) if (self.web or self.deep) else 1
        return int(self.cfg["session_max_tokens"] * mult)

    def more(self, rounds=1):
        with self.lock:
            if self.running():
                return "正在對談中"
            if not self.topic:
                return "請先開始一個話題"
            return self._launch(rounds)

    def say(self, text):
        text = (text or "").strip()[:1000]
        if not text:
            return "內容是空的"
        with self.lock:
            if not self.topic:
                return "請先開始一個話題"
            self._add("mod", self.cfg["moderator_name"], text)
            if not self.running():
                return self._launch(1)
        return None

    def stop(self):
        with self.lock:
            if not self.running():
                return None
            self.status = "stopping"
            self.stop_event.set()
            proc = self.proc
        if proc is not None:
            kill_tree(proc)
        return None

    def round_cap(self):
        """同一話題最多幾輪；不設上限時只限制一次最多排 99 輪。"""
        return self.rounds_done + 99 if self.unlimited else self.cfg["max_rounds_per_session"]

    def _launch(self, rounds):
        cap = self.round_cap()
        if self.rounds_done >= cap:
            return f"這個話題已經聊滿 {cap} 輪（每場上限），請開新話題，或到 config.json 調高 max_rounds_per_session"
        rounds = max(1, min(int(rounds or 1), cap - self.rounds_done))
        self.rounds_target = self.rounds_done + rounds
        self.stop_event = threading.Event()
        self.status = "running"
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return None

    def _set_proc(self, proc):
        with self.lock:
            self.proc = proc

    # ---- 主迴圈 ----
    def _run(self):
        cfg = self.cfg
        people = [p for p in cfg["participants"] if p["enabled"]]
        ended_by = None
        try:
            while self.rounds_done < self.rounds_target and not self.stop_event.is_set():
                spoke = 0
                for p in people:
                    if self.stop_event.is_set():
                        break
                    if p["name"] in self.disabled:
                        continue
                    reason = None if self.unlimited else block_reason(p, self.usage)
                    if reason:
                        with self.lock:
                            self.disabled[p["name"]] = reason
                            self._add("sys", "", f"{p['name']} {reason}，今天先不讓它發言。")
                        continue
                    cap = self.session_cap()
                    if cap and self.session_tokens >= cap:
                        ended_by = f"本話題已用掉約 {self.session_tokens:,} tokens，達到每場上限，自動停止。"
                        self.stop_event.set()
                        break
                    if self._turn(p, people):
                        spoke += 1
                    if not self.stop_event.is_set():
                        self.stop_event.wait(cfg["delay_seconds"])
                if self.stop_event.is_set():
                    break
                with self.lock:
                    self.rounds_done += 1
                if spoke == 0:
                    ended_by = "沒有任何一位能發言（額度用完或發生錯誤），先停在這裡。"
                    break
        except Exception as e:  # 保險
            ended_by = f"發生未預期錯誤：{e}"
        finally:
            with self.lock:
                self.current = None
                if ended_by:
                    self._add("sys", "", ended_by)
                elif self.stop_event.is_set():
                    self._add("sys", "", "已停止。")
                else:
                    self._add("sys", "", f"這段對談結束（本話題已聊 {self.rounds_done} 輪）。"
                                         "可以插話，或按「再聊一輪」。")
                self.status = "done"

    def _turn(self, p, people):
        cfg = self.cfg
        with self.lock:
            self.current = p["name"]
            others = "、".join(q["name"] for q in people if q is not p) or "（無）"
            system = build_system(cfg, p, others, self.web, self.deep)
            user = build_user(cfg, self.topic, self.messages, p)
            last = next((m["speaker"] for m in reversed(self.messages) if m["role"] == "ai"), None)
            web, deep = self.web, self.deep
        timeout = cfg.get("extended_timeout_seconds", 480) if (web or deep) else cfg["timeout_seconds"]
        t0 = time.time()
        for attempt in (1, 2):
            err, text, tokens, info = None, "", None, {}
            try:
                if p["backend"] == "mock":
                    text, tokens, info = call_mock(p, self.topic, last, self.stop_event, web, deep)
                elif p["backend"] == "api":
                    max_out = max(800, cfg["reply_max_chars"] * 3)
                    text, tokens, info = call_api(p, system, user, timeout, max_out, web, deep)
                else:
                    text, tokens, info = call_cli(p, system, user, timeout, self._set_proc, web, deep)
            except Exception as e:
                err = str(e)
            # 模型被下架之類的錯誤：自動換成可用的模型，再試一次
            if (err and attempt == 1 and p["backend"] == "cli" and not self.stop_event.is_set()
                    and is_model_error(p["provider"], err)):
                note = repair_after_error(cfg, p)
                if note:
                    self.usage.add(p["name"], 1, 0)
                    with self.lock:
                        self._add("sys", "", note)
                    continue
            break
        exact = tokens is not None
        if p["backend"] == "mock":
            tokens = 0
        elif not exact:
            tokens = est_tokens(system) + est_tokens(user) + est_tokens(text) if text else 0
        if p["backend"] != "mock":
            self.usage.add(p["name"], 1, tokens)
        with self.lock:
            self.current = None
            self.session_tokens += tokens if p["backend"] != "mock" else 0
            if self.stop_event.is_set():
                return False
            if err:
                self.fails[p["name"]] = self.fails.get(p["name"], 0) + 1
                hint = error_hint(err)
                self._add("sys", "", f"{p['name']} 發生錯誤：{clip(err, 300)}" + (f"　→ {hint}" if hint else ""))
                if self.fails[p["name"]] >= 2:
                    self.disabled[p["name"]] = "連續錯誤，本場暫停"
                    self._add("sys", "", f"{p['name']} 連續出錯，本場先暫停它（可先執行 --check 排查）。")
                return False
            self.fails[p["name"]] = 0
            self._add("ai", p["name"], clean_reply(text, p["name"]),
                      tokens=tokens, exact=exact, secs=round(time.time() - t0, 1),
                      web=int((info or {}).get("searches") or 0), deep=deep)
            return True

    def export_html(self):
        """目前這場對談的分享頁：回傳 (檔名, HTML)，並在逐字稿旁另存一份。"""
        with self.lock:
            msgs = [dict(m) for m in self.messages]
            topic, transcript = self.topic, self.transcript
            started = transcript.stem[:15] if transcript else datetime.now().strftime("%Y%m%d-%H%M%S")
        names = {m["speaker"] for m in msgs if m["role"] == "ai"}
        people = people_for(self.cfg, None if not names else names) or people_for(self.cfg)
        when = f"{started[:4]}-{started[4:6]}-{started[6:8]} {started[9:11]}:{started[11:13]}"
        html = render_export(self.cfg, topic, msgs, people, when)   # 上網／深度思考標在每則發言上
        name = export_name(topic, started[:13])
        if transcript is not None:
            try:
                transcript.with_suffix(".html").write_text(html, "utf-8")
            except OSError:
                pass
        return name, html

    # ---- 狀態 ----
    def snapshot(self, since):
        with self.lock:
            parts = []
            for p in self.cfg["participants"]:
                u = self.usage.get(p["name"])
                label = {"cli": "CLI", "api": "API", "mock": "示範"}[p["backend"]]
                model = p["api_model"] if p["backend"] == "api" else (p["model"] or "預設模型")
                if self.deep and p["backend"] == "cli" and p.get("deep_model"):
                    model = p["deep_model"]
                if p["backend"] != "mock":
                    label += f" · {model}"
                parts.append({
                    "name": p["name"], "color": p["color"], "label": label,
                    "enabled": p["enabled"],
                    "disabled": self.disabled.get(p["name"]) or (None if self.unlimited else block_reason(p, self.usage)),
                    "calls": u["calls"], "max_calls": p["daily_max_calls"],
                    "tokens": u["tokens"], "max_tokens": p["daily_max_tokens"],
                })
            return {
                "session": self.session, "status": self.status, "topic": self.topic,
                "current": self.current, "rounds_done": self.rounds_done,
                "rounds_target": self.rounds_target,
                "max_rounds": 99 if self.unlimited else self.cfg["max_rounds_per_session"],
                "default_rounds": self.cfg["default_rounds"],
                "session_tokens": self.session_tokens, "session_max_tokens": self.session_cap(),
                "web": self.web, "deep": self.deep, "unlimited": self.unlimited,
                "demo": self.demo, "participants": parts,
                "messages": [m for m in self.messages if m["id"] > since],
                "transcript": str(self.transcript.relative_to(HERE)) if self.transcript else "",
            }



# --------------------------------------------------------------------------- #
# 匯出分享頁（獨立 HTML，不含任何程式碼，可直接寄送或上傳）
# --------------------------------------------------------------------------- #
PROJECT_URL = "https://github.com/lcat2000/ai-roundtable"

EXPORT_PAGE = r"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<meta name="generator" content="AI Roundtable">
<title>__TITLE__</title>
<style>
:root{--bg:#f5f3ee;--panel:#fffdf9;--ink:#1d1c1a;--muted:#77736b;--line:#e3ded3;--mod:#2b2a27;--modink:#fbfaf7}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--panel:#1d1c1a;--ink:#ecebe6;--muted:#9a968c;--line:#2f2d29;--mod:#e9e6de;--modink:#1b1a18}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.75 -apple-system,BlinkMacSystemFont,"PingFang TC","Noto Sans TC","Microsoft JhengHei",sans-serif}
a{color:inherit}
.top{display:flex;align-items:center;gap:12px;padding:12px 20px;border-bottom:1px solid var(--line);background:var(--panel)}
.brand{font-weight:700;font-size:17px;letter-spacing:.02em}
.when{margin-left:auto;font-size:13px;color:var(--muted)}
.wrap{max-width:820px;margin:0 auto;padding:0 20px}
.intro{padding:28px 0 8px}
h1{font-size:22px;line-height:1.45;margin:0 0 14px}
.people{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px}
.chip{display:flex;align-items:center;gap:7px;padding:4px 11px;border:1px solid var(--line);border-radius:10px;background:var(--panel);font-size:13px}
.chip .dot{width:9px;height:9px;border-radius:50%;background:var(--c)}
.chip .sub{color:var(--muted)}
.modes{font-size:13px;color:var(--muted)}
.log{padding:18px 0 8px}
.msg{display:flex;gap:10px;margin:0 0 16px;align-items:flex-start}
.av{flex:none;width:34px;height:34px;border-radius:50%;background:var(--c);color:#fff;display:grid;place-items:center;font-weight:700;font-size:14px}
.bub{background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--c);border-radius:12px;padding:9px 14px;min-width:0;overflow-wrap:anywhere}
.meta{font-size:12px;color:var(--muted);margin-bottom:2px}
.meta b{color:var(--ink);font-size:13px;margin-right:6px}
.tag{display:inline-block;margin-left:6px;padding:0 7px;border:1px solid var(--line);border-radius:99px;font-size:11px}
.mod{justify-content:flex-end}
.mod .bub{background:var(--mod);color:var(--modink);border:none}
.mod .meta,.mod .meta b{color:inherit;opacity:.75}
code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.9em;background:#8881;padding:0 4px;border-radius:4px}
.foot{border-top:1px solid var(--line);margin-top:12px;padding:16px 0 32px;font-size:12.5px;color:var(--muted)}
@media (max-width:640px){.top,.wrap{padding-left:12px;padding-right:12px}.av{width:28px;height:28px;font-size:12px}}
</style></head><body>
<div class="top"><div class="brand">AI 圓桌</div><div class="when">__WHEN__</div></div>
<div class="wrap">
<section class="intro"><h1>__TOPIC__</h1><div class="people">__PEOPLE__</div><div class="modes">__MODES__</div></section>
<main class="log">__MESSAGES__</main>
<div class="foot">以 <a href="__PROJECT__" rel="noopener noreferrer">AI 圓桌</a> 匯出 · 對話內容由 AI 生成，可能有錯誤或過時的資訊，引用前請自行查證。</div>
</div></body></html>"""

URL_RE = re.compile(r"https?://[^\s<>\"'）」』】，。；、]+")


def esc_html(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def fmt_html(text):
    """跳脫後只做少量格式：粗體、行內程式碼、網址連結、換行。AI 的輸出一律當純文字。"""
    h = esc_html(text)
    h = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", h)
    h = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", h)
    h = URL_RE.sub(lambda m: f'<a href="{m.group(0)}" rel="noopener noreferrer nofollow">{m.group(0)}</a>', h)
    return h.replace("\n", "<br>")


def render_export(cfg, topic, messages, people, when, web=None, deep=None):
    """people：[{name, color, label}]；messages 只取 ai / mod。"""
    colors = {p["name"]: p["color"] for p in people}
    chips = "".join(
        f'<div class="chip" style="--c:{esc_html(p["color"])}"><span class="dot"></span>'
        f'<b>{esc_html(p["name"])}</b>' + (f'<span class="sub">{esc_html(p["label"])}</span>' if p.get("label") else "")
        + "</div>" for p in people)
    modes = []
    if web is not None:
        modes.append("上網查資料：" + ("開" if web else "關"))
    if deep is not None:
        modes.append("深度思考：" + ("開" if deep else "關"))
    items = []
    for m in messages:
        if m.get("role") not in ("ai", "mod"):
            continue
        name = cfg["moderator_name"] if m["role"] == "mod" else m["speaker"]
        tags = ""
        if m.get("web"):
            tags += f'<span class="tag">上網 {int(m["web"])} 次</span>'
        if m.get("deep"):
            tags += '<span class="tag">深度思考</span>'
        meta = f'<div class="meta"><b>{esc_html(name)}</b>{esc_html(m.get("ts", ""))}{tags}</div>'
        bub = f'<div class="bub">{meta}<div>{fmt_html(m.get("text", ""))}</div></div>'
        if m["role"] == "mod":
            items.append(f'<div class="msg mod" style="--c:#555">{bub}</div>')
        else:
            c = colors.get(name, "#888888")
            av = f'<div class="av">{esc_html(name[:1] or "?")}</div>'
            items.append(f'<div class="msg" style="--c:{esc_html(c)}">{av}{bub}</div>')
    title = f"{topic} · AI 圓桌" if topic else "AI 圓桌"
    out = EXPORT_PAGE
    for k, v in (("__TITLE__", esc_html(title)), ("__WHEN__", esc_html(when)), ("__TOPIC__", esc_html(topic or "（未命名話題）")),
                 ("__PEOPLE__", chips), ("__MODES__", esc_html(" · ".join(modes))),
                 ("__MESSAGES__", "\n".join(items) or '<p class="modes">（這場還沒有發言）</p>'),
                 ("__PROJECT__", PROJECT_URL)):
        out = out.replace(k, v)
    return out


def export_name(topic, stamp):
    slug = re.sub(r'[\\/:*?"<>|\s]+', "_", topic or "")[:30].strip("_") or "topic"
    return f"AI圓桌_{stamp}_{slug}.html"


def people_for(cfg, names=None):
    out = []
    for p in cfg["participants"]:
        if (names is None and p["enabled"]) or (names is not None and p["name"] in names):
            label = "" if p["backend"] == "mock" else (p["api_model"] if p["backend"] == "api" else p["model"])
            out.append({"name": p["name"], "color": p["color"], "label": label})
    return out


MD_HEAD_RE = re.compile(r"^\*\*(.+?)\*\*（(\d{1,2}:\d{2}:\d{2})(?:・上網 (\d+) 次)?）\s*$")


def export_markdown_file(cfg, path):
    """把 transcripts/ 裡的 .md 逐字稿轉成分享頁，存在同一個資料夾。"""
    src = Path(path)
    lines = src.read_text("utf-8").splitlines()
    topic, msgs, cur = "", [], None
    for line in lines:
        if not topic and line.startswith("# 主題："):
            topic = line[len("# 主題："):].strip()
            continue
        m = MD_HEAD_RE.match(line)
        if m:
            name = m.group(1)
            cur = {"role": "mod" if name == cfg["moderator_name"] else "ai", "speaker": name,
                   "ts": m.group(2), "web": int(m.group(3) or 0), "text": ""}
            msgs.append(cur)
            continue
        if line.startswith("> _"):          # 系統訊息不放進分享頁
            cur = None
            continue
        if cur is not None:
            cur["text"] += line + "\n"
    for m in msgs:
        m["text"] = m["text"].strip()
    msgs = [m for m in msgs if m["text"]]
    stamp_m = re.match(r"(\d{8})-(\d{6})", src.stem)
    when = (f"{stamp_m.group(1)[:4]}-{stamp_m.group(1)[4:6]}-{stamp_m.group(1)[6:]} "
            f"{stamp_m.group(2)[:2]}:{stamp_m.group(2)[2:4]}") if stamp_m else ""
    names = [m["speaker"] for m in msgs if m["role"] == "ai"]
    people = people_for(cfg, set(names))
    known = {p["name"] for p in people}
    for n in dict.fromkeys(names):
        if n not in known:
            people.append({"name": n, "color": "#888888", "label": ""})
    out = src.with_suffix(".html")
    out.write_text(render_export(cfg, topic, msgs, people, when), "utf-8")
    return out, len(msgs)


# --------------------------------------------------------------------------- #
# 網頁
# --------------------------------------------------------------------------- #
PAGE = r"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI 圓桌</title>
<style>
:root{--bg:#f5f3ee;--panel:#fffdf9;--ink:#1d1c1a;--muted:#77736b;--line:#e3ded3;--mod:#2b2a27;--modink:#fbfaf7;--warn:#b4442f}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--panel:#1d1c1a;--ink:#ecebe6;--muted:#9a968c;--line:#2f2d29;--mod:#e9e6de;--modink:#1b1a18;--warn:#e07a62}}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.7 -apple-system,BlinkMacSystemFont,"PingFang TC","Noto Sans TC","Microsoft JhengHei",sans-serif;display:flex;flex-direction:column}
header{display:flex;align-items:center;gap:12px;padding:12px 20px;border-bottom:1px solid var(--line);background:var(--panel)}
.brand{font-weight:700;font-size:17px;letter-spacing:.02em}
.badge{font-size:12px;padding:2px 8px;border-radius:99px;background:#e9c46a33;color:#9a6b00;font-weight:600}
.pill{margin-left:auto;font-size:13px;padding:3px 12px;border-radius:99px;border:1px solid var(--line);color:var(--muted);white-space:nowrap}
.pill.run{color:#1a7f4b;border-color:#1a7f4b55}
#people{display:flex;flex-wrap:wrap;gap:10px;padding:10px 20px;border-bottom:1px solid var(--line)}
.chip{display:flex;align-items:center;gap:8px;padding:6px 12px;border:1px solid var(--line);border-radius:10px;background:var(--panel);font-size:13px}
.chip .dot{width:10px;height:10px;border-radius:50%;background:var(--c)}
.chip .sub,.chip .use{color:var(--muted)}
.chip .why{color:var(--warn)}
.chip.off{opacity:.65}
#topicbar{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:baseline;padding:8px 20px;font-size:13px;color:var(--muted)}
#topic{color:var(--ink);font-weight:600;font-size:14px;flex:1 1 240px;min-width:0}
#meter{white-space:nowrap}
#tfile{max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
@media (max-width:640px){
 header,#people,#topicbar,main,footer{padding-left:12px;padding-right:12px}
 #people{gap:6px}.chip{padding:4px 8px;font-size:12px;gap:6px}.chip .sub{display:none}
 #tfile{display:none}.msg{gap:8px}.av{width:28px;height:28px;font-size:12px}
 input[type=text]{flex-basis:100%}
}
main{flex:1;overflow-y:auto;padding:16px 20px 8px}
.wrap{max-width:820px;margin:0 auto}
.msg{display:flex;gap:10px;margin:0 0 16px;align-items:flex-start}
.av{flex:none;width:34px;height:34px;border-radius:50%;background:var(--c);color:#fff;display:grid;place-items:center;font-weight:700;font-size:14px}
.bub{background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--c);border-radius:12px;padding:9px 14px;min-width:0;overflow-wrap:anywhere}
.meta{font-size:12px;color:var(--muted);margin-bottom:2px}
.meta b{color:var(--ink);font-size:13px;margin-right:6px}
.mod{justify-content:flex-end}
.mod .bub{background:var(--mod);color:var(--modink);border:none}
.mod .meta,.mod .meta b{color:inherit;opacity:.75}
.sys{text-align:center;color:var(--muted);font-size:12.5px;margin:4px 0 16px}
code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.9em;background:#8881;padding:0 4px;border-radius:4px}
#typing{color:var(--muted);font-size:13px;margin:0 0 16px 44px}
#typing i{display:inline-block;width:5px;height:5px;border-radius:50%;background:currentColor;margin-left:3px;animation:b 1.2s infinite}
#typing i:nth-child(2){animation-delay:.2s}#typing i:nth-child(3){animation-delay:.4s}
@keyframes b{0%,80%,100%{opacity:.2}40%{opacity:1}}
.empty{color:var(--muted);text-align:center;margin-top:12vh;line-height:2}
footer{border-top:1px solid var(--line);background:var(--panel);padding:10px 20px 14px}
.row{display:flex;gap:8px;max-width:820px;margin:6px auto 0;flex-wrap:wrap}
input{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:9px;padding:8px 12px;min-width:0}
input[type=text]{flex:1 1 260px}
input[type=number]{width:64px}
label{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--muted)}
button{font:inherit;font-size:14px;border:1px solid var(--line);background:var(--panel);color:var(--ink);border-radius:9px;padding:8px 14px;cursor:pointer;white-space:nowrap}
button.primary{background:var(--ink);color:var(--bg);border-color:var(--ink)}
button.danger{color:var(--warn)}
button:disabled{opacity:.4;cursor:default}
.toggles{display:flex;gap:14px;align-items:center;flex-wrap:wrap}
.tg{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--ink);cursor:pointer;user-select:none;
 border:1px solid var(--line);border-radius:99px;padding:4px 12px;background:var(--bg)}
.tg input{margin:0;accent-color:var(--ink)}
.tg.on{border-color:var(--ink);font-weight:600}
.tg.warn.on{border-color:var(--warn);color:var(--warn)}
.badge.warn{background:#b4442f22;color:var(--warn)}
.tgnote{font-size:12px;color:var(--muted)}
.mode{font-size:11.5px;padding:1px 8px;border-radius:99px;border:1px solid var(--line);color:var(--muted);white-space:nowrap}
.mode.on{color:var(--ink);border-color:var(--ink)}
#toast{position:fixed;left:50%;bottom:120px;transform:translateX(-50%);background:var(--ink);color:var(--bg);padding:8px 16px;border-radius:9px;font-size:13px;opacity:0;transition:opacity .2s;pointer-events:none;max-width:90vw}
#toast.on{opacity:.95}
</style></head><body>
<header><div class="brand">AI 圓桌</div><span id="demo" class="badge" hidden>示範模式・零 token</span><span id="unl" class="badge warn" hidden>不設上限</span><span id="status" class="pill">連線中…</span></header>
<section id="people"></section>
<div id="topicbar"><span>主題</span><span id="topic">（尚未開始）</span><span id="modes"></span><span id="meter"></span><span id="tfile"></span></div>
<main id="log"><div class="wrap" id="wrap"><div class="empty" id="empty">在下方輸入一個話題，按「開始新話題」<br>三位會輪流發言，你可以隨時插話或停止</div><div id="typing" hidden></div></div></main>
<footer>
 <div class="row toggles">
  <label class="tg" id="webTg" title="讓 AI 需要時上網搜尋最新資料；每則用量可能多數倍"><input type="checkbox" id="webIn">上網查資料</label>
  <label class="tg" id="deepTg" title="提高思考強度（Gemini 換成 high 版本）；回覆較慢、用量較多"><input type="checkbox" id="deepIn">深度思考</label>
  <label class="tg warn" id="limTg" title="圓桌不再擋每日與每場上限；各平台自己的額度仍然有效，用量照樣記錄"><input type="checkbox" id="limIn">不設上限</label>
  <span class="tgnote">開啟後回覆較慢、用量明顯增加；對談中切換會從下一位開始生效</span>
 </div>
 <div class="row"><input type="text" id="topicIn" maxlength="500" placeholder="新話題，例如：AI 代理人該不該擁有自己的錢包？">
  <label>輪數 <input type="number" id="roundsIn" min="1" max="8" value="3"></label>
  <button id="startBtn" class="primary">開始新話題</button></div>
 <div class="row"><input type="text" id="sayIn" maxlength="1000" placeholder="以主持人身分插話（Enter 送出；沒在聊時送出會讓大家各回一次）">
  <button id="sayBtn">插話</button><button id="moreBtn">再聊一輪</button><button id="stopBtn" class="danger">停止</button><button id="exportBtn" title="把這場對談存成一個獨立的 HTML 檔，可直接寄給別人或上傳">匯出分享頁</button></div>
</footer>
<div id="toast"></div>
<script>
const TOKEN="__TOKEN__";
const $=s=>document.querySelector(s);
const log=$('#log'),wrap=$('#wrap'),typing=$('#typing');
let since=0,session=null,colors={},first=true,tt;
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=s=>esc(s).replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>').replace(/`([^`\n]+)`/g,'<code>$1</code>').replace(/\n/g,'<br>');
const k=n=>n>=10000?Math.round(n/1000)+'k':n>=1000?(n/1000).toFixed(1)+'k':String(n);
function toast(t){const e=$('#toast');e.textContent=t;e.classList.add('on');clearTimeout(tt);tt=setTimeout(()=>e.classList.remove('on'),3500)}
async function api(path,body){
  try{const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-RT-Token':TOKEN},body:JSON.stringify(body||{})});
    const j=await r.json().catch(()=>({}));if(!r.ok||j.error)toast(j.error||('HTTP '+r.status));return j;}
  catch(e){toast('連不上本機程式，它還在執行嗎？')}
}
function node(m){
  const d=document.createElement('div');
  if(m.role==='sys'){d.className='sys';d.textContent=m.text;return d}
  const c=m.role==='mod'?'#555':(colors[m.speaker]||'#888');
  d.className='msg '+(m.role==='mod'?'mod':'');d.style.setProperty('--c',c);
  const tok=m.tokens?` · ${m.exact?'':'≈'}${k(m.tokens)} tok`:'';
  const secs=m.secs?` · ${m.secs}s`:'';
  const webm=m.web?` · 上網 ${m.web} 次`:'';
  const meta=`<div class="meta"><b>${esc(m.speaker)}</b>${esc(m.ts)}${tok}${secs}${webm}</div>`;
  const av=`<div class="av">${esc((m.speaker||'?').slice(0,1))}</div>`;
  const bub=`<div class="bub">${meta}<div>${fmt(m.text)}</div></div>`;
  d.innerHTML=m.role==='mod'?bub:av+bub;return d;
}
function render(s){
  if(s.session!==session){session=s.session;wrap.querySelectorAll('.msg,.sys').forEach(e=>e.remove())}
  $('#demo').hidden=!s.demo;
  for(const p of s.participants)colors[p.name]=p.color;
  const st={idle:'待命',done:'已結束',stopping:'停止中…',running:`對談中・第 ${Math.min(s.rounds_done+1,s.rounds_target)}/${s.rounds_target} 輪`}[s.status]||s.status;
  const pill=$('#status');pill.textContent=st;pill.className='pill'+(s.status==='running'?' run':'');
  $('#topic').textContent=s.topic||'（尚未開始）';
  $('#webIn').checked=!!s.web;$('#deepIn').checked=!!s.deep;
  $('#webTg').classList.toggle('on',!!s.web);$('#deepTg').classList.toggle('on',!!s.deep);
  $('#modes').innerHTML=s.topic?`<span class="mode ${s.web?'on':''}">${s.web?'上網：開':'上網：關'}</span> <span class="mode ${s.deep?'on':''}">${s.deep?'深度思考：開':'深度思考：關'}</span>`:'';
  $('#limIn').checked=!!s.unlimited;$('#limTg').classList.toggle('on',!!s.unlimited);$('#unl').hidden=!s.unlimited;
  $('#meter').textContent=s.topic?`本話題 ≈ ${k(s.session_tokens)}`+(s.session_max_tokens?` / ${k(s.session_max_tokens)} tokens`:' tokens（不設上限）'):'';
  const tf=$('#tfile');tf.textContent=s.transcript?`逐字稿：${s.transcript}`:'';tf.title=s.transcript||'';
  $('#people').innerHTML=s.participants.map(p=>{
    const lim=(p.max_calls&&!s.unlimited?`${p.calls}/${p.max_calls} 次`:`${p.calls} 次`)+`・≈${k(p.tokens)}`+(p.max_tokens&&!s.unlimited?`/${k(p.max_tokens)}`:'')+' tok';
    const why=!p.enabled?'未啟用':(p.disabled||'');
    return `<div class="chip ${why?'off':''}" style="--c:${esc(p.color)}"><span class="dot"></span><b>${esc(p.name)}</b><span class="sub">${esc(p.label)}</span><span class="use">今日 ${lim}</span>${why?`<span class="why">${esc(why)}</span>`:''}</div>`}).join('');
  const near=log.scrollHeight-log.scrollTop-log.clientHeight<160;
  for(const m of s.messages){if(m.id<=since)continue;wrap.insertBefore(node(m),typing);since=m.id}
  $('#empty').hidden=!!s.topic;
  if(s.current){typing.hidden=false;typing.innerHTML=`${esc(s.current)} 思考中<i></i><i></i><i></i>`}else typing.hidden=true;
  if(near||first)log.scrollTop=log.scrollHeight;
  const run=s.status==='running'||s.status==='stopping';
  $('#startBtn').disabled=run;$('#moreBtn').disabled=run||!s.topic;$('#stopBtn').disabled=!run;$('#sayBtn').disabled=!s.topic;$('#exportBtn').disabled=!s.topic;
  const ri=$('#roundsIn');ri.max=s.max_rounds;if(first)ri.value=s.default_rounds;
  first=false;
}
async function poll(){
  try{const r=await fetch('/api/state?since='+since);render(await r.json())}
  catch(e){const p=$('#status');p.textContent='連線中斷';p.className='pill'}
  finally{setTimeout(poll,1500)}
}
$('#startBtn').onclick=async()=>{const t=$('#topicIn').value.trim();if(!t){toast('先輸入話題');return}
  const j=await api('/api/start',{topic:t,rounds:+$('#roundsIn').value||3,web:$('#webIn').checked,deep:$('#deepIn').checked});if(j&&!j.error)$('#topicIn').value=''};
$('#moreBtn').onclick=()=>api('/api/more',{rounds:1});
$('#webIn').onchange=e=>{$('#webTg').classList.toggle('on',e.target.checked);api('/api/options',{web:e.target.checked})};
$('#deepIn').onchange=e=>{$('#deepTg').classList.toggle('on',e.target.checked);api('/api/options',{deep:e.target.checked})};
$('#limIn').onchange=e=>{const on=e.target.checked;
  if(on&&!confirm('開啟「不設上限」後，圓桌不會再擋每日與每場上限，只剩各平台自己的額度。\n用量照樣記錄，連續出錯仍會自動暫停。確定要開啟嗎？')){e.target.checked=false;return}
  $('#limTg').classList.toggle('on',on);api('/api/options',{unlimited:on})};
$('#stopBtn').onclick=()=>api('/api/stop');
$('#exportBtn').onclick=()=>{const a=document.createElement('a');a.href='/api/export';document.body.appendChild(a);a.click();a.remove();
  toast('分享頁已下載；transcripts 資料夾裡也另存了一份')};
async function say(){const t=$('#sayIn').value.trim();if(!t)return;const j=await api('/api/say',{text:t});if(j&&!j.error)$('#sayIn').value=''}
$('#sayBtn').onclick=say;
$('#sayIn').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.isComposing&&e.keyCode!==229){e.preventDefault();say()}});
$('#topicIn').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.isComposing&&e.keyCode!==229){e.preventDefault();$('#startBtn').click()}});
poll();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "AIRoundtable/1.0"

    def log_message(self, *args):
        pass

    def _host_ok(self):
        allowed = self.server.allowed_hosts
        return allowed is None or (self.headers.get("Host") or "").lower() in allowed

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if ctype.startswith("text/html"):
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                             "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden host"})
        u = urlparse(self.path)
        if u.path == "/":
            html = PAGE.replace("__TOKEN__", self.server.token).encode("utf-8")
            return self._send(200, html, "text/html; charset=utf-8")
        if u.path == "/api/state":
            try:
                since = int(parse_qs(u.query).get("since", ["0"])[0])
            except ValueError:
                since = 0
            return self._send(200, self.server.room.snapshot(since))
        if u.path == "/api/export":
            room = self.server.room
            if not room.topic:
                return self._send(400, {"error": "還沒有對談可以匯出"})
            name, html = room.export_html()
            data = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition",
                             f"attachment; filename=\"ai-roundtable.html\"; filename*=UTF-8''{quote(name)}")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
            return None
        if u.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return None
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok() or not secrets.compare_digest(self.headers.get("X-RT-Token", ""), self.server.token):
            return self._send(403, {"error": "forbidden"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > 65536:
            return self._send(413, {"error": "too large"})
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            return self._send(400, {"error": "bad json"})
        room = self.server.room
        path = urlparse(self.path).path
        if path == "/api/start":
            err = room.start(body.get("topic"), body.get("rounds") or room.cfg["default_rounds"],
                             body.get("web"), body.get("deep"))
        elif path == "/api/options":
            err = room.set_options(body.get("web"), body.get("deep"), body.get("unlimited"))
        elif path == "/api/more":
            err = room.more(body.get("rounds") or 1)
        elif path == "/api/say":
            err = room.say(body.get("text"))
        elif path == "/api/stop":
            err = room.stop()
        else:
            return self._send(404, {"error": "not found"})
        return self._send(400 if err else 200, {"error": err} if err else {"ok": True})


# --------------------------------------------------------------------------- #
# --check / --usage
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# 模型檢查與自動修正：三家會不定期下架模型。啟動時用不花額度的方式比對各 CLI 的模型清單，
# 有問題就換成可用的模型並寫回 config.json（原設定備份在 config.json.bak）；
# 對談中若遇到「模型不存在」類的錯誤，也會修正後重試一次。
# --------------------------------------------------------------------------- #
SLUG_RE = re.compile(r"(?<![\w.-])((?:gemini|claude|gpt)[a-z0-9]*(?:[-.][a-z0-9]+)+)(?![\w.-])", re.I)
EFFORTS = ("xhigh", "medium", "high", "low", "max")
CLAUDE_ALIASES = {"sonnet", "opus", "haiku", "fable", "default", "best", "opusplan"}
MODEL_ERROR_PATTERNS = {
    "antigravity": ("not recognized as a known model", "invalid model selection", "unknown model"),
    "openai": ("not supported when using codex", "model_not_found", "does not exist or you do not have access"),
    "claude": ("issue with the selected model", "may not exist or you may not have access", "not_found_error"),
}
_CONFIG_BACKED_UP = False


def is_model_error(prov, err):
    e = (err or "").lower()
    return any(k in e for k in MODEL_ERROR_PATTERNS.get(prov, ()))


def effort_of(slug):
    s = (slug or "").lower()
    for e in EFFORTS:                      # xhigh 要排在 high 前面
        if s.endswith("-" + e):
            return e
    return None


def list_agy_models(exe):
    r = subprocess.run([exe, "models"], capture_output=True, text=True, timeout=45, cwd=str(SANDBOX),
                       stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    return list(dict.fromkeys(m.group(1) for m in SLUG_RE.finditer((r.stdout or "") + "\n" + (r.stderr or ""))))


def pick_agy(old, slugs, want_effort):
    """挑替代模型：同樣的思考強度優先，其次挑快速省額度的系列（Hydrogen／Flash／Lite）。"""
    gem = [s for s in slugs if s.lower().startswith("gemini")] or slugs
    eff = effort_of(old) or want_effort

    def score(s):
        e = effort_of(s)
        same = 0 if e == eff else (1 if e is None else 2)
        cheap = 0 if any(k in s.lower() for k in ("hydrogen", "flash", "lite")) else 1
        return (same, cheap)
    return min(gem, key=score) if gem else None


def codex_catalog(exe):
    r = subprocess.run([exe, "debug", "models"], capture_output=True, text=True, timeout=60, cwd=str(SANDBOX),
                       stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    d = parse_json_loose(r.stdout)
    models = d.get("models") if isinstance(d, dict) else None
    return {m["slug"]: m for m in models or [] if isinstance(m, dict) and m.get("slug")}


def pick_codex(old, cat):
    """回傳 (新模型, 原因)；模型沒問題時回傳 (None, None)。"""
    m = cat.get(old)
    up = ((m or {}).get("upgrade") or {}).get("model")
    if m and not up:
        return None, None
    listed = sorted((x for x in cat.values() if x.get("visibility") == "list"), key=lambda x: x.get("priority", 999))
    if up and up in cat:
        return up, f"官方已建議改用 {up}"
    fam = old.rsplit("-", 1)[-1].lower() if "-" in old else ""
    same = [x for x in listed if fam and x["slug"].lower().endswith("-" + fam)]
    dflt = next((q["model"] for q in DEFAULT_CONFIG["participants"] if q["provider"] == "openai"), "")
    base = [x for x in listed if x["slug"] == dflt]     # 同系列優先，其次是本程式的預設模型
    pick = (same or base or listed or [None])[0]
    return (pick["slug"] if pick else None), "不在你帳號的可用清單上"


def inspect_models(p):
    """不花額度檢查這一位的模型設定。回傳 (要改的欄位 dict, 顯示用的文字列)；不寫檔。"""
    prov = p["provider"]
    if p["backend"] != "cli":
        return {}, []
    exe = resolve_exe(p["command"])
    if not exe:
        return {}, [f"找不到 {p['command']}，略過"]
    ch, notes = {}, []
    if prov == "antigravity":
        slugs = list_agy_models(exe)
        if not slugs:
            return {}, ["無法取得模型清單（可能還沒登入或沒有網路），略過"]
        low = {x.lower() for x in slugs}
        for k, dflt in (("model", "medium"), ("deep_model", "high")):
            old = p.get(k)
            if not old:
                continue
            if old.lower() in low:
                notes.append(f"{k} {old} ✓")
                continue
            new = pick_agy(old, slugs, dflt)
            if new:
                ch[k] = new
                notes.append(f"{k} {old} ✗ 已不在清單上 → 改成 {new}")
            else:
                notes.append(f"{k} {old} ✗ 已不在清單上，也找不到可替代的模型")
    elif prov == "openai":
        cat = codex_catalog(exe)
        if not cat:
            return {}, ["無法取得模型清單，略過"]
        model = p.get("model") or ""
        if model:
            new, why = pick_codex(model, cat)
            if new and new != model:
                ch["model"] = new
                notes.append(f"model {model} ✗ {why} → 改成 {new}")
                model = new
            elif why:
                notes.append(f"model {model} ✗ {why}，也找不到可替代的模型")
            else:
                notes.append(f"model {model} ✓")
        m = cat.get(model) or {}
        levels = [x.get("effort") for x in m.get("supported_reasoning_levels") or [] if isinstance(x, dict)]
        if levels:
            for k, prefer in (("effort", m.get("default_reasoning_level")), ("deep_effort", "high")):
                v = p.get(k)
                if v and v not in levels:
                    nv = prefer if prefer in levels else levels[0]
                    ch[k] = nv
                    notes.append(f"{k} {v} ✗ 這個模型不支援 → 改成 {nv}")
    elif prov == "claude":
        m = p.get("model") or ""
        if not m or m.split("[")[0].lower() in CLAUDE_ALIASES:
            notes.append(f"model {m or '預設'} ✓（別名會自動指向最新版）")
        else:
            notes.append(f"model {m}：無法免費確認；執行時若出錯會自動改成 sonnet")
    return ch, notes


def save_participant_changes(path, changes):
    """把 {名稱: {欄位: 值}} 寫回 config.json；第一次寫之前先備份成 config.json.bak。"""
    global _CONFIG_BACKED_UP
    f = Path(path)
    if not f.exists():
        return False
    try:
        raw = json.loads(f.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    hit = False
    for q in raw.get("participants") or []:
        for name, fields in changes.items():
            if str(q.get("name", "")).casefold() == name.casefold():
                q.update(fields)
                hit = True
    if not hit:
        return False
    try:
        if not _CONFIG_BACKED_UP:
            shutil.copyfile(f, f.with_name(f.name + ".bak"))
            _CONFIG_BACKED_UP = True
        f.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", "utf-8")
    except OSError:
        return False
    return True


def verify_models(cfg):
    """啟動時檢查所有 CLI 成員的模型（平行執行，不花額度）。回傳給網頁顯示的修正摘要。"""
    ps = [p for p in cfg["participants"] if p["enabled"] and p["backend"] == "cli"]
    if not ps:
        return []
    print("== 模型檢查（不花額度）==", flush=True)
    prepare_sandbox()
    results = {}

    def work(p):
        try:
            results[p["name"]] = inspect_models(p)
        except Exception as e:
            results[p["name"]] = ({}, [f"檢查失敗，略過：{oneline(str(e), 120)}"])
    threads = [threading.Thread(target=work, args=(p,), daemon=True) for p in ps]
    for t in threads:
        t.start()
    for t in threads:
        t.join(75)
    auto = cfg.get("auto_fix_models", True)
    changed = {}
    for p in ps:
        ch, notes = results.get(p["name"], ({}, ["檢查逾時，略過"]))
        for i, n in enumerate(notes or ["沒有可檢查的模型設定"]):
            print(f"  {p['name'] if i == 0 else '':<8} {n if auto else n.replace('→ 改成', '→ 建議改成')}")
        if ch and auto:
            p.update(ch)
            changed[p["name"]] = ch
        elif ch:
            print("           （config.json 設定 auto_fix_models = false，只提醒不修改）")
    summary = []
    if changed:
        saved = save_participant_changes(cfg.get("_config_path", "config.json"), changed)
        print("  → " + ("已自動改好並寫回 config.json（修改前的設定備份在 config.json.bak）" if saved
                        else "這次執行先改用新模型（config.json 裡沒有這一位的設定，所以沒有寫回）"))
        summary = [f"{n}：" + "、".join(f"{k} 改成 {v}" for k, v in ch.items()) for n, ch in changed.items()]
    print(flush=True)
    return summary


def repair_after_error(cfg, p):
    """對談中遇到模型類錯誤：找出可用的模型並套用。回傳要顯示的訊息；沒辦法修就回傳 None。"""
    if not cfg.get("auto_fix_models", True):
        return None
    if p["provider"] == "claude":
        ch = {} if (p.get("model") or "").split("[")[0].lower() == "sonnet" else {"model": "sonnet"}
    else:
        try:
            ch, _ = inspect_models(p)
        except Exception:
            ch = {}
    if not ch:
        return None
    p.update(ch)
    saved = save_participant_changes(cfg.get("_config_path", "config.json"), {p["name"]: ch})
    desc = "、".join(f"{k} 改成 {v}" for k, v in ch.items())
    return (f"{p['name']} 的模型有問題，已自動把 {desc}"
            + ("（已寫回 config.json，原設定備份在 config.json.bak）" if saved else "（這次執行有效）")
            + "，馬上重試。")


def check(cfg, usage, live=False):
    print("== AI 圓桌 環境檢查 ==\n")
    prepare_sandbox()
    all_ok = True
    for p in cfg["participants"]:
        head = f"[{p['name']}] backend={p['backend']}" + ("" if p["enabled"] else "（未啟用）")
        print(head)
        if not p["enabled"]:
            print()
            continue
        if p["backend"] == "cli" and p["provider"] == "gemini":
            all_ok = False
            print("  ! Google 已在 2026/6/18 停止讓個人帳號使用 Gemini CLI")
            print("    → 在 config.json 把 Gemini 的 \"backend\" 改成 \"api\"，並在 .env 放 GEMINI_API_KEY")
        if p["backend"] == "cli":
            exe = resolve_exe(p["command"])
            if not exe:
                print(f"  ✗ 找不到指令「{p['command']}」\n    安裝：{PROVIDER_DEFAULTS[p['provider']]['install']}\n")
                all_ok = False
                continue
            try:
                ver = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=60,
                                     encoding="utf-8", errors="replace").stdout.strip().splitlines()
                print(f"  ✓ {exe}  版本：{ver[-1] if ver else '?'}")
            except Exception as e:
                print(f"  ! 無法取得版本：{e}")
            help_cmd = [exe, "exec", "--help"] if p["provider"] == "openai" else [exe, "--help"]
            try:
                h = subprocess.run(help_cmd, capture_output=True, text=True, timeout=60,
                                   encoding="utf-8", errors="replace")
                helptext = h.stdout + h.stderr
                argv, _, _, _ = build_cli(p, "x", "y", exe)
                flags = sorted({a for a in argv[1:] if a.startswith("--")})
                missing = [f for f in flags if f not in helptext]
                if missing:
                    all_ok = False
                    print(f"  ! 這個版本的說明裡找不到參數：{', '.join(missing)}")
                    print("    → 請先更新 CLI；或在 config.json 把這位的 \"lean\" 設成 false 改用相容模式")
                else:
                    print(f"  ✓ 需要的參數都支援（{len(flags)} 個）")
            except Exception as e:
                print(f"  ! 無法讀取說明：{e}")
        elif p["backend"] == "api":
            key = os.environ.get(p["api_key_env"], "")
            ok = bool(key)
            all_ok &= ok
            src = KEY_SOURCE.get(p["api_key_env"], "系統環境變數")
            print(f"  {'✓' if ok else '✗'} {p['api_key_env']} "
                  + (f"來自 {src}：{mask(key)}" if ok else "未設定") + f"；模型 {p['api_model']}")
            if not ok:
                print(f"    → 在 roundtable.py 同資料夾建立 .env 檔，內容一行：{p['api_key_env']}=你的金鑰")
        else:
            print("  ✓ 示範模式，不會呼叫任何模型")
        u = usage.get(p["name"])
        print(f"  今日用量：{u['calls']}/{p['daily_max_calls'] or '∞'} 次，≈{u['tokens']:,}/{p['daily_max_tokens'] or '∞'} tokens")
        if live and p["backend"] != "mock":
            reason = block_reason(p, usage)
            if reason:
                print(f"  - 略過實測：{reason}")
            else:
                print("  … 實測中（花 1 次呼叫）", flush=True)
                system = "你是連線測試助理。只回覆兩個字：收到"
                try:
                    if p["backend"] == "api":
                        text, tok, _ = call_api(p, system, "測試", cfg["timeout_seconds"], 200)
                    else:
                        text, tok, _ = call_cli(p, system, "測試：請只回覆「收到」。", cfg["timeout_seconds"], None)
                    exact = tok is not None
                    tok = tok if exact else est_tokens(system) + est_tokens(text) + 10
                    usage.add(p["name"], 1, tok)
                    print(f"  ✓ 回覆：{clip(text, 60)}（{'' if exact else '≈'}{tok:,} tokens）")
                    if exact and tok > 20000:
                        print("    ! 單次就用了不少 token，代表 CLI 還帶著大型預設提示；可考慮換較省的模型")
                except Exception as e:
                    usage.add(p["name"], 1, 0)
                    all_ok = False
                    print(f"  ✗ 失敗：{clip(str(e), 300)}")
                    hint = error_hint(str(e))
                    print(f"    → {hint or '先在終端機直接執行一次該 CLI，確認已登入、額度未用完，再重試'}")
        print()
    print("結果：" + ("一切就緒 ✓" if all_ok else "有項目需要處理（見上方 ✗ / !）"))
    return 0 if all_ok else 1


def show_usage(cfg, usage):
    print(f"今日（{usage.today()}）用量")
    for p in cfg["participants"]:
        u = usage.get(p["name"])
        print(f"  {p['name']:<8} {u['calls']:>3}/{p['daily_max_calls'] or '∞'} 次   "
              f"≈{u['tokens']:,}/{p['daily_max_tokens'] or '∞'} tokens")


def set_enabled(path, name, on):
    """讓某一位加入或退出圓桌：只改 config.json 裡那一位的 enabled，其他設定不動。"""
    p = Path(path)
    if p.exists():
        try:
            raw = json.loads(p.read_text("utf-8"))
        except json.JSONDecodeError as e:
            sys.exit(f"config.json 格式錯誤（第 {e.lineno} 行）：{e.msg}")
    else:
        raw = json.loads(json.dumps(DEFAULT_CONFIG))
    parts = raw.get("participants") or []
    hit = [q for q in parts if str(q.get("name", "")).casefold() == name.casefold()]
    if not hit:
        names = "、".join(str(q.get("name", "")) for q in parts)
        sys.exit(f"找不到「{name}」。目前的成員：{names}")
    for q in hit:
        q["enabled"] = on
    p.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", "utf-8")
    state = "加入" if on else "退出"
    print(f"已讓「{hit[0].get('name')}」{state}圓桌（config.json 的 enabled = {'true' if on else 'false'}）")


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="AI 圓桌：讓 Claude、Gemini、ChatGPT 輪流聊天")
    ap.add_argument("--config", default=str(HERE / "config.json"), help="設定檔路徑")
    ap.add_argument("--demo", action="store_true", help="示範模式：假回覆，零 token")
    ap.add_argument("--check", action="store_true", help="檢查環境（不花 token）")
    ap.add_argument("--live", action="store_true", help="搭配 --check：每位實際送一句測試")
    ap.add_argument("--usage", action="store_true", help="顯示今日用量")
    ap.add_argument("--export", metavar="MD", nargs="+", help="把 transcripts 裡的 .md 逐字稿轉成分享頁（.html）")
    ap.add_argument("--topic", help="啟動後直接開始這個話題")
    ap.add_argument("--rounds", type=int, help="輪數（一輪 = 每位各講一次）")
    ap.add_argument("--web", action="store_true", help="一開始就開啟「上網查資料」")
    ap.add_argument("--deep", action="store_true", help="一開始就開啟「深度思考」")
    ap.add_argument("--no-limits", action="store_true", help="一開始就開啟「不設上限」（各平台額度仍有效）")
    ap.add_argument("--port", type=int, help="網頁埠號")
    ap.add_argument("--no-browser", action="store_true", help="不要自動開瀏覽器")
    ap.add_argument("--enable", metavar="NAME", help="讓某一位重新參加圓桌（例如 --enable Claude）")
    ap.add_argument("--disable", metavar="NAME", help="讓某一位不參加圓桌（例如 --disable Gemini）")
    ap.add_argument("--skip-model-check", action="store_true", help="啟動時不檢查模型（例如沒有網路時）")
    ap.add_argument("--list-clis", action="store_true", help=argparse.SUPPRESS)  # 給安裝程式用
    args = ap.parse_args()

    if args.enable or args.disable:
        return set_enabled(args.config, args.enable or args.disable, bool(args.enable))
    load_dotenv(HERE / ".env")
    cfg = load_config(args.config)
    cfg["_config_path"] = args.config
    if args.list_clis:
        for p in cfg["participants"]:
            if p["enabled"] and p["backend"] == "cli":
                print(f"{p['command']}|{p['provider']}|{p['name']}")
        return None
    if args.port:
        cfg["port"] = args.port
    if args.demo:
        for p in cfg["participants"]:
            p["backend"] = "mock"
    usage = UsageStore(USAGE_FILE)
    if args.export:
        for f in args.export:
            try:
                out, n = export_markdown_file(cfg, f)
                print(f"已匯出：{out}（{n} 則發言）")
            except OSError as e:
                print(f"無法匯出 {f}：{e}")
        return None
    if args.usage:
        return show_usage(cfg, usage)
    notices = [] if (args.demo or args.skip_model_check) else verify_models(cfg)
    if args.check:
        sys.exit(check(cfg, usage, args.live))

    prepare_sandbox()
    if args.web:
        cfg["web_search_default"] = True
    if args.deep:
        cfg["deep_thinking_default"] = True
    if args.no_limits:
        cfg["unlimited_default"] = True
    room = Room(cfg, usage, demo=args.demo, notices=notices)
    host, port = cfg["host"], int(cfg["port"])
    try:
        server = ThreadingHTTPServer((host, port), Handler)
    except OSError as e:
        sys.exit(f"無法使用埠號 {port}（{e}）。可能已經有一個圓桌在跑，或改用 --port 8766")
    server.daemon_threads = True
    server.room = room
    server.token = secrets.token_urlsafe(24)
    local = host in ("127.0.0.1", "localhost", "::1")
    server.allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"} if local else None
    url = f"http://127.0.0.1:{port}/"

    print("AI 圓桌已啟動" + ("（示範模式，零 token）" if args.demo else ""))
    print(f"  觀看網址：{url}")
    if not local:
        print(f"  ⚠ 目前綁定 {host}，同網段的裝置也能開啟這個頁面並操控對談")
    for p in cfg["participants"]:
        if p["enabled"]:
            u = usage.get(p["name"])
            print(f"  {p['name']:<8} {p['backend']:<4} 今日 {u['calls']}/{p['daily_max_calls'] or '∞'} 次")
    print("  按 Ctrl+C 結束\n")

    if args.topic:
        err = room.start(args.topic, args.rounds or cfg["default_rounds"])
        if err:
            print(err)
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\n正在結束…")
        room.stop()
        server.server_close()


if __name__ == "__main__":
    main()
