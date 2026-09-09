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

── Fix bug "nhạc nhảy bài sớm / tốc độ không ổn định" (2026-09-09) ─────
Log thật xác nhận: lỗi CHỈ xảy ra với file tải từ kênh Telegram (tg_*),
file tải từ BGMUSIC_URLS (url_*) luôn phát đúng, đủ độ dài. Nguyên nhân:
file Telegram trả về giữ nguyên định dạng gốc (mp3/m4a) do Telegram tự
encode lại, nhiều khả năng THIẾU/LỆCH metadata `duration` trong container
— pytgcalls (core ffmpeg.py::check_stream()) khi ffprobe không thấy field
`duration` sẽ coi file đó là LIVE STREAM thay vì file có độ dài cố định,
khiến lớp native (ntgcalls) tính nhịp đọc/mốc kết thúc sai → kết thúc
sớm bất thường (đôi khi bắn "hết bài" 2 lần liền) + audio dồn/tốc độ
không ổn định.

Fix: `_download_telegram_message()` giờ CONVERT NGAY file gốc sang .wav
chuẩn 48kHz/stereo (PYTGCALLS_RATE/CHANNELS, xem core/audio_convert.py)
bằng ffmpeg — ffmpeg tự mux RIFF header .wav với duration ĐÚNG 100% (đếm
byte thật lúc ghi), nên pytgcalls không còn hiểu nhầm live-stream nữa.
File gốc bị xoá ngay sau khi convert xong, chỉ giữ đúng 1 bản .wav.

Dọn cache theo yêu cầu Zosh 2026-09-09: vì .wav (PCM thô) nặng hơn nhiều
so với mp3/m4a gốc, KHÔNG cache dài hạn file .wav của nguồn Telegram như
nguồn URL — pick_random() tự xoá file .wav của LƯỢT TRƯỚC (coi như đã
phát xong, dù hết tự nhiên hay bị tin mới ngắt giữa chừng) ngay khi được
gọi xin bài KẾ TIẾP, tránh dồn dung lượng /tmp khi phát tuần tự liên tục.
Đánh đổi: mỗi lần bài đó quay lại vòng round-robin phải tải+convert lại
từ đầu — chấp nhận được vì nhạc nền phát ngầm, không cần tức thời. Nguồn
URL KHÔNG bị đụng gì (vẫn cache vĩnh viễn, tải 1 lần dùng lại mãi như cũ).
"""
import asyncio
import hashlib
import os
from typing import List, Optional

import requests

import config
from core.audio_convert import PYTGCALLS_RATE, PYTGCALLS_CHANNELS
from logger import get_logger

log = get_logger("background_music")

_AUDIO_EXTS = (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac", ".opus")
_CACHE_DIR = "/tmp/bgmusic_cache"
_DOWNLOAD_TIMEOUT = 30   # giây — nhạc/quảng cáo thường vài MB, không cần lâu hơn
_TELEGRAM_SCAN_LIMIT = 500   # quét tối đa bấy nhiêu tin gần nhất trong kênh nhạc
_FFMPEG_CONVERT_TIMEOUT = 60.0   # giây — đủ dư cho 1 bài nhạc vài phút


class BackgroundMusicLibrary:
    def __init__(self, telethon_client=None):
        """telethon_client: userbot client (đã login) — CHỈ cần nếu dùng
        nguồn kênh Telegram (config.BGMUSIC_TELEGRAM_CHANNEL). Không dùng
        nguồn này thì truyền None cũng được, không ảnh hưởng gì."""
        self._url_tracks: List[str] = []          # đã tải sẵn, local path, sync
        self._client = telethon_client
        self._tg_channel_entity = None
        self._tg_message_ids: List[int] = []       # CHƯA tải, chỉ lưu ID
        self._seq_index = 0                        # index tuần tự (round-robin)
        # Path file .wav (đã convert) của bài Telegram LƯỢT TRƯỚC — dọn ở
        # đầu pick_random() lượt kế (xem docstring đầu file, mục "Dọn cache").
        # CHỈ theo dõi nguồn Telegram — nguồn URL cache vĩnh viễn, không đụng.
        self._last_tg_wav_path: Optional[str] = None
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

    async def _convert_to_wav(self, src_path: str, dest_path: str) -> bool:
        """Convert 1 file audio bất kỳ (mp3/m4a/...) sang .wav chuẩn
        PYTGCALLS_RATE/CHANNELS bằng ffmpeg. ffmpeg tự mux RIFF header .wav
        với duration ĐÚNG 100% (đếm byte thật lúc ghi xong) — khắc phục
        đúng nguyên nhân bug "nhạc nhảy bài sớm/tốc độ không ổn định" (xem
        docstring đầu file): file gốc Telegram thiếu/lệch metadata duration
        khiến pytgcalls hiểu nhầm live-stream.

        Trả False nếu ffmpeg lỗi/timeout — caller tự fallback phát file gốc
        thay vì chặn hẳn bài đó."""
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", src_path,
            "-ar", str(PYTGCALLS_RATE), "-ac", str(PYTGCALLS_CHANNELS),
            "-f", "wav", dest_path,
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=_FFMPEG_CONVERT_TIMEOUT)
        except Exception as e:
            log.warning(f"[BackgroundMusic] Lỗi chạy ffmpeg convert WAV '{src_path}': {e}")
            return False
        if proc.returncode != 0 or not os.path.exists(dest_path):
            log.warning(f"[BackgroundMusic] ffmpeg convert WAV lỗi (code {proc.returncode}) "
                        f"'{src_path}': {stderr.decode(errors='ignore')[:300]}")
            return False
        return True

    async def _download_telegram_message(self, message_id: int) -> Optional[str]:
        """Tải 1 tin nhạc từ kênh Telegram + convert NGAY sang .wav chuẩn
        (xem _convert_to_wav) — không cache dài hạn, gọi lại là tải mới mỗi
        lần (xem docstring đầu file, mục "Dọn cache")."""
        try:
            msg = await self._client.get_messages(self._tg_channel_entity, ids=message_id)
            if not msg:
                log.warning(f"[BackgroundMusic] Tin nhắn nhạc id={message_id} không còn tồn tại "
                            f"(có thể đã bị xoá khỏi kênh) — bỏ qua.")
                return None
            os.makedirs(_CACHE_DIR, exist_ok=True)
            ext = msg.file.ext if (msg.file and msg.file.ext) else ".mp3"
            raw_path = os.path.join(_CACHE_DIR, f"tg_{message_id}_raw{ext}")
            await self._client.download_media(msg, file=raw_path)
        except Exception as e:
            log.warning(f"[BackgroundMusic] Không tải được tin nhắn nhạc id={message_id}: {e}")
            return None

        wav_path = os.path.join(_CACHE_DIR, f"tg_{message_id}.wav")
        converted = await self._convert_to_wav(raw_path, wav_path)
        if converted:
            try:
                os.remove(raw_path)   # chỉ giữ đúng 1 bản .wav, không cần file gốc nữa
            except OSError:
                pass
            log.info(f"[BackgroundMusic] Đã tải + convert WAV nhạc kênh Telegram (msg id={message_id}).")
            return wav_path
        # Convert lỗi (hiếm) — fallback phát file gốc thay vì bỏ hẳn bài.
        log.warning(f"[BackgroundMusic] Convert WAV lỗi (msg id={message_id}) — fallback phát file gốc.")
        return raw_path

    def _cleanup_last_tg_file(self) -> None:
        """Xoá file .wav (đã convert) của bài Telegram LƯỢT TRƯỚC — coi như
        đã phát xong (hết tự nhiên hoặc bị tin mới ngắt giữa chừng) tính từ
        lúc pick_random() được gọi xin bài KẾ TIẾP. CHỈ áp dụng nguồn
        Telegram (tải+convert lại mỗi lượt) — KHÔNG đụng cache nguồn URL
        (self._url_tracks, cache vĩnh viễn dùng lại nhiều lần như cũ)."""
        path = self._last_tg_wav_path
        self._last_tg_wav_path = None
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError as e:
                log.warning(f"[BackgroundMusic] Không xoá được cache cũ '{path}': {e}")

    async def pick_random(self) -> Optional[str]:
        """Trả về path 1 file audio tuần tự (round-robin) — đã có sẵn trên
        đĩa, sẵn sàng để VoiceManager.play_file() dùng ngay — hoặc None nếu
        không có nguồn nào (tính năng tắt).

        Thứ tự pool: Telegram message IDs trước, sau đó URL tracks.
        Hết pool thì quay lại đầu. Giữ tên pick_random để tương thích chỗ gọi.
        """
        self._cleanup_last_tg_file()   # dọn cache bài Telegram lượt trước (đã phát xong)
        tg_count = len(self._tg_message_ids)
        url_count = len(self._url_tracks)
        pool_size = tg_count + url_count
        if pool_size == 0:
            return None
        idx = self._seq_index % pool_size
        self._seq_index = (self._seq_index + 1) % pool_size
        if idx < tg_count:
            message_id = self._tg_message_ids[idx]
            path = await self._download_telegram_message(message_id)
            self._last_tg_wav_path = path   # nhớ để dọn ở lượt kế
            return path
        return self._url_tracks[idx - tg_count]
