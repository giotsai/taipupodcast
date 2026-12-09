def _generate_content_with_retry(client, prompt):
    for retry_index in range(4):
        try:
            return client.models.generate_content(model=MODEL, contents=prompt)
        except Exception as exc:
            error_text = f"{type(exc).__name__} {exc}".lower()
            retryable = any(marker in error_text for marker in ("503", "unavailable", "high demand", "429", "resource_exhausted", "deadline"))
            if not retryable or retry_index == 3:
                raise
            time.sleep(min(2 ** retry_index, 8))


"""隨選大埔腔客語 Podcast 生成器。"""
import base64
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

import requests
import streamlit as st
from dotenv import load_dotenv
from google import genai
from pydub import AudioSegment

load_dotenv()

MODEL = "gemini-3.5-flash-lite"
GOHAKKA_API_BASE = "https://api.gohakka.org/v3/pro"


def _response_error(response: requests.Response) -> RuntimeError:
    detail = response.text[:400].strip()
    diagnostic = ""
    if response.status_code == 401:
        sent_auth = response.request.headers.get("Authorization", "") if response.request else ""
        scheme, _, credential = sent_auth.partition(" ")
        redirect_chain = "->".join(str(item.status_code) for item in response.history) or "none"
        diagnostic = f" [Authorization={'present' if credential.strip() else 'missing'}, scheme={scheme or 'missing'}, redirects={redirect_chain}, final_url={response.url}]"
    return RuntimeError(f"Gohakka API 回應 {response.status_code}" + (f"：{detail}" if detail else "") + diagnostic)


def translate_to_dapu_hakka(zh_text: str) -> str:
    """將一句華語翻譯為大埔腔客語。"""
    token = (os.getenv("GOHAKKA_API_TOKEN") or "").strip().strip("\"'").removeprefix("Authorization:").strip().removeprefix("Bearer ").rstrip(chr(92)).strip()
    if not token:
        raise RuntimeError("尚未設定 GOHAKKA_API_TOKEN。")

    endpoint = f"{GOHAKKA_API_BASE}/text/translations"
    headers = {"Authorization": f"Bearer {token}"}
    fields = {"text": zh_text, "dialectCode": "dapu", "targetCode": "hak", "engine": "model"}
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            # 官方規格要求 multipart/form-data；None filename 代表一般文字欄位。
            response = requests.post(endpoint, headers=headers, files={key: (None, value) for key, value in fields.items()}, timeout=45)
            if response.ok:
                data = response.json()
                if not data.get("success"):
                    detail = (data.get("error") or {}).get("message", "翻譯服務回報失敗")
                    raise RuntimeError(str(detail))
                result = (data.get("data") or {}).get("hak")
                if isinstance(result, list):
                    result = result[0] if result else None
                if isinstance(result, str) and result.strip():
                    return result.strip()
                raise RuntimeError("翻譯 API 沒有回傳可用的客語文字。")
            error = _response_error(response)
            if response.status_code < 500 and response.status_code != 429:
                raise error
            last_error = error
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            last_error = exc
            if isinstance(exc, RuntimeError) and "回應 4" in str(exc):
                raise
        if attempt < 2:
            time.sleep(1 + attempt)
    raise RuntimeError(f"客語翻譯失敗（已重試 3 次）：{last_error}")


def synthesize_hakka_speech(hakka_text: str, speaker: str, output_path: str) -> str:
    """合成一句客語語音並寫入 output_path；可按 A/B 選用設定的參考聲線。"""
    token = (os.getenv("GOHAKKA_API_TOKEN") or "").strip().strip("\"'").removeprefix("Authorization:").strip().removeprefix("Bearer ").rstrip(chr(92)).strip()
    if not token:
        raise RuntimeError("尚未設定 GOHAKKA_API_TOKEN。")
    endpoint = f"{GOHAKKA_API_BASE}/audio/speech"
    headers = {"Authorization": f"Bearer {token}"}
    fields = {"text": hakka_text, "dialectCode": "dapu", "sourceCode": "hak"}
    # API 沒有 voice 欄位；refId 是文件提供的可選參考聲線識別碼。
    ref_id = os.getenv(f"GOHAKKA_SPEAKER_{speaker}_REF_ID")
    if ref_id:
        fields["refId"] = ref_id
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            response = requests.post(endpoint, headers=headers, files={key: (None, value) for key, value in fields.items()}, timeout=60)
            if response.ok:
                data = response.json()
                if not data.get("success"):
                    detail = (data.get("error") or {}).get("message", "語音服務回報失敗")
                    raise RuntimeError(str(detail))
                encoded = (data.get("data") or {}).get("audioBase64")
                if not encoded:
                    raise RuntimeError("TTS API 沒有回傳 audioBase64 音訊資料。")
                audio_bytes = base64.b64decode(encoded, validate=True)
                if not audio_bytes:
                    raise RuntimeError("TTS API 回傳空白音訊。")
                Path(output_path).write_bytes(audio_bytes)
                return output_path
            error = _response_error(response)
            if response.status_code < 500 and response.status_code != 429:
                raise error
            last_error = error
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            last_error = exc
            if isinstance(exc, RuntimeError) and "回應 4" in str(exc):
                raise
        if attempt < 2:
            time.sleep(1 + attempt)
    raise RuntimeError(f"語音合成失敗（已重試 3 次）：{last_error}")


def generate_script(topic: str, line_count: int, _attempt: int = 0) -> list[dict[str, str]]:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("尚未設定 GEMINI_API_KEY。")
    client = genai.Client(api_key=api_key)
    prompt = f"""你是 Podcast 編劇。請以「{topic}」為主題寫雙人主持人 A 與來賓 B 的華語對談，共 {line_count} 句，兩人輪流發言。每句 15～25 個中文字以內，輸出前逐句計字並確認合格；目標 20～23 字，極度口語、用短句，嚴禁成語、文言文、艱澀詞彙。只輸出純 JSON 陣列，不要 Markdown 或說明，格式為：
[{{"speaker":"A","zh":"台詞"}},{{"speaker":"B","zh":"台詞"}}]"""
    response = _generate_content_with_retry(client, prompt)
    raw = (response.text or "").strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        script: Any = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Gemini 回傳格式不是有效 JSON，請再試一次。") from exc
    if not isinstance(script, list) or not script:
        raise RuntimeError("Gemini 沒有回傳有效對談內容。")
    if len(script) != line_count:
        raise RuntimeError(f"Gemini 回傳 {len(script)} 句，未達要求的 {line_count} 句；請重新生成。")
    clean = []
    for item in script:
        if not isinstance(item, dict) or item.get("speaker") not in ("A", "B") or not isinstance(item.get("zh"), str) or not item["zh"].strip():
            raise RuntimeError("Gemini 回傳的台詞格式不完整，請再試一次。")
        zh = item["zh"].strip()
        text_chars = len(re.sub(r"[\s，。！？、；：,.!?;:'\"「」『』（）()\-]", "", zh))
        if not 15 <= text_chars <= 25 and _attempt >= 2:
            raise RuntimeError(f"有台詞長度為 {text_chars} 字，不在 15～25 字範圍內；請重新生成。")
        clean.append({"speaker": item["speaker"], "zh": zh})
    return generate_script(topic, line_count, _attempt + 1) if _attempt < 2 and any(not 15 <= len(re.sub(r"[\s，。！？、；：,.!?;:'\"「」『』（）()\-]", "", line["zh"])) <= 25 for line in clean) else clean


def create_podcast(topic: str, line_count: int) -> tuple[list[dict[str, str]], bytes]:
    script = generate_script(topic, line_count)
    progress = st.progress(0, text="正在準備生成流程…")
    with tempfile.TemporaryDirectory(prefix="dapu_podcast_") as temp_dir:
        segments: list[AudioSegment] = []
        total = len(script)
        for index, line in enumerate(script):
            label = f"第 {index + 1}/{total} 句（{line['speaker']}）"
            try:
                with st.status(f"{label}：翻譯為大埔腔客語", expanded=False) as status:
                    line["hak"] = translate_to_dapu_hakka(line["zh"])
                    status.update(label=f"{label}：合成語音", state="running")
                    clip_path = str(Path(temp_dir) / f"line_{index:03}.mp3")
                    synthesize_hakka_speech(line["hak"], line["speaker"], clip_path)
                    segments.append(AudioSegment.from_file(clip_path))
                    status.update(label=f"{label}：完成", state="complete")
            except Exception as exc:
                raise RuntimeError(f"{label}處理失敗：{exc}") from exc
            progress.progress((index + 1) / total * 0.9, text=f"已完成 {index + 1}/{total} 句")
        if not segments:
            raise RuntimeError("沒有可合併的語音片段。")
        with st.status("階段四：合併語音並匯出 MP3", expanded=False) as status:
            combined = AudioSegment.empty()
            silence = AudioSegment.silent(duration=400)
            for i, segment in enumerate(segments):
                if i:
                    combined += silence
                combined += segment
            output = Path(temp_dir) / "dapu_podcast.mp3"
            combined.export(output, format="mp3")
            audio_bytes = output.read_bytes()
            status.update(label="階段四：MP3 匯出完成", state="complete")
    progress.progress(1.0, text="Podcast 已完成")
    return script, audio_bytes


st.set_page_config(page_title="隨選大埔腔客語 Podcast", page_icon="🎙️", layout="centered")
st.title("隨選大埔腔客語 Podcast 🎙️")
st.write("輸入主題，生成華語對談、大埔腔客語翻譯與雙人語音。")

missing = [name for name in ("GEMINI_API_KEY", "GOHAKKA_API_TOKEN") if not os.getenv(name)]
if missing:
    st.info("服務尚未完成設定。請在本機 `.env` 或 Render Environment 設定：" + "、".join(missing))

with st.form("podcast_form"):
    topic = st.text_input("Podcast 主題", value="台中東勢的客家美食", max_chars=120)
    length_label = st.radio("集數長度", ["短篇（約 6 句對話）", "中篇（約 12 句對話）"], horizontal=True)
    submitted = st.form_submit_button("生成 Podcast", type="primary", use_container_width=True)

if submitted:
    if missing:
        st.error("請先完成上方環境變數設定，再開始生成。")
    elif not topic.strip():
        st.warning("請先輸入 Podcast 主題。")
    else:
        try:
            count = 6 if length_label.startswith("短篇") else 12
            with st.status("正在生成 Podcast…", expanded=True) as overall:
                st.write("階段一：生成口語華語腳本")
                script, mp3_bytes = create_podcast(topic.strip(), count)
                overall.update(label="Podcast 生成完成", state="complete", expanded=False)
            st.subheader("華語／大埔腔客語雙語逐字稿")
            for i, line in enumerate(script, 1):
                with st.container(border=True):
                    st.markdown(f"**{i}. {line['speaker']}｜華語**　{line['zh']}")
                    st.markdown(f"**大埔腔客語**　{line['hak']}")
            st.subheader("完整節目")
            st.audio(mp3_bytes, format="audio/mp3")
            st.download_button("下載完整 MP3", data=mp3_bytes, file_name="dapu_hakka_podcast.mp3", mime="audio/mpeg", use_container_width=True)
        except Exception as exc:
            st.error(f"生成未完成：{exc}")
