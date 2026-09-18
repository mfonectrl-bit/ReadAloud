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
  - Mỗi channel_id có 1 NewsEngine riêng, chạy độc lập.
"""
import asyncio
import os
import re
import random
from typing import Optional

from config import TTS_VOICE, VALID_VOICES, TTS_MAX_CHARS_PER_CALL
from core.audio_convert import pcm_to_pytgcalls, AudioConvertError
from core.news_digest import NewsDigestBuffer, DIGEST_BATCH_SIZE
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

_CHIME_TO_READ_DELAY_S = 1.0

# [v0.6.3] Số giây chờ SAU KHI người nghe thật cuối cùng rời voice chat rồi
# mới thực sự pause (không pause ngay lập tức) — để chịu được rớt mạng
# chập chờn phía client Telegram (rời rồi tự vào lại gần như ngay), tránh
# pause/resume nháy liên tục. Xác nhận với bro — xem PROJECT_STATE.md.
IDLE_PAUSE_DEBOUNCE_SECONDS = 15.0

# [v0.6.13] Khoảng poll backup trong lúc đang idle — xem docstring
# NewsEngine._idle_poll_loop(). Xác nhận với bro: 20 giây.
IDLE_POLL_INTERVAL_S = 20.0

# [v0.7.3] Khoảng poll lưới an toàn kiểm tra call còn sống hay không — xem
# docstring NewsEngine._call_health_poll_loop(). Cùng chu kỳ với
# IDLE_POLL_INTERVAL_S cho nhất quán (không có yêu cầu riêng từ bro).
CALL_HEALTH_POLL_INTERVAL_S = 20.0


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
        self.music = music   # BackgroundMusicLibrary hoặc None
        self._playing_music = False
        # Path bài nhạc vừa/đang phát (đổi khi force_new / hết bài).
        self._current_music_path: Optional[str] = None
        self._playing_chime = False
        self._ignore_stream_ends = 0
        self._stream_end_lock = asyncio.Lock()
        self._advancing = False
        self._chunk_queue: Optional[list] = None
        self._prefetch_task: Optional["asyncio.Task"] = None
        self._chunk_voice = ""
        self._chunk_accent = ""
        self._chunk_speed = 1.0

        # [v0.9.2] Task TTS đang chạy + fail_counter (nhạc nền tạm sau N fail).
        # [v0.9.3] KHÔNG cancel khi tin mới tới.
        self._current_tts_task: Optional["asyncio.Task"] = None
        self._tts_fail_counter: Optional[list] = None

        # [v0.9.4] Tin đã TTS parallel xong, FIFO. Mỗi phần tử:
        # {"item": dict, "pcm": bytes}. Phát lần lượt, không chime giữa tin.
        self._ready_buffer: list = []
        # [v0.9.7] Task nền tiếp tục TTS các tin sau tin đầu (không block phát).
        self._bg_prepare_task: Optional["asyncio.Task"] = None

        # [v0.6.3] Tự pause/resume khi vắng/có người nghe thật (không tính
        # userbot) — xem on_listener_change(). Banner "Phát trực tiếp"
        # KHÔNG bao giờ bị tắt bởi cơ chế này (không gọi voice.stop()/leave).
        self._idle = False                      # True = đang pause do vắng người
        self._idle_debounce_task: Optional["asyncio.Task"] = None
        self._was_playing_before_idle = False   # có gì đang phát lúc bắt đầu idle không
        # [Fix vắng-người-vẫn-phát-nhạc, 0.7.6] True nếu on_stream_end() bị
        # bỏ qua do đang idle (bài/nhạc đã hết thật lúc vắng người) — khi có
        # người vào lại, không còn gì để voice.resume() cả, phải chủ động
        # chuyển bài kế thay vì chỉ resume(). Xem _on_stream_end_locked() và
        # _resume_after_idle().
        self._pending_advance_on_resume = False
        # [v0.6.13] Backup polling (xem _idle_poll_loop()) — event JOINED
        # từ pytgcalls đã ghi nhận KHÔNG bắn lại lần 2 trở đi khi call đang
        # ở trạng thái pause() native (log thật bro gửi: lần 1 tự resume
        # đúng qua event, lần 2 treo im hơn 1 tiếng dù có người vào lại).
        # Không thay thế cơ chế event (vẫn resume tức thì nếu event bắn
        # được) — chỉ là lưới an toàn hỏi lại participants thật định kỳ.
        self._idle_poll_task: Optional["asyncio.Task"] = None

        # [v0.7.3] Lưới an toàn dự phòng cho on_call_ended() — xem docstring
        # _call_health_poll_loop(). Chạy suốt vòng đời engine (không gắn với
        # self._idle như _idle_poll_task ở trên, vì call có thể chết bất kỳ
        # lúc nào, không riêng lúc idle), tự huỷ ở close().
        self._rejoin_lock = asyncio.Lock()
        self._call_health_task: "asyncio.Task" = asyncio.create_task(
            self._call_health_poll_loop())

        # [v0.7.0] Bản tin audio tổng hợp (digest mỗi 20 tin) — HOÀN TOÀN
        # độc lập với luồng đọc live phía trên (không dùng chung hàng đợi,
        # không bị idle-pause ảnh hưởng). Xem core/news_digest.py.
        self.digest = NewsDigestBuffer(
            channel_id=channel_id,
            tts=tts,
            telethon_client=voice.telethon_client,
            get_voice_config_fn=self.state.get_voice_config,
            music=music,
            notify_cb=notify_cb,
        )

        self._notify = notify_cb or (lambda text: asyncio.sleep(0))
        self._refresh_panel = panel_refresh_cb or (lambda cid: asyncio.sleep(0))

    @property
    def is_playing_music(self) -> bool:
        return self._playing_music

    # ── Nhận tin nhắn mới từ channel/group đã attach ────────────────────
    async def handle_new_message(self, guid: str, text: str) -> int:
        # [v0.7.0] Luôn đẩy vào bộ đệm digest bất kể trạng thái live (kể
        # cả lúc đang idle/pause) — 2 luồng độc lập, xác nhận với bro.
        self.digest.add(text)

        if self._idle:
            # [v0.6.3] Đã xác nhận với bro: tin đến lúc không ai nghe (đã
            # pause) sẽ BỎ HẲN — không lưu vào hàng đợi, không đọc bù khi
            # có người vào lại sau này.
            log.info(f"[{self.channel_id}] Bỏ qua tin mới (guid={guid}) — "
                     f"không có ai đang nghe (đã tự pause vì vắng người).")
            return 0
        item = {"guid": guid, "text": text}
        added = await self.state.queue_push_new_items([item])
        if not added:
            return 0
        log.info(f"[{self.channel_id}] +1 tin mới vào hàng đợi.")
        mode = await self.state.get_mode()
        playback = await self.state.get_playback()
        if mode != MODE_SEQUENTIAL or playback != "playing":
            return added

        if self._advancing or self._playing_chime:
            # [v0.9.3] Khi đang có người nghe + nhiều tin dồn: CHỈ xếp hàng,
            # KHÔNG huỷ TTS tin đang chuẩn bị. Huỷ (v0.9.2 điểm 5) khiến tin
            # đã pop khỏi queue bị mất → chỉ còn tin cuối được đọc. FIFO đầy đủ.
            log.info(f"[{self.channel_id}] Đang advancing/chime — tin mới (guid={guid}) "
                     f"chỉ xếp hàng, không huỷ TTS / không play_next chồng.")
            return added
        now_playing = await self.state.get_now_playing()
        if now_playing:
            return added

        self._advancing = True
        try:
            if self._playing_music:
                log.info(f"[{self.channel_id}] Tin mới về khi đang phát nhạc nền — ngắt nhạc, báo chime và đọc tin.")
                self._playing_music = False
            
            # Luôn gọi ngắt nhạc/báo chime và đọc tin bất kể nhạc nền có đang bật hay không
            await self._interrupt_music_and_speak()
        except Exception as e:
            log.error(f"[{self.channel_id}] Lỗi bắt đầu đọc sau tin mới: {e}")
        finally:
            self._advancing = False
        return added

    @staticmethod
    def _pick_voice_accent(cfg: dict) -> tuple:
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
        return random.choice(list(VALID_VOICES.keys())), ""

    def _cancel_chunk_prefetch(self) -> None:
        self._chunk_queue = None
        if self._prefetch_task and not self._prefetch_task.done():
            self._prefetch_task.cancel()
        self._prefetch_task = None

    def _cancel_inflight_prefetch_only(self) -> None:
        if self._prefetch_task and not self._prefetch_task.done():
            self._prefetch_task.cancel()
        self._prefetch_task = None

    def _kick_off_prefetch(self) -> None:
        if self._chunk_queue:
            next_text = self._chunk_queue[0]
            self._prefetch_task = asyncio.create_task(
                self._synth_and_convert(next_text, self._chunk_voice, self._chunk_accent, self._chunk_speed)
            )
            # [v0.7.8] Xem docstring _on_prefetch_task_done() — đọc trước
            # exception (nếu có) ngay khi task xong, để asyncio KHÔNG BAO
            # GIỜ in traceback thô "Task exception was never retrieved"
            # (dễ hiểu lầm là lỗi hệ thống) trong trường hợp task fail
            # NHƯNG bị huỷ/bỏ qua (VD bro bấm /skip đúng lúc) trước khi
            # _on_stream_end_locked() kịp `await task` để xử lý bình
            # thường như hiện tại.
            self._prefetch_task.add_done_callback(self._on_prefetch_task_done)
        else:
            self._prefetch_task = None

    def _on_prefetch_task_done(self, task: "asyncio.Task") -> None:
        """[v0.7.8] Đọc kết quả/exception của task prefetch ngay khi xong,
        chỉ để tránh traceback thô "Task exception was never retrieved"
        khi task bị bỏ qua không dùng tới. KHÔNG thay đổi hành vi xử lý
        thật — `_on_stream_end_locked()` sau đó vẫn `await task` bình
        thường (đọc `.exception()` ở đây không "tiêu" mất kết quả, task
        đã hoàn thành thì `await` lại vẫn trả đúng y kết quả/raise đúng y
        exception cũ). Chỉ log DEBUG mờ ở đây — log chi tiết + notify bro
        vẫn do nơi thực sự tiêu thụ kết quả đảm nhiệm như cũ, tránh lặp
        2 dòng log cho cùng 1 lỗi."""
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            log.debug(f"[{self.channel_id}] [prefetch] Task prefetch nền lỗi "
                      f"(đã đọc để tránh traceback thô, xử lý thật ở nơi "
                      f"tiêu thụ kết quả nếu còn cần dùng tới): {exc}")

    async def _synth_and_convert(self, text_chunk: str, voice: str, accent: str, speed: float,
                                  fail_counter: Optional[list] = None) -> bytes:
        # [v0.9.2] tts.synthesize() giờ tự giới hạn trong TTS_MAX_WAIT=300s
        # (5 phút, xem core/tts.py) — KHÔNG còn gTTS fallback (bro xác nhận
        # lại 2026-09-16), nên outer timeout ở đây chỉ cần khớp đúng 300s
        # làm trần an toàn cuối cùng, không cần dư thêm cho nhánh gTTS nữa.
        # Điểm 3 đã chốt: nếu treo thật sự chạm trần này, log phải RÕ RÀNG.
        try:
            raw_pcm = await asyncio.wait_for(
                self.tts.synthesize(text_chunk, voice=voice, accent=accent, fail_counter=fail_counter),
                timeout=300.0,
            )
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError as e:
            log.error(f"[{self.channel_id}] TTS CHẠM TRẦN AN TOÀN 300s (5 phút) mà chưa xong "
                      f"— huỷ, bỏ qua tin này. text preview={text_chunk[:60]!r}")
            raise TTSError(f"TTS timeout (300s): {e}") from e
        return await pcm_to_pytgcalls(raw_pcm, speed=speed)

    # ── Chuẩn bị (TTS đoạn đầu + convert) 1 tin, KHÔNG phát ─────────────
    async def _prepare_item_audio(self, item: dict, fail_counter: Optional[list] = None) -> Optional[tuple]:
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

        # [v0.9.4] TTS parallel mọi chunk → 1 PCM đầy đủ (kể cả "Global News Hubs")
        try:
            pcm_48k = await self._prepare_item_pcm_only(
                item, voice, accent, speed, fail_counter=fail_counter)
            if not pcm_48k:
                raise TTSError("TTS parallel trả về rỗng")
        except (TTSError, VoiceManagerError, AudioConvertError, OSError) as e:
            preview = item.get("text", "")[:60]
            log.error(f"[{self.channel_id}] Lỗi phát tin '{preview}': {e}")
            await self._notify(f"⚠️ Lỗi khi đọc tin \"{preview}\": {e}")
            await self.state.set_now_playing(None)
            raise

        return pcm_48k, [], voice, accent, speed

    # ── Phát 1 tin cụ thể ──────────────────────────────────────────────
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
        
        self._kick_off_prefetch()

        await asyncio.sleep(0.15)
        await self.voice.play_pcm(self.channel_id, pcm_48k, join_as_channel=True)

    async def _interrupt_music_and_speak(self) -> None:
        """Quy trình phát tiếng chime báo tin độc lập:
        1. Tạm dừng nhạc nền nếu đang phát.
        2. Luôn phát tiếng chime (stinger 3 nốt) báo hiệu có tin mới.
        3. Chạy TTS chuẩn bị bài đọc.
        4. Phát bài đọc.
        """
        # 1. Tạm dừng nhạc nền (nếu đang chạy)
        if self._playing_music:
            try:
                await self.voice.pause(self.channel_id)
            except Exception as e:
                log.warning(f"[{self.channel_id}] Không pause được nhạc nền: {e}")

        # 2. Chime báo tin mới tới hệ thống (1 lần — không chime giữa các tin)
        was_playing_music = self._playing_music
        self._ignore_stream_ends += 1
        self._playing_chime = True
        try:
            await self._play_transition_chime()
        except Exception as e:
            log.warning(f"[{self.channel_id}] Chime lỗi (vẫn tiếp tục): {e}")
        finally:
            self._playing_chime = False

        # 3. [v0.9.15] Sau chime → bài nhạc MỚI (không replay từ đầu bài cũ).
        music_resumed_for_wait = False
        if was_playing_music or self._current_music_path:
            try:
                ok = await self._play_background_music(force_new=True)
                if ok:
                    music_resumed_for_wait = True
                    log.info(f"[{self.channel_id}] Đã chuyển bài nhạc mới trong lúc chờ TTS.")
            except Exception as e:
                log.warning(f"[{self.channel_id}] Không phát nhạc sau chime: {e}")

        # 4. Parallel TTS (không block im lặng — nhạc đang phủ thời gian chờ)
        fail_counter = [0]
        self._tts_fail_counter = fail_counter
        ready = None
        try:
            self._current_tts_task = asyncio.create_task(
                self._pop_ready_or_prepare(fail_counter=fail_counter)
            )
            while True:
                try:
                    ready = await asyncio.wait_for(
                        asyncio.shield(self._current_tts_task), timeout=0.5
                    )
                    break
                except asyncio.TimeoutError:
                    # Nhạc đã bật từ bước 3; nếu vẫn chưa có nhạc thì thử lại.
                    if (fail_counter[0] >= 3 and not self._playing_music
                            and not music_resumed_for_wait):
                        log.info(f"[{self.channel_id}] TTS fail {fail_counter[0]} lần — "
                                 f"thử mở nhạc nền tạm.")
                        try:
                            if await self._play_background_music(force_new=True):
                                music_resumed_for_wait = True
                        except Exception as e:
                            log.warning(f"[{self.channel_id}] Không mở nhạc tạm: {e}")
                    continue
        except asyncio.CancelledError:
            log.info(f"[{self.channel_id}] Parallel TTS bị huỷ.")
            ready = None
        except Exception as e:
            log.error(f"[{self.channel_id}] Lỗi parallel TTS: {e}")
            ready = None
        finally:
            self._current_tts_task = None
            self._tts_fail_counter = None

        if not ready:
            self._ignore_stream_ends = max(0, self._ignore_stream_ends - 1)
            log.warning(f"[{self.channel_id}] Không có tin TTS sẵn sàng — thử queue/nhạc nền.")
            ok = await self.play_next_sequential()
            if not ok and not self._playing_music:
                await self._play_background_music(force_new=True)
            return

        # 5. TTS xong → cắt nhạc, đọc tin
        if music_resumed_for_wait or self._playing_music:
            try:
                await self.voice.pause(self.channel_id)
            except Exception as e:
                log.warning(f"[{self.channel_id}] Không tắt được nhạc nền tạm: {e}")
            self._playing_music = False

        item = ready["item"]
        pcm_48k = ready["pcm"]
        await self.state.set_now_playing(item)
        await self._refresh_panel(self.channel_id)
        self._chunk_queue = None
        try:
            await asyncio.sleep(0.15)
            await self.voice.play_pcm(self.channel_id, pcm_48k, join_as_channel=True)
        except Exception as e:
            log.error(f"[{self.channel_id}] Lỗi đọc tin: {e}")
            await self.state.set_now_playing(None)

    async def _play_transition_chime(self) -> None:
        """Phát tiếng ping-pong 3 nốt ngắn báo hiệu tin mới."""
        owned = not self._playing_chime
        if owned:
            self._playing_chime = True
        try:
            chime_pcm = generate_news_stinger_pcm()
            await asyncio.sleep(0.1)
            await self.voice.play_pcm(self.channel_id, chime_pcm, join_as_channel=True)
            await asyncio.sleep(0.75)   # Phát đủ thời lượng 3 nốt stinger (~0.7s)
        except Exception as e:
            log.warning(f"[{self.channel_id}] Không phát được tiếng chime báo tin: {e}")
        finally:
            if owned:
                self._playing_chime = False

    async def _play_background_music(self, *, force_new: bool = False) -> bool:
        """Phát nhạc nền. force_new=True → pick_random bài mới; False → path hiện tại nếu còn."""
        if not self.music:
            return False
        if await self.state.get_music_muted():
            return False
        path = None
        if not force_new and self._current_music_path and os.path.exists(self._current_music_path):
            path = self._current_music_path
            log.info(f"[{self.channel_id}] Phát tiếp bài nhạc hiện tại: "
                     f"{os.path.basename(path)}")
        else:
            path = await self.music.pick_random()
            if path:
                self._current_music_path = path
        if not path:
            return False
        try:
            await asyncio.sleep(0.15)
            await self.voice.play_file(self.channel_id, path, join_as_channel=True)
            self._playing_music = True
            return True
        except VoiceManagerError as e:
            log.error(f"[{self.channel_id}] Lỗi phát nhạc nền: {e}")
            return False

    async def _drain_queue_all(self) -> list:
        """Lấy TOÀN BỘ tin đang trong Redis queue (FIFO), xoá khỏi queue."""
        items = []
        while True:
            it = await self.state.queue_pop_next()
            if not it:
                break
            items.append(it)
        return items

    async def _prepare_item_pcm_only(self, item: dict, voice: str, accent: str, speed: float,
                                      fail_counter: Optional[list] = None) -> Optional[bytes]:
        """[v0.9.16] TTS parallel MỌI chunk → 1 PCM đầy đủ.

        Bug cũ: chunk giữa/cuối fail → `break` bỏ nốt phần còn lại
        (thường mất 'Global News Hubs' ở chunk cuối). Nay: retry 2 lần/chunk,
        không bỏ chunk sau khi chunk trước lỗi; chỉ fail cả tin nếu chunk 0
        vẫn lỗi hoặc không còn chunk nào thành công.
        """
        text = clean_for_speech(build_reading_text(item.get("text", "")))
        if not text:
            return None
        chunks = chunk_text(text, TTS_MAX_CHARS_PER_CALL)
        if not chunks:
            return None

        async def _synth_one(c_idx: int, c_text: str) -> bytes:
            last_err: Optional[Exception] = None
            for attempt in range(2):
                try:
                    return await self._synth_and_convert(
                        c_text, voice, accent, speed, fail_counter=fail_counter)
                except Exception as e:
                    last_err = e
                    log.warning(
                        f"[{self.channel_id}] TTS chunk {c_idx}/{len(chunks)} "
                        f"guid={item.get('guid')} attempt={attempt + 1}/2: {e}"
                    )
                    if attempt == 0:
                        await asyncio.sleep(1.0)
            raise last_err if last_err else TTSError("chunk TTS fail")

        results = await asyncio.gather(
            *[_synth_one(i, c) for i, c in enumerate(chunks)],
            return_exceptions=True,
        )
        pcms: list = []
        for i, r in enumerate(results):
            if isinstance(r, Exception):
                log.error(
                    f"[{self.channel_id}] TTS chunk {i}/{len(chunks)} tin "
                    f"{item.get('guid')} HẾT retry: {r}"
                )
                if i == 0:
                    return None
                # Không break — vẫn lấy các chunk sau nếu thành công (tránh mất footer).
                continue
            pcms.append(r)

        if not pcms:
            return None
        if len(pcms) < len(chunks):
            log.warning(
                f"[{self.channel_id}] Tin {item.get('guid')}: chỉ {len(pcms)}/{len(chunks)} "
                f"chunk TTS OK — có thể thiếu phần cuối (vd Global News Hubs)."
            )
        return b"".join(pcms)

    async def _parallel_prepare_queue(self, fail_counter: Optional[list] = None) -> int:
        """[v0.9.7] Drain queue → TTS parallel từng tin (giữ FIFO).

        QUAN TRỌNG: không `gather` chờ cả lô. Tin đầu xong → đẩy buffer và
        return ngay để phát; các tin sau chạy nền tiếp (`_bg_prepare_task`).
        Trước đây 1 tin timeout 35s × N làm cả hệ thống im vì chờ gather.
        """
        items = await self._drain_queue_all()
        if not items:
            return 0
        voice_cfg = await self.state.get_voice_config()
        voice, accent = self._pick_voice_accent(voice_cfg)
        speed = voice_cfg.get("speed", 1.0)
        log.info(f"[{self.channel_id}] Parallel TTS {len(items)} tin trong queue.")

        async def _one(it):
            try:
                pcm = await self._prepare_item_pcm_only(it, voice, accent, speed, fail_counter)
                return it, pcm
            except Exception as e:
                log.error(f"[{self.channel_id}] Parallel TTS lỗi tin {it.get('guid')}: {e}")
                return it, None

        tasks = [asyncio.create_task(_one(it)) for it in items]

        async def _fill_ordered(task_list):
            ok = 0
            for t in task_list:
                try:
                    it, pcm = await t
                except Exception as e:
                    log.error(f"[{self.channel_id}] Parallel task lỗi: {e}")
                    continue
                if pcm:
                    self._ready_buffer.append({"item": it, "pcm": pcm})
                    ok += 1
                    log.info(f"[{self.channel_id}] TTS sẵn sàng guid={it.get('guid')} "
                             f"(buffer={len(self._ready_buffer)})")
                else:
                    log.warning(f"[{self.channel_id}] Bỏ tin {it.get('guid')} (TTS fail).")
            log.info(f"[{self.channel_id}] Parallel TTS lô xong: {ok}/{len(task_list)} tin OK.")
            return ok

        fill_task = asyncio.create_task(_fill_ordered(tasks))

        # Chờ đến khi buffer có ≥1 tin HOẶC cả lô xong (toàn fail).
        while not self._ready_buffer and not fill_task.done():
            await asyncio.sleep(0.15)

        if not fill_task.done():
            # Tin đầu đã sẵn sàng — các tin sau chạy nền.
            self._bg_prepare_task = fill_task
        else:
            try:
                await fill_task
            except Exception as e:
                log.error(f"[{self.channel_id}] Parallel fill lỗi: {e}")

        return len(self._ready_buffer)

    async def _pop_ready_or_prepare(self, fail_counter: Optional[list] = None) -> Optional[dict]:
        """Lấy 1 tin đã TTS từ _ready_buffer; nếu trống thì parallel-prepare
        rồi lấy. Trả {"item", "pcm"} hoặc None."""
        if self._ready_buffer:
            return self._ready_buffer.pop(0)
        # Nếu nền đang fill, đợi thêm một chút thay vì drain lại queue rỗng.
        if self._bg_prepare_task and not self._bg_prepare_task.done():
            for _ in range(200):  # tối đa ~30s chờ tin kế trong buffer
                if self._ready_buffer:
                    return self._ready_buffer.pop(0)
                if self._bg_prepare_task.done():
                    break
                await asyncio.sleep(0.15)
            if self._ready_buffer:
                return self._ready_buffer.pop(0)
        n = await self._parallel_prepare_queue(fail_counter=fail_counter)
        if n <= 0 or not self._ready_buffer:
            return None
        return self._ready_buffer.pop(0)

    async def _cold_start_check_listener(self) -> bool:
        """[v0.8.2] Dùng ở các điểm "vừa join/rejoin xong, sắp convert
        nhạc nền/TTS thật" (resume_after_restart() — gọi từ
        channel_manager.restore_from_state() Cách B — và _rejoin()).

        Bug bro báo: mỗi lần deploy/rejoin, app convert nhạc + phát ngay
        (tốn CPU convert_file() thật) rồi MỚI kiểm tra có ai nghe không
        (qua on_listener_change() debounce 15s) — thừa việc nếu chưa ai
        vào nghe (log Railway thật xác nhận: convert nhạc lúc 02:54:42,
        mãi 02:55:00 mới phát hiện "Vắng người nghe").

        Cơ chế check đã có sẵn, chỉ cần đảo thứ tự: join NHẸ bằng PCM im
        lặng trước (join_silent() — không convert file gì cả, giữ đúng
        banner "Phát trực tiếp" như Cách B yêu cầu), rồi hỏi lại
        participants THẬT qua refresh_listeners() (có sẵn từ [0.6.3],
        trước đây chỉ dùng để seed sau khi ĐÃ phát nhạc/tin thật).

        - Có người nghe → trả True, để caller convert/phát như cũ.
        - Chưa ai nghe → vào thẳng _enter_idle() (không chờ debounce 15s
          nữa vì đằng nào cũng CHƯA phát gì để mà "vắng người khỏi 1 thứ
          đang phát") — _idle_poll_loop() có sẵn sẽ tự phát hiện người
          vào sau và trigger phát THẬT lần đầu qua nhánh mới thêm ở
          _resume_after_idle(). Trả False — caller khỏi làm gì thêm."""
        try:
            await self.voice.join_silent(self.channel_id, seconds=60.0)
        except VoiceManagerError as e:
            log.warning(f"[{self.channel_id}] Lỗi join nhẹ trước khi check người nghe: {e}")
            return False
        await asyncio.sleep(1.0)
        has_listener = await self.voice.refresh_listeners(self.channel_id)
        if has_listener:
            return True
        log.info(f"[{self.channel_id}] Chưa có ai nghe ngay sau khi join — bỏ qua convert "
                 f"nhạc/tin (giữ banner 'Phát trực tiếp'), tự phát khi có người vào.")
        await self._enter_idle()
        return False

    async def resume_after_restart(self) -> bool:
        """[v0.8.2] Thay cho gọi thẳng play_next_sequential() ở
        channel_manager.restore_from_state() (Cách B) — xem
        _cold_start_check_listener() để biết lý do."""
        if await self._cold_start_check_listener():
            return await self.play_next_sequential()
        return False

    async def play_next_sequential(self) -> bool:
        """[v0.9.9] Ưu tiên _ready_buffer; hết thì parallel-prepare.
        Nếu phải chờ TTS → bật nhạc nền ngay (không im); TTS xong cắt nhạc đọc tin."""
        music_for_wait = False
        if not self._ready_buffer:
            if not self._playing_music:
                try:
                    # [v0.9.15] Đọc tin xong / chờ TTS → bài nhạc MỚI (không loop cùng file).
                    if await self._play_background_music(force_new=True):
                        music_for_wait = True
                        log.info(f"[{self.channel_id}] Bật nhạc nền (bài mới) trong lúc chờ TTS tin kế.")
                except Exception as e:
                    log.warning(f"[{self.channel_id}] Không bật nhạc lúc chờ TTS: {e}")

        ready = await self._pop_ready_or_prepare()
        if not ready:
            await self.state.set_now_playing(None)
            log.info(f"[{self.channel_id}] Hết hàng đợi — chờ bài mới.")
            if self._playing_music:
                await self._notify("📭 Đã đọc hết tin trong hàng đợi — đang phát nhạc nền, "
                                    "sẽ tự ngắt để đọc ngay khi có tin mới.")
            elif await self._play_background_music(force_new=True):
                await self._notify("📭 Đã đọc hết tin trong hàng đợi — đang phát nhạc nền, "
                                    "sẽ tự ngắt để đọc ngay khi có tin mới.")
            else:
                try:
                    await self.voice.join_silent(self.channel_id, seconds=60.0)
                    log.info(f"[{self.channel_id}] Đã chủ động join lại voice chat giữ banner.")
                except Exception as e:
                    log.warning(f"[{self.channel_id}] Không join lại được voice chat: {e}")
                await self._notify("📭 Đã đọc hết tin trong hàng đợi — sẽ tự đọc tiếp khi có tin mới.")
            await self._refresh_panel(self.channel_id)
            return False

        if music_for_wait or self._playing_music:
            try:
                await self.voice.pause(self.channel_id)
            except Exception as e:
                log.warning(f"[{self.channel_id}] Không tắt nhạc trước khi đọc tin: {e}")
            self._playing_music = False

        item, pcm_48k = ready["item"], ready["pcm"]
        try:
            await self.state.set_now_playing(item)
            await self._refresh_panel(self.channel_id)
            self._chunk_queue = None
            await asyncio.sleep(0.15)
            await self.voice.play_pcm(self.channel_id, pcm_48k, join_as_channel=True)
            return True
        except Exception as e:
            log.error(f"[{self.channel_id}] Lỗi speak tin, bỏ qua sang tin khác: {e}")
            await self.state.set_now_playing(None)
            return False

    async def play_selected(self, guid: str) -> bool:
        item = await self.state.queue_pop_by_guid(guid)
        if not item:
            await self._notify("⚠️ Bài này không còn trong hàng đợi.")
            return False
        await self._speak_item(item)
        return True

    async def on_stream_end(self) -> None:
        async with self._stream_end_lock:
            if self._ignore_stream_ends > 0:
                self._ignore_stream_ends -= 1
                log.info(f"[{self.channel_id}] on_stream_end bỏ qua (còn ignore={self._ignore_stream_ends}).")
                return
            await self._on_stream_end_locked()

    async def _on_stream_end_locked(self) -> None:
        if self._advancing:
            # [v0.9.12] Hết bài (kể cả lúc chờ TTS) → pick/download bài KẾ,
            # không loop cùng 1 file (trước force_new=False → mãi tg_50).
            if self._playing_music:
                log.info(f"[{self.channel_id}] Nhạc hết trong lúc chờ TTS — chuyển bài kế.")
                try:
                    await self._play_background_music(force_new=True)
                except Exception as e:
                    log.warning(f"[{self.channel_id}] Không phát bài kế lúc chờ TTS: {e}")
            return

        # [Fix vắng-người-vẫn-phát-nhạc, 0.7.6] Trước đây chỉ check
        # state.get_playback() (flag admin /play /stop) — không check
        # self._idle (flag tự-pause khi vắng người), nên bài/nhạc hết lúc
        # vắng người vẫn bị chuyển bài kế + play_file/play_pcm (tạo stream
        # mới, đè lên pause() đã gọi ở _enter_idle()). Giữ nguyên toàn bộ
        # state hiện tại (không đọc/không phát gì thêm), để _resume_after_idle()
        # tự chuyển bài kế khi có người vào lại.
        if self._idle:
            self._pending_advance_on_resume = True
            log.info(f"[{self.channel_id}] on_stream_end bỏ qua vì đang idle "
                     f"(vắng người) — sẽ chuyển bài kế khi có người vào lại.")
            return

        if self._chunk_queue:
            next_text = self._chunk_queue.pop(0)
            task = self._prefetch_task
            self._prefetch_task = None
            try:
                if task:
                    pcm_48k = await task
                else:
                    pcm_48k = await self._synth_and_convert(
                        next_text, self._chunk_voice, self._chunk_accent, self._chunk_speed)
            except (TTSError, VoiceManagerError, AudioConvertError, OSError) as e:
                log.error(f"[{self.channel_id}] Lỗi synth đoạn kế tiếp giữa 1 tin: {e}")
                await self._notify(f"⚠️ Lỗi khi đọc tiếp tin: {e}")
                self._chunk_queue = None
                await self.state.set_now_playing(None)
            else:
                self._kick_off_prefetch()
                await asyncio.sleep(0.15)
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

        self._advancing = True
        try:
            has_pending = bool(self._ready_buffer) or (await self.state.queue_len() > 0)
            if was_music:
                # Nhạc hết + có tin chờ → chime 1 lần (báo tin tới), rồi parallel đọc
                if has_pending:
                    self._ignore_stream_ends += 1
                    self._playing_chime = True
                    try:
                        await self._play_transition_chime()
                        await asyncio.sleep(_CHIME_TO_READ_DELAY_S)
                    except Exception as e:
                        log.warning(f"[{self.channel_id}] Chime lỗi: {e}")
                    finally:
                        self._playing_chime = False
                    ok = await self.play_next_sequential()
                    if not ok:
                        # Hết bài thật → mới pick/download bài kế
                        await self._play_background_music(force_new=True)
                else:
                    # Hết bài nhạc tự nhiên → download/pick bài kế
                    await self._play_background_music(force_new=True)
            else:
                # Hết 1 tin → tin kế KHÔNG chime (tin đã phân cách bằng
                # "Global News Hubs"). Parallel buffer / queue.
                # [v0.9.22] Đảm bảo nhạc nền luôn bật lại khi hết tin + queue trống
                # (trước đây phụ thuộc play_next_sequential; khi digest heavy /
                # CPU throttle / race state thì nhạc im đến khi có tin mới).
                await asyncio.sleep(0.2)
                ok = await self.play_next_sequential()
                if not ok:
                    has_more = bool(self._ready_buffer) or (await self.state.queue_len() > 0)
                    if has_more:
                        log.info(f"[{self.channel_id}] Tin trước lỗi — thử tin kế.")
                        await self.play_next_sequential()
                    elif not self._playing_music:
                        # Queue thật sự trống và nhạc chưa chạy → force start
                        try:
                            await self._play_background_music(force_new=True)
                        except Exception as e:
                            log.warning(f"[{self.channel_id}] Không bật nhạc sau hết tin: {e}")
        except Exception as e:
            log.error(f"[{self.channel_id}] Lỗi khi chuyển bài: {e}")
            try:
                if self._ready_buffer or await self.state.queue_len() > 0:
                    await self.play_next_sequential()
                elif not self._playing_music:
                    await self._play_background_music(force_new=True)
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
        await self.state.set_music_muted(True)
        if self._playing_music:
            try:
                await self.voice.pause(self.channel_id)
            except Exception as e:
                log.warning(f"[{self.channel_id}] Lỗi tắt nhạc nền: {e}")
            return "🔇 Đã tắt nhạc nền — tin tức vẫn đọc bình thường."
        return "🔇 Đã tắt nhạc nền (sẽ không phát nhạc chờ) — tin tức vẫn đọc bình thường."

    async def cmd_resume(self) -> str:
        playback = await self.state.get_playback()
        if playback != "playing":
            return await self.cmd_play()
        await self.state.set_music_muted(False)
        if self._playing_music:
            try:
                await self.voice.resume(self.channel_id)
                return "🔊 Đã bật lại nhạc nền."
            except Exception as e:
                log.warning(f"[{self.channel_id}] Lỗi bật lại nhạc nền: {e}")
        return "🔊 Đã bật lại nhạc nền — sẽ phát khi hết tin trong hàng đợi."

    async def cmd_skip(self) -> str:
        self._cancel_chunk_prefetch()
        mode = await self.state.get_mode()
        await self.voice.stop(self.channel_id)
        await self.state.set_now_playing(None)
        if mode == MODE_SEQUENTIAL:
            ok = await self.play_next_sequential()
            return "⏭ Đã chuyển bài kế." if ok else "📭 Hết hàng đợi."
        return "⏭ Đã dừng bài hiện tại — dùng /list để chọn bài khác."

    async def _cancel_idle_poll(self) -> None:
        """[v0.6.13] Hủy task poll backup (nếu có) — gọi bất cứ khi nào
        rời trạng thái idle theo bất kỳ đường nào (resume thật, /stop,
        /reconnect, tự rejoin do call bị đóng ngoài ý muốn)."""
        task = self._idle_poll_task
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
        self._idle_poll_task = None

    async def cmd_stop(self) -> str:
        self._cancel_chunk_prefetch()
        self._playing_music = False
        await self.state.set_playback("idle")
        await self.state.set_now_playing(None)
        await self.voice.stop(self.channel_id)
        # [v0.6.3] Rời voice chat hẳn — reset luôn trạng thái idle/debounce,
        # vì lúc /play lại sau này sẽ join lại từ đầu (VoiceManager tự seed
        # lại danh sách người nghe, xem _seed_listener_snapshot()).
        if self._idle_debounce_task and not self._idle_debounce_task.done():
            self._idle_debounce_task.cancel()
        self._idle_debounce_task = None
        await self._cancel_idle_poll()
        self._idle = False
        self._was_playing_before_idle = False
        self._pending_advance_on_resume = False
        return "⏹ Đã dừng đọc tin và rời voice chat."

    async def cmd_set_mode(self, mode: str) -> str:
        if mode not in (MODE_SEQUENTIAL, MODE_PICK):
            return f"⚠️ Mode không hợp lệ: {mode}."
        await self.state.set_mode(mode)
        label = "Đọc tuần tự" if mode == MODE_SEQUENTIAL else "Đọc bản tin được chọn"
        return f"✅ Đã đổi chế độ: {label}."

    async def cmd_reconnect(self) -> str:
        # [v0.6.10] Trước khi tin vào cờ nội bộ (is_playing_music/
        # now_playing), kiểm tra THẬT xem call có còn sống không — nếu
        # bro lỡ tay tắt "Phát trực tiếp" từ chính userbot, các cờ này
        # KHÔNG có cơ hội tự dọn (không có on_stream_end nào fire), dẫn
        # tới treo sai "tưởng vẫn đang phát" mãi mãi, bấm nút cũng vô
        # dụng — xem CHANGELOG [0.6.10] (bug bro báo, đã tái hiện bằng
        # test trước khi fix).
        if await self.voice.is_in_call(self.channel_id):
            if self.is_playing_music:
                return "🎵 Đang phát nhạc nền rồi — không cần bật lại."
            now_playing = await self.state.get_now_playing()
            if now_playing:
                return "▶️ Đang đọc tin rồi — không cần bật lại."
        else:
            log.info(f"[{self.channel_id}] cmd_reconnect(): call thực sự đã bị đóng "
                     f"(dù cờ nội bộ có thể vẫn còn treo) — dọn state cũ trước khi rejoin.")
        try:
            tail = await self._rejoin()
            return f"✅ Đã bật lại 'Phát trực tiếp' — {tail}"
        except Exception as e:
            return f"⚠️ Không bật lại được: {e}"

    async def _rejoin(self) -> str:
        """[v0.6.10] Dọn sạch state cũ (now_playing/_playing_music/prefetch/
        idle-debounce — những cờ có thể đang treo sai nếu call vừa bị đóng
        ngoài ý muốn) rồi rejoin lại voice chat. Dùng chung cho cả
        cmd_reconnect() (bro bấm tay), on_call_ended() (tự động khi
        pytgcalls báo call vừa bị đóng ngoài ý muốn qua event LEFT_CALL) và
        _call_health_poll_loop() (tự động, lưới an toàn khi event đó không
        bắn — [v0.7.3]).

        [v0.7.3] Bọc bằng self._rejoin_lock để 3 nguồn gọi trên không bao
        giờ rejoin trùng lặp nếu vô tình trigger gần như cùng lúc (VD bro
        bấm /reconnect đúng lúc poll backup cũng vừa phát hiện call chết)."""
        async with self._rejoin_lock:
            # [v0.7.3] Check lại 1 lần nữa SAU khi có lock — nếu nguồn gọi
            # khác (đang xếp hàng chờ lock) vừa rejoin xong rồi thì khỏi
            # làm lại từ đầu (tránh join 2 lần liên tiếp gây giật).
            if await self.voice.is_in_call(self.channel_id):
                return "đã kết nối lại rồi (do nguồn khác vừa xử lý)."
            self._playing_music = False
            await self.state.set_now_playing(None)
            self._cancel_chunk_prefetch()
            if self._idle_debounce_task and not self._idle_debounce_task.done():
                self._idle_debounce_task.cancel()
            self._idle_debounce_task = None
            await self._cancel_idle_poll()
            self._idle = False
            self._was_playing_before_idle = False
            self._pending_advance_on_resume = False

            # [v0.8.2] Trước đây gọi thẳng _play_background_music() ở
            # đây bất kể có ai nghe không — đúng chỗ log Railway thật bro
            # gửi bắt được (convert nhạc lúc 02:54:42, ngay sau dòng
            # "[call-health-poll] ... tự rejoin" 02:54:34, mãi 02:55:00
            # mới phát hiện vắng người). Giờ check người nghe TRƯỚC (xem
            # _cold_start_check_listener() — hàm đó tự lo cả việc
            # join_silent giữ banner nếu chưa ai nghe).
            if await self._cold_start_check_listener():
                if await self._play_background_music():
                    return "đang phát nhạc nền chờ tin mới."
                await self.voice.join_silent(self.channel_id, seconds=60.0)
                return "đang chờ (im lặng) — mọi người bấm 'Tham gia' nghe được rồi."
            return "chưa có ai nghe — giữ banner (im lặng), sẽ tự phát khi có người vào."

    async def on_call_ended(self) -> None:
        """[v0.6.10] pytgcalls báo voice chat của channel này vừa bị đóng
        NGOÀI Ý MUỐN (bị kick/discard/CLOSED_VOICE_CHAT — ví dụ bro lỡ tay
        tắt "Phát trực tiếp" từ chính userbot). KHÔNG gọi khi chính code
        mình chủ động rời qua cmd_stop()/cmd_skip() (VoiceManager tự lọc
        qua _expected_leave, xem voice_manager.py). Tự dọn state + tự
        rejoin ngay, không cần đợi bro bấm nút."""
        log.warning(f"[{self.channel_id}] Voice chat vừa bị đóng ngoài ý muốn — tự rejoin lại...")
        try:
            tail = await self._rejoin()
            log.info(f"[{self.channel_id}] Tự rejoin OK — {tail}")
            if self._notify:
                await self._notify(f"⚠️ Voice chat kênh {self.channel_id} vừa bị đóng ngoài ý "
                                    f"muốn — đã tự bật lại 'Phát trực tiếp', {tail}")
        except Exception as e:
            log.error(f"[{self.channel_id}] Tự rejoin THẤT BẠI: {e}")
            if self._notify:
                await self._notify(f"⚠️ Voice chat kênh {self.channel_id} bị đóng ngoài ý muốn "
                                    f"và tự rejoin THẤT BẠI: {e} — cần bấm 'Bật lại Phát trực tiếp' thủ công.")

    async def _call_health_poll_loop(self) -> None:
        """[v0.7.3] Lưới an toàn dự phòng cho on_call_ended().

        Bug bro báo: lỡ tay bấm "Tham gia" bằng CHÍNH account userbot trong
        lúc account đó đang host "Phát trực tiếp" (join_as_channel). Log
        thật xác nhận: ngay sau đó call chết thật (resume()/pause() sau đó
        đều báo lỗi "The userbot is not in a call"), NHƯNG event
        `ChatUpdate.Status.LEFT_CALL` (cơ chế tự-rejoin CHÍNH, xem
        [0.6.10]) KHÔNG hề bắn lần nào — khác với kịch bản gốc [0.6.10]
        (bấm tắt "Phát trực tiếp" thẳng) vốn CÓ bắn event này. Do "tự đụng
        chính mình" (2 kiểu tham gia cùng 1 session) khiến Telegram/
        pytgcalls ngắt kết nối theo đường không sinh update chuẩn, không
        có cách nào verify sâu hơn nếu không có Railway shell — nên thêm
        lưới an toàn hỏi lại is_in_call() định kỳ, CÙNG hướng đã áp dụng ở
        _idle_poll_loop() cho vấn đề tương tự (event không đáng tin 100%).

        Chạy suốt vòng đời engine — chỉ THẬT SỰ hành động khi
        state.get_playback() == "playing" (bro chưa /stop rời hẳn); nếu
        bro đã /stop, is_in_call() sẽ (đúng ý) trả False mãi mãi mà KHÔNG
        được coi là lỗi — bỏ qua, không tự rejoin thừa phá ý /stop."""
        try:
            while True:
                await asyncio.sleep(CALL_HEALTH_POLL_INTERVAL_S)
                try:
                    playback = await self.state.get_playback()
                    if playback != "playing":
                        continue
                    if await self.voice.is_in_call(self.channel_id):
                        continue
                    log.warning(f"[{self.channel_id}] [call-health-poll] Phát hiện call đã "
                                f"chết mà KHÔNG có event LEFT_CALL nào bắn — tự rejoin "
                                f"(lưới an toàn, xem CHANGELOG [0.7.3]).")
                    tail = await self._rejoin()
                    log.info(f"[{self.channel_id}] [call-health-poll] Tự rejoin OK — {tail}")
                    if self._notify:
                        await self._notify(
                            f"⚠️ Phát hiện voice chat kênh {self.channel_id} bị đóng (không "
                            f"qua sự kiện bình thường) — đã tự bật lại 'Phát trực tiếp', {tail}")
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    log.error(f"[{self.channel_id}] [call-health-poll] Lỗi trong lưới an "
                              f"toàn (bỏ qua lượt này, thử lại lượt sau): {e}")
        except asyncio.CancelledError:
            return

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
        if await self.state.get_music_muted():
            lines.append("🔇 Nhạc nền: đang TẮT (bấm nút để bật lại).")
        if self._idle:
            lines.append("⏸ Đang tạm dừng do vắng người nghe (banner vẫn giữ, tự bật lại khi có người vào).")
        lines.append(f"🎧 Bản tin audio tổng hợp: {self.digest.pending_count()}/{DIGEST_BATCH_SIZE} tin đã gom.")
        return "\n".join(lines)

    # ── [v0.6.3] Tự pause/resume khi vắng/có người nghe thật ────────────
    # (không tính userbot — xem VoiceManager._resolve_join_as() /
    # _update_listener_state()). KHÔNG bao giờ gọi voice.stop()/leave_call
    # ở đây — banner "Phát trực tiếp" luôn được giữ nguyên, chỉ pause().
    async def on_listener_change(self, has_listener: bool) -> None:
        if has_listener:
            if self._idle_debounce_task and not self._idle_debounce_task.done():
                self._idle_debounce_task.cancel()
            self._idle_debounce_task = None
            if self._idle:
                await self._resume_after_idle()
            return

        # has_listener=False: người nghe thật cuối cùng vừa rời — KHÔNG
        # pause ngay, chờ debounce (xác nhận với bro: 15s) để chịu được
        # rớt mạng chập chờn (rời/vào lại gần như ngay).
        if self._idle_debounce_task and not self._idle_debounce_task.done():
            return   # đã có timer debounce đang chờ rồi, không tạo thêm
        self._idle_debounce_task = asyncio.create_task(self._debounced_enter_idle())

    async def _debounced_enter_idle(self) -> None:
        try:
            await asyncio.sleep(IDLE_PAUSE_DEBOUNCE_SECONDS)
        except asyncio.CancelledError:
            return   # có người vào lại trong lúc chờ — huỷ, không pause
        await self._enter_idle()

    async def _enter_idle(self) -> None:
        if self._idle:
            return
        self._idle = True
        now_playing = await self.state.get_now_playing()
        self._was_playing_before_idle = bool(now_playing) or self._playing_music
        if self._was_playing_before_idle:
            try:
                await self.voice.pause(self.channel_id)
                log.info(f"[{self.channel_id}] Vắng người nghe (>{IDLE_PAUSE_DEBOUNCE_SECONDS:.0f}s) "
                         f"— đã pause, giữ nguyên banner 'Phát trực tiếp'.")
            except Exception as e:
                log.warning(f"[{self.channel_id}] Lỗi pause khi vắng người: {e}")
        # Huỷ TTS đang chuẩn bị sẵn cho đoạn kế (nếu có) để không tốn API
        # Gemini vô ích khi chưa ai nghe — KHÔNG xoá self._chunk_queue.
        self._cancel_inflight_prefetch_only()
        # [v0.6.13] Bật lưới an toàn poll định kỳ — xem _idle_poll_loop().
        self._idle_poll_task = asyncio.create_task(self._idle_poll_loop())

    async def _idle_poll_loop(self) -> None:
        """[v0.6.13] Lưới an toàn cho việc phát hiện "có người quay lại
        nghe" trong lúc đang idle/paused. Event JOINED từ pytgcalls là
        đường CHÍNH (nhanh, gần như tức thì khi hoạt động) — nhưng log
        thật bro gửi cho thấy: lần vắng người ĐẦU TIÊN, event bắn đúng và
        tự resume ngay; lần vắng người THỨ HAI trở đi, event KHÔNG bao
        giờ bắn lại nữa dù có người vào lại thật (treo im hơn 1 tiếng).
        Nghi ngờ pytgcalls/Telegram không đẩy đều đặn participant update
        khi call đang ở trạng thái pause() native — chưa có cách verify
        sâu hơn (không có shell Railway), nên thêm lưới an toàn này thay
        vì chỉ sửa phần ngọn: mỗi IDLE_POLL_INTERVAL_S giây, chủ động hỏi
        lại participants THẬT qua voice.refresh_listeners() (đã có sẵn từ
        [0.6.3], vốn chỉ dùng lúc mới join) — không phụ thuộc hoàn toàn
        vào event nữa."""
        try:
            while self._idle:
                await asyncio.sleep(IDLE_POLL_INTERVAL_S)
                if not self._idle:
                    return
                has_listener = await self.voice.refresh_listeners(self.channel_id)
                if has_listener:
                    log.info(f"[{self.channel_id}] [idle-poll] Phát hiện có người nghe "
                             f"qua polling định kỳ (event JOINED có thể đã bị lỡ) — tự resume.")
                    await self._resume_after_idle()
                    return
        except asyncio.CancelledError:
            return

    async def _resume_after_idle(self) -> None:
        self._idle = False
        await self._cancel_idle_poll()
        pending_advance = self._pending_advance_on_resume
        self._pending_advance_on_resume = False
        if self._was_playing_before_idle:
            # Nếu thứ đang paused là nhạc nền NHƯNG admin đã chủ động tắt
            # nhạc nền (lệnh /pause -> music_muted=True) TRƯỚC hoặc TRONG
            # lúc vắng người — tôn trọng lựa chọn đó, không tự resume nhạc
            # admin đã tắt chỉ vì có người vào lại.
            skip = self._playing_music and await self.state.get_music_muted()
            if skip:
                log.info(f"[{self.channel_id}] Có người vào lại nhưng nhạc nền "
                         f"đang bị admin tắt (music_muted) — không tự resume.")
            elif pending_advance:
                # [Fix vắng-người-vẫn-phát-nhạc, 0.7.6] Bài/nhạc trước đã hết
                # THẬT trong lúc idle (on_stream_end bị bỏ qua ở
                # _on_stream_end_locked()) — không còn gì để voice.resume(),
                # phải chủ động chuyển bài kế như on_stream_end bình thường
                # lẽ ra đã làm.
                log.info(f"[{self.channel_id}] Có người vào nghe lại — bài trước "
                         f"đã hết lúc vắng người, chuyển bài kế.")
                await self._on_stream_end_locked()
            else:
                try:
                    await self.voice.resume(self.channel_id)
                    log.info(f"[{self.channel_id}] Có người vào nghe lại — đã resume.")
                except Exception as e:
                    log.warning(f"[{self.channel_id}] Lỗi resume khi có người vào lại: {e}")
                if self._chunk_queue and not self._prefetch_task:
                    self._kick_off_prefetch()
        else:
            # [v0.8.2] _was_playing_before_idle=False — vào idle lúc CHƯA
            # từng phát gì thật (xem _cold_start_check_listener()), nên
            # không có stream cũ nào để voice.resume() cả. Có người nghe
            # lần đầu → đây là lúc bắt đầu phát THẬT lần đầu tiên.
            log.info(f"[{self.channel_id}] Có người nghe lần đầu sau khi giữ banner chờ "
                     f"— bắt đầu phát.")
            await self.play_next_sequential()
        self._was_playing_before_idle = False
        
    async def close(self) -> None:
        """Dọn dẹp triệt để các background task trước khi shutdown."""
        self._cancel_chunk_prefetch()
        if self._idle_debounce_task and not self._idle_debounce_task.done():
            self._idle_debounce_task.cancel()
            try:
                await self._idle_debounce_task
            except asyncio.CancelledError:
                pass
        self._idle_debounce_task = None
        # [v0.7.3] Huỷ task poll lưới an toàn call-health — xem
        # _call_health_poll_loop(), tạo trong __init__, sống suốt vòng đời
        # engine nên phải tự dọn ở đây khi shutdown.
        if self._call_health_task and not self._call_health_task.done():
            self._call_health_task.cancel()
            try:
                await self._call_health_task
            except asyncio.CancelledError:
                pass