# AI 圓桌 安裝程式（Windows）
#
# 用法：雙擊 install.cmd。
# 或在 PowerShell 執行：powershell -ExecutionPolicy Bypass -File .\install.ps1
#
# 會做的事（每一步都會先問你）：
#   1. 檢查 Python 3.9 以上；沒有的話可以用 winget 安裝
#   2. 安裝缺少的 AI 工具：Claude Code、Codex CLI、Antigravity CLI（只從三家官方網址下載）
#   3. 帶你登入三家帳號
#   4. 檢查環境，可以選擇讓每家實際回一句測試
#   5. 建立桌面捷徑
#
# 不需要系統管理員權限。只會從三家官方網址下載安裝程式（Python 則是你同意後用 winget 安裝），
# 不會收集或上傳任何資料。

$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root
$HostExe = (Get-Process -Id $PID).Path

# 三家官方安裝程式
$Installers = @{
    'claude' = @{ Label = 'Claude Code（Anthropic 官方）';     Url = 'https://claude.ai/install.ps1' }
    'codex'  = @{ Label = 'Codex CLI（OpenAI 官方）';          Url = 'https://chatgpt.com/codex/install.ps1' }
    'agy'    = @{ Label = 'Antigravity CLI（Google 官方）';    Url = 'https://antigravity.google/cli/install.ps1' }
}

# --------------------------------------------------------------------------
function Ok($msg)   { Write-Host "  ✓ $msg" -ForegroundColor Green }
function Bad($msg)  { Write-Host "  ✗ $msg" -ForegroundColor Red }
function Warn($msg) { Write-Host "  ! $msg" -ForegroundColor Yellow }
function Note($msg) { Write-Host "    $msg" -ForegroundColor Gray }
function Step($n, $msg) { Write-Host ''; Write-Host "【$n】$msg" -ForegroundColor Cyan }

function Ask($question, [bool]$default = $true) {
    $hint = if ($default) { '[Y/n]' } else { '[y/N]' }
    while ($true) {
        $a = Read-Host "  $question $hint"
        if ([string]::IsNullOrWhiteSpace($a)) { return $default }
        $a = $a.Trim().ToLower()
        if ($a -in @('y', 'yes', '是')) { return $true }
        if ($a -in @('n', 'no', '否')) { return $false }
    }
}

# 安裝程式改了 PATH 之後，這個視窗不會自動更新，所以從登錄檔重新讀一次
function Update-SessionPath {
    $parts = @()
    foreach ($scope in 'Machine', 'User') {
        $v = [Environment]::GetEnvironmentVariable('Path', $scope)
        if ($v) { $parts += $v -split ';' }
    }
    $parts += @("$env:USERPROFILE\.local\bin", "$env:LOCALAPPDATA\agy\bin", "$env:APPDATA\npm")
    $seen = @{}
    $keep = @()
    foreach ($p in $parts) {
        if (-not $p) { continue }
        $k = $p.Trim().TrimEnd('\').ToLower()
        if ($k -and -not $seen.ContainsKey($k)) { $seen[$k] = $true; $keep += $p.Trim() }
    }
    $env:Path = $keep -join ';'
}

function Test-InPath($dir) {
    $d = $dir.TrimEnd('\').ToLower()
    foreach ($scope in 'Machine', 'User') {
        $v = [Environment]::GetEnvironmentVariable('Path', $scope)
        if (-not $v) { continue }
        foreach ($p in ($v -split ';')) {
            if ($p -and ([Environment]::ExpandEnvironmentVariables($p)).TrimEnd('\').ToLower() -eq $d) { return $true }
        }
    }
    return $false
}

# 只改目前使用者的 PATH；保留原本 %VAR% 寫法（REG_EXPAND_SZ）
function Add-UserPath($dir) {
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
    if (-not $key) { return $false }
    try {
        $cur = [string]$key.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        $items = @($cur -split ';' | Where-Object { $_ })
        $key.SetValue('Path', ((@($items) + $dir) -join ';'), [Microsoft.Win32.RegistryValueKind]::ExpandString)
    } finally { $key.Close() }
    # 通知 Windows 環境變數改了，之後新開的視窗才會用新的 PATH
    [Environment]::SetEnvironmentVariable('AI_ROUNDTABLE_REFRESH', '1', 'User')
    [Environment]::SetEnvironmentVariable('AI_ROUNDTABLE_REFRESH', $null, 'User')
    return $true
}

function Find-Cli($name) {
    $c = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($c) { return $c.Source }
    return $null
}

function Test-Python($exe, $pre) {
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { return $null }
    $out = & $exe @pre -c 'import sys; print(sys.version_info[0], sys.version_info[1], sys.version_info[2])' 2>$null
    if ($LASTEXITCODE -ne 0) { return $null }
    if ("$out" -match '^\s*(\d+)\s+(\d+)\s+(\d+)') {
        if ([int]$Matches[1] -eq 3 -and [int]$Matches[2] -ge 9) {
            return @{ Exe = $exe; Pre = $pre; Ver = "$($Matches[1]).$($Matches[2]).$($Matches[3])" }
        }
    }
    return $null
}

function Find-Python {
    # python 可能是 Microsoft Store 的空殼，所以每個都實際跑一次確認
    $specs = @('python', 'py|-3', 'python3')
    foreach ($g in @("$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe")) {
        foreach ($f in @(Get-ChildItem $g -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)) {
            $specs += $f.FullName
        }
    }
    foreach ($spec in $specs) {
        $parts = $spec -split '\|'
        $pre = @($parts | Select-Object -Skip 1)
        $r = Test-Python $parts[0] $pre
        if ($r) { return $r }
    }
    return $null
}

function Invoke-Roundtable([string[]]$ArgList) {
    $pre = @($Py.Pre)
    & $Py.Exe @pre (Join-Path $Root 'roundtable.py') @ArgList
}

function Install-Cli($url) {
    # 在另一個 PowerShell 裡跑官方安裝程式，避免它的 exit 把這個視窗一起關掉
    $cmd = "[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072; irm '$url' | iex"
    & $HostExe -NoProfile -ExecutionPolicy Bypass -Command $cmd
    Update-SessionPath
}

function Login-Claude($m, $exe) {
    $help = (& $exe --help 2>&1 | Out-String)
    if ($help -notmatch '\bauth\b') {
        if (Ask "$($m.Name)：要現在登入嗎？（會開啟 claude，登入後輸入 /exit 離開）" $true) { & $exe }
        return
    }
    $st = (& $exe auth status --json 2>&1 | Out-String)
    if ($st -match '"loggedIn"\s*:\s*true') { Ok "$($m.Name)：已登入"; return }
    if ($st -match '"loggedIn"\s*:\s*false') {
        if (-not (Ask "$($m.Name)：還沒登入，要現在登入嗎？（會開瀏覽器）" $true)) { return }
    } elseif (-not (Ask "$($m.Name)：看不出是否已登入，要現在登入嗎？" $false)) { return }
    & $exe auth login
    $st = (& $exe auth status --json 2>&1 | Out-String)
    if ($st -match '"loggedIn"\s*:\s*true') { Ok "$($m.Name)：登入成功" }
    else { Warn "$($m.Name)：還沒確認登入成功，稍後的檢查會再確認一次" }
}

function Login-Codex($m, $exe) {
    $st = (& $exe login status 2>&1 | Out-String)
    if ($st -match 'not logged in') {
        if (-not (Ask "$($m.Name)：還沒登入，要現在登入嗎？（會開瀏覽器，選 Sign in with ChatGPT）" $true)) { return }
    } elseif ($st -match 'logged in') {
        Ok "$($m.Name)：已登入"; return
    } elseif (-not (Ask "$($m.Name)：看不出是否已登入，要現在登入嗎？" $false)) { return }
    & $exe login
    $st = (& $exe login status 2>&1 | Out-String)
    if ($st -notmatch 'not logged in' -and $st -match 'logged in') { Ok "$($m.Name)：登入成功" }
    else { Warn "$($m.Name)：還沒確認登入成功，稍後的檢查會再確認一次" }
}

function Login-Agy($m, $exe) {
    if (-not (Ask "$($m.Name)：要現在登入 Google 帳號嗎？（已經登入過就按 N）" $true)) { return }
    Note '接下來會開啟 agy：選 Google OAuth，在瀏覽器登入；'
    Note '看到輸入框後，輸入 /quit 按 Enter 離開，就會回到這裡繼續。'
    $dir = Join-Path $Root '.runtime\login'
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    Push-Location -LiteralPath $dir
    try { & $exe } finally { Pop-Location }
}

# --------------------------------------------------------------------------
Write-Host ''
Write-Host '=== AI 圓桌 安裝程式 ===' -ForegroundColor Cyan
Write-Host "資料夾：$Root"
Write-Host '每一步都會先問你，直接按 Enter 就是選大寫的那個。不需要系統管理員權限。'

if (-not (Test-Path -LiteralPath (Join-Path $Root 'roundtable.py'))) {
    Bad '這個資料夾裡找不到 roundtable.py。'
    Note '請先把下載的壓縮檔「全部解壓縮」，再執行解壓縮後資料夾裡的 install.cmd。'
    exit 1
}
if ($env:TEMP -and $Root.StartsWith($env:TEMP, [StringComparison]::OrdinalIgnoreCase)) {
    Warn '看起來你是直接在壓縮檔裡執行，關掉視窗後檔案可能會消失。'
    Note '建議先把壓縮檔「全部解壓縮」到固定位置（例如「文件」），再執行 install.cmd。'
    if (-not (Ask '仍要在這個暫存位置繼續嗎？' $false)) { exit 1 }
}

# ---- 1. Python -----------------------------------------------------------
Step 1 '檢查 Python'
$Py = Find-Python
if (-not $Py) {
    Bad '找不到 Python 3.9 以上'
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        if (Ask '要用 winget 安裝 Python 3.13 嗎？（Python 官方版本）' $true) {
            winget install -e --id Python.Python.3.13 --accept-package-agreements --accept-source-agreements
            Update-SessionPath
            $Py = Find-Python
        }
    }
    if (-not $Py) {
        Warn '請到 https://www.python.org/downloads/ 下載安裝。'
        Note '安裝畫面第一頁要勾選「Add python.exe to PATH」，裝好後再執行一次 install.cmd。'
        if (Ask '要現在開啟下載頁面嗎？' $true) { Start-Process 'https://www.python.org/downloads/' }
        exit 1
    }
}
$PyShow = (@($Py.Exe) + @($Py.Pre)) -join ' '
Ok "Python $($Py.Ver)（$PyShow）"

# ---- 2. 三個 CLI ----------------------------------------------------------
Step 2 '安裝 AI 工具'
Update-SessionPath
$members = @()
foreach ($line in @(Invoke-Roundtable @('--list-clis'))) {
    $f = "$line".Trim() -split '\|', 3
    if ($f.Count -eq 3) { $members += [pscustomobject]@{ Cmd = $f[0]; Provider = $f[1]; Name = $f[2] } }
}
if ($members.Count -eq 0) { Warn 'config.json 裡沒有要用 CLI 的成員，略過這一步。' }

$ready = @()
foreach ($m in $members) {
    $exe = Find-Cli $m.Cmd
    if ($exe) { Ok "$($m.Name)：$exe"; $ready += $m; continue }
    $inst = $Installers[$m.Cmd]
    if (-not $inst) {
        Bad "$($m.Name)：找不到指令「$($m.Cmd)」，這個安裝程式不認得它，請自行安裝。"
        continue
    }
    Bad "$($m.Name)：還沒安裝 $($inst.Label)"
    if (Ask "要從官方網址 $($inst.Url) 下載安裝嗎？" $true) {
        Install-Cli $inst.Url
        $exe = Find-Cli $m.Cmd
        if ($exe) { Ok "$($m.Name)：安裝完成（$exe）"; $ready += $m; continue }
        Bad "$($m.Name)：裝完還是找不到「$($m.Cmd)」。請關掉這個視窗，再執行一次 install.cmd。"
    } elseif (Ask "沒有 $($m.Name) 的帳號嗎？要讓 $($m.Name) 不參加圓桌嗎？" $false) {
        Invoke-Roundtable @('--disable', $m.Name)
        Note "之後想加回來：start.cmd --enable $($m.Name)"
    }
}

# 有些官方安裝程式不會把資料夾加進 PATH（例如之前遇過的「找不到 agy」）
$noPath = @()
foreach ($m in $ready) {
    $exe = Find-Cli $m.Cmd
    if (-not $exe) { continue }
    $dir = Split-Path -Parent $exe
    if (-not (Test-InPath $dir) -and $noPath -notcontains $dir) { $noPath += $dir }
}
if ($noPath.Count -gt 0) {
    Warn ('這些資料夾不在 PATH 裡，新開的終端機會找不到指令：' + ($noPath -join '、'))
    if (Ask '要把它們加到 PATH 嗎？（只改你自己帳號的設定）' $true) {
        foreach ($d in $noPath) { if (Add-UserPath $d) { Ok "已加入 PATH：$d" } }
    } else {
        Note 'AI 圓桌自己找得到它們，不影響使用。'
    }
}

# ---- 3. 登入 -------------------------------------------------------------
Step 3 '登入帳號'
if ($ready.Count -eq 0) { Warn '沒有可以登入的工具，略過這一步。' }
foreach ($m in $ready) {
    $exe = Find-Cli $m.Cmd
    switch ($m.Cmd) {
        'claude' { Login-Claude $m $exe }
        'codex'  { Login-Codex $m $exe }
        'agy'    { Login-Agy $m $exe }
        default  { Warn "$($m.Name)：請自行執行 $($m.Cmd) 登入" }
    }
}

# ---- 4. 檢查 -------------------------------------------------------------
Step 4 '檢查環境'
Invoke-Roundtable @('--check')
if (Ask '要讓每一家實際回一句測試嗎？（各花 1 次額度，可以確認登入成功）' $true) {
    Invoke-Roundtable @('--check', '--live')
}

# ---- 5. 捷徑 -------------------------------------------------------------
Step 5 '建立捷徑'
# 從網路下載的檔案帶有「封鎖」標記，不移除的話每次開 start.cmd 都會跳安全性警告
Get-ChildItem -LiteralPath $Root -Recurse -File -ErrorAction SilentlyContinue |
    Unblock-File -ErrorAction SilentlyContinue
Ok '已移除這個資料夾裡檔案的「從網際網路下載」標記（避免每次開啟都跳警告）'
if (Ask '要在桌面建立「AI 圓桌」捷徑嗎？' $true) {
    try {
        $desk = [Environment]::GetFolderPath('Desktop')
        $lnk = Join-Path $desk 'AI 圓桌.lnk'
        $ws = New-Object -ComObject WScript.Shell
        $sc = $ws.CreateShortcut($lnk)
        $sc.TargetPath = Join-Path $Root 'start.cmd'
        $sc.WorkingDirectory = $Root
        $sc.Description = 'AI 圓桌：讓 Claude、Gemini、ChatGPT 輪流聊天'
        $sc.Save()
        Ok "已建立：$lnk"
    } catch {
        Warn "無法建立捷徑：$($_.Exception.Message)"
        Note '可以在 start.cmd 上按右鍵 →「傳送到」→「桌面（建立捷徑）」。'
    }
}

# ---- 完成 ----------------------------------------------------------------
Write-Host ''
Write-Host '=== 安裝完成 ===' -ForegroundColor Green
Write-Host '以後雙擊桌面的「AI 圓桌」（或這個資料夾裡的 start.cmd）就能開始。'
Write-Host '想先看介面、不花額度：在這個資料夾執行 start.cmd --demo'
if (Ask '要現在開啟 AI 圓桌嗎？' $true) {
    Start-Process -FilePath (Join-Path $Root 'start.cmd') -WorkingDirectory $Root
}
