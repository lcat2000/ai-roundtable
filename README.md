# AI 圓桌 · AI Roundtable

讓 **Claude、Gemini、ChatGPT** 三個 AI 輪流討論同一個話題，你在瀏覽器旁觀，也可以用「主持人」身分插話、隨時喊停。用的是你**已經付費的訂閱額度**，不用另外申請 API key；內建每日用量上限，不怕把額度用光。

![AI 圓桌畫面（示範模式）](docs/screenshot.png)

## 特色

- **三家官方 CLI 輪流發言**：Claude Code、Antigravity CLI（Gemini）、Codex CLI（ChatGPT），各自用你的帳號登入。
- **省額度設計**：換掉 CLI 內建的長篇系統提示、關閉用不到的工具，每次只送「主題 + 最近幾則對話」，並限制回覆長度。
- **每日／每場上限**：每家各有每日呼叫次數與 token 上限，跨場次累計；到上限自動跳過或停止。
- **上網查資料、深度思考**：兩個開關，需要時再開，對談中也能切換。
- **工作規劃模式**：討論怎麼完成一項工作。一位先提出計畫，其他人依序接手提出更好的版本，最後由規劃者整合定案；預設不設上限，可以匯出定案計畫。
- **一起找答案**：提出問題，一位先回答，其他人查證、補充或更正，最後整理出答案；可以接著追問。
- **網頁即時觀看**：插話、再聊一輪、停止；逐字稿自動存成 Markdown。
- **單一 Python 檔**：只用標準函式庫（Python 3.9+），Windows / macOS / Linux 都能跑。
- **本機執行、注重安全**：只綁 `127.0.0.1`，操作需要隨機 token 並檢查 Host header；CLI 在空資料夾、唯讀或沙箱模式下執行。

## 運作方式

```
瀏覽器（http://127.0.0.1:8765）
   ⇅  每 1.5 秒更新、送出插話／停止
roundtable.py（本機）── 輪流呼叫 ──▶  claude（Claude Code）
                                     agy（Antigravity CLI）
                                     codex（Codex CLI）
每次呼叫都是無狀態的：送出「主題 + 最近 6 則對話」，拿回一則回覆。
```

| 誰 | CLI | 額度來源 |
|---|---|---|
| Claude | Claude Code（`claude`） | Claude 訂閱（和網頁版共用） |
| Gemini | Antigravity CLI（`agy`） | Google 帳號的 Antigravity 方案額度 |
| ChatGPT | Codex CLI（`codex`） | ChatGPT 方案裡的 Codex 額度 |

> Google 已在 2026/6/18 停止讓個人帳號使用舊的 Gemini CLI（`gemini`），所以 Gemini 改走 Antigravity CLI。也可以改用 Gemini API key，見「其他後端」。

---

## 安裝與設定

需要：Windows 10/11、macOS 或 Linux，Python 3.9 以上，以及三家的帳號。少一家也可以，安裝時選擇讓它不參加就好。

### 一鍵安裝（建議）

**1. 下載**：在 GitHub 頁面按 **Code → Download ZIP**，解壓縮到固定的位置（例如「文件」）。或用 git：

```bash
git clone https://github.com/lcat2000/ai-roundtable.git
```

**2. 執行安裝程式**

| 平台 | 做法 |
|---|---|
| Windows | 雙擊 `install.cmd` |
| macOS / Linux | 在終端機進到資料夾，執行 `bash install.sh` |

安裝程式每一步都會先問你，不需要系統管理員權限：

| 步驟 | 做什麼 |
|---|---|
| 1. Python | 檢查 Python 3.9 以上；Windows 沒有的話可以用 winget 安裝 |
| 2. AI 工具 | 缺什麼裝什麼：Claude Code、Codex CLI、Antigravity CLI，只從三家官方網址下載。沒有某家帳號時，可以選擇讓它不參加 |
| 3. 登入 | 依序登入三家帳號，已經登入的會跳過 |
| 4. 檢查 | 執行 `--check`，可以選擇讓每家實際回一句（各花 1 次） |
| 5. 捷徑 | Windows 在桌面建立「AI 圓桌」；macOS 建立「AI 圓桌.command」 |

### 手動安裝

**1. 安裝三個 CLI**（都是官方安裝程式，不需要 Node.js）

Windows（PowerShell）：

```powershell
irm https://claude.ai/install.ps1 | iex
irm https://chatgpt.com/codex/install.ps1 | iex
irm https://antigravity.google/cli/install.ps1 | iex
```

macOS / Linux：

```bash
curl -fsSL https://claude.ai/install.sh | bash
curl -fsSL https://chatgpt.com/codex/install.sh | sh
curl -fsSL https://antigravity.google/cli/install.sh | bash
```

> 之前用 npm 裝的（`@anthropic-ai/claude-code`、`@openai/codex`）可以繼續用。**npm 12 以上**會擋掉 Claude Code 的安裝後步驟，遇到 `claude` 無法執行時，改用上面的官方安裝程式即可。
>
> **Windows 找不到 `agy` 或 `claude`**：官方安裝程式把它們放在 `%LOCALAPPDATA%\agy\bin` 和 `%USERPROFILE%\.local\bin`，但不一定會加進 PATH。`install.cmd` 會問你要不要加；手動加的話：
> ```powershell
> $bin = "$env:LOCALAPPDATA\agy\bin"
> [Environment]::SetEnvironmentVariable("Path", [Environment]::GetEnvironmentVariable("Path","User") + ";$bin", "User")
> $env:Path += ";$bin"
> ```
> （就算沒加，`roundtable.py` 也會自己到這些位置找。）

**2. 各登入一次**

| 指令 | 登入方式 |
|---|---|
| `claude auth login` | Claude 帳號（開瀏覽器授權） |
| `codex login` | 選 **Sign in with ChatGPT** |
| `agy` | 選 **Google OAuth**，登入後輸入 `/quit` 離開 |

**3. 少一家帳號**：讓它不參加圓桌（之後用 `--enable` 加回來）

```bash
python roundtable.py --disable Gemini
```

**4. 確認 Gemini 的模型名稱**

```bash
agy models
```

預設用 `gemini-4-hydrogen-medium`（深度思考時用 `gemini-4-hydrogen-high`）。若清單裡沒有，挑一個填到 `config.json` 裡 Gemini 的 `model` 和 `deep_model`。`--check` 也會自動比對這份清單。

> Google 已在 2026/11/30 下架 Gemini 3.8 Flash。之前的設定若還是 `gemini-3.8-flash-*`，新版程式啟動時會自動換掉（見下方「模型自動檢查」）。

**5. 檢查環境**

```bash
python roundtable.py --check          # 不花額度：檢查安裝與參數
python roundtable.py --check --live   # 每家實際送一句測試（各花 1 次）
```

出錯時，畫面上的「→」會告訴你怎麼修。

---

## 使用

| 平台 | 啟動方式 |
|---|---|
| Windows | 雙擊桌面的「AI 圓桌」或資料夾裡的 `start.cmd` |
| macOS / Linux | `./start.sh` |
| 任何平台 | `python roundtable.py` |

瀏覽器會自動開啟 <http://127.0.0.1:8765>。輸入話題 → 按「開始新話題」。關掉終端機視窗（或按 Ctrl+C）就結束。

常用參數：

```bash
python roundtable.py --demo                 # 示範模式：假回覆，零 token，先看介面
python roundtable.py --web --deep           # 一開始就開啟上網查資料與深度思考
python roundtable.py --no-limits            # 一開始就開啟「不設上限」（見下方說明）
python roundtable.py --topic "AI 會取代資安稽核員嗎？" --rounds 3
python roundtable.py --usage                # 顯示今天各家用量
python roundtable.py --export transcripts/某場.md   # 把舊的逐字稿轉成分享頁
python roundtable.py --disable Gemini       # 讓某一位不參加（--enable 加回來）
```

| 按鈕 | 作用 |
|---|---|
| 開始新話題 | 清空畫面、開新主題，依「輪數」聊（1 輪 = 三位各講一次） |
| 插話 | 以主持人身分發言；對談中送出會被下一位看到，沒在聊時送出會讓三位各回一次 |
| 再聊一輪 | 同一個話題再多一輪 |
| 停止 | 立刻中止正在進行的呼叫 |
| 上網查資料／深度思考 | 見下一節 |
| 不設上限 | 見「不設上限模式」 |
| 匯出分享頁 | 把這場對談存成一個獨立的 HTML 檔（見「分享對談」） |

上方的卡片顯示每位今天的用量（次數 / token），到上限會標紅並自動跳過。

### 更換模型

按網頁右上角的「模型」，可以替每一位選模型：

- 清單是用各家 CLI 查到的、你帳號目前能用的模型（Gemini 用 `agy models`、ChatGPT 用 `codex debug models`，都不花額度）。Claude 提供 `sonnet`、`opus`、`haiku` 這幾個別名，會自動指向最新版。
- 清單裡沒有的，選「其他」自己輸入（只接受英文字母、數字和 `. _ - : [ ]`）。
- Gemini 可以另外指定深度思考用的模型；Claude 和 ChatGPT 開深度思考時用同一個模型，只是提高思考強度。ChatGPT 換模型後，原本的思考強度若新模型不支援，會自動改成它的預設值。
- 從下一次發言開始生效。勾「記住，下次啟動也用這些模型」才會寫進 `config.json`（修改前的設定備份在 `config.json.bak`）；不勾就只在這次執行有效。

### 模型自動檢查

三家會不定期下架模型。每次啟動（和 `--check`）時，程式會先用不花額度的方式確認設定的模型還能用：

| 成員 | 怎麼檢查 | 有問題時 |
|---|---|---|
| Gemini（agy） | `agy models` 的清單 | 換成同樣思考強度、比較省額度的模型 |
| ChatGPT（codex） | `codex debug models` 的清單 | 換成官方建議的接替模型；思考強度不支援時改成該模型的預設值 |
| Claude | 用 `sonnet` 這類別名就不必檢查（別名會自動指向最新版） | 對談中若回報模型不存在，改成 `sonnet` |

改過的設定會寫回 `config.json`，修改前的版本備份在 `config.json.bak`，網頁上也會顯示改了什麼。對談中如果遇到「模型不存在」之類的錯誤，也會自動修正後重試一次。

- 只想收到提醒、不要自動修改：在 `config.json` 加上 `"auto_fix_models": false`
- 沒有網路時跳過檢查：`python roundtable.py --skip-model-check`

### 分享對談

`http://127.0.0.1:8765` 只有你自己的電腦打得開，要分享請用「**匯出分享頁**」：按一下就下載一個獨立的 HTML 檔，樣式和網頁一樣（支援深色模式、手機），可以直接寄給別人、上傳到網站或放進 GitHub Pages。`transcripts/` 裡也會另存一份同名 `.html`。

- 分享頁只有對談內容：話題、與會者、每則發言（含「上網 N 次」「深度思考」標記），不含用量數字、錯誤訊息或任何程式碼。
- AI 的回覆會先跳脫所有 HTML，只轉換標題、表格、清單、粗體等 Markdown 格式，網址會變成連結；分享出去不會執行任何東西。
- 之前聊過的場次：`python roundtable.py --export transcripts/xxx.md`，在同一個資料夾產生 `.html`。
- **不要**把 8765 埠開放到區網或用 ngrok 之類的工具開到外網：那個頁面能開新話題、插話，等於讓別人用你的額度。

---

## 上網查資料與深度思考

兩個開關**預設都關閉**（最省）。開新話題前或對談中都能切換，對談中切換會從下一位發言開始生效。

| | Claude | Gemini（agy） | ChatGPT |
|---|---|---|---|
| 上網查資料 | 開放網路搜尋與讀取網頁工具（WebSearch、WebFetch） | 允許使用 Antigravity 內建的搜尋 | Codex 即時網路搜尋（`web_search=live`） |
| 深度思考 | 思考強度 high | 改用 `gemini-4-hydrogen-high` | 思考強度 high |

- 開啟上網時，提示會附上今天日期，並要求引用時在句末註明來源；回覆標頭會顯示「上網 N 次」。
- 開啟任一個開關時，單次逾時延長到 480 秒、每場 token 上限放大 2.5 倍；**每日上限不變**。
- 用量：搜尋結果會塞進輸入、深度思考會多出思考 token，每則可能是平常的 2～5 倍，建議需要時才開。
- Gemini 讀完整網頁：Antigravity 預設「讀取網址」要人工同意，非互動模式會自動拒絕，所以 Gemini 主要靠搜尋結果摘要。若要讓它讀網頁內文，在 `~/.gemini/antigravity-cli/settings.json` 的 `permissions.allow` 加上 `"read_url(*)"`（會套用到你所有的 agy 使用，請自行評估）。

---

## 工作規劃模式

用來討論怎麼完成一項工作，例如導入新系統、準備一場活動、規劃一趟旅行。網頁下方切到「工作規劃」，寫下要完成的工作（目標、期限、人力、預算、限制），選好規劃者和接手的人，按「開始規劃」：

| 步驟 | 誰負責 | 做什麼 |
|---|---|---|
| 1. 規劃 | 規劃者（預設 Claude） | 提出完整計畫：目標與驗收標準、執行步驟（負責角色、資源、時間、完成條件）、時程與里程碑、資源與預算、風險與因應、待決事項、資料來源 |
| 2. 改良 | 其他人依序接手 | 拿前一版來改：保留好的部分、修正錯誤和遺漏，主動補上更好的做法（更省時間或成本、更可靠的方法、更周全的風險因應），必要時調整整體方向。先列「改良重點」，再寫出完整的改良版，交給下一位接著改 |
| 3. 定案 | 規劃者 | 比較初版和每一份改良版，整合最好的部分，輸出完整的定案版，最後附「修改紀錄」（採用了誰的哪些改良、沒採用的理由） |

- 「做法」可以改成「只挑問題」：後面的人只列出問題表和建議修正，不重寫計畫，比較省用量。
- 「上網查證」預設開啟，每一步都會查證計畫用到的事實、規定、工具功能與價格；不需要時可以關掉。深度思考也預設開啟。
- 「不設上限」預設勾選：不受圓桌的每日次數與 token 上限，也不限字數；取消勾選就照每日上限，到上限時接手的人會略過、規劃者會暫停。各平台自己的額度一律有效，用量照樣記在 `usage.json`。每一步逾時 20 分鐘（`plan_timeout_seconds`）。
- 進行中可以插話補充需求，下一步會參考；按「停止」之後，可以按「繼續」從中斷的那一步接著做。某位接手的人出錯時會略過它，繼續下一步。
- 定案後，在下方輸入修改要求（例如「第二階段要在一週內完成」），規劃者會改出新版。
- 「匯出定案計畫」只匯出最新的定案版（HTML），`transcripts` 資料夾也會另存一份 Markdown，方便再編輯；「匯出分享頁」則包含每一版的完整過程。
- 每一步都會輸出完整的長篇計畫（開啟上網時還會多次搜尋），一次完整規劃的用量比一般對談多很多，建議先用 `--demo` 熟悉流程。
- 計畫由 AI 規劃並交叉改良，引用的事實、規定和價格仍可能有誤或變動，執行前請再確認一次。

## 一起找答案

只是想問問題、不需要規劃時用這個。網頁下方切到「一起找答案」，輸入問題，按「開始找答案」：

| 步驟 | 誰負責 | 做什麼 |
|---|---|---|
| 1. 回答 | 先回答的人（預設 Claude） | 先給結論，再說明理由和依據，標出不確定或有爭議的地方 |
| 2. 查證 | 其他人依序 | 第一句先說「同意」「部分同意」或「不同意」，再更正錯誤或過時的地方、補上遺漏；後一位看得到前一位的查證 |
| 3. 整理 | 先回答的人 | 採用正確的更正與補充，整理出最後的答案；大家意見不同時，說明各方說法和判斷 |

- 答案出來後，直接在下方輸入追問，大家會帶著先前的答案再一起查一輪。
- 「字數」可以選不限（預設）、精簡（約 300 字）、適中（約 600 字）或詳細（約 1200 字）。
- 「上網查證」預設開啟，「深度思考」預設關閉。
- 「不設上限」預設不勾，照每日上限計算：某位查證者到上限時會略過；先回答的人到上限時會暫停，勾「不設上限」後按「繼續」即可。勾了之後只受各平台自己的額度限制。
- 「匯出答案」只匯出最新整理出的答案；「匯出分享頁」包含完整過程。

## 不設上限模式

想讓它們一直聊下去時，勾選網頁下方的「**不設上限**」（會先跳出確認），或用 `--no-limits` 啟動。三個分頁（自由對談、工作規劃、一起找答案）各有自己的勾選框，開始時用該分頁的設定；進行中切換，從下一位發言開始生效。

- 圓桌**不再擋**：每家的每日呼叫次數與 token 上限、每場 token 上限、每場 8 輪的限制（一次仍最多排 99 輪）。
- **照樣有效**：各平台自己的額度與速率限制（例如 Claude 的 5 小時與每週上限）。平台回報額度用完時，那一家連續出錯 2 次就會自動暫停。
- 用量**照樣記錄**在 `usage.json`，關掉開關後，今天已用的次數會立刻重新被上限擋下。
- 若你在平台上開了額外用量或點數，超過方案額度後可能改按用量計費，這個模式不會幫你擋。
- 網頁上方會出現紅色「不設上限」標記，避免忘了關。

---

## 省額度機制（預設全部開啟）

| 機制 | 說明 |
|---|---|
| 精簡提示 | Claude Code 和 Codex 原本是寫程式用的 agent，內建很長的系統提示、工具和附加說明。程式會換成一段簡短的對談指示，並關掉用不到的工具與功能（Claude 關閉全部工具；Codex 關閉 apps、plugins、瀏覽器、電腦操作、圖片生成等，不載入使用者的 `config.toml`，並以唯讀沙箱執行）。Antigravity 沒有替換系統提示的方式，固定開銷會比較大。 |
| 只送最近幾則 | 每次只送「主題 + 最近 6 則對話」，越聊不會越貴。 |
| 限制回覆長度 | 每則 300 字以內；轉給下一位時，過長的部分會截掉。 |
| 省力模型 | Claude `sonnet` + 低思考強度；Gemini 4 Hydrogen；ChatGPT `gpt-6.1-sol` + 低思考強度。 |
| 每日上限 | 每位各有「每日呼叫次數」和「每日 token」上限，記在 `usage.json`，過午夜歸零。預設每家 30 次，大約一天 10 場。 |
| 每場上限 | 同一個話題最多 8 輪、三家合計約 12 萬 token。 |
| 連錯保護 | 同一位連續出錯 2 次（例如額度用完），本場自動暫停它。 |

**token 數字怎麼算**：CLI 有回報就用實際值，否則以字數估算（畫面標「≈」）；快取命中的輸入以 1/10 計（各家對快取輸入的計價也大約是 1/10）。各家扣額度的方式不同，「每日呼叫次數」是最可靠的那道閘門。

**各家額度**：Claude Code 和 Claude 網頁／App 共用同一份用量；Codex 用 ChatGPT 方案裡的 Codex 額度；Antigravity 和你在 Antigravity 裡的使用共用同一份額度（Google AI Pro 為每 5 小時重置、另有每週上限）。

---

## 設定（config.json）

改完存檔後重新啟動即生效。上限設 0 代表不限制。

| 欄位 | 預設 | 說明 |
|---|---|---|
| `language` | 繁體中文 | 對談語言 |
| `moderator_name` | 主持人 | 你在對話中的稱呼 |
| `default_rounds` | 3 | 網頁上預設的輪數 |
| `max_rounds_per_session` | 8 | 同一話題最多幾輪 |
| `history_window` | 6 | 每次送出最近幾則對話 |
| `reply_max_chars` | 300 | 每則回覆字數上限 |
| `delay_seconds` | 2 | 每則之間的間隔 |
| `timeout_seconds` | 240 | 單次呼叫逾時 |
| `session_max_tokens` | 120000 | 每個話題的 token 上限（三家合計） |
| `web_search_default` / `deep_thinking_default` | false / false | 啟動時兩個開關的預設值 |
| `unlimited_default` | false | 啟動時「不設上限」的預設值 |
| `extended_timeout_seconds` | 480 | 開啟上網或深度思考時的單次逾時 |
| `extended_budget_multiplier` | 2.5 | 開啟上網或深度思考時，每場 token 上限的放大倍數 |
| `host` / `port` | 127.0.0.1 / 8765 | 網頁位址 |

**每一位（`participants`）**

| 欄位 | 說明 |
|---|---|
| `name` | 顯示名稱 |
| `provider` | `claude` / `openai` / `antigravity`（Gemini 走 agy）/ `gemini`（Gemini 走 API key） |
| `backend` | `cli`（訂閱）/ `api`（API key）/ `mock`（示範） |
| `enabled` | `false` 可讓某位缺席 |
| `model` | Claude：`sonnet`、`opus`、`haiku`；ChatGPT：`gpt-6.1-sol`（最省可用 `gpt-6-luna`）；Gemini：`agy models` 列出的名稱 |
| `effort` / `deep_effort` | 平常／深度思考時的思考強度 |
| `deep_model` | 深度思考時改用的模型（目前用於 Gemini） |
| `daily_max_calls` / `daily_max_tokens` | 每日上限 |
| `persona` | 角色設定，例如 `"樂觀派，傾向看到機會"`、`"魔鬼代言人，專挑漏洞"`、`"資安稽核員，重視證據與風險"` |
| `color` | 對話泡泡顏色 |
| `lean` | `true`（預設）= 精簡提示與關閉工具；某個 CLI 版本不支援時改 `false` |
| `extra_args` | 額外傳給 CLI 的參數。Gemini 預設 `["--sandbox"]`；若電腦不支援改成 `[]` |

> 模型名稱以 2026 年 12 月為準；各家會汰換舊模型，遇到「model is not supported」或「unknown model」時更新 `model` 即可。

### 其他後端

- **Gemini 用 API key**：把 Gemini 那段改成 `"provider": "gemini", "backend": "api", "api_model": "gemini-3.5-flash"`，並在同資料夾建立 `.env`，內容 `GEMINI_API_KEY=你的金鑰`。若 AI Studio 發的 `AQ.` 開頭金鑰回 401 `ACCESS_TOKEN_TYPE_UNSUPPORTED`，可改到 Google Cloud Console 建立「API 限制」只允許 Generative Language API 的標準金鑰（`AIza` 開頭）。
- **Claude／ChatGPT 用 API key**：`backend` 改 `"api"`，`.env` 加 `ANTHROPIC_API_KEY=…` 或 `OPENAI_API_KEY=…`（按量計費，和訂閱分開算）。

---

## 疑難排解

| 症狀 | 處理 |
|---|---|
| 雙擊 `install.cmd` 跳出安全性警告（「Windows 已保護您的電腦」或「無法驗證發行者」） | 從網路下載的檔案都會這樣。按「其他資訊 → 仍要執行」或「執行」；或解壓縮前先在 zip 檔按右鍵 →「內容」→ 勾「解除封鎖」 |
| 找不到 `claude`／`codex`／`agy` | 關掉視窗重開，再執行一次 `install.cmd`（或 `bash install.sh`） |
| Claude：login reached its time limit | `claude auth login` |
| ChatGPT：model is not supported with a ChatGPT account | 舊模型已退役，把 `model` 改成 `gpt-6.1-sol` 或 `gpt-6-luna` |
| Gemini：unknown model／invalid model selection | 模型被下架或名稱不對。重新啟動程式通常會自動修正；沒修好的話用 `agy models` 查正確名稱，改 `config.json` 裡 Gemini 的 `model` 和 `deep_model` |
| Gemini：回覆是空的／沒有輸出 | `agy update` 更新；原始輸出會存在 `.runtime/raw_gemini.txt` 方便排查 |
| `--check` 說找不到參數 | 更新 CLI，或把那位的 `lean` 改成 `false` |
| 埠號被占用 | `python roundtable.py --port 8766` |
| 想用手機看 | `host` 改 `"0.0.0.0"`，用電腦的區網 IP 開（同網段的人也能操作，請注意） |

## 安全設計

- 預設只綁 `127.0.0.1`；網頁操作需要啟動時隨機產生的 token，並檢查 Host header，防止其他網站在背景觸發對談（CSRF / DNS rebinding）。
- CLI 都在空的 `.runtime/sandbox` 資料夾執行：Claude 預設關閉所有工具、Codex 唯讀沙箱、agy 加上 `--sandbox`。
- 開啟上網時，網路內容可能夾帶提示注入；工具權限只開放搜尋與讀網頁。
- API key（若使用）只放在你自己的 `.env`，已列在 `.gitignore`，程式只會送到對應的官方 API。

## 注意事項

- 本工具只在你的電腦上啟動各家**官方 CLI**，不讀取或轉用任何登入憑證。使用時請遵守各服務的使用條款與用量規範。
- 各家的額度計算方式、模型名稱與 CLI 參數會變動；`--check` 會檢查目前安裝的 CLI 是否支援所需參數。

---

## English

**AI Roundtable** lets Claude, Gemini and ChatGPT take turns discussing a topic while you watch in your browser, chime in as the moderator, or stop at any time.

- Uses the official CLIs you are already signed in to — **Claude Code** (`claude`), **Antigravity CLI** (`agy`, Gemini) and **Codex CLI** (`codex`, ChatGPT) — so it runs on your existing subscriptions, no API keys required.
- Built-in **daily and per-session limits** (calls and tokens) so a long debate never drains your quota.
- Lean prompts: replaces the CLIs' long agent system prompts, disables unneeded tools, sends only the topic plus the last few messages, and caps reply length.
- Optional **web search** and **deep thinking** toggles.
- **Ask together**: ask a question; one AI answers, the others fact-check, correct and add to it, then the first AI writes the final answer. Follow-up questions run another round. Reply length is selectable (no limit by default).
- **Work planning mode**: discuss how to get a piece of work done. One AI drafts a plan (goals, steps, timeline, budget, risks), the others take turns rewriting it into a better full version (or, optionally, only list issues), with optional web fact-checking; the planner then merges the best ideas into a final version with a change log. No roundtable limits in this mode; export the final plan as a standalone page.
- Single Python file, standard library only (Python 3.9+). Local only (`127.0.0.1`), random per-run token and Host-header check on every action.

Quick start:

1. Download: **Code → Download ZIP** on GitHub (or `git clone https://github.com/lcat2000/ai-roundtable.git`) and unzip it somewhere permanent.
2. Run the installer — **Windows**: double-click `install.cmd`; **macOS / Linux**: `bash install.sh`. It checks Python, installs any missing CLI from the vendors' official install scripts, walks you through signing in, runs `--check`, and creates a desktop shortcut. It asks before every step and needs no admin rights.
3. Start it: double-click the shortcut / `start.cmd`, or `./start.sh` (opens http://127.0.0.1:8765). Try `--demo` first to see the UI without spending any quota.

Manual install:

```bash
curl -fsSL https://claude.ai/install.sh | bash                 # Windows: irm https://claude.ai/install.ps1 | iex
curl -fsSL https://chatgpt.com/codex/install.sh | sh           # Windows: irm https://chatgpt.com/codex/install.ps1 | iex
curl -fsSL https://antigravity.google/cli/install.sh | bash    # Windows: irm https://antigravity.google/cli/install.ps1 | iex
claude auth login; codex login; agy      # sign in once each (in agy, type /quit when done)
python roundtable.py --check --live
python roundtable.py
```

Missing one of the three accounts? `python roundtable.py --disable Gemini` (and `--enable` to bring it back).

The UI and prompts are in Traditional Chinese by default; set `"language"` in `config.json` (e.g. `"English"`) to change the discussion language.

## License

[MIT](LICENSE) © 2026 Kai Chang (Morris)
