# -*- coding: utf-8 -*-
"""
core/background_music.py — Danh sách nhạc nền/quảng cáo audio, phát TUẦN TỰ
(round-robin) khi hàng đợi tin hết (xem NewsEngine._play_background_music()). Có
tin mới về là ngắt NGAY, không đợi hết bài nhạc (xem
NewsEngine.handle_new_message()).

Nguồn (dùng chung 1 pool, phát tuần tự theo thứ tự) — [v0.6.4] CHỈ CÒN 1
kênh Telegram DUY NHẤT trong config.BGMUSIC_TELEGRAM_CHANNEL, đọc CẢ 2
kiểu nội dung trong đó:
  1. File audio đính kèm (giữ nguyên từ trước — tải + convert khi cần).
  2. Link URL nhạc dán TRỰC TIẾP trong nội dung tin nhắn — KHÔNG bắt buộc
     format cố định: 1 tin nhiều link (mỗi link 1 dòng hoặc cách nhau bởi
     khoảng trắng) hoặc 1 tin 1 link đều được, tự dò bằng regex bắt mọi
     chuỗi bắt đầu http(s)://.
Đã BỎ HẲN biến env BGMUSIC_URLS (link cấu hình cứng, đổi/thêm phải
redeploy) — quản lý nhạc chỉ còn đúng 1 nơi: kênh Telegram này.

[v0.7.2] CÙNG kênh Telegram này còn dùng để lưu ẢNH/VIDEO QUẢNG CÁO —
quét + theo dõi RIÊNG (pool + round-robin độc lập với nhạc, KHÔNG trộn
chung), dùng cho tính năng đăng 1 media quảng cáo (ảnh HOẶC video) trước
mỗi bản audio tổng hợp (xem core/news_digest.py::NewsDigestBuffer). Tái
dùng đúng client + live-listener của kênh này, không dựng thêm bộ quét
riêng.

[v0.7.3] Ảnh (.jpg) và video (.mp4) quảng cáo dùng CHUNG 1 pool
round-robin duy nhất (`_tg_ad_media`, mỗi phần tử là (message_id, type)),
xen kẽ đúng theo THỨ TỰ ĐĂNG lên kênh nguồn (bro tự sắp xếp thứ tự ảnh/
video ở kênh nguồn theo ý muốn, bot chỉ phát tuần tự đúng thứ tự đó —
KHÔNG random).

Quét toàn bộ (tối đa 500 tin gần nhất) đúng 1 lần lúc khởi động
(load_telegram_source(), gọi từ main.py) để có baseline, SAU ĐÓ tự lắng
nghe tin nhắn MỚI trong kênh này (Telethon NewMessage) để nhận file/link
nhạc đăng thêm NGAY LẬP TỨC — không cần restart hay redeploy app.

Đã BỎ hoàn toàn cơ chế prefetch/ready_buffer ngầm — tải và convert
trực tiếp khi cần phát nhạc để tránh vấp/dồn tiếng/tua nhanh do tranh chấp CPU.
Cache nhạc nền được GIỮ LẠI giữa các lần restart/deploy (chỉ dọn LRU khi
vượt ngưỡng dung lượng, xem _check_and_cleanup_cache). Không còn clear
toàn bộ lúc khởi động.
"""
import asyncio
import glob
import hashlib
import os
import re
from typing import List, Optional

import requests
from telethon import events

import config
from logger import get_logger
from core.audio_convert import convert_file_to_wav48k, PYTGCALLS_RATE
from core.fast_telethon import download_media_fast

log = get_logger("background_music")

_AUDIO_EXTS = (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac", ".opus")
_CACHE_DIR = "/tmp/bgmusic_cache"
_DOWNLOAD_TIMEOUT = 30   # giây — nhạc/quảng cáo thường vài MB, không cần lâu hơn
_TELEGRAM_SCAN_LIMIT = 500   # quét tối đa bấy nhiêu tin gần nhất trong kênh nhạc
_MAX_CACHE_SIZE_MB = 80    # [v0.9.18] Giảm 300→80MB — tránh OOM Railway ~1GB
_MAX_DOWNLOAD_BYTES = 12 * 1024 * 1024  # Bỏ qua file nén >12MB (WAV 48k stereo sẽ ~3–4×)
# [v0.6.4] Bắt link nhạc dán trong nội dung tin — flexible, không ép format:
# khớp mọi chuỗi bắt đầu http(s):// tới khi gặp khoảng trắng/xuống dòng.
_URL_RE = re.compile(r"https?://\S+")


def _extract_urls(text: Optional[str]) -> List[str]:
    """Tách TẤT CẢ link http(s) có trong 1 đoạn text — 1 tin có thể có
    nhiều link (mỗi link 1 dòng hay cách nhau bởi khoảng trắng đều được)
    hoặc chỉ 1 link, không bắt buộc format cố định."""
    if not text:
        return []
    return _URL_RE.findall(text)


def _is_jpg_image(msg) -> bool:
    """[v0.7.2] Nhận diện ảnh .jpg — CẢ 2 kiểu Telegram cho phép gửi:
    (1) gửi như "Photo" (msg.photo, Telegram LUÔN nén thành jpeg khi gửi
    kiểu này bất kể định dạng gốc), (2) gửi như "File" (msg.document,
    mime_type image/jpeg — giữ nguyên chất lượng gốc). Chỉ nhận .jpg/.jpeg
    theo đúng yêu cầu, KHÔNG nhận .png/.webp/... để tránh lẫn ảnh khác
    mục đích vô tình đăng vào kênh nhạc."""
    if msg.photo:
        return True
    if msg.document and msg.document.mime_type == "image/jpeg":
        return True
    return False


def _is_video_ad(msg) -> bool:
    """[v0.7.3] Nhận diện video quảng cáo — msg.video (Telegram gửi kiểu
    "Video") hoặc msg.document mime_type video/mp4 (gửi kiểu "File").
    Chỉ nhận mp4 theo đúng yêu cầu, tương tự cách _is_jpg_image() chỉ
    nhận .jpg/.jpeg — tránh lẫn video định dạng khác chưa test."""
    if msg.video:
        return True
    if msg.document and msg.document.mime_type == "video/mp4":
        return True
    return False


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
        # [v0.6.9] Không còn clear_cache() lúc khởi động — giữ cache giữa
        # các lần restart/deploy để bài nhạc đã convert sẵn phát ngay,
        # giảm spike CPU + hiện tượng khựng/tua nhanh lần đầu. Chỉ dọn
        # LRU khi vượt _MAX_CACHE_SIZE_MB (gọi trong _finish_convert).

        self._client = telethon_client
        self._tg_channel_entity = None
        self._tg_message_ids: List[int] = []       # CHƯA tải, chỉ lưu ID (file audio đính kèm)
        self._tg_urls: List[str] = []               # [v0.6.4] link nhạc dán trong nội dung tin
        self._seq_index = 0                        # index tuần tự (round-robin) — nhạc
        self._live_listener_registered = False

        # [v0.7.3] Pool MEDIA QUẢNG CÁO (ảnh + video GỘP CHUNG 1 pool,
        # xen kẽ theo thứ tự đăng) — HOÀN TOÀN riêng, round-robin độc
        # lập với nhạc (KHÔNG dùng chung self._seq_index). Mỗi phần tử:
        # (message_id, "image" | "video").
        self._tg_ad_media: List[tuple] = []
        self._ad_seq_index = 0

    async def load_telegram_source(self) -> None:
        """Quét kênh Telegram chứa nhạc — gọi 1 lần lúc khởi động để có
        baseline (file audio đính kèm + link nhạc dán trong nội dung tin),
        sau đó tự đăng ký lắng nghe tin MỚI (xem _register_live_listener())
        để nhận file/link đăng thêm SAU đó ngay lập tức, không cần restart."""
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
        urls: List[str] = []
        seen_urls = set()
        ad_media = []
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
                elif _is_jpg_image(msg):
                    ad_media.append((msg.id, "image"))
                elif _is_video_ad(msg):
                    ad_media.append((msg.id, "video"))
                for url in _extract_urls(msg.message):
                    if url not in seen_urls:
                        seen_urls.add(url)
                        urls.append(url)
        except Exception as e:
            log.warning(f"[BackgroundMusic] Lỗi quét kênh nhạc: {e}")
            return
        self._tg_message_ids = ids
        self._tg_urls = urls
        self._seq_index = 0
        # [v0.7.2/v0.7.3] Media quảng cáo (ảnh + video xen kẽ CHUNG 1
        # pool) quét theo thứ tự CŨ -> MỚI (Telethon iter_messages mặc
        # định mới nhất trước) để phát tuần tự đúng thứ tự đăng lên kênh
        # nguồn — đảo lại danh sách.
        self._tg_ad_media = list(reversed(ad_media))
        self._ad_seq_index = 0
        n_images = sum(1 for _, t in ad_media if t == "image")
        n_videos = sum(1 for _, t in ad_media if t == "video")
        log.info(f"[BackgroundMusic] Quét kênh nhạc '{config.BGMUSIC_TELEGRAM_CHANNEL}': "
                 f"{len(ids)} file audio + {len(urls)} link nhạc + {n_images} ảnh quảng cáo "
                 f"+ {n_videos} video quảng cáo (tổng {self._pool_size()} bài nhạc).")
        self._register_live_listener()

    def _register_live_listener(self) -> None:
        """[v0.6.4] Lắng nghe tin nhắn MỚI trong kênh nhạc để tự thêm
        file/link nhạc đăng SAU lúc khởi động vào pool ngay lập tức —
        không cần restart/redeploy app. Chỉ đăng ký ĐÚNG 1 LẦN (phòng khi
        load_telegram_source() lỡ bị gọi lại nhiều lần)."""
        if self._live_listener_registered or not self._client or not self._tg_channel_entity:
            return
        self._live_listener_registered = True

        @self._client.on(events.NewMessage(chats=self._tg_channel_entity))
        async def _on_new_music_message(event):
            msg = event.message
            if msg.voice:
                return
            is_audio = bool(msg.audio) or (
                msg.document and msg.document.mime_type
                and msg.document.mime_type.startswith("audio/")
            )
            added_audio = 0
            added_ad_media = 0
            existing_ad_ids = {mid for mid, _ in self._tg_ad_media}
            if is_audio and msg.id not in self._tg_message_ids:
                self._tg_message_ids.append(msg.id)
                added_audio = 1
            elif _is_jpg_image(msg) and msg.id not in existing_ad_ids:
                self._tg_ad_media.append((msg.id, "image"))   # tin mới -> nối vào CUỐI, đúng thứ tự đăng
                added_ad_media = 1
            elif _is_video_ad(msg) and msg.id not in existing_ad_ids:
                self._tg_ad_media.append((msg.id, "video"))   # tin mới -> nối vào CUỐI, đúng thứ tự đăng
                added_ad_media = 1
            added_urls = 0
            for url in _extract_urls(msg.message):
                if url not in self._tg_urls:
                    self._tg_urls.append(url)
                    added_urls += 1
            if added_audio or added_urls or added_ad_media:
                log.info(f"[BackgroundMusic] Tin mới trong kênh nhạc: "
                         f"+{added_audio} file audio, +{added_urls} link, +{added_ad_media} media quảng cáo "
                         f"(tổng pool nhạc: {self._pool_size()} bài, media quảng cáo: {len(self._tg_ad_media)}).")

    async def _download_telegram_message(self, message_id: int) -> Optional[str]:
        """Tải + convert trực tiếp khi được gọi."""
        cache_key = f"tg_{message_id}"
        existing = glob.glob(os.path.join(_CACHE_DIR, f"{cache_key}_converted.wav"))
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
            raw_dest = os.path.join(_CACHE_DIR, f"{cache_key}_raw{ext}")

            path = await download_media_fast(self._client, msg, raw_dest)
            if not path or not os.path.exists(path):
                return None

            return await self._finish_convert(path, cache_key)
        except Exception as e:
            log.warning(f"[BackgroundMusic] Không tải/convert được tin nhắn nhạc id={message_id}: {e}")
            return None

    async def _download_url_track(self, url: str) -> Optional[str]:
        """[v0.6.4] Tải + convert 1 link nhạc dán trong tin nhắn — TƯƠNG TỰ
        _download_telegram_message() nhưng nguồn là HTTP request thay vì
        Telethon download. Cache theo hash của URL (không tải lại nếu đã
        có sẵn), request chạy trong thread riêng (asyncio.to_thread) để
        không block event loop chính lúc đang phát audio kênh khác."""
        cache_key = "url_" + hashlib.sha1(url.encode()).hexdigest()[:16]
        existing = glob.glob(os.path.join(_CACHE_DIR, f"{cache_key}_converted.wav"))
        if existing:
            os.utime(existing[0], None)
            return existing[0]
        ext = os.path.splitext(url.split("?")[0].split("#")[0])[1].lower()
        if ext not in _AUDIO_EXTS:
            ext = ".mp3"
        raw_dest = os.path.join(_CACHE_DIR, f"{cache_key}_raw{ext}")
        try:
            os.makedirs(_CACHE_DIR, exist_ok=True)
            resp = await asyncio.to_thread(requests.get, url, timeout=_DOWNLOAD_TIMEOUT, stream=True)
            resp.raise_for_status()
            cl = resp.headers.get("Content-Length")
            if cl and int(cl) > _MAX_DOWNLOAD_BYTES:
                log.warning(f"[BackgroundMusic] Bỏ link nhạc quá lớn ({int(cl)//(1024*1024)}MB > "
                            f"{_MAX_DOWNLOAD_BYTES//(1024*1024)}MB): {url[:80]}")
                return None
            buf = bytearray()
            for chunk in resp.iter_content(chunk_size=256 * 1024):
                if not chunk:
                    continue
                buf.extend(chunk)
                if len(buf) > _MAX_DOWNLOAD_BYTES:
                    log.warning(f"[BackgroundMusic] Bỏ link nhạc vượt {_MAX_DOWNLOAD_BYTES//(1024*1024)}MB: {url[:80]}")
                    return None
            with open(raw_dest, "wb") as f:
                f.write(buf)
            del buf
        except Exception as e:
            log.warning(f"[BackgroundMusic] Không tải được link nhạc '{url}': {e}")
            return None
        return await self._finish_convert(raw_dest, cache_key)

    async def _finish_convert(self, raw_path: str, cache_key: str) -> Optional[str]:
        """Convert raw -> WAV 48k + volume (1 lần) — tránh tạo thêm vol_*.wav."""
        # [v0.9.18] Chặn raw quá lớn trước convert (Telegram document).
        try:
            if os.path.getsize(raw_path) > _MAX_DOWNLOAD_BYTES:
                log.warning(f"[BackgroundMusic] Bỏ file raw quá lớn "
                            f"({os.path.getsize(raw_path)//(1024*1024)}MB): {cache_key}")
                try:
                    os.remove(raw_path)
                except OSError:
                    pass
                return None
        except OSError:
            pass

        from config import BGMUSIC_VOLUME
        wav_dest = os.path.join(_CACHE_DIR, f"{cache_key}_converted.wav")
        # max_seconds=180 — cắt bài quá dài, giảm RAM/disk WAV 48k stereo
        ok = await convert_file_to_wav48k(
            raw_path, wav_dest, volume=BGMUSIC_VOLUME, max_seconds=180)

        if os.path.exists(raw_path):
            try:
                os.remove(raw_path)
            except OSError:
                pass

        if ok and os.path.exists(wav_dest):
            log.info(f"[BackgroundMusic] Đã convert nhạc ({cache_key}) -> WAV "
                     f"{PYTGCALLS_RATE // 1000}kHz vol={BGMUSIC_VOLUME}.")
            self._check_and_cleanup_cache()
            return wav_dest
        return None

    def _pool_size(self) -> int:
        return len(self._tg_message_ids) + len(self._tg_urls)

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
                url = self._tg_urls[idx - tg_count]
                path = await self._download_url_track(url)
                if path and os.path.exists(path):
                    return path
        return None

    async def _download_telegram_ad_media(self, message_id: int, media_type: str) -> Optional[str]:
        """[v0.7.2/v0.7.3] Tải THÔ ảnh/video quảng cáo — KHÔNG convert
        (khác hẳn nhạc, ảnh/video không cần qua ffmpeg), cache trực tiếp
        file gốc. media_type: "image" -> .jpg, "video" -> .mp4."""
        ext = ".jpg" if media_type == "image" else ".mp4"
        cache_path = os.path.join(_CACHE_DIR, f"ad_{message_id}{ext}")
        if os.path.exists(cache_path):
            os.utime(cache_path, None)
            return cache_path
        try:
            msg = await self._client.get_messages(self._tg_channel_entity, ids=message_id)
            if not msg:
                log.warning(f"[BackgroundMusic] Tin nhắn media quảng cáo id={message_id} không còn tồn tại.")
                return None
            os.makedirs(_CACHE_DIR, exist_ok=True)
            path = await download_media_fast(self._client, msg, cache_path)
            if not path or not os.path.exists(path):
                return None
            self._check_and_cleanup_cache()
            return path
        except Exception as e:
            log.warning(f"[BackgroundMusic] Không tải được media quảng cáo id={message_id} "
                        f"({media_type}): {e}")
            return None

    async def pick_next_ad_media(self) -> Optional[str]:
        """[v0.7.3] Lấy media quảng cáo (ẢNH hoặc VIDEO) TIẾP THEO theo
        round-robin (tuần tự, KHÔNG random, xen kẽ đúng thứ tự đăng lên
        kênh nguồn — tự sắp xếp thứ tự ở kênh nguồn theo ý muốn) — dùng
        cho NewsDigestBuffer, đăng trước mỗi bản audio tổng hợp. Trả về
        None nếu kênh nhạc chưa có ảnh/video nào (bỏ qua đăng, không chặn
        việc đăng audio) — không coi là lỗi."""
        pool_size = len(self._tg_ad_media)
        if pool_size == 0:
            return None
        for _ in range(pool_size):
            idx = self._ad_seq_index % pool_size
            self._ad_seq_index = (self._ad_seq_index + 1) % pool_size
            message_id, media_type = self._tg_ad_media[idx]
            path = await self._download_telegram_ad_media(message_id, media_type)
            if path and os.path.exists(path):
                return path
        return None