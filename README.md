# 隨選大埔腔客語 Podcast 🎙️

以 Python、Streamlit、Gemini 與 Gohakka API 生成雙人對談、客語翻譯和 MP3 節目。

## 本機啟動

需要 Python 3.12 與 ffmpeg。專案以 `.python-version` 固定 Python 3.12，避免新版 Python 移除 `audioop` 後造成 `pydub` 無法載入。安裝 ffmpeg 後：

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

在 `.env` 填入 `GEMINI_API_KEY` 和 `GOHAKKA_API_TOKEN`，再執行：

```powershell
streamlit run app.py
```

Gohakka v3 使用[官方 API 文件](https://api.gohakka.org/v3/pro/docs)中的翻譯與 TTS 端點。TTS API 沒有獨立的男／女 voice 欄位；若帳戶有參考聲線 ID，可在 `.env` 設定 `GOHAKKA_SPEAKER_A_REF_ID` 與 `GOHAKKA_SPEAKER_B_REF_ID`。沒有參考 ID 時會使用服務預設聲線。

## 部署到 Render

1. 將專案推送到 GitHub。
2. 在 Render 選擇 **New + → Blueprint**，連結該 GitHub repository 並部署 `render.yaml`。
3. 在 Render 服務的 Environment 設定 `GEMINI_API_KEY` 與 `GOHAKKA_API_TOKEN`，儲存後重新部署。

Render 以 `$PORT` 啟動 Streamlit；生成的 MP3 會提供下載，單句暫存音檔在每次生成結束時清除。
