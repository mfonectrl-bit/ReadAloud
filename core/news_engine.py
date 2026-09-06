# -*- coding: utf-8 -*-
"""
core/news_engine.py — Bộ não điều phối việc đọc tin cho 1 kênh:
  - Poll RSS app định kỳ, đẩy bài mới vào hàng đợi (state_store).
  - 2 chế độ:
      "sequential": tự động đọc lần lượt hết hàng đợi, hết bài tự chuyển
                    bài kế (trigger qua VoiceManager.on_stream_end).
      "pick":       không tự chuyển bài — chỉ đọc đúng bài admin chọn qua
                    nút bấm, đọc xong thì dừng và chờ chọn tiếp.
  - Mỗi channel_id có 1 NewsEngine riêng, chạy độc lập — nhiều channel chạy
    song song chỉ là nhiều NewsEngine + nhiều VoiceManager session song song
    trên cùng 1 VoiceManager instance (đã hỗ trợ multi-channel, xem
    voice_manager.py).
"""
import asyncio
from typing import Optional

from config import POLL_INTERVAL_SEC, TTS_VOICE
from core.audio_convert import pcm_to_pytgcalls
from core.rss_client import RssClient, RssClientError
from core.state_store import StateStore
from core.text_utils import build_reading_text
from core.tts import GeminiTTS, TTSError
from core.voice_manager import VoiceManager, VoiceManagerError
from logger import get_logger

log = get_logger("news_engine")

MODE_SEQUENTIAL = "sequential"
MODE_PICK = "pick"


class NewsEngine:
    def __init__(self, channel_id: int, store: StateStore, rss: RssClient,
                 tts: GeminiTTS, voice: VoiceManager, notify_cb=None):
        self.channel_id = channel_id
        self.store = store
        self.state = store.channel(channel_id)
        self.rss = rss
        self.tts = tts
        self.voice = voice
        # notify_cb(text: str) -> gửi thông báo về control chat (DM admin) —
        # optional, để im lặng nếu không truyền (vd lúc test).
        self._notify = notify_cb or (lambda text: asyncio.sleep(0))
        self._poll_task: Optional[asyncio.Task] = None

    # ── Polling định kỳ tìm bài mới ────────────────────────────────────
    def start_polling(self) -> None:
        if self._poll_task and not self._poll_task.done():
            return
        self._poll_task = asyncio.create_task(self._poll_loop())

    def stop_polling(self) -> None:
        if self._poll_task:
            self._poll_task.cancel()
            self._poll_task = None

    async def _poll_loop(self) -> None:
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.error(f"[{self.channel_id}] Lỗi poll: {e}")
            await asyncio.sleep(POLL_INTERVAL_SEC)

    async def poll_once(self) -> int:
        """Gọi RSS app cho từng feed đã /attach, đẩy bài mới vào hàng đợi.
        Trả về tổng số bài mới tìm được lần này."""
        feeds = await self.state.get_feeds()
        if not feeds:
            return 0
        total_new = 0
        for feed_url in feeds:
            try:
                items = await self.rss.fetch_items(feed_url, history_limit=20, translate=True)
            except RssClientError as e:
                log.warning(f"[{self.channel_id}] Fetch feed lỗi ({feed_url}): {e}")
                continue
            added = await self.state.queue_push_new_items(items)
            total_new += added
        if total_new:
            log.info(f"[{self.channel_id}] +{total_new} bài mới vào hàng đợi.")
            mode = await self.state.get_mode()
            playback = await self.state.get_playback()
            # Mode sequential: nếu đang "playing" nhưng lỡ hết hàng đợi từ
            # trước (đã tự dừng), có bài mới thì tự động phát tiếp luôn.
            if mode == MODE_SEQUENTIAL and playback == "playing":
                now_playing = await self.state.get_now_playing()
                if not now_playing:
                    await self.play_next_sequential()
        return total_new

    # ── Phát 1 bài cụ thể (dùng chung cho cả 2 mode) ───────────────────
    async def _speak_item(self, item: dict) -> None:
        text = build_reading_text(
            title=item.get("title", ""),
            desc=item.get("desc", ""),
            source=item.get("category", ""),
        )
        if not text:
            log.warning(f"[{self.channel_id}] Bài rỗng, bỏ qua: {item.get('link')}")
            return
        await self.state.set_now_playing(item)
        try:
            raw_pcm = await self.tts.synthesize(text, voice=TTS_VOICE)
            pcm_48k = await pcm_to_pytgcalls(raw_pcm)
            await self.voice.play_pcm(self.channel_id, pcm_48k, join_as_channel=True)
        except (TTSError, VoiceManagerError) as e:
            log.error(f"[{self.channel_id}] Lỗi phát bài '{item.get('title')}': {e}")
            await self._notify(f"⚠️ Lỗi khi đọc bài \"{item.get('title', '')[:60]}\": {e}")
            await self.state.set_now_playing(None)
            raise

    async def play_next_sequential(self) -> bool:
        """Lấy bài đầu hàng đợi và phát — dùng cho mode sequential, cả lúc
        bấm 'Tiếp tục' lẫn lúc callback on_stream_end tự động gọi lại."""
        item = await self.state.queue_pop_next()
        if not item:
            await self.state.set_now_playing(None)
            await self.state.set_playback("idle")
            log.info(f"[{self.channel_id}] Hết hàng đợi — chờ bài mới.")
            await self._notify("📭 Đã đọc hết tin trong hàng đợi — sẽ tự đọc tiếp khi có tin mới.")
            return False
        await self._speak_item(item)
        return True

    async def play_selected(self, guid: str) -> bool:
        """Mode pick: phát đúng 1 bài theo guid, KHÔNG tự chuyển bài kế khi
        xong (chờ admin chọn tiếp qua /list)."""
        item = await self.state.queue_pop_by_guid(guid)
        if not item:
            await self._notify("⚠️ Bài này không còn trong hàng đợi (có thể đã bị đọc hoặc dọn do quá cũ).")
            return False
        await self._speak_item(item)
        return True

    # ── Điều khiển từ command ──────────────────────────────────────────
    async def on_stream_end(self) -> None:
        """Gọi từ VoiceManager khi 1 bài phát xong. Chỉ tự chuyển bài kế ở
        mode sequential; mode pick thì dừng, chờ chọn tiếp."""
        mode = await self.state.get_mode()
        await self.state.set_now_playing(None)
        if mode == MODE_SEQUENTIAL:
            playback = await self.state.get_playback()
            if playback == "playing":
                await self.play_next_sequential()
        # mode == pick: không làm gì thêm, chờ lệnh /list + chọn bài kế.

    async def cmd_play(self) -> str:
        mode = await self.state.get_mode()
        await self.state.set_playback("playing")
        if mode == MODE_SEQUENTIAL:
            ok = await self.play_next_sequential()
            return "▶️ Bắt đầu đọc tuần tự." if ok else "📭 Hàng đợi trống, sẽ tự đọc khi có tin mới."
        return "ℹ️ Đang ở chế độ chọn bài — dùng /list để chọn bài muốn nghe."

    async def cmd_pause(self) -> str:
        await self.state.set_playback("paused")
        try:
            await self.voice.pause(self.channel_id)
        except Exception as e:
            log.warning(f"[{self.channel_id}] Lỗi pause (có thể không đang phát): {e}")
        return "⏸ Đã tạm dừng."

    async def cmd_resume(self) -> str:
        await self.state.set_playback("playing")
        now_playing = await self.state.get_now_playing()
        if now_playing:
            try:
                await self.voice.resume(self.channel_id)
                return "▶️ Tiếp tục."
            except Exception as e:
                log.warning(f"[{self.channel_id}] Lỗi resume, phát lại từ bài kế: {e}")
        return await self.cmd_play()

    async def cmd_skip(self) -> str:
        mode = await self.state.get_mode()
        await self.voice.stop(self.channel_id)   # trigger on_stream_end tự nhiên nếu đang phát
        await self.state.set_now_playing(None)
        if mode == MODE_SEQUENTIAL:
            ok = await self.play_next_sequential()
            return "⏭ Đã chuyển bài kế." if ok else "📭 Hết hàng đợi."
        return "⏭ Đã dừng bài hiện tại — dùng /list để chọn bài khác."

    async def cmd_stop(self) -> str:
        await self.state.set_playback("idle")
        await self.state.set_now_playing(None)
        await self.voice.stop(self.channel_id)
        return "⏹ Đã dừng đọc tin và rời voice chat."

    async def cmd_set_mode(self, mode: str) -> str:
        if mode not in (MODE_SEQUENTIAL, MODE_PICK):
            return f"⚠️ Mode không hợp lệ: {mode} (chỉ nhận '{MODE_SEQUENTIAL}' hoặc '{MODE_PICK}')."
        await self.state.set_mode(mode)
        label = "Đọc tuần tự" if mode == MODE_SEQUENTIAL else "Đọc bản tin được chọn"
        return f"✅ Đã đổi chế độ: {label}."

    async def cmd_status(self) -> str:
        mode = await self.state.get_mode()
        playback = await self.state.get_playback()
        qlen = await self.state.queue_len()
        now_playing = await self.state.get_now_playing()
        mode_label = "Đọc tuần tự" if mode == MODE_SEQUENTIAL else "Đọc bản tin được chọn"
        lines = [
            f"📡 Kênh: {self.channel_id}",
            f"Chế độ: {mode_label}",
            f"Trạng thái: {playback}",
            f"Hàng đợi: {qlen} bài chưa đọc",
        ]
        if now_playing:
            lines.append(f"Đang đọc: {now_playing.get('title', '')[:80]}")
        return "\n".join(lines)
