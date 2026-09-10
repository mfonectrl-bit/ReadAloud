# -*- coding: utf-8 -*-
"""
core/background_music.py — Danh sách nhạc nền/quảng cáo audio, phát TUẦN TỰ
(round-robin) khi hàng đợi tin hết (xem NewsEngine._play_background_music()). Có
tin mới về là ngắt NGAY, không đợi hết bài nhạc (xem
NewsEngine.handle_new_message()).

Nguồn (dùng chung 1 pool, phát tuần tự theo thứ tự):
  1. Kênh Telegram trong config.BGMUSIC_TELEGRAM_CHANNEL — ưu tiên trước.
     Zosh tự up file nhạc/quảng cáo lên kênh Telegram riêng (KHÔNG cần đụng
     gì tới code hay deploy lại mỗi khi muốn đổi nhạc — chỉ cần up thêm/xoá
     bớt tin nhắn trong kênh đó). Lúc khởi động, quét danh sách ID tin nhắn
     có audio trong kênh (CHƯA tải file) — khi cần phát mới tải đúng 1 lần
     về cache, các lần sau dùng lại. Cách này né được giới hạn dung lượng
     build image (Render/Railway) vì không cần đóng gói file nhạc kèm
     project nữa.
  2. Link URL trong config.BGMUSIC_URLS — tải về cache cục bộ ĐÚNG 1 LẦN
     lúc khởi động, các lần phát sau dùng lại cache. Phát sau nguồn Telegram.

Đã BỎ hẳn cơ chế file local kèm project (BGMUSIC_DIR) theo yêu cầu Zosh
2026-09-08 — lý do: Render/Railway giới hạn dung lượng build image khá
thấp (~30MB build layer ở 1 số gói), vài file nhạc là hết chỗ. Dùng
BGMUSIC_URLS hoặc kênh Telegram không có giới hạn này (nhạc nằm ngoài
build image, tải riêng lúc runtime vào /tmp).

Nếu KHÔNG cấu hình gì cả (cả BGMUSIC_URLS rỗng lẫn không set
BGMUSIC_TELEGRAM_CHANNEL) → pick_random() luôn trả None → tính năng TỰ
TẮT, hành vi y hệt trước khi có tính năng này (im lặng chờ tin mới) —
không phá gì của người không dùng tính năng này.

[2026-09-10] Pre-buffer 2 bài sẵn (ready queue):
  - Luôn giữ tối đa 2 file đã convert sẵn → pick_random() gần như instant.
  - Refill chỉ chạy sau khi lấy 1 bài ra khỏi buffer (không prefetch
    trong lúc đang đọc tin). Mục tiêu: hết tranh CPU với audio real-time
    trên Railway Free/Hobby, tránh vấp + dồn tiếng, đồng thời delay nhạc
    sau hết tin ≈ 0.
"""
import asyncio
import glob
import hashlib
import os
from collections import deque
from typing import List, Optional

import requests

import config
from logger import get_logger
from core.audio_convert import convert_file_to_wav48k
from core.fast_telethon import download_media_fast

log = get_logger("background_music")

_AUDIO_EXTS = (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac", ".opus")
_CACHE_DIR = "/tmp/bgmusic_cache"
_DOWNLOAD_TIMEOUT = 30   # giây — nhạc/quảng cáo thường vài MB, không cần lâu hơn
_TELEGRAM_SCAN_LIMIT = 500   # quét tối đa bấy nhiêu tin gần nhất trong kênh nhạc
_READY_BUFFER_SIZE = 2       # số bài đã convert sẵn để tránh delay + tranh CPU


class BackgroundMusicLibrary:
    @staticmethod
    def clear_cache() -> None:
        """Xóa toàn bộ file cache nhạc nền cũ."""
        if os.path.exists(_CACHE_DIR):
            for f in glob.glob(os.path.join(_CACHE_DIR, "*")):
                try:
                    os.remove(f)
                except OSError:
                    pass
            log.info("[BackgroundMusic] Đã dọn dẹp toàn bộ cache nhạc nền cũ.")

    def __init__(self, telethon_client=None):
        """telethon_client: userbot client (đã login) — CHỈ cần nếu dùng
        nguồn kênh Telegram (config.BGMUSIC_TELEGRAM_CHANNEL). Không dùng
        nguồn này thì truyền None cũng được, không ảnh hưởng gì."""
        self.clear_cache()  # Tự động dọn dẹp cache cũ khi ứng dụng khởi chạy

        self._url_tracks: List[str] = []          # đã tải sẵn, local path, sync
        self._client = telethon_client
        self._tg_channel_entity = None
        self._tg_message_ids: List[int] = []       # CHƯA tải, chỉ lưu ID
        self._seq_index = 0                        # index tuần tự (round-robin)

        # Ready buffer: path đã sẵn sàng phát (Telegram = WAV converted,
        # URL = file cache gốc). maxlen bảo vệ không phình.
        self._ready_buffer: deque = deque(maxlen=_READY_BUFFER_SIZE)
        self._fill_lock = asyncio.Lock()
        self._fill_task: Optional[asyncio.Task] = None

        self._download_urls()
        total = len(self._url_tracks) + len(self._tg_message_ids)
        if total:
            log.info(f"[BackgroundMusic] Sẵn sàng {total} bài nhạc nền/quảng cáo "
                     f"({len(self._url_tracks)} từ URL, {len(self._tg_message_ids)} chờ quét kênh Telegram).")

    def _download_urls(self) -> None:
        if not config.BGMUSIC_URLS:
            return
        os.makedirs(_CACHE_DIR, exist_ok=True)
        for url in config.BGMUSIC_URLS:
            ext = os.path.splitext(url.split("?")[0])[1].lower()
            if ext not in _AUDIO_EXTS:
                ext = ".mp3"   # mặc định — hầu hết link quảng cáo/nhạc là mp3
            fname = "url_" + hashlib.sha1(url.encode()).hexdigest()[:16] + ext
            path = os.path.join(_CACHE_DIR, fname)
            if os.path.exists(path):
                self._url_tracks.append(path)
                continue
            try:
                resp = requests.get(url, timeout=_DOWNLOAD_TIMEOUT)
                resp.raise_for_status()
                with open(path, "wb") as f:
                    f.write(resp.content)
                self._url_tracks.append(path)
                log.info(f"[BackgroundMusic] Đã tải về cache: {url}")
            except Exception as e:
                log.warning(f"[BackgroundMusic] Không tải được '{url}', bỏ qua nguồn này: {e}")

    async def load_telegram_source(self) -> None:
        """Quét kênh Telegram chứa nhạc — PHẢI gọi (await) đúng 1 lần lúc
        khởi động, SAU khi userbot đã login (main.py gọi ngay sau
        client.start()). Không gọi được trong __init__ vì __init__ là hàm
        đồng bộ còn quét kênh cần gọi API bất đồng bộ của Telethon.
        Bỏ qua êm nếu không cấu hình BGMUSIC_TELEGRAM_CHANNEL hoặc không
        có client — tính năng chỉ dùng nguồn URL (nếu có).

        Sau khi quét xong, kick fill buffer (không block startup lâu)."""
        if not self._client or not config.BGMUSIC_TELEGRAM_CHANNEL:
            # Vẫn có thể fill từ URL
            if self._url_tracks:
                asyncio.create_task(self.ensure_buffer())
            return
        try:
            entity = await self._client.get_entity(config.BGMUSIC_TELEGRAM_CHANNEL)
        except Exception as e:
            log.warning(f"[BackgroundMusic] Không resolve được kênh nhạc "
                        f"'{config.BGMUSIC_TELEGRAM_CHANNEL}': {e}")
            return
        self._tg_channel_entity = entity
        ids = []
        try:
            async for msg in self._client.iter_messages(entity, limit=_TELEGRAM_SCAN_LIMIT):
                if msg.voice:
                    continue   # tin nhắn thoại (voice note) — bỏ qua, không phải nhạc
                is_audio = bool(msg.audio) or (
                    msg.document and msg.document.mime_type
                    and msg.document.mime_type.startswith("audio/")
                )
                if is_audio:
                    ids.append(msg.id)
        except Exception as e:
            log.warning(f"[BackgroundMusic] Lỗi quét kênh nhạc: {e}")
            return
        self._tg_message_ids = ids
        self._seq_index = 0   # reset index khi reload nguồn Telegram
        log.info(f"[BackgroundMusic] Quét kênh nhạc '{config.BGMUSIC_TELEGRAM_CHANNEL}': "
                 f"tìm thấy {len(ids)} file audio (trong {_TELEGRAM_SCAN_LIMIT} tin gần nhất).")
        # Kick fill sẵn 2 bài (chạy nền, không block startup)
        asyncio.create_task(self.ensure_buffer())

    async def _download_telegram_message(self, message_id: int) -> Optional[str]:
        """Tải + convert ĐẦY ĐỦ. Dùng cho fill buffer."""
        # Tìm file wav chuẩn hóa sẵn trong cache
        existing = glob.glob(os.path.join(_CACHE_DIR, f"tg_{message_id}_converted.wav"))
        if existing:
            return existing[0]
        try:
            msg = await self._client.get_messages(self._tg_channel_entity, ids=message_id)
            if not msg:
                log.warning(f"[BackgroundMusic] Tin nhắn nhạc id={message_id} không còn tồn tại.")
                return None
            os.makedirs(_CACHE_DIR, exist_ok=True)

            ext = msg.file.ext if (msg.file and msg.file.ext) else ".mp3"
            raw_dest = os.path.join(_CACHE_DIR, f"tg_{message_id}_raw{ext}")

            path = await download_media_fast(self._client, msg, raw_dest)
            if not path or not os.path.exists(path):
                return None

            return await self._finish_convert(path, message_id)
        except Exception as e:
            log.warning(f"[BackgroundMusic] Không tải/convert được tin nhắn nhạc id={message_id}: {e}")
            return None

    async def _finish_convert(self, raw_path: str, message_id: int) -> Optional[str]:
        """Convert file raw -> WAV 48kHz chuẩn (ffmpeg, CPU-bound)."""
        wav_dest = os.path.join(_CACHE_DIR, f"tg_{message_id}_converted.wav")
        ok = await convert_file_to_wav48k(raw_path, wav_dest)

        if os.path.exists(raw_path):
            try:
                os.remove(raw_path)
            except OSError:
                pass

        if ok and os.path.exists(wav_dest):
            log.info(f"[BackgroundMusic] Đã convert nhạc Telegram (msg id={message_id}) -> WAV 48kHz.")
            return wav_dest
        return None

    def _pool_size(self) -> int:
        return len(self._tg_message_ids) + len(self._url_tracks)

    async def _prepare_next_track(self) -> Optional[str]:
        """Lấy bài tiếp theo theo round-robin, tải + convert đầy đủ nếu cần.
        Trả về path sẵn sàng phát hoặc None."""
        pool_size = self._pool_size()
        if pool_size == 0:
            return None

        # Thử tối đa pool_size lần để bỏ qua bài lỗi
        for _ in range(pool_size):
            idx = self._seq_index % pool_size
            self._seq_index = (self._seq_index + 1) % pool_size

            tg_count = len(self._tg_message_ids)
            if idx < tg_count:
                message_id = self._tg_message_ids[idx]
                path = await self._download_telegram_message(message_id)
                if path and os.path.exists(path):
                    return path
            else:
                url_path = self._url_tracks[idx - tg_count]
                if url_path and os.path.exists(url_path):
                    return url_path
        return None

    async def _fill_one(self) -> bool:
        """Thêm đúng 1 bài vào ready buffer. Trả True nếu thêm thành công."""
        if len(self._ready_buffer) >= _READY_BUFFER_SIZE:
            return False
        path = await self._prepare_next_track()
        if path:
            self._ready_buffer.append(path)
            log.info(f"[BackgroundMusic] Buffer sẵn: {len(self._ready_buffer)}/{_READY_BUFFER_SIZE}")
            return True
        return False

    async def ensure_buffer(self, target: int = _READY_BUFFER_SIZE) -> None:
        """Đảm bảo buffer có đủ `target` bài sẵn. Chạy tuần tự dưới lock
        để tránh fill chồng. Gọi khi idle / sau pick / sau load_telegram."""
        async with self._fill_lock:
            while len(self._ready_buffer) < target and self._pool_size() > 0:
                added = await self._fill_one()
                if not added:
                    break

    def _kick_refill(self) -> None:
        """Tạo task refill nền nếu chưa có task đang chạy."""
        if self._fill_task and not self._fill_task.done():
            return
        if len(self._ready_buffer) >= _READY_BUFFER_SIZE:
            return
        if self._pool_size() == 0:
            return
        self._fill_task = asyncio.create_task(self.ensure_buffer())

    async def pick_random(self) -> Optional[str]:
        """Lấy 1 bài từ ready buffer (instant). Nếu buffer trống thì fill
        đồng bộ 1 bài rồi trả. Sau khi lấy → kick refill nền để giữ buffer = 2.

        Mục tiêu: khi đang phát nhạc/tin thì KHÔNG có download+convert nặng
        chạy song song (refill chỉ chạy sau khi đã lấy bài và bắt đầu play)."""
        # Ưu tiên lấy từ buffer sẵn
        if self._ready_buffer:
            path = self._ready_buffer.popleft()
            self._kick_refill()
            if path and os.path.exists(path):
                return path

        # Buffer trống → fill 1 bài đồng bộ (chỉ xảy ra lúc khởi động hoặc
        # pool rất nhỏ / lỗi trước đó). Sau đó kick refill.
        await self.ensure_buffer(target=1)
        if self._ready_buffer:
            path = self._ready_buffer.popleft()
            self._kick_refill()
            if path and os.path.exists(path):
                return path
        return None

    # Giữ API cũ để tương thích (không dùng nữa, nhưng không phá caller cũ)
    async def prefetch_next(self) -> Optional[str]:
        """Deprecated: chuyển sang ensure_buffer / ready buffer.
        Gọi ensure_buffer nền để không break nếu còn chỗ gọi cũ."""
        self._kick_refill()
        return None
