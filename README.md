# Codex Runtime Monitor

Windows 本機的 Codex CLI Runtime Observability 工具。

> 專案狀態：v0.2：支援 CLI 與 Web 模式。以下保留原始規格；實際能力與限制以末尾的使用方式及實作狀態為準。

## 目標

即時辨識 Codex CLI 的耗時究竟來自 API 等待、模型推理、CPU 運算、本機指令、外部工具、上下文壓縮、子代理協作，或其他阻塞。透過可觀測事件與本機資源統計，降低對 CLI Working 狀態的猜測。

## 開發需求

使用 Python 作為主要開發語言，透過 OpenTelemetry、Codex Session JSONL、Runtime Log 及 psutil 程序監控取得資訊。

1. 支援監控已經正在執行的 Codex CLI Session，不強制重新啟動。
2. 即時追蹤 Codex 及其子程序的 CPU、RAM、Disk I/O。
3. 監控 API Request、模型串流事件、Token Usage、Reasoning Token。
4. 追蹤 Shell Command、MCP Tool、Subagent 的執行狀態及耗時。
5. 區分 API Waiting、Local Execution、Tool Waiting、Context Compaction、Agent Coordination、Blocked、Unknown 等狀態。
6. 建立 localhost Web Dashboard，每秒更新監控資訊。
7. 提供執行時間分布、Timeline、Token 消耗趨勢、工具呼叫次數及各 Session 統計。
8. 支援多個 Codex Session 同時監控。
9. 記錄重複測試、重複工具呼叫、API Retry 及長時間無進度事件。
10. 所有監控資訊僅保存在本機，不傳送至外部服務。
11. 監控本身不得呼叫 LLM API，不消耗額外 Token。
12. 優先使用 Codex 官方事件及遙測介面，確認目前安裝版本支援的功能。無法直接量測的數據必須標示為推估或未知，不可偽造。
13. 不修改 Codex 原始碼，不干擾既有 Agent 的執行。
14. 提供 `monitor.ps1` 作為一鍵啟動入口。

## 執行狀態

| 狀態 | 說明 |
|---|---|
| API Waiting / Inference | API 請求、模型串流及回應等待 |
| Local Execution | PowerShell、Python、編譯、測試等本機工作 |
| Tool Waiting | 等待 MCP 或外部工具 |
| Network Waiting | 可觀測的連線、重試或網路等待 |
| Context Compaction | 上下文壓縮 |
| Agent Coordination | 子代理或平行任務協作 |
| Idle / Blocked | 有證據支持的閒置、授權等待或資源阻塞 |
| Unknown | 目前事件不足，無法判定 |

## Dashboard 指標

- Session elapsed、目前活動、活動持續時間、最近事件與資料來源。
- Input / cached input / output / reasoning tokens（依實際可取得欄位呈現，避免重複計入）。
- Codex 程序樹 CPU、RAM、Disk I/O。
- API Time Ratio、Tool Time Ratio、Repeated Tool Calls。
- Timeline、API Retry、長時間未更新事件及多 Session 統計。
- 可比較模型、Reasoning Effort 和不同 Agent Workflow 的執行效率。

## 觀測方式與限制

- 已在執行的 Session：使用既有 Session JSONL、Runtime Log 與程序樹監控；無法回溯的資訊明確標示未知。
- 完整 OpenTelemetry：可能需要在啟動 Codex 之前設定本機 Collector。實作前確認已安裝版本的設定與事件 schema。
- API 等待時間包含可能的排隊、傳輸及推理時間，不得直接宣稱為伺服器純推理時間。CPU 使用率與網路流量只作輔助判斷，低 CPU 不代表模型正在推理。
- Token 使用量以實際上報事件為準；尚未上報的請求不得當作即時精確用量。
- 平行事件可能重疊，時間占比分母及重疊處理方式須明確定義。
- 優先讀取結構化事件，文字 Log 作為補充。監控介面預設只綁定 loopback；避免收集或輸出 API key、prompt、原始程式碼及其他敏感內容。Runtime Log、Session 資料及本機監控輸出不得提交至 Git。

## 基本驗收

- 不重啟 Codex 即可識別既有程序並顯示可取得的資訊。
- 能辨識已知本機測試指令的執行區間，並在有 API 事件時顯示 API 等待區間。
- 能以多 Session 方式運作，並對缺漏事件與未知狀態作出標示。
- Dashboard 約每秒更新，監控不呼叫模型 API。
- 提供最小可重現測試、Windows 啟動方式、版本相容性與限制文件。
- 未完成的功能不得以模擬數據冒充真實監控結果。

## 開發原則

先完成可運行的核心監控與 Dashboard，再擴充診斷功能。保留未來支援其他 Agent CLI 的 adapter 介面，但首版聚焦 Codex CLI。


## v0.1 使用方式

Windows PowerShell，Python 3.10 以上：

    git clone https://github.com/caseykcc0124/Codex-Runtime-Monitor.git
    cd Codex-Runtime-Monitor
    powershell -ExecutionPolicy Bypass -File .\monitor.ps1

開啟 http://127.0.0.1:8765 。已執行的 Codex 不用重啟。首次啟動建立 .venv 並安裝套件。若瀏覽器比服務先開啟，重新整理即可。Ctrl+C 停止監控。

指定不同 Codex Home 或 port：

    .\monitor.ps1 -CodexHome "C:\Users\yourname\.codex" -Port 8765 -Sessions 50

亦可直接執行：

    python -m pip install -r requirements.txt
    python monitor.py --port 8765
    python -m unittest discover -s tests -v

### 可選：啟用本機 OTLP

若需要實際 API 請求完成事件的耗時，而非只看 JSONL 推估，先啟動 Monitor，再依已安裝 Codex 版本的設定 schema，在 config.toml 合併以下設定（不要重複建立 [otel] 區塊）：

    [otel]
    log_user_prompt = false
    exporter = { otlp-http = { endpoint = "http://127.0.0.1:8765/v1/logs", protocol = "binary" } }

重新啟動 Codex 才會採用 exporter。不同版本可能使用不同 protocol 名稱或事件 schema，請先確認本機版本文件；Monitor 接受 OTLP HTTP protobuf 或 JSON logs，不接受 gRPC、metrics、traces。若目前已配置公司或其他 exporter，勿直接覆蓋，請依環境政策安排。請勿把 endpoint 改成外部地址。

即使 log_user_prompt=false，部分 Codex 版本仍可能把工具輸入及輸出送到本機 receiver。Monitor 只保留允許的事件名稱、時間、數字及 UUID，不存 raw payload，不寫入磁碟。不提供外部存取。若環境不允許接收這類內容，請保持 exporter 關閉。

參考 Codex 原始碼：https://github.com/openai/codex/tree/main/codex-rs/otel

### 實作狀態與限制

- Session JSONL 增量解析，預設最近 50 份 rollout；每 5 秒重新掃描，每輪約 1 秒更新。過大的單行跳過並顯示解析錯誤。歷史讀取尚未完成時顯示 backlog。
- 使用工具 begin/end、turn started/completed 及 token_count 事件。API Waiting 為回合內未觀測到工具活動時的推估；真正 API 時間以收到的 OTLP 完成事件為準，不是伺服器純推理時間。新版本 token_usage_record 的不同 schema 可能不包含可用累計欄位。
- 多工具同時執行時按 Blocked、Compaction、Local、Tool、Coordination 優先級分配互斥時間，避免重複計入。比例排除 Idle。未完成區段最多外推 120 秒，過舊狀態顯示 Unknown。回合可能仍然在執行，不能由過舊事件證明阻塞。
- CPU 百分比以單核心 100% 計，包含可讀取的子程序；RAM 為 RSS 加總，Disk I/O 為 OS 提供的讀寫計數差值。短暫子程序可能在取樣間隔中漏掉，權限不足時顯示 N/A 或不完整。Windows 的 I/O 計數可能包含非磁碟 I/O。
- 程序樹與 Session 分開呈現；只在 resume 指令含明確 UUID 時建立關聯，不猜測其他程序與 Session 的配對。Session 列表含歷史，不代表都還在執行。
- 工具呼叫次數按事件類型計算，不跨來源合計；重複呼叫用僅存在記憶體的命令／參數指紋計數，重複測試採常見測試命令比對。不是完整工作流去重分析。
- OTLP 保留最近 5,000 筆允許事件，Dashboard 顯示最近 500 筆內與選取 Session 相符或未分配的事件；Retry 指標為這個視窗內 attempt > 1 的事件數，不是完整 Session 重試總數。沒有 OTLP 時保持未知。
- Context compaction 完成標記可能重複，未有 begin 時不能重建耗時。Approval 事件及 Subagent 依可取得的舊版／新版相容事件辨識，未支援所有版本；Network Waiting 暫不獨立分類，避免誤判。
- Token 顯示累計快照及最近上報時間，cached input 與 reasoning 為子集合，不重複加總。首版尚未提供跨 Session Token 趨勢圖、持久化統計或自動 benchmark。
- 資料只在記憶體保留，關閉即清除監控快照；原始 Codex 日誌不修改。HTTP 僅綁定 loopback 並限制 Host/Origin，無外部資源或模型請求。
- 測試 fixture 為合成資料，僅用於單元測試；Dashboard 不含示範數據。GitHub Actions 提供 Windows / Linux、Python 3.10 / 3.12 的測試矩陣。仍需 Windows 上真實 Codex session 的端到端驗證。


## v0.2 CLI 模式（不需要瀏覽器）

在另一個 PowerShell 視窗，原本的 Codex 不用重啟：

    git pull
    .\monitor.ps1 -Cli

預設每秒更新，Ctrl+C 結束。CLI 預設不建立 HTTP server、不開啟瀏覽器；使用相同 Session JSONL / ProcessSampler。Windows Terminal 支援原地刷新；不支援 ANSI 或輸出被重新導向時採逐筆輸出。終端機空間不足時截斷畫面，可放大視窗或使用 -Stream。

    .\monitor.ps1 -Cli -Interval 2
    .\monitor.ps1 -Cli -Session 019abc
    .\monitor.ps1 -Cli -Once
    .\monitor.ps1 -Cli -Stream
    .\monitor.ps1 -Cli -Otel -Port 8765

-Session 接受唯一的 Session ID 前綴，未指定時優先顯示近期有開啟回合的 session。程序樹與 session 分開列出；不要把 PID 的 CPU 強制歸因給選取的 session。
-Once 僅取樣一次，第一次 CPU 差值通常不可用；-Stream 不清畫面，適合重新導向檔案，但請留意本機資訊保護。
-Otel 啟用僅限 loopback 的 OTLP logs receiver，沒有 Web Dashboard；請搭配前述 Codex OTLP 設定。已經有 Web monitor 使用同一 port 時請先停止它，或改用另一 port 並同步修改 Codex exporter。
不加 -Cli 仍為原本 Web 模式。

亦可直接執行：

    python monitor.py --cli
    python monitor.py --cli --otel
    python monitor.py --cli --once

CLI 新增終端格式化、session 選擇、OTLP 分組與空資料測試。實機 Windows Terminal / Codex 驗證尚待確認。
