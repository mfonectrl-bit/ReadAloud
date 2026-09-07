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

Cách phát: ghi PCM (đã convert 48kHz/stereo) ra file tạm, phát bằng
MediaStream(file_path) — dùng file thay vì raw byte stream để tương thích
rộng nhất giữa các phiên bản pytgcalls, và để tận dụng cơ chế on_stream_end
có sẵn của thư viện cho việc tự động chuyển bài (mode sequential).
"""
import asyncio
import os
import tempfile
from typing import Callable, Optional

from pytgcalls import PyTgCalls, filters as pytgcalls_filters
from pytgcalls.types import MediaStream

from logger import get_logger

log = get_logger("voice_manager")

# Callback signature: async def on_stream_end(channel_id: int) -> None
StreamEndCallback = Callable[[int], "asyncio.Future"]


class VoiceManagerError(Exception):
    pass


class VoiceManager:
    def __init__(self, telethon_client):
        self._app = PyTgCalls(telethon_client)
        self._active_files: dict[int, str] = {}   # channel_id -> temp file đang phát (để dọn dẹp)
        self._on_stream_end: Optional[StreamEndCallback] = None
        self._started = False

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
        """Phát 1 đoạn PCM (đã convert 48kHz/16-bit/stereo) vào voice chat
        của channel_id. Tự join voice chat nếu chưa join (yêu cầu account
        đang là admin với quyền 'Manage Voice Chats' ở channel/group đó —
        xem README.md phần cấp quyền).

        join_as_channel=True: phát dưới danh nghĩa channel thay vì tài
        khoản cá nhân — nên bật cho use-case channel (ẩn danh tính cá nhân
        của account vận hành bot). Với group thường có thể để False.
        """
        # Ghi ra file tạm .raw — MediaStream đọc trực tiếp PCM thô kèm tham
        # số audio_parameters khớp định dạng đã convert ở audio_convert.py.
        self._cleanup_temp_file(channel_id)   # dọn file lượt trước nếu còn sót
        fd, path = tempfile.mkstemp(suffix=".raw", prefix=f"nv_{channel_id}_")
        with os.fdopen(fd, "wb") as f:
            f.write(pcm_bytes)
        self._active_files[channel_id] = path

        stream = MediaStream(
            path,
            audio_parameters=MediaStream.Audio.Parameters(
                bitrate=48000,
            ) if hasattr(MediaStream, "Audio") else None,
        )

        try:
            # [VERIFY] Chữ ký play()/join_as có thể khác theo version pytgcalls
            # đã pin trong requirements.txt — nếu lỗi TypeError ở dòng này,
            # đây là đúng chỗ cần sửa (xem docstring đầu file).
            kwargs = {}
            if join_as_channel:
                kwargs["join_as"] = channel_id
            await self._app.play(channel_id, stream, **kwargs)
            log.info(f"[{channel_id}] Đang phát ({len(pcm_bytes)} bytes PCM).")
        except Exception as e:
            self._cleanup_temp_file(channel_id)
            raise VoiceManagerError(
                f"Không phát được vào channel {channel_id}: {e}\n"
                f"Kiểm tra: (1) account đã được cấp quyền 'Manage Voice "
                f"Chats' ở kênh này chưa, (2) kênh có đang mở voice chat "
                f"hoặc account có quyền tự bật voice chat không."
            ) from e

    async def stop(self, channel_id: int) -> None:
        """Dừng phát + rời voice chat của channel_id (không ảnh hưởng các
        channel_id khác đang phát song song)."""
        self._cleanup_temp_file(channel_id)
        try:
            await self._app.leave_call(channel_id)
        except Exception as e:
            log.warning(f"[{channel_id}] Lỗi khi rời voice chat (có thể đã rời sẵn): {e}")

    async def pause(self, channel_id: int) -> None:
        await self._app.pause_stream(channel_id)

    async def resume(self, channel_id: int) -> None:
        await self._app.resume_stream(channel_id)
