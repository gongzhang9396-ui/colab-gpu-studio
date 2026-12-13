# Colab GPU Studio

[简体中文](../README.md) · **繁體中文** · [English](README.en.md) · [日本語](README.ja.md) · [한국어](README.ko.md)

[![AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-2563eb)](../LICENSE)

在 Windows 桌面上管理 Google Colab GPU 工作階段。依偏好排序申請 GPU，用 `nvidia-smi` 確認實際型號與顯示記憶體，再透過固定的本機 API 位址連接開發工具。

**拿到哪張卡？每小時消耗多少運算單位（CU）？目前載入哪個模型？** 儀表板上方顯示所有帳號的合計，下方則依機器列出模型、量化、上下文長度與生成速度。

![儀表板上的 G4 工作階段、模型、上下文和顯示記憶體用量](dashboard.png)

*操作介面採簡體中文，以下保留畫面上的按鈕原文。截圖中的帳號、餘額、費率與執行數據皆為模擬值。部署頁另列過往測速結果，僅供參考。*

## 依優先順序申請 GPU

左側勾選可接受的卡型，把首選排在最前面。右側可設定重試間隔與無人確認時的自動釋放時間。卡型供應、費率與可使用時間由 Colab 決定。

![左側排列 GPU 優先順序，右側設定重試與自動釋放](gacha.png)

## 第一次執行

適用於 Windows 10 / 11。請先安裝 [Git](https://git-scm.com/downloads/win) · [uv](https://docs.astral.sh/uv/getting-started/installation/) · [Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)

在 PowerShell 執行以下指令。若使用 **Download ZIP**，請解壓縮後在專案資料夾開啟 PowerShell，略過前兩行。

```powershell
git clone https://github.com/gongzhang9396-ui/colab-gpu-studio.git
Set-Location -LiteralPath .\colab-gpu-studio
uv tool install google-colab-cli==0.8.1
uv sync --locked --python 3.13
.\启动_桌面应用.bat
```

- 已安裝 [google-colab-cli](https://pypi.org/project/google-colab-cli/0.8.1/) 可略過工具安裝。若找不到 `colab.exe`，請執行 `uv tool update-shell` 並重新開啟終端機，或在「多账号与设置」指定路徑。
- 雙擊 `启动_桌面应用.bat` 或 `启动_Colab_GPU_Studio.vbs` 開啟桌面版。使用 `启动_纯网页模式.bat` 可在本機瀏覽器操作。
- 選用代理池才需要 [Resin v1.4.1](https://github.com/Resinat/Resin/releases/tag/v1.4.1)。下載 `resin-windows-amd64.zip`，將解壓縮後的執行檔放到 `bin\resin.exe`。預設的系統網路模式無須安裝。

## 從申請到釋放

1. 在「多账号与设置」登入並授權。確認各帳號的 CU 餘額、費率及最後更新時間，總覽上方顯示所有帳號的合計。
2. 在「智能抽卡 / 蹲卡」選擇「不自动部署」，按「立即单抽一轮」先試一輪。定時重試可搭配音效、系統匣或 Webhook 通知。
3. 在「会话与保活」確認 GPU、顯示記憶體及服務狀態。A100 可能是 40 GB 或 80 GB。偵測失敗時先重新整理，避免重複申請。
4. 在「一键云端部署」選擇目標並檢查預覽。開始部署會取代現有推論服務。完成後核對模型、上下文及並行數，再發出簡短的測試請求。
5. **先儲存雲端檔案，再按「释放」**。重新整理帳號，確認執行個體數及扣費速率。關閉視窗預設會縮到系統匣，完全退出程式也不會自動釋放雲端 GPU。

> **計費提醒**　啟用抽中後自動部署，會關閉無人確認時的自動釋放倒數。部署失敗或 GPU 閒置仍可能扣費。保持連線與倒數都需要本機程式持續執行，工作階段仍可能中斷。

## 連接開發工具

從「本地固定网关」複製 Base URL、首次啟動時產生的 API Key 與模型 ID，貼到 zcode、Cline、Cursor 或 OpenCode 等相容工具。閘道支援 SSE 串流、多個上游與通道位址更新。

| 用途 | 預設位址 |
| --- | --- |
| Studio 管理介面 | `http://127.0.0.1:18765` |
| OpenAI 相容 Base URL | `http://127.0.0.1:8888/v1` |
| Anthropic Messages 完整路徑 | `http://127.0.0.1:8888/v1/messages` |

若用戶端會自動加上 `/v1/messages`，請填 `http://127.0.0.1:8888`。閘道在線但請求失敗時，請分別檢查模型與通道。

## 選擇 Qwen4 部署方案

左側顯示上次偵測到的機器設定，右側預覽部署方案。點選方案會更新預覽，按下「一键开始部署」才會取代現有服務。

![比較三種推論引擎並預覽量化、上下文長度與 KV 快取設定](deploy.png)

| 用途 | 引擎與權重 | 預設值 |
| --- | --- | --- |
| G4 單人開發 | [Basalt](https://github.com/jesdga95/basalt/releases/tag/v0.7.3) · [SC117 NVFP4](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-Basalt) | DFlash2、256K、單路，另需下載約 34.4 GB |
| 長上下文 | [Strata](https://github.com/Niko1221/Strata) · [SC117 GGUF](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF) | 80 / 96 GB 採 Q6，40 GB 採 Q4，皆為 1M。24 GB 採 IQ3_XXS、128K，關閉視覺 |
| 多工並行 | [llama.cpp](https://github.com/ggml-org/llama.cpp) · SC117 GGUF | Q8、共用 512K 上下文，80 GB 為 2 路，96 GB 為 4 路 |

Qwen4 預設使用 SC117 社群修改版，部分方案可選官方權重。96 GB 機型的 Strata 預設讓 KV 快取常駐顯示記憶體。若資源不足，請檢查啟動紀錄是否調降設定。閘道測速包含等待時間與推理 token，可能和引擎解碼速度不同。

另支援自訂 GGUF、ComfyUI、Whisper + FFmpeg + JupyterLab 與 Bash 指令稿。儲存庫不包含模型權重，部署前請確認下載來源、磁碟空間與授權條款。

## 資料與使用注意事項

- 遵守 [Colab 使用規範](https://research.google.com/colaboratory/faq.html)，僅操作有權使用的帳號及資源。請勿透過多帳號規避配額，並確認方案對遠端存取、網頁介面及背景工作的限制。
- 管理介面可執行雲端指令。請勿將管理埠、閘道及代理管理頁面直接公開。部分方案會建立暫時的公開通道，請保護位址和金鑰。
- OAuth 憑證由系統認證管理員保存。`data/` 可能包含帳號設定、工作階段、金鑰、訂閱及記錄檔。分享前請遮蔽敏感資料、電子郵件及 Webhook。執行期間請避免在其他終端機切換 Colab CLI 帳號。

## 參與貢獻

歡迎在 [Issues](https://github.com/gongzhang9396-ui/colab-gpu-studio/issues) 回報問題或提交 Pull Request。請附重現步驟、預期與實際結果，以及已移除敏感資訊的記錄。部署問題請註明 GPU、顯示記憶體、引擎及方案。介面截圖請使用範例資料。

在專案資料夾執行 `uv run --locked python -m unittest discover -s tests -v`。部分測試需要 Node.js 和 Bash。

## 授權與免責聲明

Copyright © 2026 gongzhang9396-ui

本專案採用 [GNU AGPL 第 3 版](../LICENSE)（`AGPL-3.0-only`），允許商用。散布修改版須依同一授權條款提供對應原始碼。若修改後的程式支援透過網路遠端互動，須在明顯位置提供遠端使用者免費取得該版本對應原始碼的方式。第三方工具和模型各自適用原有授權。

本專案與 Google 無隸屬關係，按現狀提供，不作任何保證。請自行確認帳號權限、用量及費用，並備份重要資料。

## 致謝

特別感謝 [LINUX DO](https://linux.do/) 社群的佬友們分享實測與排錯經驗。希望這個小工具也能讓下一位佬友少花幾個小時摸索。

感謝以下專案及其他上游開發者的貢獻。

Google Colab · google-colab-cli · Qwen · SC117 · Strata · Basalt · llama.cpp · Resin
