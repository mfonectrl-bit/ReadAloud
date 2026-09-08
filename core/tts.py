# -*- coding: utf-8 -*-
"""
core/tts.py — Gemini TTS (one-shot, KHÔNG dùng Gemini Live).

Vì sao KHÔNG dùng Gemini Live cho việc đọc tin:
Live API là hội thoại 2 chiều real-time qua WebSocket, thiết kế cho use-case
turn-taking (xem project "AI Voice Chat" — riêng việc ổn định hoá reconnect/
turn-taking cho Live API đã tốn rất nhiều công sức). Đọc tin chỉ cần TEXT ->
AUDIO 1 chiều, một request HTTP bình thường là đủ, đơn giản và ổn định hơn
nhiều. Đây là quyết định kiến trúc quan trọng nhất của app này — xem thêm
PROJECT_STATE.md.

API dùng: models/{model}:generateContent, responseModalities=["AUDIO"].
Doc: https://ai.google.dev/gemini-api/docs/speech-generation
Model hiện tại đang ở dạng PREVIEW (không SLA từ Google) — code có retry/xoay
key nhưng KHÔNG có gì bù đắp được nếu Google tự đổi format response; nếu gặp
lỗi liên tục, xem lại doc trước.

Output: PCM s16le mono, sample rate lấy theo config.TTS_SAMPLE_RATE (mặc
định 24000Hz theo tài liệu Google) — core/audio_convert.py sẽ resample lại
đúng 48kHz mà PyTgCalls cần trước khi phát vào voice chat.
"""
import asyncio
import base64
import functools
import itertools
from typing import Optional

import requests

from config import GEMINI_API_KEYS, TTS_MODEL, TTS_VOICE, TTS_MAX_CHARS_PER_CALL
from core.text_utils import chunk_text
from logger import get_logger

log = get_logger("tts")

_GENERATE_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# Style instruction chèn vào ĐẦU text trước khi gửi Gemini TTS — đã verify
# qua tài liệu chính thức Google (ai.google.dev/gemini-api/docs/speech-
# generation): TTS 1 chiều hỗ trợ điều khiển accent/tone/pace bằng ngôn ngữ
# tự nhiên qua prefix kiểu "Say cheerfully: <nội dung>", KHÔNG bị đọc thành
# tiếng (model hiểu đây là instruction, không phải nội dung cần đọc).
_ACCENT_INSTRUCTIONS = {
    "Northern": "Speak with a Northern Vietnamese accent (giọng miền Bắc chuẩn). ",
    "Southern": "Speak with a Southern Vietnamese accent (giọng miền Nam chuẩn). ",
}


def _apply_accent(text: str, accent: str) -> str:
    prefix = _ACCENT_INSTRUCTIONS.get(accent, "")
    return prefix + text if prefix else text


class TTSError(Exception):
    pass


class GeminiTTS:
    def __init__(self, api_keys: Optional[list] = None, model: str = "", voice: str = ""):
        self.api_keys = api_keys or GEMINI_API_KEYS
        if not self.api_keys:
            raise TTSError("Chưa cấu hình GEMINI_API_KEYS/GEMINI_API_KEY trong env.")
        self.model = model or TTS_MODEL
        self.voice = voice or TTS_VOICE
        self._key_cycle = itertools.cycle(self.api_keys)

    def _call_sync(self, text: str, voice: str) -> bytes:
        """Gọi generateContent 1 lần, trả về PCM bytes thô. Raise TTSError
        nếu TOÀN BỘ key đều fail."""
        last_err = None
        for _ in range(len(self.api_keys)):
            key = next(self._key_cycle)
            url = _GENERATE_URL.format(model=self.model)
            payload = {
                "contents": [{"parts": [{"text": text}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}
                    },
                },
            }
            try:
                resp = requests.post(
                    url, params={"key": key}, json=payload, timeout=60,
                )
            except requests.RequestException as e:
                last_err = e
                log.warning(f"[TTS] Request lỗi (key ...{key[-4:]}): {e}")
                continue
            if resp.status_code == 429:
                last_err = TTSError(f"429 rate-limited (key ...{key[-4:]})")
                log.warning(f"[TTS] Key ...{key[-4:]} bị rate-limit, thử key khác.")
                continue
            if resp.status_code >= 400:
                last_err = TTSError(f"HTTP {resp.status_code}: {resp.text[:300]}")
                log.warning(f"[TTS] Lỗi HTTP (key ...{key[-4:]}): {last_err}")
                continue
            try:
                data = resp.json()
                b64_audio = (
                    data["candidates"][0]["content"]["parts"][0]
                        ["inlineData"]["data"]
                )
                return base64.b64decode(b64_audio)
            except (KeyError, IndexError, ValueError) as e:
                last_err = TTSError(f"Response không đúng format mong đợi: {e} | raw={str(data)[:300]}")
                log.error(f"[TTS] {last_err}")
                continue
        raise TTSError(f"Tất cả {len(self.api_keys)} key đều fail. Lỗi cuối: {last_err}")

    async def synthesize(self, text: str, voice: str = "", accent: str = "") -> bytes:
        """Chuyển text -> PCM bytes. Tự chia đoạn nếu text dài hơn
        TTS_MAX_CHARS_PER_CALL, nối các đoạn PCM lại (cùng sample rate/mono
        nên nối trực tiếp bằng cách cộng bytes là hợp lệ, không cần
        transcode giữa các đoạn).

        accent (tuỳ chọn): "Northern"/"Southern"/"" — chèn style instruction
        vào ĐẦU MỖI chunk (mỗi lần gọi generateContent là 1 request độc lập,
        không có context/session giữa các đoạn, nên phải lặp lại instruction
        ở từng đoạn để giữ accent nhất quán xuyên suốt cả bài dài)."""
        chunks = chunk_text(text, TTS_MAX_CHARS_PER_CALL)
        if not chunks:
            return b""
        loop = asyncio.get_running_loop()
        pcm_parts = []
        for i, chunk in enumerate(chunks):
            chunk_with_accent = _apply_accent(chunk, accent)
            fn = functools.partial(self._call_sync, chunk_with_accent, voice or self.voice)
            pcm = await loop.run_in_executor(None, fn)
            pcm_parts.append(pcm)
            log.info(f"[TTS] Đoạn {i + 1}/{len(chunks)} xong ({len(pcm)} bytes PCM).")
        return b"".join(pcm_parts)
