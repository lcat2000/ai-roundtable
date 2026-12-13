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
    "plan_timeout_seconds": 1200,        # 工作規劃模式每一步的逾時（上網查證、長篇輸出比較久）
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
# 工作規劃模式：討論怎麼完成一項工作。一位提出計畫 → 其他人逐一查證、挑問題 → 規劃者依意見修正後定案
# 這個模式不受圓桌的次數／token 上限限制，也不限字數（各平台自己的額度仍然有效）。
# --------------------------------------------------------------------------- #
PLAN_STAGE_LABEL = {"plan": "初版計畫", "improve": "改良版", "review": "檢查意見", "final": "定案版", "revise": "修改版",
                    "answer": "初步回答", "verify": "查證補充", "summary": "整理後的答案"}
PLAN_STAGE_DOING = {"plan": "規劃中", "improve": "改良中", "review": "檢查中", "final": "定案中", "revise": "修改中",
                    "answer": "回答中", "verify": "查證中", "summary": "整理中"}
PLAN_STEP_VERB = {"plan": "規劃", "improve": "改良", "review": "檢查", "final": "定案", "revise": "修改",
                  "answer": "回答", "verify": "查證", "summary": "整理"}
PLAN_STYLES = ("improve", "review")      # improve＝後面的人接手提出更好的完整版本；review＝只挑問題
CHECK_KINDS = ("improve", "review", "verify")   # 這幾步出錯時可以略過，交給下一位
FINAL_KINDS = ("final", "revise", "summary")
ASK_KINDS = ("answer", "verify", "summary")
ASK_LENGTHS = {"none": None, "short": 300, "medium": 600, "long": 1200}   # 一起找答案：每則回覆的字數上限（none＝不限）

PLAN_FORMAT = """請提出完成這項工作的完整計畫，用 Markdown 依下列格式輸出：

## 目標與範圍
這項工作要達成什麼、怎樣算完成（驗收標準）、哪些不在範圍內。需求沒寫清楚的地方，先用合理的假設規劃，並在這裡寫出你的假設。

## 執行步驟
依先後順序列成表格：
| 階段 | 工作項目 | 負責角色 | 需要的資源或工具 | 預估時間 | 怎樣算完成 |
標出哪些項目可以同時進行、哪些要等前一步完成。

## 時程與里程碑
關鍵的檢查點和日期（或第幾週）。

## 資源與預算
人力、工具、費用分項估算，標明幣別。

## 風險與因應
| 風險 | 可能性 | 影響 | 預防或因應方式 |

## 需要先確認或決定的事項
清單：要問誰、什麼時候要決定。

## 資料來源
列出你實際查到的網址（沒有上網就寫「無」）。

要求：步驟要具體、可以照著做；時間和成本要合理估算。引用的事實、規定、工具功能或價格不確定時，標明「未確認」。"""

REVIEW_FORMAT = """請檢查這份計畫，重點看：
1. 照著做能不能達成目標、有沒有漏掉必要的步驟
2. 步驟順序和相依關係是否合理、時程是否可行
3. 人力、資源與預算的估算是否實際
4. 有沒有漏掉的風險、因應方式是否可行
5. 引用的事實、規定、工具功能或價格是否正確、有沒有過時
6. 是否符合需求和限制條件

用 Markdown 依下列格式輸出：

## 檢查結論
一句話：可以直接執行、小幅修改，或需要大改。

## 問題清單
| 嚴重度 | 位置 | 問題 | 建議修正 | 依據或來源 |
嚴重度：高＝照原計畫會失敗或出大問題；中＝效果明顯變差或成本增加；低＝建議。位置寫哪一段、哪一個步驟。

## 做得好的地方
簡短幾點。

不要重寫整份計畫。"""

IMPROVE_FORMAT = """請接手這份計畫，提出「更好的完整版本」，不要只挑毛病：
- 保留做得好的部分；修正錯誤、遺漏和不可行的地方。
- 主動補上更好的做法：更省時間或成本的順序、更可靠的工具或方法、更周全的風險因應。
- 如果你認為整體方向有更好的選擇，可以大幅調整，但要說清楚理由和取捨。

用 Markdown 依下列格式輸出：

## 改良重點
| 類型 | 位置 | 原本 | 改良後 | 理由 |
類型寫「修正」（原本有錯或不可行）或「改良」（原本可行，但有更好的做法）。只列重要的項目。

---

接著輸出完整的改良版計畫，格式和原本相同（從「## 目標與範圍」開始，到「## 資料來源」），不要只寫差異。"""

FINAL_FORMAT = """請比較你的初版和其他人提出的改良版或意見，整合最好的部分，完成「定案版」計畫：
- 逐項判斷每個改良或意見：更好就採用；你判斷不正確或不符合需求的，可以不採用，但要說明理由。
- 不同版本的做法有衝突時，選最符合需求和限制條件的那一個。
- 輸出完整的定案版計畫，格式和初版相同（不要只寫差異）。
- 最後加一節「## 修改紀錄」，列出採用與未採用的改良或意見（註明是誰提的）和理由。"""

REVISE_FORMAT = """請依照主持人的修改要求調整計畫。
輸出完整的新版計畫，格式和目前的定案版相同（不要只寫差異），最後在「## 修改紀錄」說明這次改了什麼。"""


def build_plan_system(cfg, p, kind, deep=False, web=True):
    role = {"plan": "規劃者，負責提出完成這項工作的完整計畫",
            "improve": "改良者，負責接手前一版計畫並提出更好的完整版本",
            "review": "檢查者，負責找出計畫裡的問題並提出修正建議",
            "final": "規劃者，負責比較各版本與意見，整合成定案版計畫",
            "revise": "規劃者，負責依照主持人的要求修改計畫"}[kind]
    s = (f"你是「{p['name']}」，在 AI 圓桌擔任{role}。今天是 {datetime.now():%Y-%m-%d}。"
         f"請用{cfg['language']}回答，使用 Markdown（標題、表格、清單）。")
    if web:
        s += ("請上網查證計畫用到的事實、規定、工具功能、價格與時程，不要憑記憶臆測；"
              "查不到或無法確認的要標明「未確認」，並附上實際查到的網址。")
    else:
        s += "這次不能上網，請依你既有的知識作答；不確定或可能過時的地方要標明「需要查證」。"
    s += "不要讀寫檔案或執行指令；只輸出要給主持人看的內容，不要寫開場白或客套話。"
    if deep:
        s += "動筆前先仔細推敲步驟、相依關係和風險，確認可行再寫。"
    if p.get("persona"):
        s += f"你的角色設定：{p['persona']}。"
    return re.sub(r'[\r\n"%]', " ", s)


def plan_parts(plan, messages):
    """從訊息裡找出初版、改良版與檢查意見、目前的定案版，以及主持人的補充。"""
    ai = [m for m in messages if m["role"] == "ai"]
    draft = next((m for m in reversed(ai) if m.get("stage") == "plan"), None)
    reviews = [m for m in ai if m.get("stage") in ("improve", "review") and draft and m["id"] > draft["id"]]
    final = next((m for m in reversed(ai) if m.get("stage") in ("final", "revise")), None)
    notes = [m for m in messages if m["role"] == "mod" and m["id"] > plan["request_id"]]
    return draft, reviews, final, notes


def build_plan_user(cfg, plan, messages, p, kind):
    draft, reviews, final, notes = plan_parts(plan, messages)
    mod = cfg["moderator_name"]
    out = ["【要完成的工作】", plan["request"], ""]

    def add_notes(items, title=f"【{mod}的補充】"):
        if items:
            out.append(title)
            out.extend(f"- {m['text']}" for m in items)
            out.append("")

    if kind == "plan":
        add_notes(notes)
        out.append(PLAN_FORMAT)
    elif kind == "improve":
        if not draft:
            raise RuntimeError("找不到初版計畫，無法改良")
        latest = next((r for r in reversed(reviews) if r.get("stage") == "improve"), None) or draft
        chain = [draft["speaker"]] + [r["speaker"] for r in reviews if r.get("stage") == "improve"]
        if latest is draft:
            out += [f"【{draft['speaker']} 提出的初版計畫】", draft["text"], ""]
        else:
            out += [f"【目前最新的版本】（依序經過 {' → '.join(chain)}，這是 {latest['speaker']} 的改良版；"
                    "前面的「改良重點」說明了上一位改了什麼）", latest["text"], ""]
        add_notes(notes)
        out.append(IMPROVE_FORMAT)
    elif kind == "review":
        if not draft:
            raise RuntimeError("找不到初版計畫，無法檢查")
        out += [f"【{draft['speaker']} 提出的初版計畫】", draft["text"], ""]
        if reviews:
            out.append("【其他檢查者已經提出的意見】（可以補充，或指出你認為不正確的地方）")
            for r in reviews:
                out += [f"[{r['speaker']}]", r["text"], ""]
        add_notes(notes)
        out.append(REVIEW_FORMAT)
    elif kind == "final":
        if not draft:
            raise RuntimeError("找不到初版計畫，無法定案")
        out += ["【你的初版計畫】", draft["text"], ""]
        imps = [r for r in reviews if r.get("stage") == "improve"]
        revs = [r for r in reviews if r.get("stage") == "review"]
        if imps:
            out.append("【其他人依序提出的改良版】（後一版是接著前一版改的）")
            for r in imps:
                out += [f"[{r['speaker']} 的改良版]", r["text"], ""]
        if revs:
            out.append("【檢查意見】")
            for r in revs:
                out += [f"[{r['speaker']}]", r["text"], ""]
        if not reviews:
            out += ["（這次沒有收到其他人的改良版或意見，請自己再檢查一次）", ""]
        add_notes(notes)
        out.append(FINAL_FORMAT)
    else:  # revise
        base = final or draft
        if not base:
            raise RuntimeError("找不到可以修改的計畫")
        out += ["【目前的定案版】", base["text"], ""]
        add_notes([m for m in notes if m["id"] > base["id"]], f"【{mod}的修改要求】")
        out.append(REVISE_FORMAT)
    return "\n".join(out)


def call_mock_plan(p, kind, plan, stop_event):
    """示範模式：不花 token，產生看起來像真的規劃流程。"""
    stop_event.wait(random.uniform(1.0, 2.0))
    req = clip(plan["request"].splitlines()[0] if plan["request"] else "", 40)
    if kind == "review":
        text = ("## 檢查結論\n小幅修改即可（示範）。\n\n## 問題清單\n"
                "| 嚴重度 | 位置 | 問題 | 建議修正 | 依據或來源 |\n|---|---|---|---|---|\n"
                "| 高 | 執行步驟 第 3 項 | 示範：要等第 2 項完成才能開始，時程卻排成同時進行 | 往後挪一週，或先做不相依的部分 | |\n"
                "| 中 | 資源與預算 | 示範：沒算到教育訓練的時間 | 每人預留半天 | https://example.com/guide |\n"
                "| 低 | 風險與因應 | 示範：可以補上回復計畫 | 加一列「失敗時怎麼退回原狀」 | |\n\n"
                f"## 做得好的地方\n- 步驟寫得具體\n- 每一步都有完成條件\n\n（{p['name']} 的示範檢查意見）")
        return text, None, {"searches": random.choice([0, 2, 3])}
    title = {"plan": "示範計畫（初版）", "improve": f"示範計畫（{p['name']} 的改良版）",
             "final": "示範計畫（定案版）", "revise": "示範計畫（修改版）"}[kind]
    text = (f"## 目標與範圍\n{req}　{title}。這是示範模式的假資料，沒有實際上網。\n\n"
            "## 執行步驟\n| 階段 | 工作項目 | 負責角色 | 需要的資源或工具 | 預估時間 | 怎樣算完成 |\n|---|---|---|---|---|---|\n"
            "| 準備 | 1. 盤點現況 | 專案負責人 | 盤點表 | 3 天 | 清單經主管確認 |\n"
            "| 準備 | 2. 確認需求與限制 | 專案負責人 | 訪談 | 2 天 | **需求文件定稿** |\n"
            "| 執行 | 3. 分批導入 | 執行小組 | 測試環境 | 2 週 | 每批驗收通過 |\n"
            "| 收尾 | 4. 教育訓練與交接 | 專案負責人 | 簡報 | 3 天 | 使用者能自行操作 |\n\n"
            "## 時程與里程碑\n- 第 1 週：需求定稿\n- 第 3 週：導入完成\n- 第 4 週：結案\n\n"
            "## 風險與因應\n| 風險 | 可能性 | 影響 | 預防或因應方式 |\n|---|---|---|---|\n"
            "| 示範：關鍵人員請假 | 中 | 高 | 指定代理人 |\n\n"
            "## 需要先確認或決定的事項\n- [ ] 預算上限（找主管，第 1 週前）\n\n## 資料來源\n- https://example.com/guide")
    if kind == "improve":
        text = ("## 改良重點\n| 類型 | 位置 | 原本 | 改良後 | 理由 |\n|---|---|---|---|---|\n"
                "| 修正 | 執行步驟 第 3 項 | 和第 2 項同時進行 | 第 2 項完成後才開始 | 有相依關係（示範） |\n"
                "| 改良 | 執行步驟 第 3 項 | 一次全部導入 | 先找 5 人試行一週 | 早點發現問題，風險較低（示範） |\n\n---\n\n" + text)
    if kind in ("final", "revise"):
        text += "\n\n## 修改紀錄\n- 採用：第 3 項改成第 2 項完成後才開始（Gemini）\n- 採用：先找 5 人試行一週（ChatGPT）\n- 未採用：回復計畫（範圍外，另案處理）"
    return text, None, {"searches": random.choice([0, 3, 5])}


# --------------------------------------------------------------------------- #
# 一起找答案：一位先回答 → 其他人查證、補充或更正 → 先回答的人整理出答案；答案出來後可以追問
# --------------------------------------------------------------------------- #
def build_ask_system(cfg, p, kind, deep=False, web=True):
    role = {"answer": "先回答主持人的問題",
            "verify": "查證前面的回答，指出錯誤、補上遺漏",
            "summary": "整理大家的回答與查證，給出最後的答案"}[kind]
    s = (f"你是「{p['name']}」，在 AI 圓桌和其他 AI 一起找答案，這一步由你{role}。今天是 {datetime.now():%Y-%m-%d}。"
         f"請用{cfg['language']}回答，可以用 Markdown。")
    if web:
        s += "請上網查證，不要憑記憶臆測；引用資料時附上實際查到的網址。"
    else:
        s += "這次不能上網，請依你既有的知識作答；不確定或可能過時的地方要標明。"
    s += "不要讀寫檔案或執行指令；只輸出要給主持人看的內容，不要寫開場白或客套話。"
    if deep:
        s += "回答前先仔細推敲，檢查前提、證據和可能的反例。"
    if p.get("persona"):
        s += f"你的角色設定：{p['persona']}。"
    return re.sub(r'[\r\n"%]', " ", s)


def ask_parts(plan, messages):
    """這一輪的問題、先回答的內容、查證補充、之前整理出的答案，以及主持人的補充。"""
    byid = {m["id"]: m for m in messages}
    q = byid.get(plan.get("q_id"), {}).get("text") or plan["request"]
    ai = [m for m in messages if m["role"] == "ai" and m["id"] > plan.get("q_id", 0)]
    ans = next((m for m in reversed(ai) if m.get("stage") == "answer"), None)
    checks = [m for m in ai if m.get("stage") == "verify" and ans and m["id"] > ans["id"]]
    prev = [m for m in messages if m["role"] == "ai" and m.get("stage") == "summary" and m["id"] < plan.get("q_id", 0)]
    notes = [m for m in messages if m["role"] == "mod" and m["id"] > plan.get("q_id", 0)]
    return q, ans, checks, prev, notes


def build_ask_user(cfg, plan, messages, kind):
    q, ans, checks, prev, notes = ask_parts(plan, messages)
    mod = cfg["moderator_name"]
    limit = ASK_LENGTHS.get(plan.get("length") or "none")
    out = []
    if plan.get("q_id") != plan.get("request_id"):
        out += ["【原本的問題】", plan["request"], ""]
        if prev:
            out += ["【先前整理出的答案】", prev[-1]["text"], ""]
        out += ["【這次的追問】", q, ""]
    else:
        out += ["【問題】", q, ""]
    if notes:
        out.append(f"【{mod}的補充】")
        out.extend(f"- {m['text']}" for m in notes)
        out.append("")
    cap = f"\n- 回覆控制在 {limit} 字以內。" if limit else ""
    if kind == "answer":
        out.append("請先回答這個問題：\n- 先直接給結論，再說明理由和依據。\n"
                   "- 有不確定或有爭議的地方要說清楚。\n- 用到網路資料時附上來源網址。" + cap)
    elif kind == "verify":
        if not ans:
            raise RuntimeError("找不到先回答的內容，無法查證")
        out += [f"【{ans['speaker']} 的回答】", ans["text"], ""]
        if checks:
            out.append("【其他人已經提出的查證】（可以補充，或指出你認為不正確的地方）")
            for c in checks:
                out += [f"[{c['speaker']}]", c["text"], ""]
        out.append("請查證上面的回答：\n- 第一句先說「同意」「部分同意」或「不同意」。\n"
                   "- 指出錯誤或過時的地方並更正，補上重要但遺漏的資訊；沒問題的部分不用重複。\n"
                   "- 附上依據或來源網址。" + cap)
    else:  # summary
        if not ans:
            raise RuntimeError("找不到先回答的內容，無法整理")
        out += ["【你的初步回答】", ans["text"], ""]
        if checks:
            out.append("【其他人的查證與補充】")
            for c in checks:
                out += [f"[{c['speaker']}]", c["text"], ""]
        else:
            out += ["（這次沒有收到其他人的查證，請自己再檢查一次）", ""]
        out.append("請整理出最後的答案：\n- 先給結論，再列出重點。\n"
                   "- 採用正確的更正與補充；大家意見不同時，說明各方的說法和你的判斷。\n"
                   "- 有引用資料的話，最後列出「## 來源」。" + cap)
    return "\n".join(out)


def call_mock_ask(p, kind, stop_event):
    stop_event.wait(random.uniform(0.8, 1.6))
    if kind == "answer":
        text = ("**結論（示範）**：大致上可以，但要看條件。\n\n- 理由一：示範說明\n- 理由二：示範說明\n\n"
                "來源：https://example.com/a")
    elif kind == "verify":
        text = random.choice(["部分同意。", "同意。", "不同意。"]) + (
            "理由二的數字已經過時，2026 年的新規定改成 30 天（示範）。另外補充一點：要先確認適用範圍。"
            "\n\n來源：https://example.com/b")
    else:
        text = ("## 結論\n大致上可以，但期限是 30 天（示範）。\n\n## 重點\n- 理由一（大家同意）\n"
                "- 理由二：已依查證更正為 30 天\n- 補充：先確認適用範圍\n\n## 來源\n- https://example.com/a\n- https://example.com/b")
    return text + f"\n\n（{p['name']} 的示範內容，沒有實際上網）", None, {"searches": random.choice([0, 1, 2])}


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
        self.mode = "chat"          # chat = 自由對談；plan = 工作規劃
        self.plan = None
        self.current_task = None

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
                if m.get("stage"):
                    extra += f"・{PLAN_STAGE_LABEL.get(m['stage'], m['stage'])}"
                line = f"**{who}**（{m['ts']}{extra}）\n\n{m['text']}\n\n"
            with self.transcript.open("a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass

    # ---- 控制 ----
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def modes_text(self):
        if self.mode in ("plan", "ask"):
            web = self.plan.get("web", True) if self.plan else True
            if self.mode == "ask":
                n = ASK_LENGTHS.get(self.plan.get("length") or "none") if self.plan else None
                return ("一起找答案" + ("・上網查證" if web else "・不上網") + ("・深度思考" if self.deep else "")
                        + (f"・每則約 {n} 字內" if n else "・不限字數") + ("・不設上限" if self.unlimited else ""))
            return ("工作規劃" + ("・上網查證" if web else "・不上網") + ("・深度思考" if self.deep else "")
                    + ("・不設上限" if self.unlimited else "・照每日上限"))
        on = [x for x, v in (("上網查資料", self.web), ("深度思考", self.deep), ("不設上限", self.unlimited)) if v]
        return "、".join(on) if on else "標準模式（不上網、低思考強度）"

    def start(self, topic, rounds, web=None, deep=None, unlimited=None):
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
            if unlimited is not None:
                self.unlimited = bool(unlimited)
            self._reset()
            self.topic = topic[:500]
            self._add("sys", "", f"新話題：{self.topic}　（{self.modes_text()}）")
            return self._launch(rounds)

    def start_plan(self, request, planner=None, reviewers=None, deep=None, web=None, style=None, unlimited=True):
        request = (request or "").strip()[:4000]
        if not request:
            return "請先寫下要完成的工作"
        people = [p for p in self.cfg["participants"] if p["enabled"]]
        names = [p["name"] for p in people]
        if len(people) < 2:
            return "工作規劃需要至少兩位啟用的 AI（一位規劃，其他人接手改良或檢查）"
        planner = planner if planner in names else names[0]
        if reviewers is None:
            reviewers = [n for n in names if n != planner]
        reviewers = [n for n in dict.fromkeys(reviewers) if n in names and n != planner]
        if not reviewers:
            return "請至少再選一位接手的 AI"
        with self.lock:
            if self.running():
                return "正在進行中，請先按「停止」"
            if deep is not None:
                self.deep = bool(deep)
            if unlimited is not None:
                self.unlimited = bool(unlimited)
            self._reset()
            self.mode = "plan"
            first = re.split(r"[，,。；;！!？?]", request.splitlines()[0].strip())[0].strip()
            self.topic = f"工作規劃：{clip(first, 30)}"
            style = style if style in PLAN_STYLES else "improve"
            steps = [("plan", planner)] + [(style, r) for r in reviewers] + [("final", planner)]
            self.plan = {"request": request, "request_id": 0, "planner": planner, "reviewers": reviewers,
                         "steps": steps, "states": ["pending"] * len(steps), "next": 0, "final_id": None,
                         "web": True if web is None else bool(web), "style": style}
            middle = "依序提出改良版" if style == "improve" else "檢查"
            flow = f"{planner} 規劃 → {'、'.join(reviewers)} {middle} → {planner} 整合定案"
            self._add("sys", "", f"工作規劃開始：{flow}（{self.modes_text()}；每一步可能要幾分鐘）")
            self.plan["request_id"] = self._add("mod", self.cfg["moderator_name"], request)["id"]
            return self._launch_plan()

    def start_ask(self, question, answerer=None, helpers=None, deep=None, web=None, length=None, unlimited=None):
        question = (question or "").strip()[:4000]
        if not question:
            return "請先輸入問題"
        people = [p for p in self.cfg["participants"] if p["enabled"]]
        names = [p["name"] for p in people]
        if len(people) < 2:
            return "一起找答案需要至少兩位啟用的 AI"
        answerer = answerer if answerer in names else names[0]
        if helpers is None:
            helpers = [n for n in names if n != answerer]
        helpers = [n for n in dict.fromkeys(helpers) if n in names and n != answerer]
        if not helpers:
            return "請至少再選一位一起查證的 AI"
        length = length if length in ASK_LENGTHS else "none"
        with self.lock:
            if self.running():
                return "正在進行中，請先按「停止」"
            if deep is not None:
                self.deep = bool(deep)
            if unlimited is not None:
                self.unlimited = bool(unlimited)
            self._reset()
            self.mode = "ask"
            first = re.split(r"[，,。；;！!？?]", question.splitlines()[0].strip())[0].strip()
            self.topic = f"一起找答案：{clip(first, 30)}"
            steps = self._ask_cycle(answerer, helpers)
            self.plan = {"flow": "ask", "request": question, "request_id": 0, "q_id": 0, "planner": answerer,
                         "reviewers": helpers, "steps": steps, "states": ["pending"] * len(steps), "next": 0,
                         "final_id": None, "web": True if web is None else bool(web), "style": "verify",
                         "length": length}
            self._add("sys", "", f"一起找答案：{answerer} 先回答 → {'、'.join(helpers)} 查證補充 → {answerer} 整理答案"
                                 f"（{self.modes_text()}）")
            qid = self._add("mod", self.cfg["moderator_name"], question)["id"]
            self.plan["request_id"] = self.plan["q_id"] = qid
            return self._launch_plan()

    @staticmethod
    def _ask_cycle(answerer, helpers):
        return [("answer", answerer)] + [("verify", h) for h in helpers] + [("summary", answerer)]

    def plan_finished(self):
        return bool(self.plan) and self.plan["next"] >= len(self.plan["steps"])

    def _launch_plan(self):
        pl = self.plan
        for i in range(pl["next"], len(pl["steps"])):
            pl["states"][i] = "pending"
        self.stop_event = threading.Event()
        self.status = "running"
        self.thread = threading.Thread(target=self._run_plan, daemon=True)
        self.thread.start()
        return None

    def model_info(self, name, refresh=False):
        p = next((q for q in self.cfg["participants"] if q["name"] == name), None)
        if p is None:
            return {"error": "找不到這位成員"}
        if p["backend"] == "api":
            opts, note = [], "API 模式：請在「其他」輸入模型名稱。"
        else:
            opts, note, _ = model_options(p, refresh)
        return {"name": p["name"], "provider": p["provider"], "backend": p["backend"],
                "model": p.get(model_field(p)) or "", "deep_model": p.get("deep_model") or "",
                "has_deep_model": p["provider"] == "antigravity" and p["backend"] != "api",
                "options": opts, "note": note}

    def set_model(self, name, model, deep_model=None, remember=False):
        """換模型：立刻生效（從下一次發言開始）；remember=True 時也寫回 config.json。回傳 (錯誤, 結果說明)。"""
        p = next((q for q in self.cfg["participants"] if q["name"] == name), None)
        if p is None:
            return "找不到這位成員", None
        model = (model or "").strip()
        if not model:
            return f"{name}：請選一個模型", None
        for m in (model, deep_model or ""):
            if m and not MODEL_NAME_RE.match(m):
                return f"{name}：模型名稱只能用英文字母、數字和 . _ - : [ ]", None
        ch = {model_field(p): model}
        if deep_model is not None and p["provider"] == "antigravity" and p["backend"] != "api":
            ch["deep_model"] = deep_model.strip()
        notes = []
        if p["provider"] == "openai" and p["backend"] != "api":     # 新模型不支援原本的思考強度時，改成它的預設值
            _, _, cat = model_options(p)
            m = cat.get(model) or {}
            levels = [x.get("effort") for x in m.get("supported_reasoning_levels") or [] if isinstance(x, dict)]
            for k, prefer in (("effort", m.get("default_reasoning_level")), ("deep_effort", "high")):
                v = p.get(k)
                if levels and v and v not in levels:
                    ch[k] = prefer if prefer in levels else levels[0]
                    notes.append(f"{k} 改成 {ch[k]}（新模型不支援 {v}）")
        changed = {k: v for k, v in ch.items() if p.get(k) != v}
        with self.lock:
            p.update(ch)
            if changed and self.topic:
                desc = model + (f"，深度思考用 {ch['deep_model'] or model}" if "deep_model" in changed else "")
                self._add("sys", "", f"{name} 改用 {desc}（從下一次發言開始）")
        saved = save_participant_changes(self.cfg.get("_config_path", "config.json"), {name: ch}) if remember else False
        if remember and not saved:
            notes.append("沒辦法寫進 config.json（檔案不存在、格式錯誤或裡面沒有這位成員），只在這次執行有效")
        what = "已記住，下次啟動也會用" if saved else ("這次執行有效" if changed else "沒有變更")
        return None, f"{name}：{model}（{what}）" + ("；" + "；".join(notes) if notes else "")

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
            if self.mode in ("plan", "ask"):
                if self.plan_finished():
                    return ("已經有答案了；想追問的話，在下方輸入問題" if self.mode == "ask"
                            else "已經定案了；想調整的話，在下方輸入修改要求")
                self._add("sys", "", "從中斷的那一步繼續。")
                return self._launch_plan()
            return self._launch(rounds)

    def say(self, text):
        text = (text or "").strip()[:1000]
        if not text:
            return "內容是空的"
        with self.lock:
            if not self.topic:
                return "請先開始一個話題"
            msg = self._add("mod", self.cfg["moderator_name"], text)
            if self.running():
                return None
            if self.mode == "ask":
                if self.plan_finished():      # 追問：大家再一起查一輪
                    cyc = self._ask_cycle(self.plan["planner"], self.plan["reviewers"])
                    self.plan["steps"] += cyc
                    self.plan["states"] += ["pending"] * len(cyc)
                    self.plan["q_id"] = msg["id"]
                return self._launch_plan()
            if self.mode == "plan":
                if self.plan_finished():      # 定案後的修改要求：規劃者改出新版
                    self.plan["steps"].append(("revise", self.plan["planner"]))
                    self.plan["states"].append("pending")
                return self._launch_plan()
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

    def _run_plan(self):
        pl = self.plan
        people = [p for p in self.cfg["participants"] if p["enabled"]]
        byname = {p["name"]: p for p in people}
        ended_by = None
        try:
            while pl["next"] < len(pl["steps"]) and not self.stop_event.is_set():
                i = pl["next"]
                kind, name = pl["steps"][i]
                p = byname.get(name)
                if p is None:
                    ended_by = f"{name} 沒有啟用，無法進行「{PLAN_STEP_VERB[kind]}」。"
                    break
                if not self.unlimited:      # 沒勾「不設上限」時，照一般對談的每日上限
                    why = block_reason(p, self.usage)
                    if why:
                        with self.lock:
                            pl["states"][i] = "failed"
                            if kind in CHECK_KINDS and any(k in FINAL_KINDS for k, _ in pl["steps"][i + 1:]):
                                self._add("sys", "", f"{name}：{why}，這次先略過。")
                                pl["next"] = i + 1
                                continue
                        ended_by = f"{name}：{why}。可以開「不設上限」後按「繼續」。"
                        break
                with self.lock:
                    pl["states"][i] = "running"
                ok = self._turn(p, people, task=kind)
                with self.lock:
                    if self.stop_event.is_set():
                        pl["states"][i] = "pending"
                        break
                    if ok:
                        pl["states"][i] = "done"
                        pl["next"] = i + 1
                        if kind in FINAL_KINDS:
                            pl["final_id"] = self.messages[-1]["id"]
                        continue
                    pl["states"][i] = "failed"
                    if kind in CHECK_KINDS:
                        done = any(k in CHECK_KINDS and st == "done" for (k, _), st in zip(pl["steps"], pl["states"]))
                        more_reviews = any(k in CHECK_KINDS for k, _ in pl["steps"][i + 1:])
                        if done or more_reviews:
                            self._add("sys", "", f"{name} 的「{PLAN_STEP_VERB[kind]}」沒有完成，先略過，繼續下一步。")
                            pl["next"] = i + 1
                            continue
                    ended_by = f"{name} 的「{PLAN_STEP_VERB[kind]}」沒有完成。可以按「繼續」重試這一步。"
                    break
        except Exception as e:  # 保險
            ended_by = f"發生未預期錯誤：{e}"
        finally:
            with self.lock:
                self.current = None
                self.current_task = None
                if ended_by:
                    self._add("sys", "", ended_by)
                elif self.stop_event.is_set():
                    self._add("sys", "", "已停止。按「繼續」可以從這一步接著做。")
                elif self.plan_finished() and self.mode == "ask":
                    self._add("sys", "", "已整理出答案 ✓ 想追問的話，在下方輸入問題，大家會再一起查一輪。")
                elif self.plan_finished():
                    self._add("sys", "", "已定案 ✓ 可以按「匯出定案計畫」下載。想調整的話，在下方輸入修改要求，"
                                         f"{pl['planner']} 會改出新版。")
                self.status = "done"

    def _turn(self, p, people, task=None):
        cfg = self.cfg
        with self.lock:
            self.current = p["name"]
            web, deep = self.web, self.deep
            if task:                     # 工作規劃：不限字數；是否上網依開始時的選擇
                web = self.plan.get("web", True)
                self.current_task = PLAN_STAGE_DOING[task] + ("（上網查證中）" if web else "")
                try:
                    if task in ASK_KINDS:
                        system = build_ask_system(cfg, p, task, deep, web)
                        user = build_ask_user(cfg, self.plan, self.messages, task)
                    else:
                        system = build_plan_system(cfg, p, task, deep, web)
                        user = build_plan_user(cfg, self.plan, self.messages, p, task)
                except RuntimeError as e:
                    self.current = self.current_task = None
                    self._add("sys", "", f"{p['name']} 無法開始：{e}")
                    return False
            else:
                others = "、".join(q["name"] for q in people if q is not p) or "（無）"
                system = build_system(cfg, p, others, self.web, self.deep)
                user = build_user(cfg, self.topic, self.messages, p)
            last = next((m["speaker"] for m in reversed(self.messages) if m["role"] == "ai"), None)
        if task in ASK_KINDS:
            timeout = cfg.get("extended_timeout_seconds", 480) if (web or deep) else cfg["timeout_seconds"]
        elif task:
            timeout = cfg.get("plan_timeout_seconds", 1200)
        else:
            timeout = cfg.get("extended_timeout_seconds", 480) if (web or deep) else cfg["timeout_seconds"]
        t0 = time.time()
        for attempt in (1, 2):
            err, text, tokens, info = None, "", None, {}
            try:
                if p["backend"] == "mock":
                    if task in ASK_KINDS:
                        text, tokens, info = call_mock_ask(p, task, self.stop_event)
                    elif task:
                        text, tokens, info = call_mock_plan(p, task, self.plan, self.stop_event)
                    else:
                        text, tokens, info = call_mock(p, self.topic, last, self.stop_event, web, deep)
                elif p["backend"] == "api":
                    max_out = 16000 if task else max(800, cfg["reply_max_chars"] * 3)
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
            self.current_task = None
            self.session_tokens += tokens if p["backend"] != "mock" else 0
            if self.stop_event.is_set():
                return False
            if err:
                self.fails[p["name"]] = self.fails.get(p["name"], 0) + 1
                hint = error_hint(err)
                self._add("sys", "", f"{p['name']} 發生錯誤：{clip(err, 300)}" + (f"　→ {hint}" if hint else ""))
                if self.fails[p["name"]] >= 2 and self.mode == "chat":
                    self.disabled[p["name"]] = "連續錯誤，本場暫停"
                    self._add("sys", "", f"{p['name']} 連續出錯，本場先暫停它（可先執行 --check 排查）。")
                return False
            self.fails[p["name"]] = 0
            meta = {"stage": task} if task else {}
            self._add("ai", p["name"], clean_reply(text, p["name"]),
                      tokens=tokens, exact=exact, secs=round(time.time() - t0, 1),
                      web=int((info or {}).get("searches") or 0), deep=deep, **meta)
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

    def export_plan_html(self):
        """只有定案版計畫的分享頁：回傳 (檔名, HTML)；同時在逐字稿旁另存 .html 和 .md。"""
        with self.lock:
            if not self.plan or not self.plan.get("final_id"):
                return None, None
            final = next((dict(m) for m in self.messages if m["id"] == self.plan["final_id"]), None)
            plan = dict(self.plan)
            topic, transcript = self.topic, self.transcript
            started = transcript.stem[:15] if transcript else datetime.now().strftime("%Y%m%d-%H%M%S")
        if not final:
            return None, None
        when = datetime.now().strftime("%Y-%m-%d %H:%M")
        html = render_plan_export(self.cfg, topic, plan, final, when)
        suffix = "_答案" if plan.get("flow") == "ask" else "_定案"
        name = export_name(topic, started[:13]).replace(".html", suffix + ".html")
        if transcript is not None:
            try:
                base = transcript.with_name(transcript.stem + suffix)
                base.with_suffix(".html").write_text(html, "utf-8")
                base.with_suffix(".md").write_text(f"# {topic}\n\n{final['text']}\n", "utf-8")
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
                "session_tokens": self.session_tokens,
                "session_max_tokens": 0 if self.mode in ("plan", "ask") else self.session_cap(),
                "web": self.web, "deep": self.deep, "unlimited": self.unlimited,
                "demo": self.demo, "participants": parts,
                "mode": self.mode, "current_task": self.current_task,
                "plan": None if not self.plan else {
                    "planner": self.plan["planner"], "reviewers": self.plan["reviewers"],
                    "style": self.plan.get("style", "review"), "flow": self.plan.get("flow", "plan"),
                    "length": self.plan.get("length"),
                    "steps": [{"kind": k, "name": n, "verb": PLAN_STEP_VERB[k], "state": st}
                              for (k, n), st in zip(self.plan["steps"], self.plan["states"])],
                    "finished": self.plan_finished(), "final_id": self.plan["final_id"]},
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
.md p{margin:.3em 0}.md>:first-child{margin-top:0}.md>:last-child{margin-bottom:0}
.md h2,.md h3,.md h4,.md h5,.md h6{margin:.9em 0 .35em;line-height:1.4}
.md h2{font-size:1.18em}.md h3{font-size:1.1em}.md h4{font-size:1.02em}.md h5,.md h6{font-size:.96em}
.md ul,.md ol{margin:.3em 0;padding-left:1.4em}.md li.l2{margin-left:1.3em}
.md .tbl{overflow-x:auto;margin:.5em 0}
.md table{border-collapse:collapse;font-size:.92em;min-width:100%}
.md th,.md td{border:1px solid var(--line);padding:4px 8px;vertical-align:top;text-align:left}
.md th{background:#8881;font-weight:600;white-space:nowrap}
.md blockquote{margin:.4em 0;padding:.1em .8em;border-left:3px solid var(--line);color:var(--muted)}
.md pre{background:#8881;padding:8px 10px;border-radius:6px;overflow-x:auto;white-space:pre-wrap}
.md hr{border:none;border-top:1px solid var(--line);margin:.8em 0}
.stg{border-color:var(--c)!important;color:var(--ink)}
.msg.final .bub{border:2px solid var(--c);box-shadow:0 2px 10px #0000000d}
.req{margin:18px 0 6px;border:1px solid var(--line);border-radius:10px;background:var(--panel);padding:8px 14px;font-size:14px}
.req summary{cursor:pointer;color:var(--muted)}
.doc{margin:12px 0;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px 22px;overflow-wrap:anywhere}
.doc .md h2:first-child{margin-top:0}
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


# ---- Markdown（安全版）：先跳脫所有文字，只產生固定幾種標籤；網頁上的 JS 版本與這裡逐字對應 ----
MD_LINK_RE = re.compile(r"\[([^\]\n]{1,300})\]\((https?://[^\s()<>]+)\)")
MD_URL_RE = re.compile("https?://[^\\s<>\"'）」』】，。；、\x00]+")
MD_TABLE_SEP_RE = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?$")
MD_UL_RE = re.compile(r"^(\s*)[-*•]\s+(.*)$")
MD_OL_RE = re.compile(r"^(\s*)(\d{1,3})[.)]\s+(.*)$")


def trim_url(u):
    while u and (u[-1] in ".,;:!?" or (u[-1] == ")" and u.count("(") < u.count(")"))):
        u = u[:-1]
    return u


def md_inline(text):
    links = []

    def keep(label, url):
        links.append(f'<a href="{esc_html(url)}" rel="noopener noreferrer nofollow">{esc_html(label)}</a>')
        return f"\x00{len(links) - 1}\x00"
    t = (text or "").replace("\x00", "")
    t = MD_LINK_RE.sub(lambda m: keep(m.group(1), m.group(2)), t)

    def bare(m):
        u = trim_url(m.group(0))
        return keep(u, u) + m.group(0)[len(u):]
    t = MD_URL_RE.sub(bare, t)
    h = esc_html(t)
    h = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", h)
    h = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", h)
    return re.sub("\x00(\\d+)\x00", lambda m: links[int(m.group(1))], h)


def md_cells(line):
    t = line.strip()
    if t.startswith("|"):
        t = t[1:]
    if t.endswith("|"):
        t = t[:-1]
    return [c.strip() for c in t.split("|")]


def md_html(text):
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out, para, i, n = [], [], 0, len(lines)

    def flush():
        if para:
            out.append("<p>" + "<br>".join(md_inline(x) for x in para) + "</p>")
            para.clear()
    while i < n:
        line = lines[i]
        st = line.strip()
        if not st:
            flush()
            i += 1
            continue
        if st.startswith("```"):
            flush()
            j, code = i + 1, []
            while j < n and not lines[j].strip().startswith("```"):
                code.append(lines[j])
                j += 1
            out.append("<pre><code>" + esc_html("\n".join(code)) + "</code></pre>")
            i = j + 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", st)
        if m:
            flush()
            lv = min(len(m.group(1)) + 1, 6)
            out.append(f"<h{lv}>{md_inline(m.group(2).rstrip('#').strip())}</h{lv}>")
            i += 1
            continue
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", st):
            flush()
            out.append("<hr>")
            i += 1
            continue
        if st.startswith("|") and i + 1 < n and MD_TABLE_SEP_RE.match(lines[i + 1].strip()):
            flush()
            head = md_cells(st)
            rows, j = [], i + 2
            while j < n and lines[j].strip().startswith("|"):
                rows.append(md_cells(lines[j]))
                j += 1
            th = "".join(f"<th>{md_inline(c)}</th>" for c in head)
            body = "".join("<tr>" + "".join(f"<td>{md_inline(c)}</td>" for c in r) + "</tr>" for r in rows)
            out.append(f'<div class="tbl"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>')
            i = j
            continue
        if st.startswith(">"):
            flush()
            q, j = [], i
            while j < n and lines[j].strip().startswith(">"):
                q.append(re.sub(r"^>\s?", "", lines[j].strip()))
                j += 1
            out.append("<blockquote>" + "<br>".join(md_inline(x) for x in q) + "</blockquote>")
            i = j
            continue
        mu, mo = MD_UL_RE.match(line), MD_OL_RE.match(line)
        if mu or mo:
            flush()
            tag = "ul" if mu else "ol"
            items, j = [], i
            while j < n:
                ln = lines[j]
                a = MD_UL_RE.match(ln) if tag == "ul" else MD_OL_RE.match(ln)
                if a:
                    ind, body = len(a.group(1).replace("\t", "    ")), a.group(2 if tag == "ul" else 3)
                    tm = re.match(r"^\[([ xX])\]\s+(.*)$", body)
                    if tm:
                        body = ("☑ " if tm.group(1) != " " else "☐ ") + tm.group(2)
                    items.append([ind, [body]])
                    j += 1
                elif items and ln.strip() and ln[:1] in (" ", "\t") and not (MD_UL_RE.match(ln) or MD_OL_RE.match(ln)):
                    items[-1][1].append(ln.strip())
                    j += 1
                else:
                    break
            base = min(x[0] for x in items)
            lis = "".join(("<li class=\"l2\">" if ind > base else "<li>")
                          + "<br>".join(md_inline(x) for x in body) + "</li>" for ind, body in items)
            out.append(f"<{tag}>{lis}</{tag}>")
            i = j
            continue
        para.append(st)
        i += 1
    flush()
    return '<div class="md">' + "".join(out) + "</div>"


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
        stage = m.get("stage")
        if stage:
            tags = f'<span class="tag stg">{esc_html(PLAN_STAGE_LABEL.get(stage, stage))}</span>' + tags
        meta = f'<div class="meta"><b>{esc_html(name)}</b>{esc_html(m.get("ts", ""))}{tags}</div>'
        body = fmt_html(m.get("text", "")) if m["role"] == "mod" else md_html(m.get("text", ""))
        bub = f'<div class="bub">{meta}<div>{body}</div></div>'
        if m["role"] == "mod":
            items.append(f'<div class="msg mod" style="--c:#555">{bub}</div>')
        else:
            c = colors.get(name, "#888888")
            av = f'<div class="av">{esc_html(name[:1] or "?")}</div>'
            fin = " final" if stage in FINAL_KINDS else ""
            items.append(f'<div class="msg{fin}" style="--c:{esc_html(c)}">{av}{bub}</div>')
    title = f"{topic} · AI 圓桌" if topic else "AI 圓桌"
    out = EXPORT_PAGE
    for k, v in (("__TITLE__", esc_html(title)), ("__WHEN__", esc_html(when)), ("__TOPIC__", esc_html(topic or "（未命名話題）")),
                 ("__PEOPLE__", chips), ("__MODES__", esc_html(" · ".join(modes))),
                 ("__MESSAGES__", "\n".join(items) or '<p class="modes">（這場還沒有發言）</p>'),
                 ("__PROJECT__", PROJECT_URL)):
        out = out.replace(k, v)
    return out


def render_plan_export(cfg, topic, plan, final, when):
    """只有定案版計畫的分享頁。"""
    byname = {p["name"]: p for p in cfg["participants"]}
    improve = plan.get("style") == "improve"
    ask = plan.get("flow") == "ask"
    if ask:
        roles = [(plan["planner"], "回答・整理")] + [(r, "查證") for r in plan["reviewers"]]
    else:
        roles = [(plan["planner"], "規劃・定案")] + [(r, "改良" if improve else "檢查") for r in plan["reviewers"]]
    chips = "".join(
        f'<div class="chip" style="--c:{esc_html(byname.get(n, {}).get("color", "#888888"))}"><span class="dot"></span>'
        f'<b>{esc_html(n)}</b><span class="sub">{esc_html(r)}</span></div>' for n, r in roles)
    label = PLAN_STAGE_LABEL.get(final.get("stage"), "定案版")
    how = "依序提出改良版" if improve else "檢查"
    if plan.get("web", True):
        how = "上網查證並" + how
    if ask:
        how = ("上網" if plan.get("web", True) else "") + "查證補充"
        modes = (f"{plan['planner']} 先回答，{'、'.join(plan['reviewers'])} {how}，最後由 {plan['planner']} 整理"
                 f" · {label}（{final.get('ts', '')}）")
    else:
        modes = (f"{plan['planner']} 規劃，{'、'.join(plan['reviewers'])} {how}，最後整合定案"
                 f" · {label}（{final.get('ts', '')}）")
    req = (f'<details class="req"><summary>{"問題" if ask else "要完成的工作"}</summary>'
           f'<div>{fmt_html(plan["request"])}</div></details>')
    body = f'{req}<article class="doc">{md_html(final.get("text", ""))}</article>'
    out = EXPORT_PAGE
    for k, v in (("__TITLE__", esc_html(f"{topic} · AI 圓桌")), ("__WHEN__", esc_html(when)),
                 ("__TOPIC__", esc_html(topic)), ("__PEOPLE__", chips), ("__MODES__", esc_html(modes)),
                 ("__MESSAGES__", body), ("__PROJECT__", PROJECT_URL)):
        out = out.replace(k, v)
    return out.replace("對話內容由 AI 生成，可能有錯誤或過時的資訊，引用前請自行查證。",
                       "答案由 AI 回答並經 AI 交叉查證，仍可能有錯誤或過時的資訊，引用前請再確認。" if ask else
                       "計畫由 AI 規劃並經 AI 交叉檢查；引用的事實、規定和價格仍可能有誤或變動，執行前請再確認。")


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


MD_HEAD_RE = re.compile(r"^\*\*(.+?)\*\*（(\d{1,2}:\d{2}:\d{2})((?:・[^）]+)*)）\s*$")
STAGE_BY_LABEL = {**{v: k for k, v in PLAN_STAGE_LABEL.items()}, "初版行程": "plan"}  # 舊版逐字稿用「初版行程」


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
            extras = (m.group(3) or "").split("・")
            web_n = next((int(x[3:-2]) for x in extras if re.fullmatch(r"上網 \d+ 次", x)), 0)
            stage = next((STAGE_BY_LABEL[x] for x in extras if x in STAGE_BY_LABEL), None)
            cur = {"role": "mod" if name == cfg["moderator_name"] else "ai", "speaker": name,
                   "ts": m.group(2), "web": web_n, "text": ""}
            if stage:
                cur["stage"] = stage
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
.md p{margin:.3em 0}.md>:first-child{margin-top:0}.md>:last-child{margin-bottom:0}
.md h2,.md h3,.md h4,.md h5,.md h6{margin:.9em 0 .35em;line-height:1.4}
.md h2{font-size:1.15em}.md h3{font-size:1.08em}.md h4{font-size:1em}.md h5,.md h6{font-size:.95em}
.md ul,.md ol{margin:.3em 0;padding-left:1.4em}.md li.l2{margin-left:1.3em}
.md .tbl{overflow-x:auto;margin:.5em 0}
.md table{border-collapse:collapse;font-size:.92em;min-width:100%}
.md th,.md td{border:1px solid var(--line);padding:4px 8px;vertical-align:top;text-align:left}
.md th{background:#8881;font-weight:600;white-space:nowrap}
.md blockquote{margin:.4em 0;padding:.1em .8em;border-left:3px solid var(--line);color:var(--muted)}
.md pre{background:#8881;padding:8px 10px;border-radius:6px;overflow-x:auto;white-space:pre-wrap}
.md hr{border:none;border-top:1px solid var(--line);margin:.8em 0}
.stg{display:inline-block;margin-left:6px;padding:0 8px;border:1px solid var(--c);border-radius:99px;font-size:11px;color:var(--ink)}
.msg.final .bub{border:2px solid var(--c);box-shadow:0 2px 12px #00000012}
.msg.final .stg{background:var(--c);color:#fff}
.tabs{gap:4px}
.tab{border-radius:99px;padding:4px 14px;font-size:13px;color:var(--muted)}
.tab.on{background:var(--ink);color:var(--bg);border-color:var(--ink)}
textarea{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:9px;padding:8px 12px;flex:1 1 100%;min-height:62px;height:62px;resize:vertical}
select{font:inherit;font-size:13px;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:9px;padding:5px 8px}
.revs{display:flex;gap:6px;flex-wrap:wrap;align-items:center;font-size:13px;color:var(--muted)}
.steps{display:inline-flex;flex-wrap:wrap;gap:4px 6px;align-items:center}
.step{font-size:11.5px;padding:1px 8px;border-radius:99px;border:1px solid var(--line);color:var(--muted);white-space:nowrap}
.step.done{color:var(--ink);border-color:var(--ink)}
.step.running{color:#1a7f4b;border-color:#1a7f4b;font-weight:600}
.step.failed{color:var(--warn);border-color:var(--warn)}
.hbtn{font-size:13px;padding:3px 12px;border-radius:99px}
.modal{position:fixed;inset:0;background:#0006;display:flex;align-items:flex-start;justify-content:center;padding:6vh 16px;z-index:50;overflow:auto}
.modal[hidden]{display:none}
.card{background:var(--panel);color:var(--ink);border:1px solid var(--line);border-radius:14px;max-width:680px;width:100%;padding:18px 20px;box-shadow:0 10px 40px #0003}
.card h3{margin:0 0 4px;font-size:17px}
.mhint{margin:0 0 12px;font-size:12.5px;color:var(--muted)}
.mrow{border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin-bottom:10px}
.mname{display:flex;align-items:center;gap:8px;margin-bottom:8px}
.mname .dot{width:10px;height:10px;border-radius:50%;background:var(--c)}
.mnote{font-size:12px;color:var(--muted);margin-left:auto;text-align:right}
.mline{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:4px 0;font-size:13px}
.mline[hidden]{display:none}
.mline>span{width:5.5em;color:var(--muted)}
.mline select{flex:1 1 260px;min-width:0;max-width:100%}
.mline input{flex:1 1 200px;font:inherit;font-size:13px;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:9px;padding:5px 8px}
.mfoot{font-size:12px;color:var(--muted);margin-top:2px}
.mdesc{font-size:12px;color:var(--muted);margin:0 0 6px 6.1em;min-height:1em}
.mdesc[hidden],.mfoot[hidden]{display:none}
.rem{display:flex;gap:8px;align-items:flex-start;font-size:13px;margin:6px 2px 14px;line-height:1.5}
.acts{display:flex;gap:8px;align-items:center}.acts .sp{flex:1}
#toast{position:fixed;z-index:60;max-width:90vw;left:50%;bottom:120px;transform:translateX(-50%);background:var(--ink);color:var(--bg);padding:8px 16px;border-radius:9px;font-size:13px;opacity:0;transition:opacity .2s;pointer-events:none;max-width:90vw}
#toast.on{opacity:.95}
</style></head><body>
<header><div class="brand">AI 圓桌</div><span id="demo" class="badge" hidden>示範模式・零 token</span><span id="unl" class="badge warn" hidden>不設上限</span><span id="status" class="pill">連線中…</span><button id="modelBtn" class="hbtn" title="更換 Claude、Gemini、ChatGPT 的模型">模型</button></header>
<div id="mdl" class="modal" hidden><div class="card" role="dialog" aria-labelledby="mdlTitle">
 <h3 id="mdlTitle">更換模型</h3>
 <p class="mhint">從下一次發言開始生效。清單是用各家 CLI 查到的、你帳號目前能用的模型（不花額度）。</p>
 <div id="mdlRows"></div>
 <label class="rem"><input type="checkbox" id="mdlRemember">記住，下次啟動也用這些模型（寫入 config.json，修改前的設定備份在 config.json.bak）</label>
 <div class="acts"><button id="mdlRefresh" title="重新向各家 CLI 查詢清單">重新整理清單</button><span class="sp"></span><button id="mdlCancel">取消</button><button id="mdlApply" class="primary">套用</button></div>
</div></div>
<section id="people"></section>
<div id="topicbar"><span>主題</span><span id="topic">（尚未開始）</span><span id="modes"></span><span id="meter"></span><span id="tfile"></span></div>
<main id="log"><div class="wrap" id="wrap"><div class="empty" id="empty">在下方輸入一個話題，按「開始新話題」<br>三位會輪流發言，你可以隨時插話或停止</div><div id="typing" hidden></div></div></main>
<footer>
 <div class="row tabs"><button class="tab on" id="tabChat">自由對談</button><button class="tab" id="tabPlan" title="討論怎麼完成一項工作：一位規劃、其他人接手改良，最後整合定案">工作規劃</button><button class="tab" id="tabAsk" title="提出問題：一位先回答，其他人查證補充，最後整理出答案">一起找答案</button></div>
 <div id="chatPane">
 <div class="row toggles">
  <label class="tg" id="webTg" title="讓 AI 需要時上網搜尋最新資料；每則用量可能多數倍"><input type="checkbox" id="webIn">上網查資料</label>
  <label class="tg" id="deepTg" title="提高思考強度（Gemini 換成 high 版本）；回覆較慢、用量較多"><input type="checkbox" id="deepIn">深度思考</label>
  <label class="tg warn" id="limTg" title="圓桌不再擋每日與每場上限；各平台自己的額度仍然有效，用量照樣記錄"><input type="checkbox" id="limIn">不設上限</label>
  <span class="tgnote">開啟後回覆較慢、用量明顯增加；對談中切換會從下一位開始生效</span>
 </div>
 <div class="row"><input type="text" id="topicIn" maxlength="500" placeholder="新話題，例如：AI 代理人該不該擁有自己的錢包？">
  <label>輪數 <input type="number" id="roundsIn" min="1" max="8" value="3"></label>
  <button id="startBtn" class="primary">開始新話題</button></div>
 </div>
 <div id="planPane" hidden>
 <div class="row"><textarea id="planIn" maxlength="4000" placeholder="寫下要完成的工作，目標、期限、人力、預算和限制寫得越具體越好。例如：兩週內把部門 50 人、約 2 TB 的共用檔案從 NAS 搬到雲端硬碟，不能影響日常作業，預算有限。"></textarea></div>
 <div class="row toggles"><label>規劃 <select id="plannerIn"></select></label><span class="revs" id="revsIn"></span>
  <label title="後面的人要做什麼">做法 <select id="styleIn"><option value="improve" selected>提出更好的版本</option><option value="review">只挑問題</option></select></label>
  <label class="tg on" id="planWebTg" title="讓每一步上網查證事實、規定、工具與價格"><input type="checkbox" id="planWebIn" checked>上網查證</label>
  <label class="tg on" id="planDeepTg" title="提高思考強度；比較慢、用量比較多"><input type="checkbox" id="planDeepIn" checked>深度思考</label>
  <label class="tg warn on" id="planLimTg" title="圓桌不擋每日次數與 token 上限；各平台自己的額度仍然有效，用量照樣記錄"><input type="checkbox" id="planLimIn" checked>不設上限</label>
  <button id="planBtn" class="primary">開始規劃</button></div>
 <div class="row"><span class="tgnote">流程：一位提出計畫 → 其他人依序接手，提出更好的完整版本（或只挑問題）→ 規劃者比較各版本，整合定案。勾「不設上限」時不受圓桌的每日次數與 token 上限（各平台自己的額度仍然有效）；每一步可能要幾分鐘。</span></div>
 </div>
 <div id="askPane" hidden>
 <div class="row"><textarea id="askIn" maxlength="4000" placeholder="輸入想問的問題，例如：台灣的勞工一年有幾天特休？年資未滿一年怎麼算？"></textarea></div>
 <div class="row toggles"><label>先回答 <select id="askerIn"></select></label><span class="revs" id="helpersIn"></span>
  <label title="每則回覆的字數">字數 <select id="askLenIn"><option value="none" selected>不限</option><option value="short">精簡（約 300 字）</option><option value="medium">適中（約 600 字）</option><option value="long">詳細（約 1200 字）</option></select></label>
  <label class="tg on" id="askWebTg" title="讓每一步上網查證"><input type="checkbox" id="askWebIn" checked>上網查證</label>
  <label class="tg" id="askDeepTg" title="提高思考強度；比較慢、用量比較多"><input type="checkbox" id="askDeepIn">深度思考</label>
  <label class="tg warn" id="askLimTg" title="圓桌不擋每日次數與 token 上限；各平台自己的額度仍然有效，用量照樣記錄"><input type="checkbox" id="askLimIn">不設上限</label>
  <button id="askBtn" class="primary">開始找答案</button></div>
 <div class="row"><span class="tgnote">流程：一位先回答 → 其他人查證、補充或更正 → 先回答的人整理出答案；答案出來後可以直接追問。沒勾「不設上限」時照每日上限計算（各平台自己的額度一律有效）。</span></div>
 </div>
 <div class="row"><input type="text" id="sayIn" maxlength="1000" placeholder="以主持人身分插話（Enter 送出；沒在聊時送出會讓大家各回一次）">
  <button id="sayBtn">插話</button><button id="moreBtn">再聊一輪</button><button id="stopBtn" class="danger">停止</button><button id="exportBtn" title="把這場對談存成一個獨立的 HTML 檔，可直接寄給別人或上傳">匯出分享頁</button><button id="planExportBtn" class="primary" hidden title="只匯出定案版計畫（HTML），transcripts 資料夾也會另存 Markdown">匯出定案計畫</button></div>
</footer>
<div id="toast"></div>
<script>
const TOKEN="__TOKEN__";
const $=s=>document.querySelector(s);
const log=$('#log'),wrap=$('#wrap'),typing=$('#typing');
let since=0,session=null,colors={},first=true,tt,tab='chat',last=null;
const STAGE={plan:'初版計畫',improve:'改良版',review:'檢查意見',final:'定案版',revise:'修改版',answer:'初步回答',verify:'查證補充',summary:'整理後的答案'};
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=s=>esc(s).replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>').replace(/`([^`\n]+)`/g,'<code>$1</code>').replace(/\n/g,'<br>');
const MD_LINK=/\[([^\]\n]{1,300})\]\((https?:\/\/[^\s()<>]+)\)/g;
const MD_URL=/https?:\/\/[^\s<>"'）」』】，。；、\u0000]+/g;
const TSEP=/^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?$/;
const ULR=/^(\s*)[-*•]\s+(.*)$/,OLR=/^(\s*)(\d{1,3})[.)]\s+(.*)$/;
function trimUrl(u){while(u&&('.,;:!?'.includes(u.slice(-1))||(u.slice(-1)===')'&&u.split('(').length<u.split(')').length)))u=u.slice(0,-1);return u}
function mdi(text){
  const links=[];const keep=(l,u)=>{links.push(`<a href="${esc(u)}" rel="noopener noreferrer nofollow">${esc(l)}</a>`);return '\u0000'+(links.length-1)+'\u0000'};
  let t=String(text||'').replace(/\u0000/g,'');
  t=t.replace(MD_LINK,(m,l,u)=>keep(l,u));
  t=t.replace(MD_URL,m=>{const u=trimUrl(m);return keep(u,u)+m.slice(u.length)});
  const h=esc(t).replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>').replace(/`([^`\n]+)`/g,'<code>$1</code>');
  return h.replace(/\u0000(\d+)\u0000/g,(m,i)=>links[+i]);
}
function cells(line){let t=line.trim();if(t.startsWith('|'))t=t.slice(1);if(t.endsWith('|'))t=t.slice(0,-1);return t.split('|').map(c=>c.trim())}
function md(text){
  const L=String(text||'').replace(/\r\n/g,'\n').replace(/\r/g,'\n').split('\n'),n=L.length,out=[],para=[];let i=0;
  const flush=()=>{if(para.length){out.push('<p>'+para.map(mdi).join('<br>')+'</p>');para.length=0}};
  while(i<n){
    const line=L[i],st=line.trim();let m;
    if(!st){flush();i++;continue}
    if(st.startsWith('```')){flush();let j=i+1;const code=[];while(j<n&&!L[j].trim().startsWith('```')){code.push(L[j]);j++}
      out.push('<pre><code>'+esc(code.join('\n'))+'</code></pre>');i=j+1;continue}
    if((m=st.match(/^(#{1,6})\s+(.*)$/))){flush();const lv=Math.min(m[1].length+1,6);out.push(`<h${lv}>${mdi(m[2].replace(/#+$/,'').trim())}</h${lv}>`);i++;continue}
    if(/^(-{3,}|\*{3,}|_{3,})$/.test(st)){flush();out.push('<hr>');i++;continue}
    if(st.startsWith('|')&&i+1<n&&TSEP.test(L[i+1].trim())){flush();const head=cells(st),rows=[];let j=i+2;
      while(j<n&&L[j].trim().startsWith('|')){rows.push(cells(L[j]));j++}
      out.push('<div class="tbl"><table><thead><tr>'+head.map(c=>`<th>${mdi(c)}</th>`).join('')+'</tr></thead><tbody>'+
        rows.map(r=>'<tr>'+r.map(c=>`<td>${mdi(c)}</td>`).join('')+'</tr>').join('')+'</tbody></table></div>');i=j;continue}
    if(st.startsWith('>')){flush();const q=[];let j=i;while(j<n&&L[j].trim().startsWith('>')){q.push(L[j].trim().replace(/^>\s?/,''));j++}
      out.push('<blockquote>'+q.map(mdi).join('<br>')+'</blockquote>');i=j;continue}
    const mu=line.match(ULR),mo=line.match(OLR);
    if(mu||mo){flush();const tag=mu?'ul':'ol',re=mu?ULR:OLR,items=[];let j=i;
      while(j<n){const ln=L[j],a=ln.match(re);
        if(a){let body=a[mu?2:3];const tm=body.match(/^\[([ xX])\]\s+(.*)$/);if(tm)body=(tm[1]!==' '?'☑ ':'☐ ')+tm[2];
          items.push([a[1].replace(/\t/g,'    ').length,[body]]);j++}
        else if(items.length&&ln.trim()&&(ln[0]===' '||ln[0]==='\t')&&!(ULR.test(ln)||OLR.test(ln))){items[items.length-1][1].push(ln.trim());j++}
        else break}
      const base=Math.min(...items.map(x=>x[0]));
      out.push(`<${tag}>`+items.map(([ind,b])=>(ind>base?'<li class="l2">':'<li>')+b.map(mdi).join('<br>')+'</li>').join('')+`</${tag}>`);i=j;continue}
    para.push(st);i++;
  }
  flush();return '<div class="md">'+out.join('')+'</div>';
}
const k=n=>n>=10000?Math.round(n/1000)+'k':n>=1000?(n/1000).toFixed(1)+'k':String(n);
function toast(t){const e=$('#toast');e.textContent=t;e.classList.add('on');clearTimeout(tt);tt=setTimeout(()=>e.classList.remove('on'),Math.max(3500,t.length*90))}
async function api(path,body){
  try{const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-RT-Token':TOKEN},body:JSON.stringify(body||{})});
    const j=await r.json().catch(()=>({}));if(!r.ok||j.error)toast(j.error||('HTTP '+r.status));return j;}
  catch(e){toast('連不上本機程式，它還在執行嗎？')}
}
function node(m){
  const d=document.createElement('div');
  if(m.role==='sys'){d.className='sys';d.textContent=m.text;return d}
  const c=m.role==='mod'?'#555':(colors[m.speaker]||'#888');
  const fin=m.stage==='final'||m.stage==='revise'||m.stage==='summary';
  d.className='msg '+(m.role==='mod'?'mod':'')+(fin?' final':'');d.style.setProperty('--c',c);
  const tok=m.tokens?` · ${m.exact?'':'≈'}${k(m.tokens)} tok`:'';
  const secs=m.secs?` · ${m.secs}s`:'';
  const webm=m.web?` · 上網 ${m.web} 次`:'';
  const stg=m.stage?`<span class="stg">${esc(STAGE[m.stage]||m.stage)}</span>`:'';
  const meta=`<div class="meta"><b>${esc(m.speaker)}</b>${esc(m.ts)}${tok}${secs}${webm}${stg}</div>`;
  const av=`<div class="av">${esc((m.speaker||'?').slice(0,1))}</div>`;
  const bub=`<div class="bub">${meta}<div>${m.role==='mod'?fmt(m.text):md(m.text)}</div></div>`;
  d.innerHTML=m.role==='mod'?bub:av+bub;
  d.querySelectorAll('a[href]').forEach(a=>{a.target='_blank'});return d;
}
function render(s){
  if(s.session!==session){session=s.session;wrap.querySelectorAll('.msg,.sys').forEach(e=>e.remove())}
  $('#demo').hidden=!s.demo;
  for(const p of s.participants)colors[p.name]=p.color;
  last=s;
  const pl=s.plan,plan=(s.mode==='plan'||s.mode==='ask')&&pl,ask=s.mode==='ask'&&pl;
  let runTxt=`對談中・第 ${Math.min(s.rounds_done+1,s.rounds_target)}/${s.rounds_target} 輪`;
  const base=ask?Math.max(0,pl.steps.map(x=>x.kind).lastIndexOf('answer')):0,vis=plan?pl.steps.slice(base):[];
  if(plan){const i=vis.findIndex(x=>x.state==='running'),w=ask?'找答案中':'規劃中';runTxt=i>=0?`${w}・第 ${i+1}/${vis.length} 步：${vis[i].name} ${vis[i].verb}`:w}
  const st={idle:'待命',done:plan?(pl.finished?(ask?'已有答案':'已定案'):'已暫停'):'已結束',stopping:'停止中…',running:runTxt}[s.status]||s.status;
  const pill=$('#status');pill.textContent=st;pill.className='pill'+(s.status==='running'?' run':'');
  $('#topic').textContent=s.topic||'（尚未開始）';
  $('#webIn').checked=!!s.web;$('#deepIn').checked=!!s.deep;
  $('#webTg').classList.toggle('on',!!s.web);$('#deepTg').classList.toggle('on',!!s.deep);
  if(plan){const mark={done:' ✓',running:' …',failed:' ✗',pending:''};
    $('#modes').innerHTML='<span class="steps">'+vis.map((x,i)=>`<span class="step ${x.state}">${i+1}. ${esc(x.name)} ${esc(x.verb)}${mark[x.state]||''}</span>`).join('')+'</span>'}
  else $('#modes').innerHTML=s.topic?`<span class="mode ${s.web?'on':''}">${s.web?'上網：開':'上網：關'}</span> <span class="mode ${s.deep?'on':''}">${s.deep?'深度思考：開':'深度思考：關'}</span>`:'';
  if(first||s.mode==='chat'){$('#limIn').checked=!!s.unlimited;$('#limTg').classList.toggle('on',!!s.unlimited)}
  $('#unl').hidden=!s.unlimited;
  if(plan){const f=ask?'ask':'plan';$('#'+f+'LimIn').checked=!!s.unlimited;$('#'+f+'LimTg').classList.toggle('on',!!s.unlimited)}
  $('#meter').textContent=s.topic?`本話題 ≈ ${k(s.session_tokens)}`+(s.session_max_tokens?` / ${k(s.session_max_tokens)} tokens`:(plan?' tokens':' tokens（不設上限）')):'';
  const tf=$('#tfile');tf.textContent=s.transcript?`逐字稿：${s.transcript}`:'';tf.title=s.transcript||'';
  $('#people').innerHTML=s.participants.map(p=>{
    const lim=(p.max_calls&&!s.unlimited?`${p.calls}/${p.max_calls} 次`:`${p.calls} 次`)+`・≈${k(p.tokens)}`+(p.max_tokens&&!s.unlimited?`/${k(p.max_tokens)}`:'')+' tok';
    const why=!p.enabled?'未啟用':(p.disabled||'');
    return `<div class="chip ${why?'off':''}" style="--c:${esc(p.color)}"><span class="dot"></span><b>${esc(p.name)}</b><span class="sub">${esc(p.label)}</span><span class="use">今日 ${lim}</span>${why?`<span class="why">${esc(why)}</span>`:''}</div>`}).join('');
  const near=log.scrollHeight-log.scrollTop-log.clientHeight<160;
  for(const m of s.messages){if(m.id<=since)continue;wrap.insertBefore(node(m),typing);since=m.id}
  $('#empty').hidden=!!s.topic;
  if(s.current){typing.hidden=false;typing.innerHTML=`${esc(s.current)} ${esc(s.current_task||'思考中')}`+(s.current_task?'，可能要幾分鐘':'')+'<i></i><i></i><i></i>'}else typing.hidden=true;
  if(near||first)log.scrollTop=log.scrollHeight;
  const run=s.status==='running'||s.status==='stopping';
  $('#startBtn').disabled=run;$('#planBtn').disabled=run;$('#askBtn').disabled=run;$('#stopBtn').disabled=!run;$('#sayBtn').disabled=!s.topic;$('#exportBtn').disabled=!s.topic;
  const mb=$('#moreBtn');mb.textContent=plan?'繼續':'再聊一輪';mb.disabled=run||!s.topic||(plan&&pl.finished);
  mb.title=plan?'從中斷的那一步接著做':'';
  const pe=$('#planExportBtn');pe.hidden=!(plan&&pl.final_id);pe.textContent=ask?'匯出答案':'匯出定案計畫';
  pe.title=ask?'只匯出最新整理出的答案（HTML），transcripts 資料夾也會另存 Markdown':'只匯出定案版計畫（HTML），transcripts 資料夾也會另存 Markdown';
  $('#sayIn').placeholder=ask?(pl.finished&&!run?'想追問什麼？（Enter 送出，大家會再一起查一輪）':'補充說明（會給下一步參考；Enter 送出）')
    :plan?(pl.finished&&!run?'提出修改要求，例如：第二階段要在一週內完成（Enter 送出，規劃者會改出新版）':'補充需求（會給下一步參考；Enter 送出）'):'以主持人身分插話（Enter 送出；沒在聊時送出會讓大家各回一次）';
  if(first&&(s.mode==='plan'||s.mode==='ask'))setTab(s.mode);
  renderPickers(s.participants);
  const ri=$('#roundsIn');ri.max=s.max_rounds;if(first)ri.value=s.default_rounds;
  first=false;
}
async function poll(){
  try{const r=await fetch('/api/state?since='+since);render(await r.json())}
  catch(e){const p=$('#status');p.textContent='連線中斷';p.className='pill'}
  finally{setTimeout(poll,1500)}
}
$('#startBtn').onclick=async()=>{const t=$('#topicIn').value.trim();if(!t){toast('先輸入話題');return}
  const j=await api('/api/start',{topic:t,rounds:+$('#roundsIn').value||3,web:$('#webIn').checked,deep:$('#deepIn').checked,unlimited:$('#limIn').checked});if(j&&!j.error)$('#topicIn').value=''};
$('#moreBtn').onclick=()=>api('/api/more',{rounds:1});
const MODEL_RE=/^[A-Za-z0-9][A-Za-z0-9._:\-\[\]]{0,79}$/;
let mdlInfo={};
function opt(v,l,sel){return `<option value="${esc(v)}" ${sel?'selected':''}>${esc(l)}</option>`}
function fillSel(sel,txt,list,cur,deep){
  const ids=list.map(o=>o.id);let h='';
  if(deep)h+=opt('','（跟平常一樣）',cur==='');
  if(cur&&!ids.includes(cur))h+=opt(cur,`${cur}（目前設定）`,true);
  h+=list.map(o=>opt(o.id,o.id===cur?o.label+'（目前）':o.label,o.id===cur)).join('');
  h+=opt('__custom__','其他（自己輸入）…',false);
  sel.innerHTML=h;txt.hidden=true;txt.value='';
  const info=sel.closest('.mline').nextElementSibling,show=()=>{const o=list.find(x=>x.id===sel.value);
    info.textContent=o?o.desc:(sel.value==='__custom__'?'輸入完整的模型名稱':(sel.value?'不在目前的清單上':'深度思考時用平常的模型'))};
  show();sel.onchange=()=>{txt.hidden=sel.value!=='__custom__';if(!txt.hidden)txt.focus();show()};
}
async function loadModel(name,refresh){
  const row=$(`#mdlRows .mrow[data-n="${CSS.escape(name)}"]`);if(!row)return;
  row.querySelector('.mnote').textContent='查詢清單中…';
  const j=await api('/api/models',{name,refresh:!!refresh});if(!j||j.error){row.querySelector('.mnote').textContent='無法取得清單';return}
  mdlInfo[name]=j;row.querySelector('.mnote').textContent=j.note||'';
  fillSel(row.querySelector('.msel'),row.querySelector('.mtxt'),j.options,j.model,false);
  const d=row.querySelector('.dline');d.hidden=!j.has_deep_model;row.querySelector('.ddesc').hidden=!j.has_deep_model;
  row.querySelector('.mfoot').hidden=j.has_deep_model;
  if(j.has_deep_model)fillSel(row.querySelector('.dsel'),row.querySelector('.dtxt'),j.options,j.deep_model,true);
}
function openModels(refresh){
  const parts=(last&&last.participants||[]).filter(p=>p.enabled);mdlInfo={};
  $('#mdlRows').innerHTML=parts.map(p=>`<div class="mrow" data-n="${esc(p.name)}" style="--c:${esc(p.color)}">
    <div class="mname"><span class="dot"></span><b>${esc(p.name)}</b><span class="mnote">查詢清單中…</span></div>
    <div class="mline"><span>平常</span><select class="msel"><option>載入中…</option></select><input class="mtxt" hidden placeholder="輸入模型名稱" maxlength="80"></div>
    <div class="mdesc"></div>
    <div class="mline dline" hidden><span>深度思考</span><select class="dsel"></select><input class="dtxt" hidden placeholder="輸入模型名稱" maxlength="80"></div>
    <div class="mdesc ddesc" hidden></div>
    <div class="mfoot" hidden>開啟深度思考時用同一個模型，只是提高思考強度。</div>
  </div>`).join('')||'<p class="mhint">目前沒有啟用的成員。</p>';
  $('#mdlRemember').checked=false;$('#mdl').hidden=false;
  parts.forEach(p=>loadModel(p.name,refresh));
}
function pick(sel,txt){return sel.value==='__custom__'?txt.value.trim():sel.value}
$('#modelBtn').onclick=()=>openModels(false);
$('#mdlRefresh').onclick=()=>Object.keys(mdlInfo).length?[...$('#mdlRows').querySelectorAll('.mrow')].forEach(r=>loadModel(r.dataset.n,true)):openModels(true);
$('#mdlCancel').onclick=()=>{$('#mdl').hidden=true};
$('#mdl').addEventListener('click',e=>{if(e.target.id==='mdl')$('#mdl').hidden=true});
document.addEventListener('keydown',e=>{if(e.key==='Escape')$('#mdl').hidden=true});
$('#mdlApply').onclick=async()=>{
  const remember=$('#mdlRemember').checked,msgs=[];
  for(const row of $('#mdlRows').querySelectorAll('.mrow')){
    const n=row.dataset.n,info=mdlInfo[n];if(!info)continue;
    const m=pick(row.querySelector('.msel'),row.querySelector('.mtxt'));
    const d=info.has_deep_model?pick(row.querySelector('.dsel'),row.querySelector('.dtxt')):null;
    if(!m||!MODEL_RE.test(m)||(d&&!MODEL_RE.test(d))){toast(`${n}：模型名稱只能用英文字母、數字和 . _ - : [ ]`);return}
    if(m===info.model&&(d===null||d===info.deep_model)&&!remember)continue;
    const body={name:n,model:m,remember};if(d!==null)body.deep_model=d;
    const j=await api('/api/model',body);if(!j||j.error)return;msgs.push(j.message);
  }
  $('#mdl').hidden=true;toast(msgs.length?msgs.join('　'):'沒有變更');
};
const EMPTY={chat:'在下方輸入一個話題，按「開始新話題」<br>三位會輪流發言，你可以隨時插話或停止',
  plan:'在下方寫下要完成的工作，按「開始規劃」<br>一位先提出計畫，其他人依序提出更好的版本，最後整合定案',
  ask:'在下方輸入想問的問題，按「開始找答案」<br>一位先回答，其他人查證、補充或更正，最後整理出答案'};
function setTab(t){tab=t;for(const x of ['chat','plan','ask']){$('#tab'+x[0].toUpperCase()+x.slice(1)).classList.toggle('on',t===x);$('#'+x+'Pane').hidden=t!==x}
  $('#empty').innerHTML=EMPTY[t]}
$('#tabChat').onclick=()=>setTab('chat');$('#tabPlan').onclick=()=>setTab('plan');$('#tabAsk').onclick=()=>setTab('ask');
function picker(selId,boxId,label){
  const st={sel:'',off:new Set(),key:''};
  st.draw=parts=>{const names=parts.filter(p=>p.enabled).map(p=>p.name);
    if(!st.sel||!names.includes(st.sel))st.sel=names.includes('Claude')?'Claude':(names[0]||'');
    const key=names.join('|')+'#'+st.sel+'#'+[...st.off].join('|');if(key===st.key)return;st.key=key;
    $(selId).innerHTML=names.map(n=>`<option ${n===st.sel?'selected':''}>${esc(n)}</option>`).join('');
    $(boxId).innerHTML=label+names.filter(n=>n!==st.sel).map(n=>`<label class="tg ${st.off.has(n)?'':'on'}"><input type="checkbox" data-n="${esc(n)}" ${st.off.has(n)?'':'checked'}>${esc(n)}</label>`).join('');
    $(boxId).querySelectorAll('input').forEach(c=>c.onchange=()=>{c.checked?st.off.delete(c.dataset.n):st.off.add(c.dataset.n);st.key='';st.draw(last.participants)})};
  st.others=()=>last.participants.filter(p=>p.enabled).map(p=>p.name).filter(n=>n!==st.sel&&!st.off.has(n));
  $(selId).onchange=e=>{st.sel=e.target.value;st.key='';st.draw(last.participants)};
  return st}
const planPick=picker('#plannerIn','#revsIn','接手'),askPick=picker('#askerIn','#helpersIn','一起查證');
function renderPickers(parts){planPick.draw(parts);askPick.draw(parts)}
$('#planDeepIn').onchange=e=>$('#planDeepTg').classList.toggle('on',e.target.checked);
$('#planWebIn').onchange=e=>$('#planWebTg').classList.toggle('on',e.target.checked);
$('#askWebIn').onchange=e=>$('#askWebTg').classList.toggle('on',e.target.checked);
$('#askDeepIn').onchange=e=>$('#askDeepTg').classList.toggle('on',e.target.checked);
$('#askBtn').onclick=async()=>{const t=$('#askIn').value.trim();if(!t){toast('先輸入問題');return}
  const names=askPick.others();if(!names.length){toast('至少再選一位一起查證的 AI');return}
  const j=await api('/api/ask',{question:t,answerer:askPick.sel,helpers:names,length:$('#askLenIn').value,web:$('#askWebIn').checked,deep:$('#askDeepIn').checked,unlimited:$('#askLimIn').checked});
  if(j&&!j.error)toast('開始找答案')};
$('#planBtn').onclick=async()=>{const t=$('#planIn').value.trim();if(!t){toast('先寫下要完成的工作');return}
  const names=planPick.others();
  if(!names.length){toast('至少再選一位接手的 AI');return}
  const j=await api('/api/plan',{request:t,planner:planPick.sel,reviewers:names,deep:$('#planDeepIn').checked,web:$('#planWebIn').checked,style:$('#styleIn').value,unlimited:$('#planLimIn').checked});if(j&&!j.error)toast('開始規劃：每一步可能要幾分鐘')};
$('#planExportBtn').onclick=()=>{const a=document.createElement('a');a.href='/api/export?final=1';document.body.appendChild(a);a.click();a.remove();
  toast((last&&last.mode==='ask'?'答案':'定案計畫')+'已下載；transcripts 資料夾裡也另存了 HTML 和 Markdown')};
$('#webIn').onchange=e=>{$('#webTg').classList.toggle('on',e.target.checked);api('/api/options',{web:e.target.checked})};
$('#deepIn').onchange=e=>{$('#deepTg').classList.toggle('on',e.target.checked);api('/api/options',{deep:e.target.checked})};
const limOk=on=>!on||confirm('開啟「不設上限」後，圓桌不會再擋每日與每場上限，只剩各平台自己的額度。\n用量照樣記錄。確定要開啟嗎？');
$('#limIn').onchange=e=>{const on=e.target.checked;if(!limOk(on)){e.target.checked=false;return}
  $('#limTg').classList.toggle('on',on);if(last&&last.mode==='chat'&&last.topic)api('/api/options',{unlimited:on})};
for(const [flow,inp,tg] of [['plan','#planLimIn','#planLimTg'],['ask','#askLimIn','#askLimTg']])
  $(inp).onchange=e=>{const on=e.target.checked;if(!limOk(on)){e.target.checked=false;return}
    $(tg).classList.toggle('on',on);if(last&&last.mode===flow&&last.topic)api('/api/options',{unlimited:on})};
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
            if parse_qs(u.query).get("final") == ["1"]:
                name, html = room.export_plan_html()
                if not html:
                    return self._send(400, {"error": "還沒有定案版計畫"})
            else:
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
            unl = body.get("unlimited") if isinstance(body.get("unlimited"), bool) else None
            err = room.start(body.get("topic"), body.get("rounds") or room.cfg["default_rounds"],
                             body.get("web"), body.get("deep"), unl)
        elif path == "/api/plan":
            reviewers = body.get("reviewers")
            if not (isinstance(reviewers, list) and all(isinstance(x, str) for x in reviewers)):
                reviewers = None
            planner = body.get("planner") if isinstance(body.get("planner"), str) else None
            req = body.get("request") if isinstance(body.get("request"), str) else ""
            style = body.get("style") if body.get("style") in PLAN_STYLES else None
            unl = body.get("unlimited") if isinstance(body.get("unlimited"), bool) else True
            err = room.start_plan(req, planner, reviewers, body.get("deep"), body.get("web"), style, unl)
        elif path == "/api/ask":
            helpers = body.get("helpers")
            if not (isinstance(helpers, list) and all(isinstance(x, str) for x in helpers)):
                helpers = None
            answerer = body.get("answerer") if isinstance(body.get("answerer"), str) else None
            q = body.get("question") if isinstance(body.get("question"), str) else ""
            length = body.get("length") if body.get("length") in ASK_LENGTHS else None
            unl = body.get("unlimited") if isinstance(body.get("unlimited"), bool) else None
            err = room.start_ask(q, answerer, helpers, body.get("deep"), body.get("web"), length, unl)
        elif path == "/api/models":         # 會在本機執行 agy models / codex debug models，所以放在需要 token 的 POST
            name = body.get("name") if isinstance(body.get("name"), str) else ""
            info = room.model_info(name, bool(body.get("refresh")))
            return self._send(400 if info.get("error") else 200, info)
        elif path == "/api/model":
            name = body.get("name") if isinstance(body.get("name"), str) else ""
            model = body.get("model") if isinstance(body.get("model"), str) else ""
            deep = body.get("deep_model") if isinstance(body.get("deep_model"), str) else None
            err, msg = room.set_model(name, model, deep, body.get("remember") is True)
            return self._send(400 if err else 200, {"error": err} if err else {"ok": True, "message": msg})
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


MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-\[\]]{0,79}$")   # 擋掉空白和 & | 等符號（Windows .cmd 會經過 cmd.exe）
CLAUDE_MODEL_CHOICES = [("sonnet", "預設：能力和速度平衡，自動用最新版"),
                        ("opus", "最強：適合困難的工作，比較慢、用量比較多"),
                        ("haiku", "最快、最省：適合簡單的工作")]

# ChatGPT（Codex）模型清單附的說明是英文：已知的逐句翻譯，沒看過的依系列名稱說明，不會顯示英文
CODEX_DESC_ZH = {
    "Fast, go-to model for coding and everyday work.": "主力款：速度快，適合寫程式和日常工作",
    "Our most capable model for complex coding and professional work.": "最強款：適合複雜、專業的工作，用量比較多",
    "Efficient model that excels at visual understanding and computer use.": "效率款：擅長看圖和操作電腦",
    "Previous generation model for coding and everyday work.": "上一代主力款：適合寫程式和日常工作",
    "Previous generation model for complex coding and professional work.": "上一代最強款：適合複雜、專業的工作",
    "Legacy model for coding and everyday work.": "舊版主力款",
    "Fast and affordable model for easier tasks.": "輕量款：快又省，適合簡單的任務",
    "Legacy balanced model for agentic coding.": "舊版平衡款",
    "Legacy fast model for simpler tasks.": "舊版輕量款：適合簡單的任務",
    "Legacy coding model.": "舊版模型",
}
CODEX_TIER_ZH = {"sol": "主力款：速度快，適合寫程式和日常工作", "astra": "最強款：適合複雜、專業的工作，用量比較多",
                 "terra": "效率款：擅長看圖和操作電腦", "luna": "輕量款：快又省，適合簡單的任務"}
# Gemini（agy）只給模型代號，這裡依系列和思考強度補上說明
AGY_FAMILY_ZH = [("hydrogen", "Gemini 4 Hydrogen：快速、適合日常工作，各方案都能用，最省額度"),
                 ("neon", "Gemini 4 Neon：介於 Hydrogen 和 Carbon 之間的高階模型（Google AI Pro／Ultra）"),
                 ("carbon", "Gemini 4 Carbon：最強，適合長時間、困難的任務，用量最多"),
                 ("flash", "Gemini Flash：快速、省額度"), ("pro", "Gemini Pro：能力較強，用量較多")]
EFFORT_ZH = {"low": "思考強度低，最快最省", "medium": "思考強度中等", "high": "思考強度高，比較慢、用量較多",
             "xhigh": "思考強度最高，最慢、用量最多", "max": "思考強度最大，最慢、用量最多"}


def codex_desc_zh(m):
    en = str(m.get("description") or "").strip()
    zh = CODEX_DESC_ZH.get(en)
    if not zh:
        zh = CODEX_TIER_ZH.get(str(m.get("slug", "")).rsplit("-", 1)[-1].lower(), "")
        low = en.lower()
        if low.startswith("legacy"):
            zh = "舊版" + (zh.split("：")[0] if zh else "模型")
        elif low.startswith("previous generation"):
            zh = "上一代" + (zh or "模型")
        zh = zh or "（官方沒有提供說明）"
    up = ((m.get("upgrade") or {}).get("model"))
    return zh + (f"；官方建議改用 {up}" if up else "")


def agy_desc_zh(slug):
    sl = slug.lower()
    if sl.startswith("claude"):
        return "Anthropic 的 Claude，透過 Antigravity 使用（算 Google 的額度）"
    if sl.startswith("gpt"):
        return "OpenAI 的開放權重模型，透過 Antigravity 使用（算 Google 的額度）"
    fam = next((z for k, z in AGY_FAMILY_ZH if k in sl), "Gemini 模型")
    eff = effort_of(slug)
    return fam + (f"；{EFFORT_ZH[eff]}" if eff in EFFORT_ZH else "")


AGY_FAMILY_SHORT = {"hydrogen": "快速省額度", "neon": "高階", "carbon": "最強", "flash": "快速", "pro": "較強"}
EFFORT_SHORT = {"low": "思考少", "medium": "思考中等", "high": "思考多", "xhigh": "思考最多", "max": "思考最多"}


def agy_short_zh(slug):
    sl = slug.lower()
    if sl.startswith(("claude", "gpt")):
        return "透過 Antigravity"
    fam = next((v for k, v in AGY_FAMILY_SHORT.items() if k in sl), "")
    eff = EFFORT_SHORT.get(effort_of(slug) or "", "")
    return "・".join(x for x in (fam, eff) if x)


def opt_item(mid, desc, short=None):
    short = desc.split("；")[0] if short is None else short
    return {"id": mid, "label": f"{mid}　{short}" if short else mid, "desc": desc}
_MODEL_LIST_CACHE = {}
_MODEL_LIST_LOCK = threading.Lock()


def model_options(p, refresh=False):
    """列出這位可以選的模型（不花額度，快取 10 分鐘）。回傳 (選項 [{id, label}], 說明, codex 模型目錄)。"""
    key = (p["provider"], p["command"])
    with _MODEL_LIST_LOCK:
        hit = _MODEL_LIST_CACHE.get(key)
    if hit and not refresh and time.time() - hit[0] < 600:
        return hit[1], hit[2], hit[3]
    prov, opts, note, cat = p["provider"], [], "", {}
    if prov == "claude":
        opts = [opt_item(a, d) for a, d in CLAUDE_MODEL_CHOICES]
        note = "Claude 用別名，會自動指向最新版；也可以選「其他」輸入完整的模型名稱。"
    elif prov == "gemini":
        note = "Gemini CLI 已不支援個人帳號；請在「其他」輸入模型名稱。"
    else:
        exe = resolve_exe(p["command"])
        if not exe:
            note = f"找不到 {p['command']}，無法列出模型；可以選「其他」自己輸入。"
        else:
            prepare_sandbox()
            try:
                if prov == "antigravity":
                    slugs = list_agy_models(exe)
                    gem = [x for x in slugs if x.lower().startswith("gemini")]
                    opts = [opt_item(x, agy_desc_zh(x), agy_short_zh(x)) for x in gem + [x for x in slugs if x not in gem]]
                    note = "清單來自 agy models（你的帳號目前能用的模型）。" if slugs else "無法取得清單（可能還沒登入或沒有網路）。"
                elif prov == "openai":
                    cat = codex_catalog(exe)
                    listed = sorted((m for m in cat.values() if m.get("visibility") == "list"),
                                    key=lambda m: m.get("priority", 999))
                    opts = [opt_item(m["slug"], codex_desc_zh(m)) for m in listed]
                    note = "清單來自 codex debug models（你的帳號目前能用的模型）。" if listed else "無法取得清單。"
            except Exception as e:
                note = f"無法取得清單：{oneline(str(e), 100)}"
    if opts:
        with _MODEL_LIST_LOCK:
            _MODEL_LIST_CACHE[key] = (time.time(), opts, note, cat)
    return opts, note, cat


def model_field(p):
    return "api_model" if p["backend"] == "api" else "model"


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
