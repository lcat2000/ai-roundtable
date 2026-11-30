#!/usr/bin/env bash
# AI 圓桌 安裝程式（macOS / Linux）
#
# 用法：在終端機進到這個資料夾，執行  bash install.sh
#
# 會做的事（每一步都會先問你）：
#   1. 檢查 Python 3.9 以上
#   2. 安裝缺少的 AI 工具：Claude Code、Codex CLI、Antigravity CLI（只從三家官方網址下載）
#   3. 帶你登入三家帳號
#   4. 檢查環境，可以選擇讓每家實際回一句測試
#   5. （macOS）在桌面建立可以雙擊的啟動檔
#
# 不需要 sudo。只會從三家官方網址下載安裝程式，不會收集或上傳任何資料。

cd "$(dirname "$0")" || exit 1
ROOT="$(pwd)"
export PATH="$PATH:$HOME/.local/bin"
export PYTHONUTF8=1

if [ -t 1 ]; then
  G=$'\033[32m'; R=$'\033[31m'; Y=$'\033[33m'; C=$'\033[36m'; D=$'\033[90m'; N=$'\033[0m'
else
  G=; R=; Y=; C=; D=; N=
fi
ok()   { printf '  %s✓%s %s\n' "$G" "$N" "$1"; }
bad()  { printf '  %s✗%s %s\n' "$R" "$N" "$1"; }
warn() { printf '  %s!%s %s\n' "$Y" "$N" "$1"; }
note() { printf '    %s%s%s\n' "$D" "$1" "$N"; }
step() { printf '\n%s【%s】%s%s\n' "$C" "$1" "$2" "$N"; }

# ask "問題" Y|N：回答「是」就回傳 0。直接按 Enter = 預設值
ask() {
  local def="${2:-Y}" hint ans
  if [ "$def" = Y ]; then hint='[Y/n]'; else hint='[y/N]'; fi
  while true; do
    printf '  %s %s ' "$1" "$hint"
    IFS= read -r ans </dev/tty || ans=""
    [ -z "$ans" ] && ans="$def"
    case "$ans" in
      [Yy]|[Yy][Ee][Ss]|是) return 0 ;;
      [Nn]|[Nn][Oo]|否) return 1 ;;
    esac
  done
}

find_cli() {
  local c="$1" p
  p="$(command -v "$c" 2>/dev/null)" && [ -n "$p" ] && { echo "$p"; return 0; }
  for p in "$HOME/.local/bin/$c" "$HOME/.$c/bin/$c" "/usr/local/bin/$c" "/opt/homebrew/bin/$c"; do
    [ -x "$p" ] && { echo "$p"; return 0; }
  done
  return 1
}

label_of() {
  case "$1" in
    claude) echo 'Claude Code（Anthropic 官方）' ;;
    codex)  echo 'Codex CLI（OpenAI 官方）' ;;
    agy)    echo 'Antigravity CLI（Google 官方）' ;;
  esac
}
url_of() {
  case "$1" in
    claude) echo 'https://claude.ai/install.sh' ;;
    codex)  echo 'https://chatgpt.com/codex/install.sh' ;;
    agy)    echo 'https://antigravity.google/cli/install.sh' ;;
  esac
}
install_cli() {
  case "$1" in
    claude) curl -fsSL https://claude.ai/install.sh | bash ;;
    codex)  curl -fsSL https://chatgpt.com/codex/install.sh | sh ;;
    agy)    curl -fsSL https://antigravity.google/cli/install.sh | bash ;;
    *) return 1 ;;
  esac
  hash -r
}

login_claude() {  # $1 名稱 $2 路徑
  local st
  if ! "$2" --help 2>&1 | grep -qw auth; then
    ask "$1：要現在登入嗎？（會開啟 claude，登入後輸入 /exit 離開）" Y && "$2"
    return
  fi
  st="$("$2" auth status --json 2>&1)"
  if printf '%s' "$st" | grep -Eq '"loggedIn"[[:space:]]*:[[:space:]]*true'; then ok "$1：已登入"; return; fi
  if printf '%s' "$st" | grep -Eq '"loggedIn"[[:space:]]*:[[:space:]]*false'; then
    ask "$1：還沒登入，要現在登入嗎？（會開瀏覽器）" Y || return
  else
    ask "$1：看不出是否已登入，要現在登入嗎？" N || return
  fi
  "$2" auth login
  st="$("$2" auth status --json 2>&1)"
  if printf '%s' "$st" | grep -Eq '"loggedIn"[[:space:]]*:[[:space:]]*true'; then ok "$1：登入成功"
  else warn "$1：還沒確認登入成功，稍後的檢查會再確認一次"; fi
}

login_codex() {
  local st
  st="$("$2" login status 2>&1)"
  if printf '%s' "$st" | grep -qi 'not logged in'; then
    ask "$1：還沒登入，要現在登入嗎？（會開瀏覽器，選 Sign in with ChatGPT）" Y || return
  elif printf '%s' "$st" | grep -qi 'logged in'; then
    ok "$1：已登入"; return
  else
    ask "$1：看不出是否已登入，要現在登入嗎？" N || return
  fi
  "$2" login
  st="$("$2" login status 2>&1)"
  if ! printf '%s' "$st" | grep -qi 'not logged in' && printf '%s' "$st" | grep -qi 'logged in'; then
    ok "$1：登入成功"
  else
    warn "$1：還沒確認登入成功，稍後的檢查會再確認一次"
  fi
}

login_agy() {
  ask "$1：要現在登入 Google 帳號嗎？（已經登入過就按 N）" Y || return
  note '接下來會開啟 agy：選 Google OAuth，在瀏覽器登入；'
  note '看到輸入框後，輸入 /quit 按 Enter 離開，就會回到這裡繼續。'
  mkdir -p "$ROOT/.runtime/login"
  (cd "$ROOT/.runtime/login" && "$2")
}

# --------------------------------------------------------------------------
printf '\n%s=== AI 圓桌 安裝程式 ===%s\n' "$C" "$N"
echo "資料夾：$ROOT"
echo '每一步都會先問你，直接按 Enter 就是選大寫的那個。不需要 sudo。'

if [ ! -f "$ROOT/roundtable.py" ]; then
  bad '這個資料夾裡找不到 roundtable.py。請先把下載的壓縮檔解壓縮，再到解壓縮後的資料夾執行。'
  exit 1
fi

# ---- 1. Python -----------------------------------------------------------
step 1 '檢查 Python'
PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1 &&
     "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  bad '找不到 Python 3.9 以上'
  case "$(uname -s)" in
    Darwin) note '請到 https://www.python.org/downloads/ 下載安裝，或用 Homebrew：brew install python' ;;
    *)      note '請用系統的套件管理員安裝，例如 sudo apt install python3（Debian/Ubuntu）或 sudo dnf install python3（Fedora）' ;;
  esac
  note '裝好後再執行一次：bash install.sh'
  exit 1
fi
ok "Python $("$PY" -c 'import platform; print(platform.python_version())')（$(command -v "$PY")）"

# ---- 2. 三個 CLI ----------------------------------------------------------
step 2 '安裝 AI 工具'
MEMBERS="$("$PY" roundtable.py --list-clis)" || { bad '讀不到 config.json，請確認格式正確'; exit 1; }
CMDS=(); NAMES=()
while IFS='|' read -r cmd prov name; do
  [ -n "$cmd" ] || continue
  CMDS+=("$cmd"); NAMES+=("$name")
done <<EOF
$MEMBERS
EOF
[ "${#CMDS[@]}" -eq 0 ] && warn 'config.json 裡沒有要用 CLI 的成員，略過這一步。'

READY_CMDS=(); READY_NAMES=()
i=0
while [ "$i" -lt "${#CMDS[@]}" ]; do
  cmd="${CMDS[$i]}"; name="${NAMES[$i]}"; i=$((i + 1))
  if exe="$(find_cli "$cmd")"; then
    ok "$name：$exe"; READY_CMDS+=("$cmd"); READY_NAMES+=("$name"); continue
  fi
  url="$(url_of "$cmd")"
  if [ -z "$url" ]; then
    bad "$name：找不到指令「$cmd」，這個安裝程式不認得它，請自行安裝。"; continue
  fi
  bad "$name：還沒安裝 $(label_of "$cmd")"
  if ask "要從官方網址 $url 下載安裝嗎？" Y; then
    if ! command -v curl >/dev/null 2>&1; then
      bad '找不到 curl，請先安裝 curl 再執行一次。'; continue
    fi
    install_cli "$cmd"
    if exe="$(find_cli "$cmd")"; then
      ok "$name：安裝完成（$exe）"; READY_CMDS+=("$cmd"); READY_NAMES+=("$name"); continue
    fi
    bad "$name：裝完還是找不到「$cmd」。請關掉終端機重開，再執行一次 bash install.sh。"
  elif ask "沒有 $name 的帳號嗎？要讓 $name 不參加圓桌嗎？" N; then
    "$PY" roundtable.py --disable "$name"
    note "之後想加回來：./start.sh --enable $name"
  fi
done

# ---- 3. 登入 -------------------------------------------------------------
step 3 '登入帳號'
[ "${#READY_CMDS[@]}" -eq 0 ] && warn '沒有可以登入的工具，略過這一步。'
i=0
while [ "$i" -lt "${#READY_CMDS[@]}" ]; do
  cmd="${READY_CMDS[$i]}"; name="${READY_NAMES[$i]}"; i=$((i + 1))
  exe="$(find_cli "$cmd")" || continue
  case "$cmd" in
    claude) login_claude "$name" "$exe" ;;
    codex)  login_codex "$name" "$exe" ;;
    agy)    login_agy "$name" "$exe" ;;
    *)      warn "$name：請自行執行 $cmd 登入" ;;
  esac
done

# ---- 4. 檢查 -------------------------------------------------------------
step 4 '檢查環境'
"$PY" roundtable.py --check
if ask '要讓每一家實際回一句測試嗎？（各花 1 次額度，可以確認登入成功）' Y; then
  "$PY" roundtable.py --check --live
fi

# ---- 5. 啟動檔 -----------------------------------------------------------
chmod +x "$ROOT/start.sh" "$ROOT/install.sh" 2>/dev/null
if [ "$(uname -s)" = Darwin ] && [ -d "$HOME/Desktop" ]; then
  step 5 '建立桌面啟動檔'
  if ask '要在桌面建立「AI 圓桌.command」，以後雙擊就能開始嗎？' Y; then
    f="$HOME/Desktop/AI 圓桌.command"
    printf '#!/bin/bash\ncd %q && exec sh ./start.sh\n' "$ROOT" > "$f" && chmod +x "$f" && ok "已建立：$f"
  fi
fi

# ---- 完成 ----------------------------------------------------------------
printf '\n%s=== 安裝完成 ===%s\n' "$G" "$N"
echo "以後在這個資料夾執行 ./start.sh 就能開始。"
echo "想先看介面、不花額度：./start.sh --demo"
if ask '要現在開啟 AI 圓桌嗎？' Y; then
  exec sh "$ROOT/start.sh"
fi
