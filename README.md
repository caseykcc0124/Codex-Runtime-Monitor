# Codex Runtime Monitor

Windows 本機的 Codex CLI Runtime Observability 工具。

> 專案狀態：初始開發規格，尚未實作。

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
