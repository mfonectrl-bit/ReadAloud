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
"""
import glob
import hashlib
import os
from typing import List, Optional

import requests

import config
from logger import get_logger
from core.audio_convert import convert_file_to_wav48k

log = get_logger("background_music")

_AUDIO_EXTS = (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac", ".opus")
_CACHE_DIR = "/tmp/bgmusic_cache"
_DOWNLOAD_TIMEOUT = 30   # giây — nhạc/quảng cáo thường vài MB, không cần lâu hơn
_TELEGRAM_SCAN_LIMIT = 500   # quét tối đa bấy nhiêu tin gần nhất trong kênh nhạc


class BackgroundMusicLibrary:

    class BackgroundMusicLibrary:
    @staticmethod
    def clear_cache() -> None:
        """Xóa toàn bộ file cache nhạc nền cũ khi khởi động."""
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
        self.clear_cache()  # <--- TỰ ĐỘNG DỌN CACHE CŨ TẠI ĐÂY

        self._url_tracks: List[str] = []          # đã tải sẵn, local path, sync
        self._client = telethon_client
        self._tg_channel_entity = None
        self._tg_message_ids: List[int] = []       # CHƯA tải, chỉ lưu ID
        self._seq_index = 0                        # index tuần tự (round-robin)
        self._download_urls()
        self._prefetched_path: Optional[str] = None
        total = len(self._url_tracks) + len(self._tg_message_ids)
        if total:
            log.info(f"[BackgroundMusic] Sẵn sàng {total} bài nhạc nền/quảng cáo "
                     f"({len(self._url_tracks)} từ URL, {len(self._tg_message_ids)} chờ quét kênh Telegram).")
            
    def __init__(self, telethon_client=None):
        """telethon_client: userbot client (đã login) — CHỈ cần nếu dùng
        nguồn kênh Telegram (config.BGMUSIC_TELEGRAM_CHANNEL). Không dùng
        nguồn này thì truyền None cũng được, không ảnh hưởng gì."""
        self._url_tracks: List[str] = []          # đã tải sẵn, local path, sync
        self._client = telethon_client
        self._tg_channel_entity = None
        self._tg_message_ids: List[int] = []       # CHƯA tải, chỉ lưu ID
        self._seq_index = 0                        # index tuần tự (round-robin)
        self._download_urls()
        self._prefetched_path: Optional[str] = None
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
        có client — tính năng chỉ dùng nguồn URL (nếu có)."""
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

    async def _download_telegram_message(self, message_id: int) -> Optional[str]:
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
            wav_dest = os.path.join(_CACHE_DIR, f"tg_{message_id}_converted.wav")
            
            # Tải file gốc về
            path = await self._client.download_media(msg, file=raw_dest)
            if not path or not os.path.exists(path):
                return None
                
            # Convert sang định dạng WAV 48kHz Stereo chuẩn
            ok = await convert_file_to_wav48k(path, wav_dest)
            
            # Dọn dẹp file raw sau khi convert xong
            if os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass

            if ok and os.path.exists(wav_dest):
                log.info(f"[BackgroundMusic] Đã tải và chuẩn hóa nhạc Telegram (msg id={message_id}) -> WAV 48kHz.")
                return wav_dest
            return None
        except Exception as e:
            log.warning(f"[BackgroundMusic] Không tải/convert được tin nhắn nhạc id={message_id}: {e}")
            return None

    async def prefetch_next(self) -> Optional[str]:
            """Tải trước bài nhạc nền tiếp theo vào cache để chuẩn bị phát ngay."""
            tg_count = len(self._tg_message_ids)
            url_count = len(self._url_tracks)
            pool_size = tg_count + url_count
            if pool_size == 0:
                self._prefetched_path = None
                return None

            # Lấy index tuần tự tiếp theo nhưng chưa tăng self._seq_index vội (hoặc tính trước)
            idx = self._seq_index % pool_size
            if idx < tg_count:
                message_id = self._tg_message_ids[idx]
                self._prefetched_path = await self._download_telegram_message(message_id)
            else:
                self._prefetched_path = self._url_tracks[idx - tg_count]
            return self._prefetched_path

    async def pick_random(self) -> Optional[str]:
        """Lấy bài nhạc nền đã prefetch sẵn. Nếu chưa prefetch thì mới tải."""
        if self._prefetched_path:
            path = self._prefetched_path
            self._prefetched_path = None
            # Tăng index tuần tự sau khi đã sử dụng file prefetch
            tg_count = len(self._tg_message_ids)
            url_count = len(self._url_tracks)
            pool_size = tg_count + url_count
            if pool_size > 0:
                self._seq_index = (self._seq_index + 1) % pool_size
            return path

        # Fallback nếu chưa prefetch
        tg_count = len(self._tg_message_ids)
        url_count = len(self._url_tracks)
        pool_size = tg_count + url_count
        if pool_size == 0:
            return None
        idx = self._seq_index % pool_size
        self._seq_index = (self._seq_index + 1) % pool_size
        if idx < tg_count:
            message_id = self._tg_message_ids[idx]
            return await self._download_telegram_message(message_id)
        return self._url_tracks[idx - tg_count]
