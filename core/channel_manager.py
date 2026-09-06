# -*- coding: utf-8 -*-
"""core/channel_manager.py — Giữ danh sách NewsEngine đang chạy, 1 cái/kênh.
Đây là nơi thể hiện rõ nhất tính "song song đa kênh": mỗi channel_id có 1
NewsEngine + 1 polling task riêng, hoàn toàn độc lập với channel khác."""
from typing import Dict, Optional

from core.news_engine import NewsEngine
from core.rss_client import RssClient
from core.state_store import StateStore
from core.tts import GeminiTTS
from core.voice_manager import VoiceManager
from logger import get_logger

log = get_logger("channel_manager")


class ChannelManager:
    def __init__(self, store: StateStore, rss: RssClient, tts: GeminiTTS, voice: VoiceManager):
        self.store = store
        self.rss = rss
        self.tts = tts
        self.voice = voice
        self._engines: Dict[int, NewsEngine] = {}
        self.voice.set_stream_end_callback(self._on_stream_end)

    async def _on_stream_end(self, channel_id: int) -> None:
        engine = self._engines.get(channel_id)
        if engine:
            await engine.on_stream_end()
        else:
            log.warning(f"[{channel_id}] on_stream_end nhưng không có engine đang quản lý (đã /leave chưa dọn?).")

    def get_or_create(self, channel_id: int, notify_cb=None) -> NewsEngine:
        engine = self._engines.get(channel_id)
        if not engine:
            engine = NewsEngine(channel_id, self.store, self.rss, self.tts, self.voice, notify_cb=notify_cb)
            engine.start_polling()
            self._engines[channel_id] = engine
            log.info(f"[{channel_id}] NewsEngine mới được tạo (tổng {len(self._engines)} kênh đang active).")
        return engine

    def get(self, channel_id: int) -> Optional[NewsEngine]:
        return self._engines.get(channel_id)

    async def detach(self, channel_id: int) -> None:
        engine = self._engines.pop(channel_id, None)
        if engine:
            engine.stop_polling()
            await engine.cmd_stop()
            log.info(f"[{channel_id}] Đã detach ({len(self._engines)} kênh còn lại).")

    async def restore_from_state(self, notify_cb=None) -> int:
        """Sau khi restart process, quét Redis tìm các kênh đã /attach từ
        trước và tạo lại NewsEngine cho từng kênh (KHÔNG tự resume phát —
        chỉ khôi phục polling, admin tự /play lại nếu muốn, tránh bất ngờ
        phát audio vào channel ngay lúc vừa deploy xong)."""
        channel_ids = await self.store.list_active_channels()
        for cid in channel_ids:
            self.get_or_create(cid, notify_cb=notify_cb)
        log.info(f"Khôi phục {len(channel_ids)} kênh từ Redis sau restart.")
        return len(channel_ids)
