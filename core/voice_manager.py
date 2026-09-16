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

Cách phát: ghi PCM (đã convert theo PYTGCALLS_RATE/stereo) ra file tạm **.wav** (CÓ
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
import time
import wave
from typing import Callable, Optional

from pytgcalls import PyTgCalls, filters as pytgcalls_filters
from pytgcalls.types import MediaStream, GroupCallConfig, GroupCallParticipant, ChatUpdate
from pytgcalls.types.raw import AudioParameters

import config
from core.audio_convert import PYTGCALLS_RATE, PYTGCALLS_CHANNELS, convert_file_to_wav48k
from logger import get_logger

log = get_logger("voice_manager")

# [v0.6.5] BẮT BUỘC truyền audio_parameters này vào MỌI MediaStream(...) —
# nếu không, pytgcalls tự dùng mặc định AudioQuality.HIGH = (48000Hz, 2
# kênh) BẤT KỂ file .wav mình đưa vào đã convert sẵn đúng PYTGCALLS_RATE
# hay chưa (verify bằng đọc source thật `pytgcalls/types/stream/
# media_stream.py` + `pytgcalls/ffmpeg.py` — pytgcalls tự spawn 1 tiến
# trình ffmpeg RIÊNG của nó đọc lại file, luôn ép -ar/-ac theo
# audio_parameters trước khi đưa vào NTgCalls mã hoá Opus, hoàn toàn
# TÁCH BIỆT với bước convert nội bộ của mình ở audio_convert.py). Thiếu
# dòng này thì pytgcalls bỏ qua PYTGCALLS_RATE của mình, tự resample lên
# 48kHz/stereo — tốn CPU y hệt (thậm chí hơn), không giảm được tình trạng
# khựng/tua nhanh khi CPU host bị nghẽn.
_STREAM_AUDIO_PARAMS = AudioParameters(bitrate=PYTGCALLS_RATE, channels=PYTGCALLS_CHANNELS)

# Cache file nhạc nền ĐÃ áp volume — dùng chung thư mục cache với
# core/background_music.py ("/tmp/bgmusic_cache") vì thư mục này đã được
# BackgroundMusicLibrary.clear_cache() dọn sạch mỗi lần khởi động (xem
# background_music.py), nên cache volume ở đây cũng tự "làm mới" mỗi lần
# deploy/redeploy — đúng lúc biến env BGMUSIC_VOLUME (nếu đổi) có hiệu lực.
_BGMUSIC_VOLUME_CACHE_DIR = "/tmp/bgmusic_cache"

# Callback signature: async def on_stream_end(channel_id: int) -> None
StreamEndCallback = Callable[[int], "asyncio.Future"]

# Callback signature: async def on_listener_change(channel_id: int, has_listener: bool) -> None
# Gọi mỗi khi tập hợp "người nghe thật" (loại trừ chính userbot) của 1 channel
# chuyển từ rỗng -> có hoặc có -> rỗng. Dùng cho tính năng tự pause/resume khi
# vắng người (xem NewsEngine.on_listener_change) — xem đầu file
# VoiceManager._resolve_join_as() để hiểu vì sao userbot (join_as=channel) lại
# tự xuất hiện trong danh sách participants với user_id == channel_id.
ListenerChangeCallback = Callable[[int, bool], "asyncio.Future"]

# [v0.6.10] Callback signature: async def on_call_ended(channel_id: int) -> None
# Gọi khi voice chat của channel_id bị đóng NGOÀI Ý MUỐN (bị kick, bị đóng
# "Phát trực tiếp" từ chính userbot, call bị discard...) — KHÔNG gọi khi
# chính code mình chủ động rời qua VoiceManager.stop()/stop_all() (xem
# _expected_leave bên dưới). Dùng để tự rejoin lại banner mà không cần
# đợi bro bấm nút — xem NewsEngine.on_call_ended().
CallEndedCallback = Callable[[int], "asyncio.Future"]

# Khoảng thời gian (giây) TÍNH TỪ LÚC gọi VoiceManager.stop() — nếu event
# "call đã kết thúc" từ pytgcalls đến trong khoảng này thì coi là HỆ QUẢ
# của chính lệnh stop() đó (VD /stop, /skip đều gọi stop() rồi rejoin ngay
# sau), KHÔNG phải bị đóng ngoài ý muốn — bỏ qua, không auto-rejoin. Quá
# khoảng này mới coi là thật sự ngoài ý muốn.
_EXPECTED_LEAVE_WINDOW_S = 5.0


class VoiceManagerError(Exception):
    pass


class VoiceManager:
    def __init__(self, telethon_client):
        self._client = telethon_client  # giữ lại để resolve InputPeer khi join_as
        self._app = PyTgCalls(telethon_client)
        self._active_files: dict[int, str] = {}   # channel_id -> temp file đang phát (để dọn dẹp)
        self._on_stream_end: Optional[StreamEndCallback] = None
        self._started = False

        # [v0.6.3] Theo dõi "người nghe thật" mỗi channel để tự pause/resume
        # khi vắng người — xem set_listener_change_callback().
        # channel_id -> set(user_id) CÁC user_id THẬT đang trong voice chat,
        # ĐÃ loại trừ chính userbot (vì join_as_channel=True nên userbot cũng
        # xuất hiện trong participants với user_id == channel_id — xem
        # _resolve_join_as() và _handle_participant_update()).
        self._listeners: dict[int, set] = {}
        self._on_listener_change: Optional[ListenerChangeCallback] = None
        # Giữ reference các task seed snapshot participants lúc mới join, để
        # KHÔNG bị garbage-collect giữa chừng (bài học từ bug "Task was
        # destroyed but it is pending" — xem CHANGELOG [0.6.2]).
        self._seed_tasks: dict[int, "asyncio.Task"] = {}

        # [v0.6.10] channel_id -> timestamp lúc CHÍNH mình chủ động gọi
        # stop() — xem _EXPECTED_LEAVE_WINDOW_S + _handle_call_ended().
        self._expected_leave: dict[int, float] = {}
        self._on_call_ended: Optional[CallEndedCallback] = None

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

    def set_listener_change_callback(self, cb: ListenerChangeCallback) -> None:
        self._on_listener_change = cb

    def set_call_ended_callback(self, cb: CallEndedCallback) -> None:
        self._on_call_ended = cb

    async def is_in_call(self, channel_id: int) -> bool:
        """[v0.6.10] Kiểm tra THẬT (đọc trực tiếp từ pytgcalls, không dựa
        vào cờ nội bộ như now_playing/_playing_music — những cờ này CÓ
        THỂ bị treo sai nếu call bị đóng ngoài ý muốn, xem CHANGELOG) xem
        userbot có đang thật sự tham gia voice chat của channel_id không."""
        try:
            active = await self._app.group_calls
        except Exception as e:
            log.warning(f"[{channel_id}] Không kiểm tra được trạng thái call: {e}")
            return False
        return channel_id in active

    def has_listener(self, channel_id: int) -> bool:
        """True nếu hiện đang có >=1 người nghe THẬT (không tính userbot)."""
        return bool(self._listeners.get(channel_id))

    @property
    def telethon_client(self):
        """[v0.7.0] Trả về Telethon client thô — dùng cho các tác vụ KHÔNG
        liên quan pytgcalls (VD đăng file lên channel, xem
        core/news_digest.py). Không thêm method mới nào lên VoiceManager
        cho việc này — digest tự thao tác thẳng qua client, VoiceManager
        chỉ lo đúng phần voice chat như từ trước tới giờ."""
        return self._client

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

        @self._app.on_update(pytgcalls_filters.call_participant())
        async def _handle_participant_update(_client, update):
            channel_id = update.chat_id
            user_id = update.participant.user_id
            action = update.action
            if action & GroupCallParticipant.Action.JOINED:
                await self._update_listener_state(channel_id, user_id, joined=True)
            elif action & (GroupCallParticipant.Action.LEFT
                           | GroupCallParticipant.Action.KICKED):
                await self._update_listener_state(channel_id, user_id, joined=False)
            # Action.UPDATED (đổi mic/video/...) không ảnh hưởng có-nghe-hay-không.

        @self._app.on_update(pytgcalls_filters.chat_update(ChatUpdate.Status.LEFT_CALL))
        async def _handle_call_ended(_client, update):
            channel_id = update.chat_id
            ts = self._expected_leave.pop(channel_id, None)
            if ts is not None and (time.time() - ts) < _EXPECTED_LEAVE_WINDOW_S:
                # Hệ quả của chính mình gọi stop() (VD /stop, /skip) —
                # KHÔNG phải bị đóng ngoài ý muốn, bỏ qua.
                return
            log.warning(f"[{channel_id}] Voice chat bị đóng NGOÀI Ý MUỐN "
                        f"(status={update.status}) — dọn state cũ + báo callback tự rejoin.")
            self._cleanup_temp_file(channel_id)
            self._listeners.pop(channel_id, None)
            old_seed = self._seed_tasks.pop(channel_id, None)
            if old_seed and not old_seed.done():
                old_seed.cancel()
            if self._on_call_ended:
                try:
                    await self._on_call_ended(channel_id)
                except Exception as e:
                    log.error(f"[{channel_id}] Lỗi callback on_call_ended: {e}")

        await self._app.start()
        self._started = True
        log.info("[VoiceManager] PyTgCalls đã start.")

    async def _update_listener_state(self, channel_id: int, user_id: int, joined: bool) -> None:
        """Cập nhật tập user_id đang nghe THẬT của channel_id, TRỪ chính
        userbot (user_id == channel_id, do join_as_channel=True — xem
        _resolve_join_as()). Chỉ gọi callback khi trạng thái "có/không có
        người nghe" THỰC SỰ đổi (rỗng<->không rỗng), không gọi mỗi lần
        join/leave lặt vặt khi vẫn còn người khác đang nghe."""
        if user_id == channel_id:
            return   # chính userbot — không tính là "người nghe"
        listeners = self._listeners.setdefault(channel_id, set())
        had_listener = bool(listeners)
        if joined:
            listeners.add(user_id)
        else:
            listeners.discard(user_id)
        has_listener = bool(listeners)
        if had_listener != has_listener and self._on_listener_change:
            try:
                await self._on_listener_change(channel_id, has_listener)
            except Exception as e:
                log.error(f"[{channel_id}] Lỗi callback on_listener_change: {e}")

    async def refresh_listeners(self, channel_id: int) -> bool:
        """Lấy snapshot participants HIỆN TẠI từ Telegram (không đợi event
        JOINED/LEFT) — dùng đúng 1 lần sau khi userbot vừa join voice chat
        của channel_id (restart/redeploy có thể "join" vào 1 call đã có sẵn
        người nghe từ trước, event-driven JOINED sẽ không tự fire lại cho
        những người đã ở trong call từ trước khi userbot join).
        Trả về True nếu đang có người nghe thật (loại trừ userbot)."""
        try:
            participants = await self._app.get_participants(channel_id)
        except Exception as e:
            log.warning(f"[{channel_id}] Không lấy được participants hiện tại: {e}")
            return self.has_listener(channel_id)
        real = {p.user_id for p in (participants or []) if p.user_id != channel_id}
        self._listeners[channel_id] = real
        return bool(real)

    def _seed_listener_snapshot(self, channel_id: int) -> None:
        """Kick 1 task (CÓ giữ reference — xem self._seed_tasks, tránh lặp
        lại bug GC task từ CHANGELOG [0.6.2]) để snapshot participants
        ngay sau khi vừa join voice chat lần đầu trong phiên chạy này, rồi
        báo callback nếu cần. Chỉ seed 1 lần/channel/phiên chạy — các thay
        đổi sau đó do event JOINED/LEFT tự cập nhật."""
        if channel_id in self._listeners:
            return   # đã seed hoặc đã có event JOINED/LEFT cập nhật trước đó
        old = self._seed_tasks.get(channel_id)
        if old and not old.done():
            return
        self._seed_tasks[channel_id] = asyncio.create_task(
            self._do_seed_listener_snapshot(channel_id)
        )

    async def _do_seed_listener_snapshot(self, channel_id: int) -> None:
        try:
            # Đợi 1 chút để pytgcalls kịp đồng bộ danh sách participant
            # ngay sau lúc join — gọi ngay lập tức có thể ra danh sách rỗng
            # giả (chưa kịp cập nhật) dù thực ra đã có người nghe từ trước.
            await asyncio.sleep(1.0)
            has_listener = await self.refresh_listeners(channel_id)
            if self._on_listener_change:
                await self._on_listener_change(channel_id, has_listener)
        except Exception as e:
            log.error(f"[{channel_id}] Lỗi seed listener snapshot: {e}")
        finally:
            self._seed_tasks.pop(channel_id, None)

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

        stream = MediaStream(path, audio_parameters=_STREAM_AUDIO_PARAMS)

        try:
            # [VERIFY] Chữ ký play()/join_as có thể khác theo version pytgcalls
            # đã pin trong requirements.txt — nếu lỗi TypeError ở dòng này,
            # đây là đúng chỗ cần sửa (xem docstring đầu file).
            # py-tgcalls 3.0.x: join_as PHẢI là InputPeer thật, không phải raw
            # int (xem _resolve_join_as() — nguyên nhân gốc bug chat_id cũ).
            cfg = None
            if join_as_channel:
                join_as = await self._resolve_join_as(channel_id)
                cfg = GroupCallConfig(join_as=join_as)
            await self._app.play(channel_id, stream, config=cfg)
            log.info(f"[{channel_id}] Đang phát ({len(pcm_bytes)} bytes PCM).")
            self._seed_listener_snapshot(channel_id)
            self._expected_leave.pop(channel_id, None)   # [v0.6.10] rejoin OK, dọn cờ chờ cũ (nếu có)
        except Exception as e:
            self._cleanup_temp_file(channel_id)
            raise VoiceManagerError(
                f"Không phát được vào channel {channel_id}: {e}\n"
                f"Kiểm tra: (1) account đã được cấp quyền 'Manage Voice "
                f"Chats' ở kênh này chưa, (2) kênh có đang mở voice chat "
                f"hoặc account có quyền tự bật voice chat không."
            ) from e

    async def _get_volume_adjusted_file(self, file_path: str, volume: float) -> str:
        """[v0.5.6] Trả về đường dẫn file ĐÃ áp volume bằng ffmpeg subprocess
        thật (không phụ thuộc pytgcalls xử lý ffmpeg_parameters đúng hay
        không — xem docstring play_file()). Cache theo (đường dẫn gốc +
        volume) để không phải chạy lại ffmpeg mỗi lần phát cùng 1 bài với
        cùng 1 mức volume — chỉ tốn 1 lần ffmpeg cho lần phát đầu của mỗi
        bài, các lần lặp lại (round-robin quay vòng) dùng thẳng file cache.

        volume=1.0 (không giảm âm lượng): trả nguyên file gốc, không cần
        chạy ffmpeg tốn thời gian vô ích.
        """
        if volume is None or volume == 1.0:
            return file_path
        # [v0.9.18] File *_converted.wav đã bake volume lúc convert nhạc nền.
        if file_path.endswith("_converted.wav") and "bgmusic_cache" in file_path:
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
            log.warning(f"Áp volume={volume} cho '{file_path}' thất bại — "
                        f"phát tạm bằng âm lượng gốc (100%) để không chặn luồng phát.")
            return file_path
        except Exception as e:
            log.warning(f"Lỗi áp volume cho '{file_path}': {e} — phát tạm bằng âm lượng gốc.")
            return file_path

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
            đổi biến env này có hiệu lực từ lần khởi động (deploy/restart)
            tiếp theo (cache volume-adjusted bị dọn sạch mỗi lần start, xem
            _BGMUSIC_VOLUME_CACHE_DIR).

            [v0.5.6] ĐÃ BỎ cách truyền `ffmpeg_parameters="-filter:a volume=..."`
            thẳng cho MediaStream — không verify được (không có network trong
            sandbox lúc sửa) là pytgcalls 3.0.0rc3 có thực sự áp dụng tham số
            này hay không, và đây khớp với hiện tượng bro báo: đổi
            BGMUSIC_VOLUME nhưng tiếng vẫn to y như cũ. Giờ TỰ chạy ffmpeg
            subprocess áp volume trực tiếp ra 1 file cache riêng (dùng lại
            đúng hàm convert_file_to_wav48k() ở core/audio_convert.py — hàm
            này ĐÃ verify chạy đúng, xem CHANGELOG [0.5.4]), rồi phát file đã
            áp volume đó — không phụ thuộc thư viện pytgcalls xử lý đúng hay
            không nữa.
            """
            if volume is None:
                volume = config.BGMUSIC_VOLUME

            play_path = await self._get_volume_adjusted_file(file_path, volume)
            stream = MediaStream(play_path, audio_parameters=_STREAM_AUDIO_PARAMS)

            try:
                # py-tgcalls 3.0.x: join_as PHẢI là InputPeer thật, không phải
                # raw int (xem _resolve_join_as() — nguyên nhân gốc bug chat_id cũ).
                cfg = None
                if join_as_channel:
                    join_as = await self._resolve_join_as(channel_id)
                    cfg = GroupCallConfig(join_as=join_as)
                await self._app.play(channel_id, stream, config=cfg)
                log.info(f"[{channel_id}] Đang phát file nhạc nền: {os.path.basename(file_path)} (volume: {int(volume * 100)}%)")
                self._seed_listener_snapshot(channel_id)
                self._expected_leave.pop(channel_id, None)   # [v0.6.10] rejoin OK, dọn cờ chờ cũ (nếu có)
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
        self._listeners.pop(channel_id, None)
        old_seed = self._seed_tasks.pop(channel_id, None)
        if old_seed and not old_seed.done():
            old_seed.cancel()
        # [v0.6.10] Đánh dấu đây là lần rời CHỦ ĐỘNG — xem _EXPECTED_LEAVE_WINDOW_S
        # + _handle_call_ended() (tránh tự rejoin nhầm ngay sau /stop, /skip).
        self._expected_leave[channel_id] = time.time()
        try:
            await self._app.leave_call(channel_id)
        except Exception as e:
            log.warning(f"[{channel_id}] Lỗi khi rời voice chat (có thể đã rời sẵn): {e}")

    async def stop_all(self) -> None:
        """[v0.6.8] Rời TOÀN BỘ voice chat đang tham gia — gọi lúc shutdown
        app (main.py) TRƯỚC KHI disconnect Telethon client. Trước bản này,
        main.py gọi `voice.stop_all()` qua `hasattr()` guard nhưng method
        này CHƯA TỪNG được định nghĩa — hasattr luôn False nên toàn bộ
        bước dọn dẹp voice chat lúc shutdown bị bỏ qua âm thầm, khiến
        pytgcalls còn call/connection sống ngay lúc Telethon client bị
        disconnect đột ngột ngay sau đó (nghi ngờ liên quan lỗi
        'RuntimeError: coroutine ignored GeneratorExit' ở
        Connection._recv_loop bro báo lúc shutdown/restart — xem
        CHANGELOG [0.6.8])."""
        try:
            active = await self._app.group_calls
        except Exception as e:
            log.warning(f"[VoiceManager] Không lấy được danh sách voice chat đang active lúc shutdown: {e}")
            return
        channel_ids = list(active.keys())
        if not channel_ids:
            return
        log.info(f"[VoiceManager] Rời {len(channel_ids)} voice chat đang active trước khi shutdown...")
        for channel_id in channel_ids:
            try:
                await self.stop(channel_id)
            except Exception as e:
                log.warning(f"[{channel_id}] Lỗi rời voice chat lúc shutdown: {e}")

    async def pause(self, channel_id: int) -> None:
        await self._app.pause(channel_id)

    async def resume(self, channel_id: int) -> None:
        await self._app.resume(channel_id)
