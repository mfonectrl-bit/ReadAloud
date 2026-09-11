# -*- coding: utf-8 -*-
"""
core/news_engine.py — Bộ nào điều phối việc đọc tin cho 1 kênh
  - Bổ sung logic tự dừng toàn bộ process ngầm khi không có người nghe (ngoại trừ userbot)
  - Tự động khôi phục lại luồng phát khi có ít nhất 1 người tham gia voice call.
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

_GM_TAG_RE = re.compile(r"\bGM\d+(?:\.\d+)*\s*:\s*", re.IGNORECASE)
_URL_RE = re.compile(r"https?://\S+|www\.\S+|t\.me/\S+", re.IGNORECASE)
_MULTI_LINK_PHRASE = re.compile(r"(?:Xem link ở bản tin[\s.,;:]*){2,}", re.IGNORECASE)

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
        self.music = music   # BackgroundMusicLibrary hoặc None
        self._playing_music = False
        self._playing_chime = False
        self._ignore_stream_ends = 0
        self._stream_end_lock = asyncio.Lock()
        self._advancing = False
        self._chunk_queue: Optional[list] = None
        self._prefetch_task: Optional["asyncio.Task"] = None
        self._chunk_voice = ""
        self._chunk_accent = ""
        self._chunk_speed = 1.0

        self._notify = notify_cb or (lambda text: asyncio.sleep(0))
        self._refresh_panel = panel_refresh_cb or (lambda cid: asyncio.sleep(0))

        # Core Task kiểm tra định kỳ số lượng listener trong call
        self._call_monitor_task: Optional[asyncio.Task] = None
        self._is_paused_due_to_no_listeners = False
        self._start_call_monitor()

    @property
    def is_playing_music(self) -> bool:
        return self._playing_music

    # ── Task ngầm giám sát người tham gia Video Call ────────────────────
    def _start_call_monitor(self):
        if not self._call_monitor_task or self._call_monitor_task.done():
            self._call_monitor_task = asyncio.create_task(self._monitor_listeners_loop())

    async def _has_active_listeners(self) -> bool:
        """Kiểm tra ngoài Userbot/Bot có ít nhất 1 listener thực sự trong call không."""
        try:
            if hasattr(self.voice, "get_listeners_count"):
                listeners = await self.voice.get_listeners_count(self.channel_id)
                return listeners > 0
        except Exception as e:
            log.warning(f"[{self.channel_id}] Lỗi khi kiểm tra listeners count: {e}")
        # Mặc định cho phép chạy nếu chưa implement hoặc gọi bị lỗi
        return True

    async def _monitor_listeners_loop(self):
        """Loop định kỳ kiểm tra trạng thái video call mỗi 5 giây."""
        while True:
            try:
                await asyncio.sleep(5)
                has_listeners = await self._has_active_listeners()

                if not has_listeners and not self._is_paused_due_to_no_listeners:
                    playback = await self.state.get_playback()
                    if playback == "playing":
                        log.info(f"[{self.channel_id}] Không có người nghe trong call. Tạm dừng toàn bộ tiến trình...")
                        self._is_paused_due_to_no_listeners = True
                        self._cancel_chunk_prefetch()
                        self._playing_music = False
                        await self.voice.stop(self.channel_id)
                        await self._notify("⏸ Không có người nghe trong Video Call. Tạm dừng phát ngầm...")

                elif has_listeners and self._is_paused_due_to_no_listeners:
                    log.info(f"[{self.channel_id}] Phát hiện người tham gia call! Khôi phục tiến trình phát...")
                    self._is_paused_due_to_no_listeners = False
                    await self._notify("▶️ Có người tham gia Video Call! Đang tiếp tục đọc tin...")
                    playback = await self.state.get_playback()
                    if playback == "playing":
                        await self.play_next_sequential()

            except asyncio.CancelledError:
                break
            except Exception as e:
                log.error(f"[{self.channel_id}] Error in call monitor loop: {e}")
                await asyncio.sleep(5)

    # ── Nhận tin nhắn mới từ channel/group đã attach ────────────────────
    async def handle_new_message(self, guid: str, text: str) -> int:
        item = {"guid": guid, "text": text}
        added = await self.state.queue_push_new_items([item])
        if not added:
            return 0
        log.info(f"[{self.channel_id}] +1 tin mới vào hàng đợi.")

        # Nếu đang tạm dừng do không có người nghe thì dừng lại, chỉ lưu vào queue
        if self._is_paused_due_to_no_listeners:
            log.info(f"[{self.channel_id}] Hiện chưa có người nghe — chỉ xếp hàng tin mới.")
            return added

        mode = await self.state.get_mode()
        playback = await self.state.get_playback()
        if mode != MODE_SEQUENTIAL or playback != "playing":
            return added

        if self._advancing or self._playing_chime:
            log.info(f"[{self.channel_id}] Đang advancing/chime — chỉ xếp hàng, không play_next chồng.")
            return added
        now_playing = await self.state.get_now_playing()
        if now_playing:
            return added

        self._advancing = True
        try:
            if self._playing_music:
                log.info(f"[{self.channel_id}] Tin mới về khi đang phát nhạc nền — ngắt nhạc, báo chime và đọc tin.")
                self._playing_music = False
            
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

    def _kick_off_prefetch(self) -> None:
        # Nếu đang không có người nghe thì không prefetch TTS gây tốn tài nguyên
        if self._is_paused_due_to_no_listeners:
            return
        if self._chunk_queue:
            next_text = self._chunk_queue[0]
            self._prefetch_task = asyncio.create_task(
                self._synth_and_convert(next_text, self._chunk_voice, self._chunk_accent, self._chunk_speed)
            )
        else:
            self._prefetch_task = None

    async def _synth_and_convert(self, text_chunk: str, voice: str, accent: str, speed: float) -> bytes:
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

    # ── Phát 1 tin cụ thể ──────────────────────────────────────────────
    async def _speak_item(self, item: dict) -> None:
        if self._is_paused_due_to_no_listeners:
            log.info(f"[{self.channel_id}] Không có người nghe, bỏ qua lệnh speak_item.")
            return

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
        if self._is_paused_due_to_no_listeners:
            return

        if self._playing_music:
            try:
                await self.voice.pause(self.channel_id)
            except Exception as e:
                log.warning(f"[{self.channel_id}] Không pause được nhạc nền: {e}")

        item = await self._pop_coalesced_from_queue()
        if not item:
            if self._playing_music:
                try:
                    await self.voice.resume(self.channel_id)
                except Exception as e:
                    log.warning(f"[{self.channel_id}] Không resume được nhạc nền: {e}")
            await self.play_next_sequential()
            return

        self._ignore_stream_ends += 1
        self._playing_chime = True
        try:
            await self._play_transition_chime()
        except Exception as e:
            log.warning(f"[{self.channel_id}] Chime lỗi (vẫn tiếp tục): {e}")
        finally:
            self._playing_chime = False

        try:
            prepared = await self._prepare_item_audio(item)
        except (TTSError, VoiceManagerError, AudioConvertError, OSError) as e:
            log.error(f"[{self.channel_id}] Lỗi chuẩn bị tin '{item.get('guid')}': {e}")
            prepared = None

        if not prepared:
            log.warning(f"[{self.channel_id}] Tin lỗi TTS, thử chuyển tin tiếp theo hoặc bật lại nhạc nền...")
            ok = await self.play_next_sequential()
            if not ok and not self._playing_music:
                await self._play_background_music()
            return

        pcm_48k, chunks_rest, voice, accent, speed = prepared

        self._chunk_queue = chunks_rest
        self._chunk_voice, self._chunk_accent, self._chunk_speed = voice, accent, speed
        self._kick_off_prefetch()
        try:
            await asyncio.sleep(0.15)
            await self.voice.play_pcm(self.channel_id, pcm_48k, join_as_channel=True)
        except Exception as e:
            log.error(f"[{self.channel_id}] Lỗi đọc tin: {e}")
            await self.state.set_now_playing(None)

    async def _play_transition_chime(self) -> None:
        owned = not self._playing_chime
        if owned:
            self._playing_chime = True
        try:
            chime_pcm = generate_news_stinger_pcm()
            await asyncio.sleep(0.1)
            await self.voice.play_pcm(self.channel_id, chime_pcm, join_as_channel=True)
            await asyncio.sleep(0.75)
        except Exception as e:
            log.warning(f"[{self.channel_id}] Không phát được tiếng chime báo tin: {e}")
        finally:
            if owned:
                self._playing_chime = False

    async def _play_background_music(self) -> bool:
        if self._is_paused_due_to_no_listeners:
            return False
        if not self.music:
            return False
        if await self.state.get_music_muted():
            return False
        path = await self.music.pick_random()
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

    async def _pop_coalesced_from_queue(self) -> Optional[dict]:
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

    async def play_next_sequential(self) -> bool:
        if self._is_paused_due_to_no_listeners:
            log.info(f"[{self.channel_id}] Bỏ qua play_next_sequential vì chưa có người nghe.")
            return False

        item = await self._pop_coalesced_from_queue()
        if not item:
            await self.state.set_now_playing(None)
            log.info(f"[{self.channel_id}] Hết hàng đợi — chờ bài mới.")
            if await self._play_background_music():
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
        try:
            await self._speak_item(item)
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
        if self._ignore_stream_ends > 0:
            self._ignore_stream_ends -= 1
            log.info(f"[{self.channel_id}] on_stream_end bỏ qua (còn ignore={self._ignore_stream_ends}).")
            return

        async with self._stream_end_lock:
            if self._ignore_stream_ends > 0:
                self._ignore_stream_ends -= 1
                return
            await self._on_stream_end_locked()

    async def _on_stream_end_locked(self) -> None:
        if self._ignore_stream_ends > 0:
            self._ignore_stream_ends -= 1
            return
        if self._advancing or self._is_paused_due_to_no_listeners:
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
            if was_music:
                item = await self._pop_coalesced_from_queue()
                if item:
                    try:
                        prepared = await self._prepare_item_audio(item)
                    except (TTSError, VoiceManagerError, AudioConvertError, OSError) as e:
                        log.error(f"[{self.channel_id}] Lỗi chuẩn bị tin sau nhạc nền: {e}")
                        prepared = None
                    if prepared:
                        pcm_48k, chunks_rest, voice, accent, speed = prepared
                        self._ignore_stream_ends += 1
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
                            await asyncio.sleep(0.15)
                            await self.voice.play_pcm(self.channel_id, pcm_48k, join_as_channel=True)
                        except Exception as e:
                            log.error(f"[{self.channel_id}] Lỗi play tin sau chime: {e}")
                            await self.state.set_now_playing(None)
                    else:
                        if await self.state.queue_len() > 0:
                            await self.play_next_sequential()
                else:
                    await self._play_background_music()
            else:
                await asyncio.sleep(0.2)
                ok = await self.play_next_sequential()
                if not ok and (await self.state.queue_len() > 0):
                    log.info(f"[{self.channel_id}] Tin trước lỗi — thử tin kế trong queue.")
                    await self.play_next_sequential()
        except Exception as e:
            log.error(f"[{self.channel_id}] Lỗi khi chuyển bài: {e}")
            try:
                if await self.state.queue_len() > 0:
                    await self.play_next_sequential()
            except Exception as e2:
                log.error(f"[{self.channel_id}] Retry chuyển bài cũng lỗi: {e2}")
        finally:
            self._advancing = False

    async def cmd_play(self) -> str:
        self._is_paused_due_to_no_listeners = False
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
        self._is_paused_due_to_no_listeners = False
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

    async def cmd_stop(self) -> str:
        if self._call_monitor_task and not self._call_monitor_task.done():
            self._call_monitor_task.cancel()
        self._cancel_chunk_prefetch()
        self._playing_music = False
        await self.state.set_playback("idle")
        await self.state.set_now_playing(None)
        await self.voice.stop(self.channel_id)
        return "⏹ Đã dừng đọc tin và rời voice chat."

    async def cmd_set_mode(self, mode: str) -> str:
        if mode not in (MODE_SEQUENTIAL, MODE_PICK):
            return f"⚠️ Mode không hợp lệ: {mode}."
        await self.state.set_mode(mode)
        label = "Đọc tuần tự" if mode == MODE_SEQUENTIAL else "Đọc bản tin được chọn"
        return f"✅ Đã đổi chế độ: {label}."

    async def cmd_reconnect(self) -> str:
        self._is_paused_due_to_no_listeners = False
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
        if self._is_paused_due_to_no_listeners:
            lines.append("⏸ Tạm dừng do không có ai trong Video Call.")
        elif self._playing_music:
            lines.append("🎵 Đang phát nhạc nền chờ tin mới.")
        elif now_playing:
            lines.append(f"Đang đọc: {now_playing.get('text', '')[:80]}")
        if await self.state.get_music_muted():
            lines.append("🔇 Nhạc nền: đang TẮT (bấm nút để bật lại).")
        return "\n".join(lines)