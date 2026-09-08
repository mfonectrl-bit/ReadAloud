# -*- coding: utf-8 -*-
"""
core/news_engine.py — Bộ não điều phối việc đọc tin cho 1 kênh:
  - Nhận tin nhắn mới từ chính channel/group đã /attach (đẩy vào từ
    telethon_bot.py mỗi khi có NewMessage), KHÔNG tự đi lấy dữ liệu ở đâu
    cả — hoàn toàn bị động, đẩy vào hàng đợi (state_store).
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
import random
from typing import Optional

from config import TTS_VOICE, VALID_VOICES
from core.audio_convert import pcm_to_pytgcalls, AudioConvertError
from core.state_store import StateStore
from core.text_utils import build_reading_text
from core.tts import GeminiTTS, TTSError
from core.voice_manager import VoiceManager, VoiceManagerError
from logger import get_logger

log = get_logger("news_engine")

MODE_SEQUENTIAL = "sequential"
MODE_PICK = "pick"


class NewsEngine:
    def __init__(self, channel_id: int, store: StateStore,
                 tts: GeminiTTS, voice: VoiceManager, notify_cb=None,
                 panel_refresh_cb=None):
        self.channel_id = channel_id
        self.store = store
        self.state = store.channel(channel_id)
        self.tts = tts
        self.voice = voice
        # notify_cb(text: str) -> gửi thông báo về control chat (DM admin) —
        # optional, để im lặng nếu không truyền (vd lúc test).
        self._notify = notify_cb or (lambda text: asyncio.sleep(0))
        # panel_refresh_cb(channel_id: int) -> tự cập nhật lại ĐÚNG message
        # bảng điều khiển /menu đang mở (nếu có) với trạng thái/tin đang đọc
        # MỚI NHẤT. Khác với notify_cb (gửi tin nhắn báo 1 lần) — cái này
        # SỬA ĐÈ (edit) panel hiện có, và quan trọng là được gọi ở CẢ 2
        # đường: thủ công (bấm nút) lẫn TỰ ĐỘNG (on_stream_end tự chuyển
        # bài) — trước đây chỉ đường thủ công mới refresh được panel, nên
        # nếu bot tự đọc nhiều tin liên tiếp mà không ai bấm nút gì, panel
        # đứng yên hiện tin CŨ dù tin đang đọc thật đã đổi từ lâu.
        self._refresh_panel = panel_refresh_cb or (lambda cid: asyncio.sleep(0))

    # ── Nhận tin nhắn mới từ channel/group đã attach ────────────────────
    async def handle_new_message(self, guid: str, text: str) -> int:
        """Gọi từ telethon_bot.py mỗi khi channel/group có tin nhắn mới.
        Đẩy vào hàng đợi (dedup theo guid = message id), tự đọc luôn nếu
        đang ở mode sequential + playback đang "playing" mà không có bài
        nào đang phát dở. Trả về 1 nếu tin được thêm mới, 0 nếu trùng/bỏ qua."""
        item = {"guid": guid, "text": text}
        added = await self.state.queue_push_new_items([item])
        if not added:
            return 0
        log.info(f"[{self.channel_id}] +1 tin mới vào hàng đợi.")
        mode = await self.state.get_mode()
        playback = await self.state.get_playback()
        if mode == MODE_SEQUENTIAL and playback == "playing":
            now_playing = await self.state.get_now_playing()
            if not now_playing:
                await self.play_next_sequential()
        return added

    @staticmethod
    def _pick_voice_accent(cfg: dict) -> tuple:
        """Chọn (voice, accent) cho 1 tin SẮP đọc, dựa theo cfg['mode']:
        - "auto":   ngẫu nhiên 1 trong 30 giọng, KHÔNG áp accent.
        - "single": luôn dùng đúng giọng+accent đã cấu hình cố định.
        - "dual":   ngẫu nhiên giữa dual_a/dual_b (KHÔNG luân phiên theo thứ
          tự cố định — đã chốt với admin, xem CHANGELOG).
        Quyết định 1 LẦN cho cả bài (kể cả bài dài phải chia nhiều đoạn TTS)
        để giữ giọng nhất quán trong cùng 1 tin — xem _speak_item gọi hàm
        này đúng 1 lần trước khi vào GeminiTTS.synthesize()."""
        mode = cfg.get("mode", "auto")
        if mode == "single":
            s = cfg.get("single") or {}
            return s.get("voice") or TTS_VOICE, s.get("accent", "")
        if mode == "dual":
            a = cfg.get("dual_a") or {}
            b = cfg.get("dual_b") or {}
            candidates = [c for c in (a, b) if c.get("voice")]
            if candidates:
                pick = random.choice(candidates)
                return pick.get("voice") or TTS_VOICE, pick.get("accent", "")
            # Chưa cấu hình đủ 2 giọng — rơi về auto để không lỗi.
        return random.choice(list(VALID_VOICES.keys())), ""

    # ── Phát 1 tin cụ thể (dùng chung cho cả 2 mode) ────────────────────
    async def _speak_item(self, item: dict) -> None:
        text = build_reading_text(item.get("text", ""))
        if not text:
            log.warning(f"[{self.channel_id}] Tin rỗng, bỏ qua: {item.get('guid')}")
            return
        await self.state.set_now_playing(item)
        await self._refresh_panel(self.channel_id)
        try:
            voice_cfg = await self.state.get_voice_config()
            voice, accent = self._pick_voice_accent(voice_cfg)
            speed = voice_cfg.get("speed", 1.0)
            raw_pcm = await self.tts.synthesize(text, voice=voice, accent=accent)
            pcm_48k = await pcm_to_pytgcalls(raw_pcm, speed=speed)
            await self.voice.play_pcm(self.channel_id, pcm_48k, join_as_channel=True)
        except (TTSError, VoiceManagerError, AudioConvertError, OSError) as e:
            preview = item.get("text", "")[:60]
            log.error(f"[{self.channel_id}] Lỗi phát tin '{preview}': {e}")
            await self._notify(f"⚠️ Lỗi khi đọc tin \"{preview}\": {e}")
            await self.state.set_now_playing(None)
            raise

    async def play_next_sequential(self) -> bool:
        """Lấy bài đầu hàng đợi và phát — dùng cho mode sequential, cả lúc
        bấm 'Tiếp tục' lẫn lúc callback on_stream_end tự động gọi lại."""
        item = await self.state.queue_pop_next()
        if not item:
            await self.state.set_now_playing(None)
            # KHÔNG set_playback("idle") ở đây — nếu đang "playing" thì phải
            # GIỮ NGUYÊN "playing" (chỉ tạm hết bài để đọc, không phải user
            # bấm Stop). Bug cũ: hạ về "idle" khiến handle_new_message()
            # (điều kiện `playback == "playing"`) không tự đọc được tin mới
            # tới sau đó nữa, phải vào menu bấm Resume tay mới đọc tiếp —
            # trái với đúng thông báo bên dưới ("sẽ tự đọc khi có tin mới").
            log.info(f"[{self.channel_id}] Hết hàng đợi — chờ bài mới.")
            await self._notify("📭 Đã đọc hết tin trong hàng đợi — sẽ tự đọc tiếp khi có tin mới.")
            await self._refresh_panel(self.channel_id)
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
            f"Hàng đợi: {qlen} tin chưa đọc",
        ]
        if now_playing:
            lines.append(f"Đang đọc: {now_playing.get('text', '')[:80]}")
        return "\n".join(lines)
