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
import os
import tempfile
import wave
from typing import Callable, Optional

from pytgcalls import PyTgCalls, filters as pytgcalls_filters
from pytgcalls.types import MediaStream, GroupCallConfig

import config
from core.audio_convert import PYTGCALLS_RATE, PYTGCALLS_CHANNELS
from logger import get_logger

log = get_logger("voice_manager")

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
        """Resolve channel_id (int) → InputPeer để truyền vào GroupCallConfig.
        py-tgcalls 3.0.x KHÔNG chấp nhận raw int cho join_as — trace thật
        qua source code pytgcalls (methods/stream/play.py): giá trị
        `config.join_as` bị lưu THẲNG vào cache nội bộ
        (`_cache_user_peer.put(chat_id, config.join_as)`), sau đó mỗi khi
        có update MTProto mới tới, cache này được lấy lại và gọi
        `.chat_id` trên đó (handle_mtproto_updates.py) — nếu giá trị lưu
        là raw int (như code cũ `join_as=channel_id`) thay vì InputPeer
        thật, sẽ crash đúng y hệt `AttributeError: 'int' object has no
        attribute 'chat_id'` (bug đã gặp lặp lại nhiều lần deploy trước,
        không rõ nguyên nhân — giờ đã xác nhận đúng chỗ này)."""
        return await self._client.get_input_entity(channel_id)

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
        # Ghi ra file tạm .wav (CÓ header chuẩn WAV) — KHÔNG ghi .raw thô.
        #
        # ⚠️ Lý do bắt buộc phải có header (đã verify thật, không đoán):
        # pytgcalls tự dựng lệnh `ffmpeg -i <path> ... -f s16le -ar 48000
        # -ac 2 ... pipe:1` — nhưng cờ định dạng đó chỉ áp cho OUTPUT, ffmpeg
        # KHÔNG được báo trước INPUT là PCM thô định dạng gì. Với file .raw
        # không header, ffmpeg phải tự đoán codec — test thật (dựng đúng
        # lệnh ffmpeg này với 1 file .raw mẫu) cho thấy ffmpeg đoán NHẦM
        # thành codec "adpcm_dtk" (audio Dreamcast, không liên quan), sample
        # rate/kênh sai theo → ra toàn tiếng rè/vỡ, đúng y hệt triệu chứng
        # thật. Dùng module `wave` (built-in, không thêm dependency) ghi
        # header WAV chuẩn 48kHz/16-bit/stereo → ffmpeg nhận diện đúng
        # 100% (đã verify: convert ra lại khớp byte-for-byte với PCM gốc).
        self._cleanup_temp_file(channel_id)   # dọn file lượt trước nếu còn sót
        fd, path = tempfile.mkstemp(suffix=".wav", prefix=f"nv_{channel_id}_")
        os.close(fd)
        with wave.open(path, "wb") as wf:
            wf.setnchannels(PYTGCALLS_CHANNELS)
            wf.setsampwidth(2)   # 16-bit = 2 byte/sample, khớp PYTGCALLS_SAMPLE_FMT "s16le"
            wf.setframerate(PYTGCALLS_RATE)
            wf.writeframes(pcm_bytes)
        self._active_files[channel_id] = path

        stream = MediaStream(path)

        try:
            # [VERIFY] Chữ ký play()/join_as có thể khác theo version pytgcalls
            # đã pin trong requirements.txt — nếu lỗi TypeError ở dòng này,
            # đây là đúng chỗ cần sửa (xem docstring đầu file).
            # py-tgcalls 3.0.x: join_as PHẢI là InputPeer thật, không phải raw
            # int (xem _resolve_join_as() — nguyên nhân gốc bug chat_id cũ).
            config = None
            if join_as_channel:
                join_as = await self._resolve_join_as(channel_id)
                config = GroupCallConfig(join_as=join_as)
            await self._app.play(channel_id, stream, config=config)
            log.info(f"[{channel_id}] Đang phát ({len(pcm_bytes)} bytes PCM).")
        except Exception as e:
            self._cleanup_temp_file(channel_id)
            raise VoiceManagerError(
                f"Không phát được vào channel {channel_id}: {e}\n"
                f"Kiểm tra: (1) account đã được cấp quyền 'Manage Voice "
                f"Chats' ở kênh này chưa, (2) kênh có đang mở voice chat "
                f"hoặc account có quyền tự bật voice chat không."
            ) from e

    async def play_file(self, channel_id: int, file_path: str,
                            join_as_channel: bool = True,
                            volume: float = None) -> None:
            """Phát trực tiếp 1 file audio ĐÃ CÓ SẴN TRÊN ĐĨA (mp3/wav/...) —
            KHÁC với play_pcm(): file này vốn đã có header đúng chuẩn, ffmpeg
            tự nhận diện được, không cần tự ghi file .wav tạm như play_pcm().
            Dùng cho nhạc nền/quảng cáo — xem core/background_music.py. File
            này KHÔNG bị xoá sau khi phát xong (khác file tạm của play_pcm())
            vì đây là file nguồn cố định/cache, có thể dùng lại nhiều lần.

            volume: Hệ số âm lượng (0.40 = 40% âm lượng gốc). Mặc định lấy
            từ config.BGMUSIC_VOLUME (biến env BGMUSIC_VOLUME trên Railway) —
            ĐÂY LÀ NƠI DUY NHẤT áp giảm âm lượng nhạc nền, file cache/convert
            KHÔNG bị bake volume vào (xem core/audio_convert.py), nên đổi
            biến env này có hiệu lực ngay từ lần phát tiếp theo.
            """
            if volume is None:
                volume = config.BGMUSIC_VOLUME
            try:
                # Thử truyền volume trực tiếp cho MediaStream (hỗ trợ bởi hầu hết các phiên bản pytgcalls)
                stream = MediaStream(
                    file_path,
                    ffmpeg_parameters=f"-filter:a volume={volume}"
                )
            except TypeError:
                # Fallback nếu phiên bản MediaStream hiện tại không nhận ffmpeg_parameters
                stream = MediaStream(file_path)

            try:
                # py-tgcalls 3.0.x: join_as PHẢI là InputPeer thật, không phải
                # raw int (xem _resolve_join_as() — nguyên nhân gốc bug chat_id cũ).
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
        """Chủ động JOIN voice chat NGAY bằng 1 đoạn PCM im lặng ngắn, KHÔNG
        cần đợi có tin thật để đọc. Dùng lúc restore sau restart khi
        playback đang "playing" nhưng hàng đợi đang rỗng (xem
        channel_manager.restore_from_state) — nếu không có bước này,
        "Phát trực tiếp" phía Telegram chỉ bật lên khi có tin MỚI tới kích
        hoạt play_pcm() lần đầu, có thể rất lâu sau khi deploy xong, dù
        kênh thực chất đang ở trạng thái "đang on air" (playback=playing).

        Đoạn im lặng ngắn (mặc định 3s) là đủ để trigger join — sau khi
        phát hết, on_stream_end tự nhiên fire, NewsEngine thấy hàng đợi
        rỗng thì chỉ log + chờ (hành vi bình thường, không tự leave call)."""
        num_samples = int(PYTGCALLS_RATE * seconds)
        silence_pcm = b"\x00\x00" * (num_samples * PYTGCALLS_CHANNELS)
        await self.play_pcm(channel_id, silence_pcm, join_as_channel=join_as_channel)

    async def stop(self, channel_id: int) -> None:
        """Dừng phát + rời voice chat của channel_id (không ảnh hưởng các
        channel_id khác đang phát song song)."""
        self._cleanup_temp_file(channel_id)
        try:
            await self._app.leave_call(channel_id)
        except Exception as e:
            log.warning(f"[{channel_id}] Lỗi khi rời voice chat (có thể đã rời sẵn): {e}")

    async def pause(self, channel_id: int) -> None:
        await self._app.pause(channel_id)

    async def resume(self, channel_id: int) -> None:
        await self._app.resume(channel_id)
