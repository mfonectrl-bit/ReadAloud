# -*- coding: utf-8 -*-
"""
core/news_digest.py — [v0.7.0] Bản tin audio tổng hợp (digest).

Gom DIGEST_BATCH_SIZE tin gần nhất (mặc định 20), TTS + ghép lại thành 1
file MP3 duy nhất (chèn tiếng chime giữa mỗi tin), đăng thẳng lên chính
channel đang chạy kèm caption ngắn + 1 tin nhắn riêng liệt kê tiêu đề
từng tin (Telegram giới hạn caption media 1024 ký tự — 20 dòng dễ vượt
nên tách hẳn ra 1 tin nhắn theo sau, đã xác nhận với bro).

HOÀN TOÀN ĐỘC LẬP với luồng đọc live (NewsEngine.handle_new_message()) —
không dùng chung hàng đợi Redis, không bị ảnh hưởng bởi tự-pause khi vắng
người nghe (NewsEngine._idle). Bộ đệm chỉ sống trong bộ nhớ tiến trình —
restart giữa chừng thì mất phần dở, tự đếm lại từ 0 (đã xác nhận với bro,
chấp nhận được vì đây chỉ là tính năng phụ trợ, không phải luồng chính).

Giọng đọc + accent: random MỖI BẢN TỔNG HỢP (không đổi giữa các tin trong
cùng 1 bản, để nghe liền mạch). Tốc độ: theo đúng cấu hình kênh hiện tại
(không random). Có chèn thêm 1 style instruction "giọng phát thanh viên"
— CHỈ đọc ở ĐẦU tin đầu tiên và LẶP LẠI ở CUỐI cùng của cả audio (KHÔNG
lặp lại trước mỗi tin nữa — [v0.7.1], trước đó bị đọc lặp lại ở mọi tin
nghe khá rườm; các tin ở giữa chỉ phân biệt bằng tiếng chime).
"""
import asyncio
import io
import random
import re
import time
from datetime import datetime
from typing import Awaitable, Callable, List, Optional

from config import VALID_ACCENTS, VALID_VOICES, TTS_MAX_CHARS_PER_CALL
from core.audio_convert import (
    AudioConvertError, PYTGCALLS_CHANNELS, PYTGCALLS_RATE, pcm_to_mp3, pcm_to_pytgcalls,
)
from core.sound_effects import generate_news_stinger_pcm
from core.text_utils import build_reading_text, chunk_text
from core.tts import GeminiTTS, TTSError
from logger import get_logger

log = get_logger("news_digest")

# [v0.9.15] Giới hạn TTS song song trong 1 lô digest — tránh đốt hàng chục
# key cùng lúc (trước gather cả jobs → timeout/429 hàng loạt).
_DIGEST_TTS_CONCURRENCY = 4

# [v0.7.0] Nhân bản Y HỆT core/news_engine.py::clean_for_speech() (không
# import chéo từ news_engine.py để tránh circular import VÀ tránh đụng
# vào file đang chạy ổn định — chỉ sửa đúng scope). Đổi 1 bên thì phải
# đổi bên còn lại cho khớp.
_GM_TAG_RE = re.compile(r"\bGM\d+(?:\.\d+)*\s*:\s*", re.IGNORECASE)
_URL_RE = re.compile(r"https?://\S+|www\.\S+|t\.me/\S+", re.IGNORECASE)
_MULTI_LINK_PHRASE = re.compile(r"(?:Xem link ở bản tin[\s.,;:]*){2,}", re.IGNORECASE)


def _clean_for_speech(text: str) -> str:
    if not text:
        return ""
    text = _GM_TAG_RE.sub("", text)
    text = _URL_RE.sub("Xem link ở bản tin", text)
    text = _MULTI_LINK_PHRASE.sub("Xem link ở bản tin. ", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()

# Xác nhận với bro: cứ 20 tin thì xuất 1 bản audio tổng hợp.
DIGEST_BATCH_SIZE = 20

_TITLE_PREVIEW_CHARS = 60   # xác nhận với bro

# [v0.7.0] Style instruction chèn vào ĐẦU mỗi tin trước khi gửi TTS — cùng
# cơ chế "prefix ngôn ngữ tự nhiên" đã verify ở core/tts.py::_apply_accent
# (model hiểu đây là hướng dẫn giọng đọc, KHÔNG đọc thành tiếng). Xác nhận
# nguyên văn với bro.
_NEWSREADER_INSTRUCTION = (
    "Đây là các bản tin thời sự, đọc bằng giọng phát thanh viên chuyên "
    "nghiệp, rõ ràng, nghiêm túc. "
)

# Bytes / sample cho PCM s16le stereo — dùng để ước lượng duration cho
# DocumentAttributeAudio (không cần chính xác tuyệt đối, chỉ để hiển thị
# đúng thanh tiến trình phát trong Telegram).
_BYTES_PER_SAMPLE_FRAME = 2 * PYTGCALLS_CHANNELS  # s16le = 2 byte/kênh


class NewsDigestBuffer:
    """1 instance riêng cho mỗi channel_id, sống trong NewsEngine — xem
    NewsEngine.__init__() / handle_new_message()."""

    def __init__(self, channel_id: int, tts: GeminiTTS, telethon_client,
                 get_voice_config_fn: Callable[[], Awaitable[dict]],
                 music=None, notify_cb=None):
        self.channel_id = channel_id
        self.tts = tts
        self.client = telethon_client
        self._get_voice_config = get_voice_config_fn
        self.music = music   # [Fix] Lưu thêm tham số music phục vụ quảng cáo/nhạc nền
        self._notify = notify_cb or (lambda text: asyncio.sleep(0))
        self._items: List[dict] = []   # [{"text": str, "arrived_at": float}]
        self._flush_task: Optional["asyncio.Task"] = None

    def pending_count(self) -> int:
        """Số tin đang chờ trong lô hiện tại — dùng cho cmd_status()."""
        return len(self._items)

    def add(self, text: str) -> None:
        """Gọi từ NewsEngine.handle_new_message() cho MỌI tin mới, kể cả
        lúc đang idle (vắng người nghe live) — 2 luồng độc lập nhau."""
        self._items.append({"text": text, "arrived_at": time.time()})
        if len(self._items) < DIGEST_BATCH_SIZE:
            return
        batch = self._items[:DIGEST_BATCH_SIZE]
        self._items = self._items[DIGEST_BATCH_SIZE:]
        # Chạy nền — KHÔNG chặn handle_new_message()/luồng đọc live đang chạy.
        self._flush_task = asyncio.create_task(self._build_and_post(batch))

    async def _synth_digest_chunk(self, text: str, voice: str, accent: str) -> bytes:
        """TTS 1 đoạn — timeout 300s đồng bộ live (tts.synthesize TTS_MAX_WAIT)."""
        try:
            raw_pcm = await asyncio.wait_for(
                self.tts.synthesize(text, voice=voice, accent=accent),
                timeout=300.0,
            )
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError as e:
            raise TTSError(f"TTS timeout (300s) [digest]: {e}") from e
        # speed=1.0 — tốc độ kênh áp 1 LẦN cho cả khối ở _build_and_post().
        return await pcm_to_pytgcalls(raw_pcm, speed=1.0)

    @staticmethod
    def _build_caption(count: int, start_ts: float, end_ts: float) -> str:
        start_s = datetime.fromtimestamp(start_ts).strftime("%H:%M")
        end_s = datetime.fromtimestamp(end_ts).strftime("%H:%M")
        return f"🎧 Bản tin audio tổng hợp {count} tin — {start_s} - {end_s}"

    @staticmethod
    def _build_list_message(batch: List[dict], start_ts: float, end_ts: float) -> str:
        start_s = datetime.fromtimestamp(start_ts).strftime("%H:%M")
        end_s = datetime.fromtimestamp(end_ts).strftime("%H:%M")
        lines = [f"📋 Bản tin audio {len(batch)} tin gần nhất từ {start_s} - {end_s}:"]
        for i, item in enumerate(batch, start=1):
            full_text = item["text"].strip().replace("\n", " ")
            preview = full_text[:_TITLE_PREVIEW_CHARS]
            # [v0.7.5] Bro báo: cắt 60 ký tự nhưng KHÔNG có "..." báo hiệu
            # câu bị cụt — chỉ nối "..." khi THẬT SỰ bị cắt (câu gốc dài
            # hơn 60 ký tự), tránh nối thừa vào câu vốn đã ngắn sẵn.
            if len(full_text) > _TITLE_PREVIEW_CHARS:
                preview += "..."
            lines.append(f"{i}. {preview}")
        return "\n".join(lines)

    async def _build_and_post(self, batch: List[dict]) -> None:
        try:
            voice = random.choice(list(VALID_VOICES.keys()))
            accent = random.choice(list(VALID_ACCENTS.keys()))
            voice_cfg = await self._get_voice_config()
            speed = voice_cfg.get("speed", 1.0)
            log.info(f"[{self.channel_id}] [digest] Bắt đầu tạo bản audio tổng hợp "
                     f"{len(batch)} tin (voice={voice}, accent={accent}, speed={speed}).")

            # [v0.9.4] Parallel TTS toàn bộ chunk của mọi tin trong lô —
            # giữ thứ tự (item_idx, chunk_idx), ghép lại sau. Đọc HẾT chunk
            # (trước đây chỉ chunks[0] → mất phần cuối tin, vd "Global News Hubs").
            jobs: List[tuple] = []  # (item_idx, chunk_idx, text)
            valid_items: List[tuple] = []  # (orig_idx, item)
            for idx, item in enumerate(batch):
                text = item["text"].strip()
                if not text:
                    continue
                text_for_tts = _clean_for_speech(build_reading_text(text))
                chunks = chunk_text(text_for_tts, TTS_MAX_CHARS_PER_CALL)
                if not chunks:
                    continue
                item_slot = len(valid_items)
                valid_items.append((idx, item))
                for c_idx, chunk in enumerate(chunks):
                    tts_text = chunk
                    if item_slot == 0 and c_idx == 0:
                        tts_text = _NEWSREADER_INSTRUCTION + tts_text
                    jobs.append((item_slot, c_idx, tts_text))

            if not jobs:
                log.warning(f"[{self.channel_id}] [digest] Lô không có text hợp lệ — bỏ qua.")
                return

            log.info(f"[{self.channel_id}] [digest] Parallel TTS {len(jobs)} đoạn "
                     f"({len(valid_items)} tin, concurrency={_DIGEST_TTS_CONCURRENCY}).")

            # [v0.9.15] Cùng pool REST-first + chunk ngắn (config/tts); giới hạn
            # concurrent để không spam key như gather unlimited trước đây.
            sem = asyncio.Semaphore(_DIGEST_TTS_CONCURRENCY)

            async def _one(job):
                item_slot, c_idx, tts_text = job
                async with sem:
                    last_err = None
                    for attempt in range(2):
                        try:
                            pcm = await self._synth_digest_chunk(tts_text, voice, accent)
                            return item_slot, c_idx, pcm, None
                        except (TTSError, AudioConvertError) as e:
                            last_err = e
                            log.warning(
                                f"[{self.channel_id}] [digest] TTS item={item_slot} "
                                f"chunk={c_idx} attempt={attempt + 1}/2: {e}"
                            )
                            if attempt == 0:
                                await asyncio.sleep(1.0)
                    return item_slot, c_idx, None, last_err

            results = await asyncio.gather(*[_one(j) for j in jobs])

            # Gom PCM theo item_slot, giữ thứ tự chunk.
            by_item: dict = {i: {} for i in range(len(valid_items))}
            for item_slot, c_idx, pcm, err in results:
                if err is not None or pcm is None:
                    log.warning(f"[{self.channel_id}] [digest] Lỗi TTS item={item_slot} "
                                f"chunk={c_idx}: {err}")
                    continue
                by_item[item_slot][c_idx] = pcm

            segments: List[bytes] = []
            kept_items: List[dict] = []
            for item_slot, (_orig_idx, item) in enumerate(valid_items):
                chunk_map = by_item.get(item_slot) or {}
                if not chunk_map:
                    log.warning(f"[{self.channel_id}] [digest] Bỏ tin slot={item_slot} "
                                f"(mọi chunk TTS lỗi).")
                    continue
                ordered = [chunk_map[k] for k in sorted(chunk_map.keys())]
                segments.append(b"".join(ordered))
                kept_items.append(item)

            if not segments:
                log.warning(f"[{self.channel_id}] [digest] Cả lô lỗi TTS — bỏ qua lô này.")
                await self._notify(f"⚠️ Không tạo được bản tin audio tổng hợp (lỗi TTS toàn bộ {len(batch)} tin).")
                return

            # Câu giới thiệu cuối audio (chime tách) — lỗi thì bỏ, không huỷ lô.
            try:
                closing_pcm = await self._synth_digest_chunk(_NEWSREADER_INSTRUCTION, voice, accent)
                segments.append(closing_pcm)
            except (TTSError, AudioConvertError) as e:
                log.warning(f"[{self.channel_id}] [digest] Lỗi TTS câu kết — bỏ qua: {e}")

            chime = generate_news_stinger_pcm()
            combined = segments[0]
            for seg in segments[1:]:
                combined += chime + seg

            if abs(speed - 1.0) >= 0.02:
                # Áp speed 1 LẦN cho cả khối đã ghép — cùng cơ chế atempo
                # trong pcm_to_pytgcalls(), tái dùng luôn hàm này với
                # PCM giả lập "đầu vào đã ở PYTGCALLS_RATE" để khỏi phải
                # viết lại logic atempo riêng.
                combined = await pcm_to_pytgcalls(
                    combined, src_rate=PYTGCALLS_RATE, src_channels=PYTGCALLS_CHANNELS, speed=speed)

            duration_s = len(combined) // (PYTGCALLS_RATE * _BYTES_PER_SAMPLE_FRAME)
            mp3_bytes = await pcm_to_mp3(combined)

            start_ts = kept_items[0]["arrived_at"]
            end_ts = kept_items[-1]["arrived_at"]
            caption = self._build_caption(len(kept_items), start_ts, end_ts)
            list_message = self._build_list_message(kept_items, start_ts, end_ts)

            await self._post_to_channel(mp3_bytes, duration_s, caption, list_message)
            log.info(f"[{self.channel_id}] [digest] Đã đăng bản audio tổng hợp {len(kept_items)} tin "
                     f"({len(mp3_bytes)} bytes MP3).")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error(f"[{self.channel_id}] [digest] Lỗi tạo/đăng bản audio tổng hợp: {e}")
            await self._notify(f"⚠️ Lỗi khi tạo bản tin audio tổng hợp: {e}")

    async def _post_to_channel(self, mp3_bytes: bytes, duration_s: int,
                                caption: str, list_message: str) -> None:
        from telethon.tl.types import DocumentAttributeAudio

        # Lấy media quảng cáo tiếp theo từ pool (ảnh hoặc video, nếu có)
        ad_media_path = None
        if self.music:
            ad_media_path = await self.music.pick_next_ad_media()

        buf = io.BytesIO(mp3_bytes)
        buf.name = f"digest_{self.channel_id}_{int(time.time())}.mp3"
        
        # Nếu có media quảng cáo, gửi trước — send_file tự nhận diện
        # ảnh/video theo phần mở rộng file, không cần code riêng 2 nhánh.
        if ad_media_path:
            try:
                await self.client.send_file(
                    self.channel_id,
                    ad_media_path,
                    caption="📢 Quảng cáo"
                )
            except Exception as e:
                log.warning(f"[{self.channel_id}] Không đăng được media quảng cáo: {e}")

        sent = await self.client.send_file(
            self.channel_id,
            buf,
            caption=caption,
            attributes=[DocumentAttributeAudio(
                duration=max(1, duration_s),
                title="Bản tin audio tổng hợp",
                performer="ReadAloud",
            )],
        )
        await self.client.send_message(self.channel_id, list_message, reply_to=sent.id)
