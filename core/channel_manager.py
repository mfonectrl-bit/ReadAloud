# -*- coding: utf-8 -*-
"""core/channel_manager.py — Giữ danh sách NewsEngine đang chạy, 1 cái/kênh.
Đây là nơi thể hiện rõ nhất tính "song song đa kênh": mỗi channel_id có 1
NewsEngine riêng, hoàn toàn độc lập với channel khác — tin nhắn mới của
kênh nào chỉ đẩy vào đúng NewsEngine của kênh đó."""
from typing import Dict, Optional

from core.news_engine import NewsEngine
from core.state_store import StateStore
from core.tts import GeminiTTS
from core.voice_manager import VoiceManager
from logger import get_logger

log = get_logger("channel_manager")


class ChannelManager:
    def __init__(self, store: StateStore, tts: GeminiTTS, voice: VoiceManager, music_library=None):
        self.store = store
        self.tts = tts
        self.voice = voice
        self.music = music_library   # BackgroundMusicLibrary hoặc None (tính năng tắt)
        self._engines: Dict[int, NewsEngine] = {}
        self._panel_refresh_cb = None
        self.voice.set_stream_end_callback(self._on_stream_end)
        self.voice.set_listener_change_callback(self._on_listener_change)
        self.voice.set_call_ended_callback(self._on_call_ended)

    def set_panel_refresh_cb(self, cb) -> None:
        """Gắn callback async(channel_id) dùng để tự edit lại panel /menu
        đang mở — do core/telethon_bot.py cung cấp (cần bot_client + hàm
        dựng nút, chỉ có ở đó). PHẢI gọi hàm này TRƯỚC khi bất kỳ NewsEngine
        nào được tạo (get_or_create/restore_from_state) để engine nhận được
        đúng callback — main.py đã đảm bảo đúng thứ tự này."""
        self._panel_refresh_cb = cb

    async def _on_stream_end(self, channel_id: int) -> None:
        engine = self._engines.get(channel_id)
        if engine:
            await engine.on_stream_end()
        else:
            log.warning(f"[{channel_id}] on_stream_end nhưng không có engine đang quản lý (đã /leave chưa dọn?).")

    async def _on_listener_change(self, channel_id: int, has_listener: bool) -> None:
        """[v0.6.3] VoiceManager báo có/hết người nghe thật — chuyển tiếp
        cho đúng NewsEngine của channel đó (nếu channel không có engine
        đang quản lý, tức không phải channel bot đang /attach — bỏ qua)."""
        engine = self._engines.get(channel_id)
        if engine:
            await engine.on_listener_change(has_listener)

    async def _on_call_ended(self, channel_id: int) -> None:
        """[v0.6.10] VoiceManager báo voice chat vừa bị đóng NGOÀI Ý MUỐN
        (bị kick, tắt "Phát trực tiếp" từ chính userbot...) — chuyển tiếp
        cho đúng NewsEngine để tự dọn state cũ + tự rejoin ngay."""
        engine = self._engines.get(channel_id)
        if engine:
            await engine.on_call_ended()

    def get_or_create(self, channel_id: int, notify_cb=None) -> NewsEngine:
        engine = self._engines.get(channel_id)
        if not engine:
            engine = NewsEngine(channel_id, self.store, self.tts, self.voice,
                                 notify_cb=notify_cb, panel_refresh_cb=self._panel_refresh_cb,
                                 music=self.music)
            self._engines[channel_id] = engine
            log.info(f"[{channel_id}] NewsEngine mới được tạo (tổng {len(self._engines)} kênh đang active).")
        return engine

    def get(self, channel_id: int) -> Optional[NewsEngine]:
        return self._engines.get(channel_id)

    async def detach(self, channel_id: int) -> None:
        engine = self._engines.pop(channel_id, None)
        if engine:
            await engine.state.set_attached(False)
            await engine.cmd_stop()
            log.info(f"[{channel_id}] Đã detach ({len(self._engines)} kênh còn lại).")

    async def restore_from_state(self, notify_cb=None) -> int:
        """Sau khi restart process, quét Redis tìm các kênh đã /attach từ
        trước và tạo lại NewsEngine cho từng kênh.

        ⚠️ BẮT BUỘC dọn `now_playing` cũ (xem CHANGELOG bug "hàng đợi cứ
        dài thêm, không tự phát"): `now_playing` sống sót qua restart
        trong Redis, nhưng phiên phát audio thật (VoiceManager/PyTgCalls)
        thì KHÔNG — mỗi lần restart là 1 phiên hoàn toàn mới, chẳng có gì
        đang phát cả. Nếu không dọn, `now_playing` cũ khiến
        `NewsEngine.handle_new_message()` tưởng nhầm đang phát dở, chặn
        luôn việc tự phát tin mới mãi mãi (điều kiện `if not now_playing`).

        Cách B (đã chọn, xem thảo luận CHANGELOG): nếu `playback` đang
        "playing" lúc restart, TỰ ĐỘNG phát tiếp từ hàng đợi luôn — không
        chờ tin mới hay admin bấm gì. Đây là hành vi CHỦ Ý, không phải
        default an toàn — nếu admin restart lúc kênh đang "playing", voice
        chat sẽ tự phát lại ngay lập tức không báo trước."""
        channel_ids = await self.store.list_active_channels()
        for cid in channel_ids:
            engine = self.get_or_create(cid, notify_cb=notify_cb)
            now_playing = await engine.state.get_now_playing()
            if now_playing:
                await engine.state.set_now_playing(None)
                log.info(f"[{cid}] Dọn now_playing cũ ('{now_playing.get('text','')[:40]}') "
                         f"còn sót lại từ trước restart — phiên phát audio thật không còn tồn tại.")
            playback = await engine.state.get_playback()
            if playback == "playing":
                log.info(f"[{cid}] playback='playing' lúc restart — tự phát tiếp hàng đợi (Cách B).")
                # [v0.8.2] Trước đây gọi thẳng play_next_sequential() ở
                # đây — convert nhạc/TTS thật ngay, KHÔNG kiểm tra có ai
                # đang nghe không (log Railway thật xác nhận: convert
                # nhạc lúc mới deploy dù chưa ai vào nghe, mãi 15-46s sau
                # mới phát hiện vắng người qua debounce). Giờ dùng
                # resume_after_restart() — tự join nhẹ (không convert) +
                # check người nghe THẬT trước, chỉ convert/phát nếu có
                # người, không thì giữ banner chờ (xem CHANGELOG [0.8.2],
                # NewsEngine._cold_start_check_listener()).
                await engine.resume_after_restart()
        log.info(f"Khôi phục {len(channel_ids)} kênh từ Redis sau restart.")
        return len(channel_ids)
