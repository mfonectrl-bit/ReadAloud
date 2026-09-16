# -*- coding: utf-8 -*-
"""
core/tts.py — Gemini TTS qua GeminiPool (round-robin model + key).

[v0.8.0] Thay đổi thiết kế: TRƯỚC đây chỉ có đúng 1 model REST (TTS_MODEL)
+ 1 model Live (TTS_LIVE_MODEL) cố định qua env, gọi REST trước rồi mới
fallback Live nếu fail — KHÔNG round-robin model thật, chỉ round-robin KEY
(_KeyPool cũ). Chuyển sang dùng core/gemini_pool.py để round-robin CẢ model
LẪN key, có rate-limit tracking riêng từng cặp (model, key).

[v0.9.0] core/gemini_pool.py đã bỏ hẳn "weighted cycle" (mix cả 4 model
theo trọng số, gây bug thứ tự Live-trước-REST — xem CHANGELOG), thay bằng
priority sweep tuần tự đúng yêu cầu: 2 model REST thử hết key trước, hết
mới rơi xuống 2 model Live. `synthesize()` ở dưới không đổi cách gọi
`pick_slot()`/`record_failure()` — chỉ bản thân pool đổi thứ tự trả về.

Luồng synthesize():
  1. Xin 1 slot (model, key) từ GeminiPool (chờ tối đa 5s nếu chưa có slot
     rảnh — xem GeminiPool.wait_and_pick()).
  2. Gọi đúng slot đó — Live API nếu model thuộc LIVE_TTS_MODELS, REST
     generateContent nếu không.
  3. Fail → record_failure() lên pool (rate-limit sẽ block cả model đó
     trên key vừa dùng), rồi xin slot KHÁC ngay (không chờ thêm 5s nữa —
     chỉ chờ 5s cho LẦN ĐẦU tìm slot, các lần thử lại sau đó lấy ngay slot
     đang rảnh nếu có).
  4. Nếu pool cạn slot (không model/key nào dùng được) → fallback cuối
     cùng: gTTS (Google Translate TTS, free, không cần API key) — giọng
     đọc khác hẳn giọng Gemini (Kore...) nhưng còn hơn im lặng.

Output: luôn trả PCM s16le mono theo config.TTS_SAMPLE_RATE (kể cả nhánh
gTTS — tự decode MP3→PCM bằng ffmpeg để khớp interface cũ) — core/
audio_convert.py sẽ resample lại đúng 48kHz PyTgCalls cần.
"""
import asyncio
import base64
import functools
from typing import Optional

import requests
from google import genai
from google.genai import types as genai_types

from config import GEMINI_API_KEYS, TTS_VOICE, TTS_SAMPLE_RATE
from core.gemini_pool import get_gemini_pool, LIVE_TTS_MODELS, TTS_QUOTA
from logger import get_logger

log = get_logger("tts")

# [v0.8.1] Timeout riêng cho MỖI lần thử 1 slot (model, key) — bug v0.8.0:
# _call_live() không có timeout nào cả, _call_rest() có timeout=60s BẰNG
# ĐÚNG outer timeout cũ ở news_engine.py/news_digest.py → 1 slot treo
# (network chậm/key có vấn đề) chiếm trọn budget, synthesize() không bao
# giờ kịp cycle sang slot khác.
#
# [v0.9.0] 20s → 8s. Bro chỉ ra đúng: 429/lỗi HTTP thật trả về gần như NGAY
# LẬP TỨC (dưới 1-2s) — SLOT_TIMEOUT không có tác dụng "chống 429" (429 tự
# fail nhanh, không cần timeout mới bắt được), nó CHỈ có tác dụng chặn
# trường hợp treo mạng/Live không trả turn_complete. Để 20s quá lớn cho
# việc đó — với hàng chục/hàng trăm key cần quét qua khi 1 model bị lỗi
# hàng loạt, mỗi lần treo tốn 20s làm budget cạn sau vài slot, không bao
# giờ quét hết nổi 1 model 76 key. 8s vẫn đủ rộng rãi cho 1 call REST/Live
# bình thường (thực tế ~1-3s) nhưng cắt treo nhanh hơn nhiều để còn thời
# gian thử các key/model khác.
SLOT_TIMEOUT = 8.0

# [v0.9.0] Ngân sách thời gian NỘI BỘ cho toàn bộ vòng lặp quét GeminiPool
# (tất cả các slot, mọi model/key) — tách riêng khỏi outer timeout ở
# news_engine.py/news_digest.py. Lý do cần cái này: nếu vòng lặp cứ chạy
# tới khi outer timeout (asyncio.wait_for ở caller) huỷ NGANG synthesize(),
# thì fallback gTTS bên trong hàm này (dưới) KHÔNG BAO GIỜ kịp chạy — toàn
# bộ coroutine (kể cả nhánh gTTS) bị cancel cùng lúc. Đặt trần nội bộ thấp
# hơn outer timeout một khoảng an toàn để LUÔN dừng vòng Gemini đúng lúc,
# nhường thời gian còn lại cho gTTS + decode ffmpeg chạy trọn vẹn trước khi
# outer timeout kịp bắn.
GEMINI_POOL_BUDGET = 65.0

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

# gTTS chỉ nhận mã ngôn ngữ, không có khái niệm "giọng"/accent riêng biệt
# như Gemini — dùng chung 1 mã "vi" cho cả 2 accent Bắc/Nam.
_GTTS_LANG = "vi"

_READ_PROMPT_TEMPLATE = (
    "Read the following text aloud exactly, word for word. "
    "Do not summarize, do not comment, do not ask questions, "
    "do not add any extra words. Only speak the text:\n\n{text}"
)

_LIVE_SYSTEM_INSTRUCTION = (
    "You are a pure text-to-speech engine. "
    "Read the given text aloud exactly, word for word. "
    "Never summarize, paraphrase, ask questions, or add commentary. "
    "Skip version tags like GM3.1: GM2.5: GM3.5: — do not read them. "
    "If you see a URL or link, say only: Xem link ở bản tin."
)


def _apply_accent(text: str, accent: str) -> str:
    prefix = _ACCENT_INSTRUCTIONS.get(accent, "")
    return prefix + text if prefix else text


class TTSError(Exception):
    pass


def _is_rate_limit_error(err_str: str) -> bool:
    low = err_str.lower()
    return "429" in err_str or "rate" in low or "quota" in low or "resource_exhausted" in low


class GeminiTTS:
    def __init__(self, api_keys: Optional[list] = None, voice: str = ""):
        self.api_keys = api_keys or GEMINI_API_KEYS
        if not self.api_keys:
            raise TTSError("Chưa cấu hình GEMINI_API_KEYS/GEMINI_API_KEY trong env.")
        self.voice = voice or TTS_VOICE
        self._pool = get_gemini_pool(self.api_keys)

    # ── Single-attempt call helpers (đúng 1 model + 1 key, không tự retry) ──

    def _call_rest_sync(self, text: str, voice: str, model: str, key: str) -> bytes:
        """1 lần gọi REST generateContent, đúng 1 key/model. Raise TTSError
        khi fail — KHÔNG tự xoay key/model ở đây, việc đó do synthesize()
        + GeminiPool đảm nhiệm."""
        url = _GENERATE_URL.format(model=model)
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
            resp = requests.post(url, params={"key": key}, json=payload, timeout=60)
        except requests.RequestException as e:
            raise TTSError(f"Request lỗi: {e}") from e
        if resp.status_code == 429:
            raise TTSError(f"429 rate-limited: {resp.text[:300]}")
        if resp.status_code >= 400:
            raise TTSError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        try:
            data = resp.json()
            b64_audio = data["candidates"][0]["content"]["parts"][0]["inlineData"]["data"]
            return base64.b64decode(b64_audio)
        except (KeyError, IndexError, ValueError) as e:
            raise TTSError(f"Response không đúng format mong đợi: {e} | raw={str(resp.text)[:300]}") from e

    async def _call_rest(self, text: str, voice: str, model: str, key: str) -> bytes:
        loop = asyncio.get_running_loop()
        fn = functools.partial(self._call_rest_sync, text, voice, model, key)
        return await loop.run_in_executor(None, fn)

    async def _call_live(self, text: str, voice: str, accent: str, model: str, key: str) -> bytes:
        """1 lần gọi Live API (WebSocket), đúng 1 key/model — mở kết nối
        riêng cho đoạn này (giống code cũ), KHÔNG tự xoay key/model."""
        text = _apply_accent(text, accent)
        read_prompt = _READ_PROMPT_TEMPLATE.format(text=text)
        client = genai.Client(api_key=key)
        live_config = genai_types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            speech_config=genai_types.SpeechConfig(
                voice_config=genai_types.VoiceConfig(
                    prebuilt_voice_config=genai_types.PrebuiltVoiceConfig(voice_name=voice)
                )
            ),
            system_instruction=genai_types.Content(
                parts=[genai_types.Part(text=_LIVE_SYSTEM_INSTRUCTION)]
            ),
        )
        async with client.aio.live.connect(model=model, config=live_config) as session:
            await session.send_client_content(
                turns=genai_types.Content(role="user", parts=[genai_types.Part(text=read_prompt)]),
                turn_complete=True,
            )
            pcm_parts = []
            async for response in session.receive():
                sc = response.server_content
                if sc and sc.model_turn:
                    for part in sc.model_turn.parts:
                        data = getattr(getattr(part, "inline_data", None), "data", None)
                        if data:
                            if isinstance(data, str):
                                data = base64.b64decode(data)
                            pcm_parts.append(data)
                if sc and sc.turn_complete:
                    break
        if not pcm_parts:
            raise TTSError("Live API trả về audio rỗng.")
        return b"".join(pcm_parts)

    def _call_gtts_sync(self, text: str) -> bytes:
        """Fallback cuối cùng — gTTS (Google Translate TTS, free, không
        cần API key). Trả MP3 bytes thô (decode sang PCM ở lớp gọi
        _decode_mp3_to_pcm, dùng chung ffmpeg subprocess)."""
        from gtts import gTTS
        import io
        buf = io.BytesIO()
        gTTS(text=text, lang=_GTTS_LANG, slow=False).write_to_fp(buf)
        return buf.getvalue()

    async def _decode_mp3_to_pcm(self, mp3_bytes: bytes) -> bytes:
        """Decode MP3 (gTTS) → PCM s16le mono @ TTS_SAMPLE_RATE, để khớp
        đúng định dạng mà pcm_to_pytgcalls()/pcm_to_mp3() ở audio_convert.py
        đang mong đợi (giống hệt output của Gemini REST/Live)."""
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-f", "mp3", "-i", "pipe:0",
            "-f", "s16le", "-ar", str(TTS_SAMPLE_RATE), "-ac", "1",
            "pipe:1",
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate(input=mp3_bytes)
        if proc.returncode != 0 or not stdout:
            raise TTSError(f"ffmpeg decode gTTS mp3 lỗi: {stderr.decode(errors='ignore')[:300]}")
        return stdout

    async def _call_gtts(self, text: str, accent: str) -> bytes:
        text = _apply_accent(text, accent)
        loop = asyncio.get_running_loop()
        fn = functools.partial(self._call_gtts_sync, text)
        mp3_bytes = await loop.run_in_executor(None, fn)
        return await self._decode_mp3_to_pcm(mp3_bytes)

    # ── Public API ───────────────────────────────────────────────────────

    async def synthesize(self, text_chunk: str, voice: str = "", accent: str = "") -> bytes:
        """Tổng hợp giọng nói cho ĐÚNG 1 đoạn text (đã chia sẵn bởi caller,
        xem text_utils.chunk_text) — round-robin qua GeminiPool (model +
        key), fallback gTTS nếu pool cạn slot. Trả PCM s16le mono @
        TTS_SAMPLE_RATE, sẵn sàng đưa vào pcm_to_pytgcalls()."""
        voice = voice or self.voice
        # Trần cứng số lần thử — chỉ để chặn vòng lặp chạy vô hạn nếu có bug
        # logic khác (không phải cơ chế chính); cơ chế chính giới hạn thời
        # gian là GEMINI_POOL_BUDGET ở dưới.
        max_attempts = len(TTS_QUOTA) * max(len(self.api_keys), 1)

        start_time = asyncio.get_event_loop().time()
        slot = await self._pool.wait_and_pick(timeout=5.0)
        attempts = 0
        last_err: Optional[Exception] = None

        while slot is not None and attempts < max_attempts:
            if asyncio.get_event_loop().time() - start_time >= GEMINI_POOL_BUDGET:
                log.warning(
                    f"[TTS/Pool] Hết ngân sách {GEMINI_POOL_BUDGET:.0f}s quét GeminiPool "
                    f"(đã thử {attempts} slot, last_err={last_err}) → dừng sớm, fallback gTTS."
                )
                break
            model, ki, key = slot
            attempts += 1
            try:
                # [v0.8.1] Bọc timeout riêng SLOT_TIMEOUT (20s) cho ĐÚNG 1
                # lần thử này — trước đây không có (Live) hoặc bằng đúng
                # outer timeout (REST=60s), khiến 1 slot treo là mất hết
                # budget, không kịp cycle sang slot khác (xem CHANGELOG
                # [0.8.1]).
                if model in LIVE_TTS_MODELS:
                    pcm = await asyncio.wait_for(
                        self._call_live(text_chunk, voice, accent, model, key),
                        timeout=SLOT_TIMEOUT,
                    )
                else:
                    text_with_accent = _apply_accent(text_chunk, accent)
                    pcm = await asyncio.wait_for(
                        self._call_rest(text_with_accent, voice, model, key),
                        timeout=SLOT_TIMEOUT,
                    )
                await self._pool.record_success(model, ki)
                return pcm
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                err_str = f"slot timeout ({SLOT_TIMEOUT:.0f}s)"
                await self._pool.record_failure(model, ki, is_rate_limit=False, error_str=err_str)
                log.warning(f"[TTS/Pool] model={model} key=...{key[-4:]} {err_str} → chuyển slot khác.")
                last_err = TTSError(err_str)
                slot = await self._pool.pick_slot()
            except Exception as e:
                err_str = str(e)
                is_rl = _is_rate_limit_error(err_str)
                await self._pool.record_failure(model, ki, is_rate_limit=is_rl, error_str=err_str)
                log.warning(f"[TTS/Pool] model={model} key=...{key[-4:]} fail (rate_limit={is_rl}): {e}")
                last_err = e
                # Không chờ lại 5s nữa — chỉ lấy NGAY slot khác nếu còn rảnh.
                slot = await self._pool.pick_slot()

        # Pool cạn slot (hết model/key rảnh, hoặc mọi slot đều vừa fail) →
        # fallback cuối cùng.
        log.warning(f"[TTS/Pool] GeminiPool cạn slot (last_err={last_err}) → fallback gTTS.")
        try:
            return await self._call_gtts(text_chunk, accent)
        except asyncio.CancelledError:
            raise
        except Exception as e2:
            raise TTSError(f"Toàn bộ Gemini pool + gTTS đều fail. Lỗi cuối: {last_err or e2}") from e2
