# -*- coding: utf-8 -*-
"""
core/tts.py — Gemini TTS.

Có 2 đường:
  1. synthesize_chunk() — REST generateContent (1 chiều, HTTP thường). Đơn
     giản, ổn định, nhưng: (a) rate-limit thấp (model REST hiện ~3
     request/phút), (b) phải đợi TOÀN BỘ các đoạn (chunk) của 1 bài dài
     xong hết mới có audio để phát → delay cộng dồn theo số đoạn (bug đã
     gặp: bài dài 3 đoạn phải đợi ~30s mới nghe được).
  2. synthesize_chunk_live() — Gemini Live API (WebSocket), MỚI thêm để
     giải quyết cả 2 vấn đề trên (xem CHANGELOG bug "delay 30s"): model
     Live không giới hạn RPD (tham khảo project "VDDubb" đã dùng ổn định
     thật), và mở kết nối RIÊNG cho TỪNG đoạn (không dùng 1 session dùng
     chung nhiều đoạn) — cho phép NewsEngine chạy prefetch: vừa phát đoạn
     hiện tại vừa synth NGẦM đoạn kế tiếp song song, gần như xoá hẳn
     khoảng chờ giữa các đoạn (xem NewsEngine._speak_item()/on_stream_end()).

API dùng: models/{model}:generateContent (REST) hoặc client.aio.live.connect
(Live, qua SDK google-genai). Doc: https://ai.google.dev/gemini-api/docs/speech-generation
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
import threading
from typing import Optional

import requests
from google import genai
from google.genai import types as genai_types

from config import GEMINI_API_KEYS, TTS_MODEL, TTS_VOICE, TTS_MAX_CHARS_PER_CALL, TTS_LIVE_MODEL, TTS_LIVE_MODELS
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


class _KeyPool:
    """Round-robin key pool né trùng key giữa các kênh đang gọi TTS đồng
    thời (nhiều kênh = nhiều NewsEngine chạy song song, xem
    core/channel_manager.py, đều dùng chung 1 GeminiTTS instance tạo ở
    main.py).

    Vấn đề của itertools.cycle cũ: chỉ xoay vòng tuần tự theo THỨ TỰ GỌI,
    không biết key nào đang có request bay (in-flight) — 2 kênh gọi gần
    như đồng thời có thể bị phát trùng key nếu cycle quay đúng lúc, nhất
    là khi có retry (key fail/429 làm cycle bị xáo global, không theo
    kênh). REST path (_call_sync) còn chạy trong thread pool executor
    thật (xem synthesize_chunk() -> loop.run_in_executor) nên đây là race
    điều kiện đa luồng thật, không chỉ lý thuyết — dùng threading.Lock
    (không dùng asyncio.Lock vì asyncio.Lock không an toàn xuyên thread).

    acquire(): trả về key đang RẢNH đầu tiên theo thứ tự round-robin (bỏ
    qua key đang busy). Nếu toàn bộ key đang busy (số cuộc gọi đồng thời
    > số key cấu hình) thì fallback trả key theo vòng bình thường, chấp
    nhận dùng trùng tạm — không block vô hạn, chỉ log cảnh báo.
    release(): luôn gọi trong finally ở nơi dùng, trả key về pool ngay
    khi request đó xong (thành công hay lỗi), không giữ suốt cả hàm.
    """

    def __init__(self, keys: list):
        self._keys = list(keys)
        self._n = len(self._keys)
        self._busy = set()
        self._rr_idx = 0
        self._lock = threading.Lock()

    def acquire(self) -> str:
        with self._lock:
            for _ in range(self._n):
                key = self._keys[self._rr_idx]
                self._rr_idx = (self._rr_idx + 1) % self._n
                if key not in self._busy:
                    self._busy.add(key)
                    return key
            key = self._keys[self._rr_idx]
            self._rr_idx = (self._rr_idx + 1) % self._n
            log.warning(
                f"[TTS/KeyPool] Toàn bộ {self._n} key đang busy — dùng trùng "
                f"key ...{key[-4:]} (số cuộc gọi TTS đồng thời > số key cấu hình)."
            )
            return key

    def release(self, key: str):
        with self._lock:
            self._busy.discard(key)

    def __len__(self):
        return self._n


class GeminiTTS:
    def __init__(self, api_keys: Optional[list] = None, model: str = "", voice: str = "", live_model: str = ""):
        self.api_keys = api_keys or GEMINI_API_KEYS
        if not self.api_keys:
            raise TTSError("Chưa cấu hình GEMINI_API_KEYS/GEMINI_API_KEY trong env.")
        self.model = model or TTS_MODEL
        self.voice = voice or TTS_VOICE
        self.live_model = live_model or TTS_LIVE_MODEL
        # Danh sách model Live luân phiên (xem config.TTS_LIVE_MODELS) — nếu
        # caller truyền live_model tay (override), chỉ dùng đúng model đó,
        # không luân phiên (giữ hành vi override rõ ràng, không bất ngờ).
        self.live_models = [live_model] if live_model else list(TTS_LIVE_MODELS)
        self._key_pool = _KeyPool(self.api_keys)

    def _call_sync(self, text: str, voice: str) -> bytes:
        """Gọi generateContent 1 lần, trả về PCM bytes thô. Raise TTSError
        nếu TOÀN BỘ key đều fail."""
        last_err = None
        for _ in range(len(self.api_keys)):
            key = self._key_pool.acquire()
            try:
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
            finally:
                self._key_pool.release(key)
        raise TTSError(f"Tất cả {len(self.api_keys)} key đều fail. Lỗi cuối: {last_err}")

    async def synthesize_chunk_live(self, text_chunk: str, voice: str = "", accent: str = "") -> bytes:
        """Tổng hợp giọng nói cho ĐÚNG 1 đoạn text (đã chia sẵn bởi caller,
        xem text_utils.chunk_text — KHÔNG tự chia ở đây, khác với
        synthesize()) qua Gemini Live API. Mở kết nối WebSocket RIÊNG cho
        đoạn này (không dùng chung 1 session nhiều đoạn như project
        "VDDubb" làm cho use-case dubbing của họ) — đơn giản hoá, và quan
        trọng hơn: cho phép NewsEngine gọi hàm này CHẠY SONG SONG (đoạn kế
        tiếp synth ngầm trong lúc đoạn hiện tại đang phát) mà không cần lo
        khoá thứ tự giữa các đoạn qua chung 1 kết nối.

        accent: chèn style instruction vào ĐẦU đoạn text (giống synthesize()
        REST cũ) — mỗi đoạn 1 kết nối độc lập nên vẫn phải lặp lại
        instruction ở từng đoạn để giữ accent nhất quán.

        Luân phiên model: mỗi lần thử (mỗi key) sẽ round-robin qua
        self.live_models (xem config.TTS_LIVE_MODELS, mặc định 2 model:
        gemini-3.1-flash-live-preview + gemini-2.5-flash-native-audio-
        preview-12-2025) — né trường hợp 1 model bị Google rate-limit/
        nghẽn làm mất trắng toàn bộ đoạn (bug 15/09/2026: chỉ có 1 model
        3.1, fail liên tục không còn model nào khác để thử)."""
        text_chunk = _apply_accent(text_chunk, accent)
        voice = voice or self.voice
        # Ép Live model đọc NGUYÊN VĂN — không tóm tắt, không hỏi lại.
        # Live API là model hội thoại; thiếu instruction sẽ tự tóm tắt + hỏi.
        read_prompt = (
            "Read the following text aloud exactly, word for word. "
            "Do not summarize, do not comment, do not ask questions, "
            "do not add any extra words. Only speak the text:\n\n"
            f"{text_chunk}"
        )
        last_err = None
        n_models = len(self.live_models)
        for attempt in range(len(self.api_keys)):
            key = self._key_pool.acquire()
            # Luân phiên (round-robin) model Live theo từng lần thử — mục
            # đích: khi 1 model bị Google rate-limit/nghẽn (vd bug "chỉ
            # chạy 3.1 fail liên tục" 15/09/2026), các lần thử kế tiếp vẫn
            # có cơ hội rơi vào model khác thay vì lặp lại đúng 1 model cho
            # tới khi hết key/hết timeout.
            live_model = self.live_models[attempt % n_models]
            log.info(f"[TTS/Live] Thử model={live_model} key ...{key[-4:]} (lần {attempt + 1}/{len(self.api_keys)}).")
            try:
                client = genai.Client(api_key=key)
                live_config = genai_types.LiveConnectConfig(
                    response_modalities=["AUDIO"],
                    speech_config=genai_types.SpeechConfig(
                        voice_config=genai_types.VoiceConfig(
                            prebuilt_voice_config=genai_types.PrebuiltVoiceConfig(voice_name=voice)
                        )
                    ),
                    system_instruction=genai_types.Content(
                        parts=[genai_types.Part(
                            text=(
                                "You are a pure text-to-speech engine. "
                                "Read the given text aloud exactly, word for word. "
                                "Never summarize, paraphrase, ask questions, or add commentary. "
                                "Skip version tags like GM3.1: GM2.5: GM3.5: — do not read them. "
                                "If you see a URL or link, say only: Xem link ở bản tin."
                            )
                        )]
                    ),
                )
                async with client.aio.live.connect(model=live_model, config=live_config) as session:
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
                if pcm_parts:
                    return b"".join(pcm_parts)
                last_err = TTSError("Live API trả về audio rỗng.")
                log.warning(f"[TTS/Live] Audio rỗng (model={live_model}, key ...{key[-4:]}), thử tiếp.")
            except Exception as e:
                last_err = e
                log.warning(f"[TTS/Live] Lỗi (model={live_model}, key ...{key[-4:]}): {type(e).__name__}: {e}")
                continue
            finally:
                self._key_pool.release(key)
        raise TTSError(f"Tất cả {len(self.api_keys)} key đều fail (Live API, models={self.live_models}). Lỗi cuối: {last_err}")

    async def synthesize_chunk(self, text_chunk: str, voice: str = "", accent: str = "") -> bytes:
        """REST generateContent cho ĐÚNG 1 đoạn (đã chia sẵn) — dùng cho
        đọc tin nguyên văn (ổn định hơn Live dialog model). Live vẫn giữ
        cho use-case streaming khi cần."""
        text_chunk = _apply_accent(text_chunk, accent)
        voice = voice or self.voice
        loop = asyncio.get_running_loop()
        fn = functools.partial(self._call_sync, text_chunk, voice)
        return await loop.run_in_executor(None, fn)


