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
import asyncio
import glob
import hashlib
import os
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
        self._download_urls()
        # LƯU TASK ĐANG PREFETCH (thay vì lưu string path)
        self._prefetch_task: Optional[asyncio.Task] = None
        self._prefetch_message_id: Optional[int] = None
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
        """Tải + convert ĐẦY ĐỦ, ĐỒNG BỘ (dùng cho nhánh fallback khi chưa
        từng gọi prefetch_next() — lúc đó không có track nào khác đang phát
        song song nên chạy đồng bộ ở đây không gây tranh CPU với audio
        real-time)."""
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

            # --- TĂNG TỐC TẢI TỪ TELEGRAM BẰNG FAST TELETHON ---
            path = await download_media_fast(self._client, msg, raw_dest)
            if not path or not os.path.exists(path):
                return None

            return await self._finish_convert(path, message_id)
        except Exception as e:
            log.warning(f"[BackgroundMusic] Không tải/convert được tin nhắn nhạc id={message_id}: {e}")
            return None

    async def _finish_convert(self, raw_path: str, message_id: int) -> Optional[str]:
        """Convert file raw -> WAV 48kHz chuẩn (ffmpeg, CPU-bound). Tách
        riêng khỏi bước tải để prefetch_next() có thể CHỈ tải trong lúc
        đang phát (network-bound, nhẹ CPU hơn), rồi convert ĐÚNG lúc
        pick_random() cần dùng — lúc đó track trước đã phát xong, không còn
        tranh CPU với luồng audio real-time nữa.

        [Lý do sửa] Trên Railway Free/Hobby (CPU thấp/shared): chạy
        download đa luồng (FastTelethon) + ffmpeg convert CÙNG LÚC trong
        background Task trong khi track hiện tại đang phát → tranh CPU với
        luồng đẩy audio real-time → rớt frame → tgcalls tự đẩy nhanh lại để
        bắt kịp mốc thời gian → nghe như "khựng rồi tăng tốc kiểu
        livestream". Tách convert ra khỏi prefetch để giảm tranh CPU đúng
        lúc đang phát (CHƯA verify được bằng log thật trên Railway — cần
        nghe thử lại sau khi deploy bản này để xác nhận hết hẳn hay chỉ đỡ
        hơn)."""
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

    async def _prefetch_telegram_raw(self, message_id: int):
        """CHỈ tải RAW (FastTelethon đa luồng) — KHÔNG convert ở đây (xem
        docstring _finish_convert() lý do). Trả về tuple:
          ("ready", wav_path)  — đã có sẵn cache converted, dùng luôn.
          ("raw", raw_path)    — mới tải xong raw, pick_random() sẽ tự convert.
          (None, None)         — lỗi tải."""
        existing = glob.glob(os.path.join(_CACHE_DIR, f"tg_{message_id}_converted.wav"))
        if existing:
            return ("ready", existing[0])
        try:
            msg = await self._client.get_messages(self._tg_channel_entity, ids=message_id)
            if not msg:
                log.warning(f"[BackgroundMusic] Tin nhắn nhạc id={message_id} không còn tồn tại.")
                return (None, None)
            os.makedirs(_CACHE_DIR, exist_ok=True)

            ext = msg.file.ext if (msg.file and msg.file.ext) else ".mp3"
            raw_dest = os.path.join(_CACHE_DIR, f"tg_{message_id}_raw{ext}")

            path = await download_media_fast(self._client, msg, raw_dest)
            if not path or not os.path.exists(path):
                return (None, None)
            return ("raw", path)
        except Exception as e:
            log.warning(f"[BackgroundMusic] Prefetch (tải raw) lỗi tin nhắn id={message_id}: {e}")
            return (None, None)

    async def prefetch_next(self) -> Optional[str]:
        """Kích hoạt Task tải ngầm bài tiếp theo (CHỈ tải, KHÔNG convert —
        xem _finish_convert())."""
        tg_count = len(self._tg_message_ids)
        url_count = len(self._url_tracks)
        pool_size = tg_count + url_count
        if pool_size == 0:
            return None

        # Nếu đã có 1 task prefetch đang chạy/hoàn thành -> không tạo lại
        if self._prefetch_task and not self._prefetch_task.done():
            return None

        idx = self._seq_index % pool_size
        self._seq_index = (self._seq_index + 1) % pool_size

        # Tạo Task chạy ngầm thực sự cho Telegram / URL
        if idx < tg_count:
            message_id = self._tg_message_ids[idx]
            self._prefetch_message_id = message_id
            self._prefetch_task = asyncio.create_task(self._prefetch_telegram_raw(message_id))
        else:
            url_path = self._url_tracks[idx - tg_count]
            self._prefetch_message_id = None
            # Tạo task giả lập trả về path cho URL (nguồn URL không convert
            # trước, giữ nguyên hành vi cũ — play_file() tự xử lý format)
            fut = asyncio.Future()
            fut.set_result(("ready", url_path))
            self._prefetch_task = fut

        return None

    async def pick_random(self) -> Optional[str]:
        """Lấy bài nhạc đã prefetch. Đợi task tải hoàn tất nếu chưa xong,
        rồi convert (nếu cần) NGAY LÚC NÀY — lúc track trước đã phát xong,
        không còn tranh CPU với audio real-time."""
        result = None
        prefetch_message_id = self._prefetch_message_id
        if self._prefetch_task:
            try:
                result = await self._prefetch_task
            except Exception as e:
                log.warning(f"[BackgroundMusic] Prefetch task lỗi: {e}")
            finally:
                self._prefetch_task = None
                self._prefetch_message_id = None

        if result:
            kind, path = result
            if kind == "ready" and path and os.path.exists(path):
                return path
            if kind == "raw" and path and os.path.exists(path) and prefetch_message_id is not None:
                converted = await self._finish_convert(path, prefetch_message_id)
                if converted:
                    return converted

        # Fallback nếu chưa từng gọi prefetch_next() (hoặc prefetch lỗi)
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