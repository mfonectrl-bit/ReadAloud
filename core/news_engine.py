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
import re
import random
from typing import Optional

from config import TTS_VOICE, VALID_VOICES, TTS_MAX_CHARS_PER_CALL
from core.audio_convert import pcm_to_pytgcalls, AudioConvertError
from core.sound_effects import generate_news_stinger_pcm
from core.state_store import StateStore
from core.text_utils import build_reading_text, chunk_text
from core.tts import GeminiTTS, TTSError
from core.voice_manager import VoiceManager, VoiceManagerError
from logger import get_logger

log = get_logger("news_engine")

# GM3.1: / GM2.5: ... — mã version model dịch, không đọc thành tiếng.
_GM_TAG_RE = re.compile(r"\bGM\d+(?:\.\d+)*\s*:\s*", re.IGNORECASE)
# URL / t.me link → nói ngắn, không đánh vần link.
_URL_RE = re.compile(r"https?://\S+|www\.\S+|t\.me/\S+", re.IGNORECASE)
_MULTI_LINK_PHRASE = re.compile(r"(?:Xem link ở bản tin[\s.,;:]*){2,}", re.IGNORECASE)

# Khoảng chờ CỐ ĐỊNH sau khi tiếng bíp chuyển tiếp (nhạc nền -> tin) phát
# xong, trước khi bắt đầu đọc. Yêu cầu bro 2026-09-09: trước đây bíp phát
# NGAY khi có tin mới, rồi mới chạy TTS phía sau — khoảng lặng sau bíp dài
# ngắn tùy TTS, người nghe cảm thấy không liền mạch/real-time. Giờ TTS chạy
# NGẦM trước (xem _prepare_item_audio), bíp chỉ phát khi audio đã sẵn sàng,
# rồi chờ đúng khoảng CỐ ĐỊNH này (ngắn, đoán trước được) mới đọc.
_CHIME_TO_READ_DELAY_S = 1.0


def clean_for_speech(text: str) -> str:
    """Làm sạch text trước TTS: bỏ mã GM*, thay link bằng câu ngắn."""
    if not text:
        return ""
    text = _GM_TAG_RE.sub("", text)
    text = _URL_RE.sub("Xem link ở bản tin", text)
    text = _MULTI_LINK_PHRASE.sub("Xem link ở bản tin. ", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


MODE_SEQUENTIAL = "sequential"
MODE_PICK = "pick"


class NewsEngine:
    def __init__(self, channel_id: int, store: StateStore,
                 tts: GeminiTTS, voice: VoiceManager, notify_cb=None,
                 panel_refresh_cb=None, music=None):
        self.channel_id = channel_id
        self.store = store
        self.state = store.channel(channel_id)
        self.tts = tts
        self.voice = voice
        self.music = music   # BackgroundMusicLibrary hoặc None (tính năng tắt)
        # True khi đang phát 1 bài NHẠC NỀN (không phải tin) — KHÔNG lưu
        # Redis (chỉ tồn tại trong bộ nhớ phiên hiện tại): sau restart,
        # phiên phát nhạc cũ chắc chắn không còn tồn tại nữa (y hệt lý do
        # phải dọn now_playing ở restore_from_state()), nên để mặc định
        # False sau mỗi lần khởi tạo lại là đúng, không cần persist.
        self._playing_music = False
        # True khi đang phát tiếng chuông chuyển nhạc→tin — on_stream_end
        # PHẢI bỏ qua, nếu không sẽ coi chime là "hết bài" rồi nhảy sang
        # nhạc/hàng đợi, làm MẤT tin vừa pop (bug log: luôn phát đúng 67200
        # bytes = chime 0.35s rồi "Hết hàng đợi").
        self._playing_chime = False
        self._ignore_stream_ends = 0  # số stream_end (stop/chime) cần bỏ qua
        # Khoá đơn giản tránh on_stream_end chạy chồng (stop+chime+play
        # tạo nhiều stream_end gần như cùng lúc).
        self._stream_end_lock = asyncio.Lock()
        self._advancing = False  # đang TTS/play tin kế — bỏ qua stream_end chồng
        # Streaming/prefetch cho 1 tin nhiều đoạn (xem _speak_item() +
        # on_stream_end()) — xem CHANGELOG bug "delay 30s trước khi đọc":
        # _chunk_queue: list text các đoạn CÒN LẠI của tin đang đọc dở
        # (None nghĩa là không đang ở giữa 1 tin nhiều đoạn); _prefetch_task:
        # Task đang synth NGẦM đoạn `_chunk_queue[0]` (chạy song song trong
        # lúc đoạn hiện tại đang phát), None nếu chưa/không có gì đang prefetch.
        self._chunk_queue: Optional[list] = None
        self._prefetch_task: Optional["asyncio.Task"] = None
        self._chunk_voice = ""
        self._chunk_accent = ""
        self._chunk_speed = 1.0
        # Prefetch TIN KẾ TIẾP (khác prefetch đoạn trong cùng 1 tin) — pop sẵn
        # + synth đoạn 1 trong lúc tin hiện tại còn đang phát, để hết tin
        # hiện tại là phát luôn, không chờ TTS (giảm delay giữa các bản tin).
        self._next_item = None
        self._next_item_task: Optional["asyncio.Task"] = None
        self._next_item_chunks: Optional[list] = None
        self._next_item_voice = ""
        self._next_item_accent = ""
        self._next_item_speed = 1.0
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

    @property
    def is_playing_music(self) -> bool:
        return self._playing_music

    # ── Nhận tin nhắn mới từ channel/group đã attach ────────────────────
    async def handle_new_message(self, guid: str, text: str) -> int:
        """Gọi từ telethon_bot.py mỗi khi channel/group có tin nhắn mới.
        Đẩy vào hàng đợi (dedup theo guid = message id), tự đọc luôn nếu
        đang ở mode sequential + playback đang "playing" mà không có bài
        nào đang phát dở. Trả về 1 nếu tin được thêm mới, 0 nếu trùng/bỏ qua.

        QUAN TRỌNG: nếu đang chime/advancing/đang đọc — CHỈ enqueue, không
        gọi play_next thêm (tránh race nhiều tin dồn → pop chồng → mất tin)."""
        item = {"guid": guid, "text": text}
        added = await self.state.queue_push_new_items([item])
        if not added:
            return 0
        log.info(f"[{self.channel_id}] +1 tin mới vào hàng đợi.")
        mode = await self.state.get_mode()
        playback = await self.state.get_playback()
        if mode != MODE_SEQUENTIAL or playback != "playing":
            return added

        # Đang đọc / đang chuyển bài → chỉ xếp hàng, stream_end sẽ lấy tiếp.
        if self._advancing or self._playing_chime:
            log.info(f"[{self.channel_id}] Đang advancing/chime — chỉ xếp hàng, không play_next chồng.")
            return added
        now_playing = await self.state.get_now_playing()
        if now_playing:
            return added

        # Idle (hoặc đang nhạc nền): một task duy nhất bắt đầu đọc.
        self._advancing = True
        try:
            if self._playing_music:
                log.info(f"[{self.channel_id}] Tin mới về giữa lúc phát nhạc nền — ngắt nhạc, đọc tin ngay.")
                self._playing_music = False
                await self._interrupt_music_and_speak()
            else:
                await self.play_next_sequential()
        except Exception as e:
            log.error(f"[{self.channel_id}] Lỗi bắt đầu đọc sau tin mới: {e}")
        finally:
            self._advancing = False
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
        này đúng 1 lần trước khi vào GeminiTTS.synthesize_chunk_live()."""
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

    def _cancel_chunk_prefetch(self) -> None:
        """Huỷ prefetch đoạn trong tin + prefetch tin kế (nếu có)."""
        self._chunk_queue = None
        if self._prefetch_task and not self._prefetch_task.done():
            self._prefetch_task.cancel()
        self._prefetch_task = None

    def _cancel_next_item_prefetch(self, *, requeue: bool = True) -> None:
        """Huỷ prefetch tin kế. Nếu đã pop sẵn thì đẩy lại đầu hàng đợi."""
        item = self._next_item
        task = self._next_item_task
        self._next_item = None
        self._next_item_task = None
        self._next_item_chunks = None
        if task and not task.done():
            task.cancel()
        if requeue and item:
            # fire-and-forget requeue — không block skip/stop
            asyncio.create_task(self._requeue_item_front(item))

    async def _requeue_item_front(self, item: dict) -> None:
        """Đưa tin đã prefetch (pop sớm) trả lại hàng đợi — best effort."""
        try:
            # Ưu tiên API có sẵn; fallback push_new (có thể bị dedup theo guid)
            if hasattr(self.state, "queue_push_front"):
                await self.state.queue_push_front(item)
            else:
                await self.state.queue_push_new_items([item])
            log.info(f"[{self.channel_id}] Đã trả lại tin prefetch vào hàng đợi: {item.get('guid')}")
        except Exception as e:
            log.warning(f"[{self.channel_id}] Không requeue được tin prefetch: {e}")

    def _kick_off_prefetch(self) -> None:
        """Bắt đầu synth NGẦM đoạn `_chunk_queue[0]` (nếu còn đoạn).
        Đồng thời luôn cố gắng giữ 1 tin kế đã prefetch sẵn (buffer 1 tin)
        để hết tin hiện tại là phát luôn, không chờ TTS → giảm delay giữa
        2 bản tin mà không gây co giật âm thanh (TTS chạy nền song song)."""
        if self._chunk_queue:
            next_text = self._chunk_queue[0]
            self._prefetch_task = asyncio.create_task(
                self._synth_and_convert(next_text, self._chunk_voice, self._chunk_accent, self._chunk_speed)
            )
        else:
            self._prefetch_task = None
        # Buffer 1 tin kế: kick sớm (không đợi đoạn cuối) để tin sau sẵn sàng.
        asyncio.create_task(self._kick_off_next_item_prefetch())

    async def _kick_off_next_item_prefetch(self) -> None:
        """Pop sẵn 1 tin kế + synth đoạn đầu trong lúc tin hiện tại còn phát."""
        if self._next_item is not None:
            return
        try:
            mode = await self.state.get_mode()
            if mode != MODE_SEQUENTIAL:
                return
            playback = await self.state.get_playback()
            if playback != "playing":
                return
            if await self.state.queue_len() <= 0:
                return
            item = await self.state.queue_pop_next()
            if not item:
                return
            text = clean_for_speech(build_reading_text(item.get("text", "")))
            if not text:
                return
            voice_cfg = await self.state.get_voice_config()
            voice, accent = self._pick_voice_accent(voice_cfg)
            speed = voice_cfg.get("speed", 1.0)
            chunks = chunk_text(text, TTS_MAX_CHARS_PER_CALL)
            if not chunks:
                return
            self._next_item = item
            self._next_item_chunks = chunks[1:]
            self._next_item_voice = voice
            self._next_item_accent = accent
            self._next_item_speed = speed
            self._next_item_task = asyncio.create_task(
                self._synth_and_convert(chunks[0], voice, accent, speed)
            )
            log.info(f"[{self.channel_id}] Prefetch tin kế: {item.get('guid')} ({len(chunks)} đoạn)")
        except Exception as e:
            log.warning(f"[{self.channel_id}] Prefetch tin kế thất bại: {e}")
            self._next_item = None
            self._next_item_task = None

    async def _synth_and_convert(self, text_chunk: str, voice: str, accent: str, speed: float) -> bytes:
        """TTS 1 đoạn + convert 48kHz. REST trước, Live fallback. Timeout để
        1 request treo không làm bot im forever khi tin đổ dồn."""
        try:
            raw_pcm = await asyncio.wait_for(
                self.tts.synthesize_chunk(text_chunk, voice=voice, accent=accent),
                timeout=45.0,
            )
        except (TTSError, asyncio.TimeoutError) as e:
            log.warning(f"[{self.channel_id}] REST TTS fail/timeout, fallback Live: {e}")
            try:
                raw_pcm = await asyncio.wait_for(
                    self.tts.synthesize_chunk_live(text_chunk, voice=voice, accent=accent),
                    timeout=35.0,
                )
            except Exception as e2:
                raise TTSError(f"TTS timeout/fail REST+Live: {e2}") from e2
        return await pcm_to_pytgcalls(raw_pcm, speed=speed)

    # ── Chuẩn bị (TTS đoạn đầu + convert) 1 tin, KHÔNG phát ─────────────
    async def _prepare_item_audio(self, item: dict) -> Optional[tuple]:
        """Dùng chung cho _speak_item() lẫn 2 chỗ chuyển tiếp có chime
        (_interrupt_music_and_speak() / _on_stream_end_locked() nhánh
        was_music) — xem _CHIME_TO_READ_DELAY_S: TTS phải chạy NGẦM xong
        trước khi bíp, nên tách bước "chuẩn bị audio" ra khỏi bước "phát".

        Set now_playing + refresh panel ngay khi bắt đầu xử lý (tin đã được
        pop ra khỏi hàng đợi, coi như đang xử lý), TRƯỚC khi TTS chạy xong —
        giữ đúng hành vi cũ của _speak_item().

        Trả None nếu tin rỗng (không phải lỗi, không cần retry). RAISE lại
        TTSError/VoiceManagerError/AudioConvertError/OSError nếu TTS thật sự
        lỗi (đã tự notify/log/dọn state) — để caller tự quyết định retry tin
        khác, giữ đúng hành vi cũ."""
        text = clean_for_speech(build_reading_text(item.get("text", "")))
        if not text:
            log.warning(f"[{self.channel_id}] Tin rỗng, bỏ qua: {item.get('guid')}")
            await self.state.set_now_playing(None)
            return None

        await self.state.set_now_playing(item)
        await self._refresh_panel(self.channel_id)

        voice_cfg = await self.state.get_voice_config()
        voice, accent = self._pick_voice_accent(voice_cfg)
        speed = voice_cfg.get("speed", 1.0)
        chunks = chunk_text(text, TTS_MAX_CHARS_PER_CALL)
        if not chunks:
            await self.state.set_now_playing(None)
            return None

        try:
            pcm_48k = await self._synth_and_convert(chunks[0], voice, accent, speed)
        except (TTSError, VoiceManagerError, AudioConvertError, OSError) as e:
            preview = item.get("text", "")[:60]
            log.error(f"[{self.channel_id}] Lỗi phát tin '{preview}': {e}")
            await self._notify(f"⚠️ Lỗi khi đọc tin \"{preview}\": {e}")
            await self.state.set_now_playing(None)
            raise

        return pcm_48k, chunks[1:], voice, accent, speed

    # ── Phát 1 tin cụ thể (dùng chung cho cả 2 mode) ────────────────────
    async def _speak_item(self, item: dict) -> None:
            self._playing_music = False
            self._cancel_chunk_prefetch()
            prepared = await self._prepare_item_audio(item)
            if not prepared:
                self._chunk_queue = None
                return
            pcm_48k, chunks_rest, voice, accent, speed = prepared
            self._chunk_queue = chunks_rest
            self._chunk_voice, self._chunk_accent, self._chunk_speed = voice, accent, speed
            
            # Bắt đầu prefetch đoạn tiếp theo của tin
            self._kick_off_prefetch()

            # KHÔNG prefetch nhạc nền lúc đang đọc tin (tránh tranh CPU → vấp + dồn tiếng).
            # Buffer 2 bài sẵn được refill sau khi pick_random() lấy bài (xem background_music.py).

            await self.voice.play_pcm(self.channel_id, pcm_48k, join_as_channel=True)

    async def _interrupt_music_and_speak(self) -> None:
        """Tin mới về giữa lúc đang phát nhạc nền: KHÔNG dừng nhạc/bíp NGAY
        — pop tin + chạy TTS NGẦM trong lúc nhạc nền vẫn đang phát (tránh lộ
        khoảng lặng dài, khó đoán trước, sau tiếng bíp — yêu cầu bro
        2026-09-09). Chỉ khi audio đã sẵn sàng để phát mới: đổi stream sang
        bíp (KHÔNG rời voice chat — xem CHANGELOG bug "khựng+dồn tiếng" do
        rời/join call 2 lần liên tiếp) -> chờ đúng _CHIME_TO_READ_DELAY_S
        giây (cố định, ngắn) -> đọc ngay — tạo cảm giác liền mạch/real-time
        thay vì im lặng dài không rõ khi nào xong."""
        item = await self._pop_coalesced_from_queue()
        if not item:
            # Bị tin khác lấy mất / hàng đợi rỗng giữa chừng — quay lại
            # luồng bình thường (tự lo nhạc nền/join_silent nếu cần).
            await self.play_next_sequential()
            return

        try:
            prepared = await self._prepare_item_audio(item)
        except (TTSError, VoiceManagerError, AudioConvertError, OSError) as e:
            log.error(f"[{self.channel_id}] Lỗi chuẩn bị tin khi đang phát nhạc: {e}")
            prepared = None

        if not prepared:
            # Tin rỗng/lỗi TTS — bỏ qua tin này, thử tin kế (không chime,
            # không để nhạc đứng im chờ).
            try:
                await self.play_next_sequential()
            except Exception as e:
                log.error(f"[{self.channel_id}] Lỗi đọc tin kế sau khi tin trước lỗi: {e}")
            return

        pcm_48k, chunks_rest, voice, accent, speed = prepared

        # Audio đã sẵn sàng — giờ mới bíp + chờ cố định rồi đọc.
        #
        # KHÔNG gọi voice.stop() (=leave_call) ở đây nữa (bug đã fix — xem
        # CHANGELOG): rời voice chat rồi join lại 2 lần liên tiếp (1 lần
        # cho chime, 1 lần cho tin) trong vòng 1-2s gây khựng+dồn tiếng,
        # verify được qua log Railway thật (chime + tin play cách nhau
        # đúng lúc âm thanh bị lỗi). _play_transition_chime() bên dưới tự
        # gọi play_pcm() → pytgcalls ĐỔI STREAM TRỰC TIẾP trong cùng phiên
        # đang join (y hệt cơ chế mượt của luồng tin→tin tự động qua
        # on_stream_end, không hề rời call giữa 2 tin) — không cần rời
        # call ở bước chuyển nhạc→tin nữa.
        self._ignore_stream_ends += 1  # bỏ qua stream_end của chính tiếng chime
        self._playing_chime = True
        try:
            await self._play_transition_chime()
            await asyncio.sleep(_CHIME_TO_READ_DELAY_S)
        except Exception as e:
            log.warning(f"[{self.channel_id}] Chime lỗi (vẫn đọc tin): {e}")
        finally:
            self._playing_chime = False

        self._chunk_queue = chunks_rest
        self._chunk_voice, self._chunk_accent, self._chunk_speed = voice, accent, speed
        self._kick_off_prefetch()
        try:
            await self.voice.play_pcm(self.channel_id, pcm_48k, join_as_channel=True)
        except Exception as e:
            log.error(f"[{self.channel_id}] Lỗi đọc tin sau ngắt nhạc: {e}")
            await self.state.set_now_playing(None)

    async def _play_transition_chime(self) -> None:
            """Phát tiếng ping-pong 3 nốt ngắn chuyển từ NHẠC NỀN sang ĐỌC TIN."""
            owned = not self._playing_chime
            if owned:
                self._playing_chime = True
            try:
                chime_pcm = generate_news_stinger_pcm()
                await self.voice.play_pcm(self.channel_id, chime_pcm, join_as_channel=True)
                await asyncio.sleep(0.75)   # Phát đủ thời lượng 3 nốt stinger (~0.7s)
            except Exception as e:
                log.warning(f"[{self.channel_id}] Không phát được tiếng chuyển tiếp nhạc->tin: {e}")
            finally:
                if owned:
                    self._playing_chime = False

    async def _play_background_music(self) -> bool:
        """Thử phát 1 bài nhạc nền ngẫu nhiên. Trả False ngay (không làm
        gì) nếu tính năng tắt (self.music là None hoặc không có nguồn nào)
        — để nơi gọi phân biệt được nên fallback sang gì tiếp theo."""
        if not self.music:
            return False
        path = await self.music.pick_random()
        if not path:
            return False
        try:
            await self.voice.play_file(self.channel_id, path, join_as_channel=True)
            self._playing_music = True
            return True
        except VoiceManagerError as e:
            log.error(f"[{self.channel_id}] Lỗi phát nhạc nền: {e}")
            return False

    async def _pop_coalesced_from_queue(self) -> Optional[dict]:
        """Lấy tin đầu queue; nếu còn tin phía sau thì GỘP text (cách nhau
        bằng xuống dòng) tới giới hạn ký tự — đọc liên tục, không bỏ tin
        khi dồn 4–5 tin một lúc.

        Giới hạn ~3x TTS_MAX_CHARS_PER_CALL để vẫn chia đoạn TTS bình thường
        mà không tạo một bài quá dài một lần pop."""
        first = await self.state.queue_pop_next()
        if not first:
            return None
        texts = [first.get("text") or ""]
        guids = [str(first.get("guid") or "")]
        limit = max(TTS_MAX_CHARS_PER_CALL * 3, 4000)
        total = len(texts[0])
        merged = 0
        while True:
            qlen = await self.state.queue_len()
            if qlen <= 0:
                break
            nxt = await self.state.queue_pop_next()
            if not nxt:
                break
            t = nxt.get("text") or ""
            if total + len(t) + 2 > limit:
                # Trả lại tin không gộp được — đẩy lại queue (cuối; chấp nhận
                # lệch thứ tự nhẹ nếu không có queue_push_front).
                try:
                    if hasattr(self.state, "queue_push_front"):
                        await self.state.queue_push_front(nxt)
                    else:
                        await self.state.queue_push_new_items([nxt])
                except Exception as e:
                    log.warning(f"[{self.channel_id}] Không trả lại tin thừa khi gộp: {e}")
                break
            texts.append(t)
            guids.append(str(nxt.get("guid") or ""))
            total += len(t) + 2
            merged += 1
        if merged:
            log.info(f"[{self.channel_id}] Gộp {merged + 1} tin thành 1 lượt đọc ({total} ký tự).")
            return {
                "guid": "+".join(guids),
                "text": "\n\n".join(texts),
                "merged": True,
                "merged_count": merged + 1,
            }
        return first

    async def _play_prefetched_next_item(self) -> bool:
        """Phát tin đã prefetch (PCM đoạn 1 sẵn) — rút ngắn khoảng nghỉ giữa 2 tin."""
        item = self._next_item
        task = self._next_item_task
        chunks_rest = self._next_item_chunks or []
        voice = self._next_item_voice
        accent = self._next_item_accent
        speed = self._next_item_speed
        self._next_item = None
        self._next_item_task = None
        self._next_item_chunks = None
        self._playing_music = False
        self._cancel_chunk_prefetch()
        try:
            pcm_48k = await task
        except Exception as e:
            log.warning(f"[{self.channel_id}] Prefetch PCM lỗi, synth lại: {e}")
            try:
                await self._speak_item(item)
                return True
            except Exception as e2:
                log.error(f"[{self.channel_id}] Không phát được tin prefetch: {e2}")
                return False
        await self.state.set_now_playing(item)
        await self._refresh_panel(self.channel_id)
        self._chunk_queue = list(chunks_rest)
        self._chunk_voice, self._chunk_accent, self._chunk_speed = voice, accent, speed
        self._kick_off_prefetch()  # chunk + buffer tin kế tiếp theo
        try:
            await self.voice.play_pcm(self.channel_id, pcm_48k, join_as_channel=True)
            log.info(f"[{self.channel_id}] Phát tin prefetch ngay (không chờ TTS).")
        except Exception as e:
            log.error(f"[{self.channel_id}] Lỗi play tin prefetch: {e}")
            await self.state.set_now_playing(None)
            return False
        return True

    async def play_next_sequential(self) -> bool:
        """Lấy bài đầu hàng đợi và phát — dùng cho mode sequential, cả lúc
        bấm 'Tiếp tục' lẫn lúc callback on_stream_end tự động gọi lại.
        Nếu đã prefetch tin kế sẵn → phát ngay, không chờ TTS."""
        if self._next_item is not None and self._next_item_task is not None:
            return await self._play_prefetched_next_item()
        item = await self._pop_coalesced_from_queue()
        if not item:
            await self.state.set_now_playing(None)
            # KHÔNG set_playback("idle") ở đây — nếu đang "playing" thì phải
            # GIỮ NGUYÊN "playing" (chỉ tạm hết bài để đọc, không phải user
            # bấm Stop). Bug cũ: hạ về "idle" khiến handle_new_message()
            # (điều kiện `playback == "playing"`) không tự đọc được tin mới
            # tới sau đó nữa, phải vào menu bấm Resume tay mới đọc tiếp —
            # trái với đúng thông báo bên dưới ("sẽ tự đọc khi có tin mới").
            log.info(f"[{self.channel_id}] Hết hàng đợi — chờ bài mới.")
            if await self._play_background_music():
                await self._notify("📭 Đã đọc hết tin trong hàng đợi — đang phát nhạc nền, "
                                    "sẽ tự ngắt để đọc ngay khi có tin mới.")
            else:
                # Không có nhạc nền (tính năng tắt/hết nguồn) — bot vừa rời
                # (hoặc chưa từng vào) voice chat, để vậy banner "Phát trực
                # tiếp" sẽ TẮT và đứng im tới khi có tin MỚI thật sự tới, có
                # thể rất lâu (Zosh báo: tắt máy đi ngủ là mất banner, không
                # ai "Tham gia" nghe được). Chủ động join lại NGAY bằng đoạn
                # im lặng dài (60s, không phải 3s mặc định — tránh lặp lại
                # join/hết mỗi 3 giây suốt đêm, tốn tài nguyên + spam log).
                try:
                    await self.voice.join_silent(self.channel_id, seconds=60.0)
                    log.info(f"[{self.channel_id}] Đã chủ động join lại voice chat "
                             f"(giữ banner 'Phát trực tiếp' luôn bật) dù không có gì để phát.")
                except Exception as e:
                    log.warning(f"[{self.channel_id}] Không join lại được voice chat: {e}")
                await self._notify("📭 Đã đọc hết tin trong hàng đợi — sẽ tự đọc tiếp khi có tin mới.")
            await self._refresh_panel(self.channel_id)
            return False
        try:
            await self._speak_item(item)
            return True
        except Exception as e:
            log.error(f"[{self.channel_id}] Lỗi speak tin, bỏ qua sang tin khác: {e}")
            await self.state.set_now_playing(None)
            return False

    async def play_selected(self, guid: str) -> bool:
        """Mode pick: phát đúng 1 bài theo guid, KHÔNG tự chuyển bài kế khi
        xong (chờ admin chọn tiếp qua /list)."""
        item = await self.state.queue_pop_by_guid(guid)
        if not item:
            await self._notify("⚠️ Bài này không còn trong hàng đợi (có thể đã bị đọc hoặc dọn do quá cũ).")
            return False
        await self._speak_item(item)
        return True

    async def play_replay(self, guid: str, text: str) -> bool:
        """Nghe LẠI 1 tin BẤT KỲ LÚC NÀO qua nút 🔊 "Nghe đọc" dưới bài gốc.
        Khác play_selected(): KHÔNG tra hàng đợi (hàng đợi pop/xoá tin ngay
        khi đọc xong -> tra ở đó cho tin ĐÃ đọc luôn fail, đây là nguyên
        nhân bug "Không tìm thấy tin" bro báo kèm ảnh chụp màn hình).

        `text` do CALLER (telethon_bot.py) tự fetch lại TRỰC TIẾP từ tin
        gốc trên Telegram bằng message id (guid) ngay trước khi gọi hàm này
        — tin gốc vẫn còn nguyên trong kênh nên đọc lại được vô thời hạn,
        KHÔNG cần cache/TTL riêng (đã bỏ bản Redis history 7 ngày trước đó
        theo đúng góp ý của bro — tin gốc vẫn còn thì đọc lại được, mất/bị
        xoá thì thôi).

        Ngắt NGAY phát hiện tại (nhạc nền hoặc tin khác) để đọc tin được
        chọn trước — giống hệt hành vi play_selected()/pick, không tự động
        chuyển bài kế tiếp khi đọc xong."""
        text = (text or "").strip()
        if not text:
            await self._notify("⚠️ Không tìm thấy nội dung tin gốc (có thể đã bị xoá).")
            return False
        await self._speak_item({"guid": guid, "text": text})
        return True

    # ── Điều khiển từ command ──────────────────────────────────────────
    async def on_stream_end(self) -> None:
        """Callback khi hết audio bài phát."""
        if self._ignore_stream_ends > 0:
            self._ignore_stream_ends -= 1
            log.info(f"[{self.channel_id}] on_stream_end bỏ qua (còn ignore={self._ignore_stream_ends}).")
            return

        async with self._stream_end_lock:
            # Kiểm tra lại lần nữa trong lock
            if self._ignore_stream_ends > 0:
                self._ignore_stream_ends -= 1
                return
            
            # QUAN TRỌNG: Không bị return đứt đoạn bởi _advancing ở đây nữa
            await self._on_stream_end_locked()

    async def _on_stream_end_locked(self) -> None:
        if self._ignore_stream_ends > 0:
            self._ignore_stream_ends -= 1
            return
        if self._advancing:
            return
        # Còn đoạn (chunk) kế tiếp của CÙNG 1 tin đang đọc dở? (bài dài bị
        # chia nhiều đoạn TTS — xem _speak_item()). Việc này PHẢI kiểm tra
        # TRƯỚC mọi logic khác (nhạc nền/hàng đợi) vì đây vẫn là 1 tin,
        # chưa đọc xong — không phải "hết bài" thật.
        if self._chunk_queue:
            next_text = self._chunk_queue.pop(0)
            task = self._prefetch_task
            self._prefetch_task = None
            try:
                if task:
                    pcm_48k = await task   # đã prefetch sẵn lúc đoạn trước đang phát — gần như tức thời
                else:
                    # Hiếm: prefetch chưa kịp set (vd đoạn trước phát quá
                    # nhanh) — synth luôn bây giờ, chấp nhận delay nhỏ.
                    pcm_48k = await self._synth_and_convert(
                        next_text, self._chunk_voice, self._chunk_accent, self._chunk_speed)
            except (TTSError, VoiceManagerError, AudioConvertError, OSError) as e:
                log.error(f"[{self.channel_id}] Lỗi synth đoạn kế tiếp giữa 1 tin: {e}")
                await self._notify(f"⚠️ Lỗi khi đọc tiếp tin (đoạn giữa chừng): {e}")
                self._chunk_queue = None
                await self.state.set_now_playing(None)
                # KHÔNG return ở đây — rơi xuống logic bên dưới để tiếp tục
                # sang tin/nhạc nền kế tiếp thay vì đứng im hẳn vì 1 đoạn lỗi.
            else:
                self._kick_off_prefetch()
                await self.voice.play_pcm(self.channel_id, pcm_48k, join_as_channel=True)
                return

        was_music = self._playing_music
        self._playing_music = False
        await self.state.set_now_playing(None)
        mode = await self.state.get_mode()
        if mode != MODE_SEQUENTIAL:
            return
        playback = await self.state.get_playback()
        if playback != "playing":
            return

        # Đánh dấu advancing: stream_end khác bỏ qua; TTS timeout không kẹt forever.
        # Tin lỗi → thử tin kế trong queue (không im).
        self._advancing = True
        try:
            if was_music:
                # Nhạc đã hết tự nhiên (không có gì đang phát) — pop tin +
                # chạy TTS NGẦM TRƯỚC, chỉ bíp khi audio đã sẵn sàng, rồi
                # chờ đúng _CHIME_TO_READ_DELAY_S (cố định, ngắn) mới đọc —
                # cùng nguyên tắc với _interrupt_music_and_speak() (yêu cầu
                # bro 2026-09-09, tránh im lặng dài khó đoán sau tiếng bíp).
                item = await self._pop_coalesced_from_queue()
                if item:
                    try:
                        prepared = await self._prepare_item_audio(item)
                    except (TTSError, VoiceManagerError, AudioConvertError, OSError) as e:
                        log.error(f"[{self.channel_id}] Lỗi chuẩn bị tin sau khi nhạc nền hết: {e}")
                        prepared = None
                    if prepared:
                        pcm_48k, chunks_rest, voice, accent, speed = prepared
                        self._ignore_stream_ends += 1  # chỉ chime (nhạc đã hết tự nhiên)
                        self._playing_chime = True
                        try:
                            await self._play_transition_chime()
                            await asyncio.sleep(_CHIME_TO_READ_DELAY_S)
                        except Exception as e:
                            log.warning(f"[{self.channel_id}] Chime lỗi: {e}")
                        finally:
                            self._playing_chime = False
                        self._chunk_queue = chunks_rest
                        self._chunk_voice, self._chunk_accent, self._chunk_speed = voice, accent, speed
                        self._kick_off_prefetch()
                        try:
                            await self.voice.play_pcm(self.channel_id, pcm_48k, join_as_channel=True)
                        except Exception as e:
                            log.error(f"[{self.channel_id}] Lỗi play tin sau chime: {e}")
                            await self.state.set_now_playing(None)
                    else:
                        # Tin rỗng/lỗi TTS — thử tin kế nếu còn (không chime lại).
                        if await self.state.queue_len() > 0 or self._next_item is not None:
                            await self.play_next_sequential()
                else:
                    await self._play_background_music()
            else:
                ok = await self.play_next_sequential()
                if not ok and (await self.state.queue_len() > 0 or self._next_item is not None):
                    log.info(f"[{self.channel_id}] Tin trước lỗi — thử tin kế trong queue.")
                    await self.play_next_sequential()
        except Exception as e:
            log.error(f"[{self.channel_id}] Lỗi khi chuyển bài: {e}")
            try:
                if await self.state.queue_len() > 0 or self._next_item is not None:
                    await self.play_next_sequential()
            except Exception as e2:
                log.error(f"[{self.channel_id}] Retry chuyển bài cũng lỗi: {e2}")
        finally:
            self._advancing = False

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
        self._cancel_chunk_prefetch()
        self._cancel_next_item_prefetch(requeue=True)
        mode = await self.state.get_mode()
        await self.voice.stop(self.channel_id)   # trigger on_stream_end tự nhiên nếu đang phát
        await self.state.set_now_playing(None)
        if mode == MODE_SEQUENTIAL:
            ok = await self.play_next_sequential()
            return "⏭ Đã chuyển bài kế." if ok else "📭 Hết hàng đợi."
        return "⏭ Đã dừng bài hiện tại — dùng /list để chọn bài khác."

    async def cmd_stop(self) -> str:
        self._cancel_chunk_prefetch()
        self._cancel_next_item_prefetch(requeue=True)
        self._playing_music = False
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

    async def cmd_reconnect(self) -> str:
        """Chủ động join lại voice chat NGAY LẬP TỨC — dùng khi banner
        'Phát trực tiếp' biến mất (vd Telegram tự đóng phía server) mà
        không muốn đợi tin mới hay nhạc nền tự trigger. KHÔNG đổi
        playback/hàng đợi gì cả — chỉ đảm bảo voice chat đang mở để mọi
        người bấm 'Tham gia' nghe được."""
        if self.is_playing_music:
            return "🎵 Đang phát nhạc nền rồi — không cần bật lại."
        now_playing = await self.state.get_now_playing()
        if now_playing:
            return "▶️ Đang đọc tin rồi — không cần bật lại."
        try:
            if await self._play_background_music():
                return "🎵 Đã bật lại 'Phát trực tiếp' — đang phát nhạc nền chờ tin mới."
            await self.voice.join_silent(self.channel_id, seconds=60.0)
            return "✅ Đã bật lại 'Phát trực tiếp' — mọi người bấm 'Tham gia' nghe được rồi."
        except Exception as e:
            return f"⚠️ Không bật lại được: {e}"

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
        if self._playing_music:
            lines.append("🎵 Đang phát nhạc nền chờ tin mới.")
        elif now_playing:
            lines.append(f"Đang đọc: {now_playing.get('text', '')[:80]}")
        return "\n".join(lines)