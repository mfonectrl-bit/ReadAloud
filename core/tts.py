# -*- coding: utf-8 -*-
"""
core/tts.py — Gemini TTS qua GeminiPool (round-robin model + key).

[v0.9.2] Thiết kế lại synthesize() theo ĐÚNG cơ chế `tts_gemini()` của
VDDubb (workers/tts_worker.py) — đã verify chạy production ổn định thật
(log VDDubb 2026-09-16: dính quota lỗi thật 2 lần liên tiếp lúc 07:35:00,
tự chuyển key/model trong <1s, không gây gián đoạn). Bro xác nhận
2026-09-16: port lại cơ chế có sẵn, không bịa thêm.

Thay đổi so với [v0.9.1]:
  - Bỏ SLOT_TIMEOUT=8s cứng (chưa từng áp dụng đúng, là nguyên nhân bug
    "hàng loạt key lỗi" bro báo) → per-attempt timeout giờ = TTS_TIMEOUT_
    SEC=60s cho REST (y hệt VDDubb), Live = min(60s, thời gian còn lại
    tới deadline - 1s) — đúng công thức VDDubb dùng ở _call_live_tts().
  - Bỏ GEMINI_POOL_BUDGET=65s (khiến 1 tin chỉ kịp thử ~8 slot rồi bỏ
    cuộc oan) → 1 deadline TỔNG duy nhất TTS_MAX_WAIT=300s (5 phút) cho
    cả lượt synthesize(), y hệt GEMINI_TTS_MAX_WAIT của VDDubb.
  - Quyết định "khi nào chuyển model" chuyển từ pool (global streak) sang
    ĐÚNG NƠI VDDubb đặt: đếm fail liên tiếp riêng cho LƯỢT GỌI này
    (max_fails = min(max(n_keys*4, 12), 20) — công thức y hệt VDDubb),
    đủ ngưỡng thì chuyển sang model kế trong TTS_PRIORITY qua
    gemini_pool.next_model_in_chain(). KHÔNG dùng Redis lock/generation
    counter như VDDubb vì ReadAloud chạy 1 process/asyncio, mỗi lượt
    synthesize() chỉ có đúng 1 coroutine xử lý — không có race giữa
    nhiều worker như VDDubb (multi-process qua Redis queue), nên biến
    local là đủ, không cần state phân tán.
  - Backoff giữa các lần fail: random.uniform(0.3, 1.5)s — y hệt số VDDubb
    đang dùng thật (workers/tts_worker.py dòng ~1222), thay vì pick lại
    ngay lập tức không nghỉ như bản cũ.
  - fail_counter (param mới, optional): list 1 phần tử, tăng +1 mỗi lần
    1 attempt fail — CHỈ để news_engine.py đọc ngoài (không chờ) hòng biết
    "đã fail mấy lần liên tiếp" cho cơ chế mở nhạc nền tạm (điểm 2 bro đã
    chốt) — không ảnh hưởng logic retry bên trong hàm này.
  - VẪN giữ nguyên [v0.9.1]: KHÔNG có fallback gTTS (bro xác nhận lại
    2026-09-16: giọng gTTS nghe không phù hợp) — hết model/deadline thì
    raise TTSError thẳng cho caller (news_engine.py đã bắt sẵn).

Output: luôn trả PCM s16le mono theo config.TTS_SAMPLE_RATE.
"""
import asyncio
import base64
import functools
import time
from typing import Optional

import requests
from google import genai
from google.genai import types as genai_types

from config import GEMINI_API_KEYS, TTS_VOICE, TTS_SAMPLE_RATE
from core.gemini_pool import (
    get_gemini_pool,
    LIVE_TTS_MODELS,
    next_model_in_chain,
    LIVE_SEMAPHORE,
    LIVE_MAX_FAILS_BEFORE_SWITCH,
    REST_MAX_FAILS_BEFORE_SWITCH,
)
from logger import get_logger

log = get_logger("tts")

# [v0.9.10] Timeout 1 lần gọi = thời gian CHỜ API trả lời (không phải
# delay giữa key). Live hay treo → timeout ngắn để xoay key nhanh.
# Sau fail chỉ ngủ KEY_SWITCH_DELAY (2s) rồi thử key kế.
REST_ATTEMPT_TIMEOUT = 20.0
LIVE_ATTEMPT_TIMEOUT = 15.0

TTS_MAX_WAIT = 600.0

# Delay cố định sau mỗi key fail trước khi thử key kế (tránh 429).
KEY_SWITCH_DELAY = 2.0

_GENERATE_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# Accent CHỈ đưa vào system_instruction (Live) — KHÔNG ghép vào text
# gửi TTS. Ghép vào text khiến model đọc luôn câu "Speak with a ... accent".
_ACCENT_SYSTEM = {
    "Northern": "Speak with a Northern Vietnamese accent (giọng miền Bắc chuẩn). ",
    "Southern": "Speak with a Southern Vietnamese accent (giọng miền Nam chuẩn). ",
}

# User message chỉ chứa NGUYÊN VĂN bản tin — không instruction tiếng Anh.
# Instruction nằm hết ở system_instruction.
_READ_PROMPT_TEMPLATE = "{text}"

_LIVE_SYSTEM_INSTRUCTION_BASE = (
    "You are a pure text-to-speech engine for Vietnamese news. "
    "Your ONLY output is spoken audio of the user text. "
    "Read the user text aloud exactly, word for word, from the first word "
    "to the last word. "
    "Do NOT summarize, paraphrase, translate, comment, greet, ask questions, "
    "or add any extra words. "
    "Do NOT speak any system or style instructions — only the user text. "
    "Never skip the ending: always read channel names, signatures, and "
    "footers such as 'Global News Hubs' in full. "
    "Skip version tags like GM3.1: GM2.5: GM3.5: — do not read them. "
    "If you see a URL or link, say only: Xem link ở bản tin."
)


def _live_system_instruction(accent: str = "") -> str:
    """System instruction Live = base + accent (accent không nằm trong text)."""
    accent_part = _ACCENT_SYSTEM.get(accent, "")
    return accent_part + _LIVE_SYSTEM_INSTRUCTION_BASE if accent_part else _LIVE_SYSTEM_INSTRUCTION_BASE


def _apply_accent(text: str, accent: str) -> str:
    """[v0.9.5] DEPRECATED no-op — giữ signature để không vỡ import cũ.
    Accent không còn ghép vào text (tránh model đọc instruction)."""
    return text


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
            resp = requests.post(url, params={"key": key}, json=payload, timeout=REST_ATTEMPT_TIMEOUT)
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
        # [v0.9.5] Text = NGUYÊN VĂN bản tin. Accent + anti-babble nằm
        # trong system_instruction — không ghép vào text (tránh đọc instruction).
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
                parts=[genai_types.Part(text=_live_system_instruction(accent))]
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

    # ── Public API ───────────────────────────────────────────────────────

    async def synthesize(
        self,
        text_chunk: str,
        voice: str = "",
        accent: str = "",
        fail_counter: Optional[list] = None,
    ) -> bytes:
        """Tổng hợp giọng nói cho ĐÚNG 1 đoạn text — round-robin qua
        GeminiPool (model + key), y hệt cơ chế tts_gemini() của VDDubb.
        Raise TTSError nếu hết deadline TTS_MAX_WAIT (5 phút) mà vẫn chưa
        có audio — KHÔNG fallback gTTS.

        fail_counter: nếu truyền vào (list 1 phần tử, [0] khởi tạo bởi
        caller), sẽ được tăng +1 mỗi lần 1 attempt fail — news_engine.py
        đọc giá trị này TỪ BÊN NGOÀI (không chờ) để quyết định mở nhạc
        nền tạm sau N lần fail liên tiếp."""
        voice = voice or self.voice
        n_keys = max(len(self.api_keys), 1)

        deadline = time.time() + TTS_MAX_WAIT
        current_model: Optional[str] = None
        fails_on_current_model = 0
        last_err: Optional[Exception] = None
        attempts = 0

        # Lần pick đầu: quét TTS_PRIORITY từ đầu.
        slot = await self._pool.wait_and_pick(timeout=5.0)
        if slot:
            current_model = slot[0]

        while slot is not None and time.time() < deadline:
            model, ki, key = slot
            attempts += 1
            remaining = deadline - time.time()
            if remaining <= 2.0:
                await self._pool.release_key(ki)
                break
            is_live = model in LIVE_TTS_MODELS
            base_timeout = LIVE_ATTEMPT_TIMEOUT if is_live else REST_ATTEMPT_TIMEOUT
            per_attempt_timeout = min(base_timeout, remaining - 1.0)
            # [v0.9.13] Live chuyển model sớm (8 fail); REST 12 — không vét 76 key.
            max_fails = LIVE_MAX_FAILS_BEFORE_SWITCH if is_live else min(REST_MAX_FAILS_BEFORE_SWITCH, n_keys)

            try:
                if is_live:
                    # [v0.9.13] Giống VDDubb: giới hạn Live WebSocket song song.
                    async with LIVE_SEMAPHORE:
                        pcm = await asyncio.wait_for(
                            self._call_live(text_chunk, voice, accent, model, key),
                            timeout=per_attempt_timeout,
                        )
                else:
                    pcm = await asyncio.wait_for(
                        self._call_rest(text_chunk, voice, model, key),
                        timeout=per_attempt_timeout,
                    )
                await self._pool.record_success(model, ki)
                await self._pool.release_key(ki)
                return pcm
            except asyncio.CancelledError:
                await self._pool.release_key(ki)
                raise
            except asyncio.TimeoutError:
                err_str = f"attempt timeout ({per_attempt_timeout:.0f}s)"
                await self._pool.record_failure(model, ki, is_rate_limit=False, error_str=err_str)
                log.warning(f"[TTS/Pool] model={model} key=...{key[-4:]} {err_str}")
                last_err = TTSError(err_str)
            except Exception as e:
                err_str = str(e)
                is_rl = _is_rate_limit_error(err_str)
                await self._pool.record_failure(model, ki, is_rate_limit=is_rl, error_str=err_str)
                log.warning(f"[TTS/Pool] model={model} key=...{key[-4:]} fail (rate_limit={is_rl}): {e}")
                last_err = e
            finally:
                await self._pool.release_key(ki)

            if fail_counter is not None:
                fail_counter[0] += 1
            fails_on_current_model += 1

            if fails_on_current_model >= max_fails:
                nxt = next_model_in_chain(model)
                if nxt:
                    log.warning(
                        f"[TTS/Pool] model={model} fail {fails_on_current_model} lần "
                        f"→ chuyển model kế: {nxt}"
                    )
                    current_model = nxt
                    fails_on_current_model = 0
                else:
                    log.warning(
                        f"[TTS/Pool] model={model} fail {fails_on_current_model} lần, "
                        f"hết chain — không còn model."
                    )
                    break

            await asyncio.sleep(KEY_SWITCH_DELAY)
            slot = await self._pool.wait_and_pick(timeout=5.0, locked_model=current_model)
            if slot is None and current_model:
                nxt = next_model_in_chain(current_model)
                if nxt:
                    log.warning(f"[TTS/Pool] model={current_model} cạn slot → {nxt}")
                    current_model = nxt
                    fails_on_current_model = 0
                    slot = await self._pool.wait_and_pick(timeout=5.0, locked_model=current_model)

        log.warning(f"[TTS/Pool] Hết deadline {TTS_MAX_WAIT:.0f}s hoặc cạn slot "
                    f"(đã thử {attempts} lần, last_err={last_err}) → hết cách.")
        raise TTSError(f"Toàn bộ Gemini pool (4 model) đều fail trong {TTS_MAX_WAIT:.0f}s. Lỗi cuối: {last_err}")
