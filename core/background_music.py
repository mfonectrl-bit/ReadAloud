# -*- coding: utf-8 -*-
"""
core/background_music.py — Danh sách nhạc nền/quảng cáo audio, phát TUẦN TỰ
(round-robin) khi hàng đợi tin hết (xem NewsEngine._play_background_music()). Có
tin mới về là ngắt NGAY, không đợi hết bài nhạc (xem
NewsEngine.handle_new_message()).

Nguồn (dùng chung 1 pool, phát tuần tự theo thứ tự):
  1. Kênh Telegram trong config.BGMUSIC_TELEGRAM_CHANNEL — ưu tiên trước.
  2. Link URL trong config.BGMUSIC_URLS — tải về cache cục bộ ĐÚNG 1 LẦN
     lúc khởi động, các lần phát sau dùng lại cache. Phát sau nguồn Telegram.

Đã BỎ hoàn toàn cơ chế prefetch/ready_buffer ngầm — tải và convert
trực tiếp khi cần phát nhạc để tránh vấp/dồn tiếng/tua nhanh do tranh chấp CPU.
Tích hợp tự động dọn dẹp bộ nhớ tạm (LRU Auto-Clean max 500MB).
"""
import asyncio
import glob
import hashlib
import os
from typing import List, Optional

import requests

import config
from logger import get_logger
from core.audio_convert import convert_file_to_wav48k, PYTGCALLS_RATE
from core.fast_telethon import download_media_fast

log = get_logger("background_music")

_AUDIO_EXTS = (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac", ".opus")
_CACHE_DIR = "/tmp/bgmusic_cache"
_DOWNLOAD_TIMEOUT = 30   # giây — nhạc/quảng cáo thường vài MB, không cần lâu hơn
_TELEGRAM_SCAN_LIMIT = 500   # quét tối đa bấy nhiêu tin gần nhất trong kênh nhạc
_MAX_CACHE_SIZE_MB = 300   # Giới hạn dung lượng tối đa cho thư mục cache nhạc nền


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

    @staticmethod
    def _check_and_cleanup_cache(max_size_mb: int = _MAX_CACHE_SIZE_MB) -> None:
        """Kiểm tra và dọn dẹp bớt các file WAV cũ nếu tổng dung lượng cache vượt ngưỡng (MB)."""
        if not os.path.exists(_CACHE_DIR):
            return
        
        max_bytes = max_size_mb * 1024 * 1024
        files = []
        total_size = 0

        for fname in os.listdir(_CACHE_DIR):
            fpath = os.path.join(_CACHE_DIR, fname)
            if os.path.isfile(fpath):
                size = os.path.getsize(fpath)
                mtime = os.path.getmtime(fpath)
                files.append((fpath, size, mtime))
                total_size += size

        if total_size > max_bytes:
            # Sắp xếp các file theo mtime (cũ nhất đứng trước)
            files.sort(key=lambda x: x[2])
            
            for fpath, size, _ in files:
                try:
                    os.remove(fpath)
                    total_size -= size
                    log.info(f"[BackgroundMusic] Dọn dẹp cache cũ: {os.path.basename(fpath)} (-{size // (1024*1024)}MB)")
                except OSError:
                    pass
                if total_size <= max_bytes:
                    break

    def __init__(self, telethon_client=None):
        self.clear_cache()  # Tự động dọn dẹp cache cũ khi ứng dụng khởi chạy

        self._url_tracks: List[str] = []          # đã tải sẵn, local path, sync
        self._client = telethon_client
        self._tg_channel_entity = None
        self._tg_message_ids: List[int] = []       # CHƯA tải, chỉ lưu ID
        self._seq_index = 0                        # index tuần tự (round-robin)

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
                ext = ".mp3"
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
        """Quét kênh Telegram chứa nhạc — gọi 1 lần lúc khởi động."""
        if not self._client or not config.BGMUSIC_TELEGRAM_CHANNEL:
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
                    continue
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
        self._seq_index = 0
        log.info(f"[BackgroundMusic] Quét kênh nhạc '{config.BGMUSIC_TELEGRAM_CHANNEL}': "
                 f"tìm thấy {len(ids)} file audio.")

    async def _download_telegram_message(self, message_id: int) -> Optional[str]:
        """Tải + convert trực tiếp khi được gọi."""
        existing = glob.glob(os.path.join(_CACHE_DIR, f"tg_{message_id}_converted.wav"))
        if existing:
            # Cập nhật mtime để ghi nhận bài này vừa được truy cập/phát gần đây
            os.utime(existing[0], None)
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
        """Convert file raw -> WAV chuẩn theo PYTGCALLS_RATE (ffmpeg)."""
        wav_dest = os.path.join(_CACHE_DIR, f"tg_{message_id}_converted.wav")
        ok = await convert_file_to_wav48k(raw_path, wav_dest)

        if os.path.exists(raw_path):
            try:
                os.remove(raw_path)
            except OSError:
                pass

        if ok and os.path.exists(wav_dest):
            log.info(f"[BackgroundMusic] Đã convert nhạc Telegram (msg id={message_id}) -> WAV {PYTGCALLS_RATE // 1000}kHz.")
            # Dọn dẹp tự động nếu tổng folder vượt ngưỡng 500MB
            self._check_and_cleanup_cache()
            return wav_dest
        return None

    def _pool_size(self) -> int:
        return len(self._tg_message_ids) + len(self._url_tracks)

    async def pick_random(self) -> Optional[str]:
        """Lấy bài tiếp theo theo round-robin trực tiếp, không qua buffer/prefetch.
        Xử lý đồng bộ ngay khi gọi — trả về path sẵn sàng phát hoặc None."""
        pool_size = self._pool_size()
        if pool_size == 0:
            return None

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

    async def prefetch_next(self) -> Optional[str]:
        """Giữ lại API cũ để tương thích (không làm gì cả)."""
        return None