# -*- coding: utf-8 -*-
"""
core/voice_manager.py — Quản lý phát audio vào voice chat của NHIỀU kênh
cùng lúc, dùng CHUNG 1 account Telethon (chế độ "shared", xem config.py).

Đã verify (xem PROJECT_STATE.md): 1 account Telethon/PyTgCalls join được
NHIỀU voice chat khác nhau SONG SONG — không có giới hạn "1 lúc 1 kênh".
Mỗi channel_id có 1 "phiên" độc lập (đang phát bài nào, callback khi hết bài
để tự động phát bài kế — dùng cho mode "sequential").

⚠️ LƯU Ý QUAN TRỌNG VỀ THƯ VIỆN pytgcalls:
API của pytgcalls thay đổi khá nhiều giữa các phiên bản (tham khảo project
"AI Voice Chat" đã dùng nó ổn định — copy đúng cách gọi/version pin từ đó
nếu khác với code dưới đây). File này CỐ TÌNH cô lập toàn bộ lời gọi
pytgcalls-specific vào 1 chỗ duy nhất (class VoiceManager) để nếu cần chỉnh
theo đúng version cài trên máy, chỉ phải sửa đúng file này, không lan ra
chỗ khác. Đã pin version cụ thể trong requirements.txt — nếu nâng cấp version,
kiểm tra lại đúng các lời gọi bên dưới trước.

Cách phát: ghi PCM (đã convert 48kHz/stereo) ra file tạm **.wav** (CÓ
header WAV chuẩn — không phải .raw thô, xem chú thích trong play_pcm() lý
do bắt buộc phải có header), phát bằng MediaStream(file_path) — dùng file
thay vì raw byte stream để tương thích rộng nhất giữa các phiên bản
pytgcalls, và để tận dụng cơ chế on_stream_end có sẵn của thư viện cho
việc tự động chuyển bài (mode sequential).
"""
import asyncio
import hashlib
import os
import tempfile
import wave
from typing import Callable, Optional

from pytgcalls import PyTgCalls, filters as pytgcalls_filters
from pytgcalls.types import MediaStream, GroupCallConfig
from telethon.tl.functions.phone import GetGroupCallParticipantsRequest
from telethon.tl.types import InputGroupCall

import config
from core.audio_convert import PYTGCALLS_RATE, PYTGCALLS_CHANNELS, convert_file_to_wav48k
from logger import get_logger

log = get_logger("voice_manager")

# Cache file nhạc nền ĐÃ áp volume — dùng chung thư mục cache với
# core/background_music.py ("/tmp/bgmusic_cache") vì thư mục này đã được
# BackgroundMusicLibrary.clear_cache() dọn sạch mỗi lần khởi động (xem
# background_music.py), nên cache volume ở đây cũng tự "làm mới" mỗi lần
# deploy/redeploy — đúng lúc biến env BGMUSIC_VOLUME (nếu đổi) có hiệu lực.
_BGMUSIC_VOLUME_CACHE_DIR = "/tmp/bgmusic_cache"

# Callback signature: async def on_stream_end(channel_id: int) -> None
StreamEndCallback = Callable[[int], "asyncio.Future"]


class VoiceManagerError(Exception):
    pass


class VoiceManager:
    def __init__(self, telethon_client):
        self._client = telethon_client  # giữ lại để resolve InputPeer khi join_as
        self._app = PyTgCalls(telethon_client)
        self._active_files: dict[int, str] = {}   # channel_id -> temp file đang phát (để dọn dẹp)
        self._on_stream_end: Optional[StreamEndCallback] = None
        self._started = False

    async def _resolve_join_as(self, channel_id: int):
        """Resolve channel_id (int) → InputPeer để truyền vào GroupCallConfig."""
        return await self._client.get_input_entity(channel_id)

    async def get_listeners_count(self, channel_id: int) -> int:
        """[v0.6.0] Kiểm tra số lượng người nghe THỰC SỰ trong Video/Voice Call,
        loại trừ Userbot/Bot chính chủ. Trả về 0 nếu không có ai hoặc call chưa mở.
        """
        try:
            peer = await self._client.get_input_entity(channel_id)
            full_chat = await self._client.get_entity(peer)
            call_info = getattr(full_chat, "call", None)

            # Nếu không tìm thấy call_info từ entity, thử tìm từ đối tượng call của PyTgCalls
            if not call_info and hasattr(self._app, "calls"):
                active_call = getattr(self._app, "calls", {}).get(channel_id)
                if active_call and hasattr(active_call, "full_chat"):
                    call_info = getattr(active_call.full_chat, "call", None)

            if not call_info:
                log.debug(f"[{channel_id}] Không tìm thấy thông tin GroupCall active.")
                return 0

            input_call = InputGroupCall(id=call_info.id, access_hash=call_info.access_hash)

            res = await self._client(GetGroupCallParticipantsRequest(
                call=input_call,
                ids=[],
                sources=[],
                offset="",
                limit=100
            ))

            # Lọc chỉ đếm thành viên thực (không phải bot/userbot hiện tại, chưa thoát)
            real_listeners = [
                p for p in res.participants
                if not getattr(p, "left", False) and not getattr(p, "is_self", False)
            ]

            count = len(real_listeners)
            log.info(f"[{channel_id}] Số người nghe trong Call: {count}")
            return count

        except Exception as e:
            log.warning(f"[{channel_id}] Không lấy được số lượng listener trong call: {e}")
            # Mặc định trả về 1 nếu gặp lỗi API để tránh tự ngắt luồng ngoài ý muốn
            return 1

    def set_stream_end_callback(self, cb: StreamEndCallback) -> None:
        self._on_stream_end = cb

    async def start(self) -> None:
        if self._started:
            return

        @self._app.on_update(pytgcalls_filters.stream_end())
        async def _handle_stream_end(_client, update):
            channel_id = update.chat_id
            self._cleanup_temp_file(channel_id)
            log.info(f"[{channel_id}] Hết bài — trigger callback chuyển bài kế.")
            if self._on_stream_end:
                try:
                    await self._on_stream_end(channel_id)
                except Exception as e:
                    log.error(f"[{channel_id}] Lỗi trong on_stream_end callback: {e}")

        await self._app.start()
        self._started = True
        log.info("[VoiceManager] PyTgCalls đã start.")

    def _cleanup_temp_file(self, channel_id: int) -> None:
        path = self._active_files.pop(channel_id, None)
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass

    async def play_pcm(self, channel_id: int, pcm_bytes: bytes,
                        join_as_channel: bool = True) -> None:
        """Phát 1 đoạn PCM (đã convert 48kHz/16-bit/stereo) vào voice chat của channel_id."""
        self._cleanup_temp_file(channel_id)
        fd, path = tempfile.mkstemp(suffix=".wav", prefix=f"nv_{channel_id}_")
        os.close(fd)
        with wave.open(path, "wb") as wf:
            wf.setnchannels(PYTGCALLS_CHANNELS)
            wf.setsampwidth(2)   # 16-bit = 2 byte/sample
            wf.setframerate(PYTGCALLS_RATE)
            wf.writeframes(pcm_bytes)
        self._active_files[channel_id] = path

        stream = MediaStream(path)

        try:
            config_obj = None
            if join_as_channel:
                join_as = await self._resolve_join_as(channel_id)
                config_obj = GroupCallConfig(join_as=join_as)
            await self._app.play(channel_id, stream, config=config_obj)
            log.info(f"[{channel_id}] Đang phát ({len(pcm_bytes)} bytes PCM).")
        except Exception as e:
            self._cleanup_temp_file(channel_id)
            raise VoiceManagerError(
                f"Không phát được vào channel {channel_id}: {e}\n"
                f"Kiểm tra: (1) account đã được cấp quyền 'Manage Voice "
                f"Chats' ở kênh này chưa, (2) kênh có đang mở voice chat "
                f"hoặc account có quyền tự bật voice chat không."
            ) from e

    async def _get_volume_adjusted_file(self, file_path: str, volume: float) -> str:
        """Trả về đường dẫn file ĐÃ áp volume bằng ffmpeg subprocess."""
        if volume is None or volume == 1.0:
            return file_path
        try:
            os.makedirs(_BGMUSIC_VOLUME_CACHE_DIR, exist_ok=True)
            key = hashlib.sha1(f"{file_path}|{volume}".encode()).hexdigest()[:16]
            out_path = os.path.join(_BGMUSIC_VOLUME_CACHE_DIR, f"vol_{key}.wav")
            if os.path.exists(out_path):
                return out_path
            ok = await convert_file_to_wav48k(file_path, out_path, volume=volume)
            if ok and os.path.exists(out_path):
                return out_path
            log.warning(f"Áp volume={volume} cho '{file_path}' thất bại — phát tạm bằng âm lượng gốc.")
            return file_path
        except Exception as e:
            log.warning(f"Lỗi áp volume cho '{file_path}': {e} — phát tạm bằng âm lượng gốc.")
            return file_path

    async def play_file(self, channel_id: int, file_path: str,
                        join_as_channel: bool = True,
                        volume: float = None) -> None:
        """Phát trực tiếp 1 file audio ĐÃ CÓ SẴN TRÊN ĐĨA (mp3/wav/...)."""
        if volume is None:
            volume = config.BGMUSIC_VOLUME

        play_path = await self._get_volume_adjusted_file(file_path, volume)
        stream = MediaStream(play_path)

        try:
            cfg = None
            if join_as_channel:
                join_as = await self._resolve_join_as(channel_id)
                cfg = GroupCallConfig(join_as=join_as)
            await self._app.play(channel_id, stream, config=cfg)
            log.info(f"[{channel_id}] Đang phát file nhạc nền: {os.path.basename(file_path)} (volume: {int(volume * 100)}%)")
        except Exception as e:
            raise VoiceManagerError(
                f"Không phát được file nhạc nền '{file_path}' vào channel {channel_id}: {e}"
            ) from e

    async def join_silent(self, channel_id: int, seconds: float = 3.0,
                           join_as_channel: bool = True) -> None:
        """Chủ động JOIN voice chat NGAY bằng 1 đoạn PCM im lặng ngắn."""
        num_samples = int(PYTGCALLS_RATE * seconds)
        silence_pcm = b"\x00\x00" * (num_samples * PYTGCALLS_CHANNELS)
        await self.play_pcm(channel_id, silence_pcm, join_as_channel=join_as_channel)

    async def stop(self, channel_id: int) -> None:
        """Dừng phát + rời voice chat của channel_id."""
        self._cleanup_temp_file(channel_id)
        try:
            await self._app.leave_call(channel_id)
        except Exception as e:
            log.warning(f"[{channel_id}] Lỗi khi rời voice chat (có thể đã rời sẵn): {e}")

    async def pause(self, channel_id: int) -> None:
        await self._app.pause(channel_id)

    async def resume(self, channel_id: int) -> None:
        await self._app.resume(channel_id)