# CHANGELOG — News Voice Bot

---

## [0.9.23] — 2026-11-24 — Fix Railway build lỗi ntgcalls==3.0.0

### Bug
Railway build fail ở bước `pip install -r requirements.txt`:
`No matching distribution found for ntgcalls==3.0.0` (PyPI chỉ còn 3.0.6, 3.0.7 + bản beta/alpha).

### Nguyên nhân
`requirements.txt` pin cứng `ntgcalls==3.0.0`, bản này không còn trên PyPI.

### Đã sửa
- `requirements.txt`: `ntgcalls==3.0.0` → `ntgcalls==3.0.7` (py-tgcalls 3.0.0 yêu cầu `ntgcalls>=3.0.0,<4.0.0`).
- Verify: dry-run + cài thật trong venv sạch OK; import `PyTgCalls`, `MediaStream`, `GroupCallConfig`, `GroupCallParticipant`, `ChatUpdate`, `AudioParameters` OK.
- Scope: chỉ 1 file, không đụng code Python.

---

## [0.9.22] — 2026-09-18 — Fix nhạc nền im sau digest / hết tin

### Bug
Sau khi đăng bản tin audio tổng hợp (digest 20 tin), nhạc nền im bặt
cho đến khi có tin mới. Log: sau "Hết bài" không có "Hết hàng đợi" /
"Đang phát file nhạc nền".

### Nguyên nhân
Nhánh `_on_stream_end_locked` (hết tin, was_music=False) chỉ gọi
`play_next_sequential()`. Khi digest heavy + CPU throttle / race state,
fallback start nhạc bên trong `play_next_sequential` không chạy hoặc
state `_playing_music` lệch → im.

### Đã sửa
- `core/news_engine.py` — `_on_stream_end_locked` else branch + except:
  nếu `play_next_sequential()` trả False và queue thật sự trống và
  `_playing_music` vẫn False → force `_play_background_music(force_new=True)`.
- Scope: chỉ 1 file, đúng nhánh hết-tin → nhạc. Không đụng digest /
  voice_manager / background_music.

---

## [0.9.21] — 2026-09-17 — Chống Live TTS đọc lặp câu

### Bug
Sau khi thêm `gemini-3.8-live` (ưu tiên đầu), một số câu trong cùng 1 tin
bị model đọc 2 lần. Log không cho thấy cùng guid play 2 lần → không phải
race queue/playback; là hành vi Live model tự lặp phrase.

### Đã sửa
- `core/tts.py`: siết `_LIVE_SYSTEM_INSTRUCTION_BASE` — thêm CRITICAL:
  đọc mỗi câu/phrase đúng 1 lần, không restart/re-read bất kỳ phần nào.
- Scope: chỉ system instruction Live. Không đổi queue, chunk, priority.

---

## [0.9.20] — 2026-09-16 — Thêm gemini-3.8-live (unlimited RPD)

### Docs
- `gemini-3.8-live`: audio TTS, thay 3.1 Flash Live, low-latency.
- `gemini-3.8-live-extended-thinking`: **không thêm** — thinking async,
  `turn_complete` không = idle → không hợp đọc tin thuần.

### Pool
- Ưu tiên: **3.8 Live → 3.1 Live → 2.5 native → REST**
- Quota Live: unlimited rpm/interval 0

---

## [0.9.19] — 2026-09-16 — Giảm 429 + fix digest mp3_bytes

### 429
- Log: `You exceeded your current quota` → vừa **request dồn** (parallel tin + digest)
  vừa **quota thật** trên model REST.
- `TTS_GLOBAL_CONCURRENCY = 3` (semaphore toàn cục)
- Sau 429: nghỉ **3s** (thường 1.5s)

### Bug digest
- `del mp3_bytes` trước khi log size → UnboundLocalError — đã fix.

---

## [0.9.18] — 2026-09-16 — Chống OOM (Railway ~1GB)

### Nguyên nhân (log)
- Convert nhạc URL 50–120MB → WAV 48k stereo + vol_* trùng → peak RAM
- Digest atempo **cả khối** PCM ~100MB → `pcm_to_pytgcalls in: 101MB`
- Cache disk 300MB + nhiều bản WAV

### Đã sửa
1. **Cache nhạc** 300→**80MB**; bỏ file nén >**12MB**
2. **Cắt bài** max **180s** khi convert
3. **Bake volume** lúc convert — không tạo thêm `vol_*.wav`
4. Digest: speed **từng chunk**, `del` + `gc` sau encode MP3

---

## [0.9.17] — 2026-09-16 — Audit tính năng + dọn code thừa

### Checklist tính năng (static / log)
| Tính năng | Trạng thái |
|-----------|------------|
| /attach /detach /menu + nút | OK (telethon_bot) |
| Đọc tin sequential + FIFO queue | OK |
| Mode pick + play_selected | OK |
| Chime + nhạc bài mới lúc chờ TTS | OK (log) |
| Parallel TTS + buffer FIFO | OK |
| REST-first + chunk 500 + retry chunk | OK |
| Không cụt Global News Hubs | OK (0.9.16) |
| Idle khi vắng người / resume | OK (on_listener_change) |
| Pause/resume nhạc (music_muted) | OK |
| Digest 20 tin + concurrent 4 | OK (log đăng MP3) |
| Restore channel sau restart | OK |
| Call health / rejoin | OK (paths còn) |

### Dọn code
- Xóa `_pop_coalesced_from_queue` (không còn call-site)
- Rút docstring dài lỗi thời `tts.py` / `gemini_pool.py`
- Sửa comment cũ (`_apply_accent` prefix, coalesced)

### Giữ lại (không phải dead)
- `_chunk_queue` / prefetch: vẫn dùng `/pick` + `on_stream_end` chunk path
- `_apply_accent` no-op: giữ signature an toàn

---

## [0.9.16] — 2026-09-16 — Không cụt tin / mất Global News Hubs

### Bug
TTS chunk giữa/cuối fail → code `break` bỏ các chunk còn lại → tin bị cụt,
thường mất dòng cuối "Global News Hubs".

### Đã sửa
- `_prepare_item_pcm_only`: retry 2 lần/chunk; **không break** khi 1 chunk lỗi;
  vẫn ghép các chunk sau nếu OK; log nếu thiếu chunk.
- Digest: retry 2 lần/chunk tương tự.
- Live system instruction: nhấn mạnh đọc hết kể cả footer.

### Rà soát
- Nhạc force_new sau tin: ổn theo log.
- REST-first + chunk 500: ổn.
- RAM cao do file nhạc lớn (url_* 50–120MB) — không phải bug TTS; cache
  cleanup đã chạy.

---

## [0.9.15] — 2026-09-16 — Digest concurrent limit + nhạc bài mới sau tin

### Digest (`news_digest.py`)
- Parallel TTS giới hạn **4** job cùng lúc (Semaphore) — tránh spam key
  khi gather cả lô 20 tin × nhiều chunk.
- Vẫn dùng chung REST-first + chunk 500 (config/tts đã có).

### Nhạc nền (`news_engine.py`)
- Sau chime / hết tin / chờ TTS: **`force_new=True`** (bài mới).
- Không replay từ đầu cùng file (pause mid-song không khả dụng sau chime).

---

## [0.9.14] — 2026-09-16 — REST trước + chunk ngắn (ổn định như VDDubb)

### Mục tiêu
Nghe liên tục, giảm timeout / tin bị bỏ.

### Đã sửa
1. **TTS_PRIORITY**: REST → REST → Live → Live (REST trước).
2. **Chunk** mặc định **500** ký tự (trước 1800) — gần segment VDDubb.
3. **Timeout** REST/Live **45s** (trước 15–20s — cắt oan tin dài).
4. Failover sớm: REST 6 fail / Live 4 fail → model kế.
5. KEY_SWITCH_DELAY = 1s.

### File
`gemini_pool.py`, `tts.py`, `config.py`, `text_utils.py`

---

## [0.9.13] — 2026-09-16 — Soi VDDubb: siết Live concurrent + failover sớm

### Phân tích VDDubb vs ReadAloud
- **turn_complete**: hai bên GIỐNG NHAU (break khi `server_content.turn_complete`).
  Không phải nguyên nhân treo.
- VDDubb có `TTS_GLOBAL_SEMAPHORE` (giới hạn Live WS song song).
- ReadAloud parallel nhiều tin × 76 key trên Live trước khi sang REST → treo hàng loạt.

### Đã sửa
- `LIVE_SEMAPHORE` max 6 Live WebSocket cùng lúc (giống tinh thần VDDubb).
- Live: sau **8** fail → model kế (không vét 76×15s).
- REST: sau **12** fail → model kế.

---

## [0.9.12] — 2026-09-16 — Hết bài nhạc → luôn pick bài kế (không loop 1 file)

### Bug
Nhạc hết lúc chờ TTS gọi `force_new=False` → log mãi
"Phát tiếp bài nhạc hiện tại: tg_50_converted.wav".

### Đã sửa
`_on_stream_end_locked` khi `_advancing` + hết nhạc: `force_new=True`
(download/pick bài kế). `force_new=False` chỉ còn sau chime (tiếp cùng bài
đang dở, chưa hết).

---

## [v0.9.11] — 2026-09-16 — Lock key đang busy (giảm 409 Conflict)

### Yêu cầu
Parallel TTS đụng cùng key → 409 Conflict. Cần: key đang dùng thì
request khác phải chọn key khác.

### Đã sửa
**core/gemini_pool.py**
- `_busy_keys`: set key index đang giữ bởi 1 request.
- `pick_slot`: bỏ qua key busy; đánh dấu busy khi pick.
- `release_key(ki)`: nhả sau attempt.
- 409 Conflict → block key 5s trên mọi model.

**core/tts.py**
- Mỗi attempt: `finally: release_key(ki)`.

---

## [0.9.10] — 2026-09-16 — Giảm timeout 1 lần thử Live 15s / REST 20s

### Giải thích
Log `attempt timeout (35s)` là **chờ API Live treo**, không phải delay giữa key.
`KEY_SWITCH_DELAY` vẫn = **2s**. Tổng khoảng cách log ≈ timeout + 2s.

### Đã sửa
- `LIVE_ATTEMPT_TIMEOUT`: 35 → **15s**
- `REST_ATTEMPT_TIMEOUT`: 35 → **20s**
- `KEY_SWITCH_DELAY`: giữ **2s**

---

## [0.9.9] — 2026-09-16 — Nhạc nền khi chờ TTS tin kế (sau khi hết tin đang đọc)

### Bug (log)
Đọc xong tin → Parallel TTS tin kế (timeout 35s×N) → **im hoàn toàn**.
Nhạc chỉ được bật trong `_interrupt_music_and_speak` (ngắt từ nhạc),
không bật khi `play_next_sequential` chờ TTS sau khi hết tin đang đọc.

### Đã sửa (`core/news_engine.py`)
- `play_next_sequential`: buffer trống → bật nhạc (`force_new=False`) trước
  khi chờ TTS; TTS xong → pause nhạc → đọc tin.
- `_on_stream_end_locked` khi `_advancing` + đang nhạc: nhạc hết giữa lúc
  chờ TTS → phát lại cùng bài (không im).

---

## [0.9.8] — 2026-09-16 — Sau chime phát lại ngay bài nhạc đang dở (không download bài mới)

### Yêu cầu
Sau chime chờ TTS lâu → im. Cần: chime xong phát tiếp **cùng bài nhạc**
đang dở ngay; chỉ download bài kế khi **hết bài** tự nhiên.

### Đã sửa (`core/news_engine.py`)
- `_current_music_path`: nhớ path bài đang phát.
- `_play_background_music(force_new=False)`: phát lại path hiện tại, không
  `pick_random`/download.
- `force_new=True` chỉ khi hết bài tự nhiên (`on_stream_end` was_music).
- `_interrupt_music_and_speak`: sau chime → phát lại nhạc ngay, TTS chạy
  song song; TTS xong mới cắt nhạc đọc tin.

---

## [0.9.7] — 2026-09-16 — Fix im lặng khi nhiều tin dồn + nhạc tạm không phát

### Bug (log Railway)
6 tin vào liên tiếp → Parallel TTS 2 tin → 1 tin convert xong nhưng
`asyncio.gather` vẫn chờ tin kia timeout 35s×N → không phát gì.
Log "mở nhạc nền tạm" nhưng `voice.resume()` sau chime (stream đã hết)
→ nhạc không phát.

### Đã sửa (`core/news_engine.py`)
1. Parallel TTS: **không gather cả lô**. Tin đầu xong → buffer + phát ngay;
   các tin sau TTS nền (`_bg_prepare_task`), giữ FIFO.
2. Nhạc tạm lúc chờ TTS: dùng `_play_background_music()` thay `resume()`.

---

## [0.9.6] — 2026-09-16 — Fix round-robin TTS: delay 2s/key, vét đủ key rồi mới model kế

### Bug (log Railway)
Mỗi lần thử Live treo **60s** mới timeout → key kế (SouA → sUFY → u3Ak).
`max_fails` cap 20 → chưa hết 76 key đã có thể nhảy model.
Fail thường vẫn block slot 60s.

### Yêu cầu bro
- Delay ~2s giữa 2 lần thử key (tránh 429, không cần 60s).
- Vét đủ 76 key của model hiện tại → model kế → … → hết mới báo lỗi.

### Đã sửa
**core/tts.py**
- `KEY_SWITCH_DELAY = 2.0`
- `LIVE/REST_ATTEMPT_TIMEOUT = 35s` (đủ TTS thành công ~15–25s, fail nhanh hơn 60s)
- `max_fails_per_model = n_keys` (vét đủ key)
- `TTS_MAX_WAIT = 600s`

**core/gemini_pool.py**
- Fail thường (timeout): block slot **2s** (`RETRY_AFTER_TRANSIENT`)
- 429/quota: vẫn block dài
- Bỏ block cả model khi streak=20 (tts.py điều khiển chuyển model)

---

## [0.9.5] — 2026-09-16 — Fix AI đọc instruction accent + ba lăng nhăng (digest/live)

### Bug
Digest (và Live): AI đọc thành tiếng câu kiểu
"Speak with a Northern Vietnamese accent..." và nói thêm ngoài bản tin.

### Nguyên nhân
`_apply_accent()` ghép instruction tiếng Anh vào **text gửi TTS**.
Model TTS đọc nguyên text → đọc luôn instruction.

### Đã sửa (`core/tts.py`)
- Accent chuyển vào **system_instruction** (Live only).
- REST: gửi **nguyên văn bản tin**, không ghép accent text.
- User message = chỉ nội dung tin (`_READ_PROMPT_TEMPLATE = "{text}"`).
- System instruction siết: chỉ đọc user text, không comment/dịch/chào hỏi.

### Verify
ast.parse PASS; không còn `text_with_accent` / ghép prefix vào text.

---

## [0.9.4] — 2026-09-16 — Parallel TTS (live + digest) + siết prompt đọc đủ "Global News Hubs"

### Yêu cầu
1. Sau chime, TTS nhiều tin không gộp tuần tự — mỗi tin 1 luồng parallel,
   giữ thứ tự, merge rồi phát (giảm thời gian chờ sau chime).
2. AI tự bỏ đọc "Global News Hubs" (dòng cuối mỗi tin / tên kênh) → siết prompt.
3. Live: không chime giữa các tin (chỉ chime khi tin mới tới hệ thống).
4. Cả live + digest đều parallel.

### Đã sửa

**core/tts.py**
- `_READ_PROMPT_TEMPLATE` + `_LIVE_SYSTEM_INSTRUCTION`: bắt buộc đọc từ
  đầu đến cuối, không bỏ chữ ký/footer, nêu rõ "Global News Hubs".

**core/news_digest.py**
- Parallel TTS mọi chunk mọi tin trong lô (`asyncio.gather`), ghép theo
  (item_idx, chunk_idx).
- Trước đây chỉ `chunks[0]` → mất phần cuối tin dài.
- Timeout digest 110s → 300s (khớp live).

**core/news_engine.py**
- Bỏ gộp tin (`_pop_coalesced` chỉ còn pop 1).
- `_parallel_prepare_queue` / `_ready_buffer`: drain toàn queue → TTS
  parallel từng tin → phát FIFO.
- `_prepare_item_pcm_only`: TTS parallel mọi chunk trong 1 tin.
- Chime chỉ khi tin mới tới / hết nhạc có tin chờ — không chime giữa tin.
- Giữ idle-skip và FIFO không-cancel ([v0.9.3]).

### Verify
- ast.parse PASS 3 file
- Prompt có "Global News Hubs"
- Digest có gather + không chỉ chunks[0]

---

## [0.9.3] — 2026-09-16 — Fix nhiều tin dồn chỉ đọc tin cuối (đang có người nghe)

### Bug report
Khi đang có người nghe, 5 tin tới gần như cùng lúc → app chỉ đọc tin cuối.
(Idle/pause bỏ tin khi không ai nghe — giữ nguyên, đúng thiết kế.)

### Reproduce
Người đang nghe + N tin tới trong lúc TTS/chime/advancing đang chạy.

### Nguyên nhân
handle_new_message() (v0.9.2 điểm 5): tin mới tới lúc `_current_tts_task`
chạy → `cancel()` TTS tin trước. Tin đó đã `queue_pop` rồi → mất hẳn.
Cancel lặp → chỉ còn tin cuối sống sót.

### Đã sửa (đúng scope)
**core/news_engine.py** — `handle_new_message()`:
- Bỏ nhánh `_current_tts_task.cancel()` khi tin mới tới lúc advancing/chime.
- Chỉ xếp hàng (queue_push đã chạy trước đó), không huỷ TTS, không play_next chồng.
- FIFO: tin đã pop tiếp tục TTS; tin sau nằm queue → đọc tuần tự / coalesce.

Không đụng idle-skip, không đụng coalesce, không refactor.

### Verify
- py_compile / ast.parse PASS
- Grep: không còn cancel TTS trong handle_new_message

---

## [0.9.2] — 2026-09-16 — Fix ImportError next_model_in_chain + locked_model support

### Bug report
Deploy crash ngay khi start:
`ImportError: cannot import name 'next_model_in_chain' from 'core.gemini_pool'`

### Reproduce
main.py → channel_manager → news_engine → news_digest → tts.py:53
from core.gemini_pool import get_gemini_pool, LIVE_TTS_MODELS, next_model_in_chain

### Nguyên nhân
tts.py (thiết kế v0.9.2) gọi next_model_in_chain() và wait_and_pick(locked_model=...)
nhưng gemini_pool.py chưa export/implement 2 phần đó.

### Đã sửa (đúng scope)
**core/gemini_pool.py**
- Thêm next_model_in_chain(model) → model kế trong TTS_PRIORITY hoặc None.
- pick_slot(locked_model=None) + wait_and_pick(..., locked_model=None):
  khi locked_model có giá trị chỉ quét đúng model đó.

Không đụng tts.py, không refactor, không đổi behavior khác.

### Verify
- Import get_gemini_pool, LIVE_TTS_MODELS, next_model_in_chain: OK
- next_model_in_chain logic đúng theo TTS_PRIORITY
- py_compile / ast.parse PASS
- File gốc giữ nguyên, chỉ sửa trên draft

---

## [0.9.1] — 2026-09-16 — Sweep không chạm nổi model kế khi 1 model outage diện rộng + bỏ hẳn fallback gTTS (giọng nghe không nổi)

### Bug report (từ bro, log Railway thật sau khi deploy [0.9.0])
Nghe thử: chime báo tin tới nhưng đợi khá lâu mới ra giọng — hoá ra là
giọng gTTS, không phải Gemini TTS. Bro nghi thứ tự sweep (REST hết key
mới sang model kế) chưa chạy đúng.

### Nguyên nhân — xác nhận từ log, không đoán
Log (`1789537108015_logs_...log`) cho thấy đúng như bro nghi: 9-10 lần
thử liên tiếp, **100% đều là `gemini-2.5-flash-preview-tts`** (REST-1),
chưa từng chạm `gemini-3.1-flash-tts-preview` (REST-2) hay 2 model Live,
trước khi "Hết ngân sách 65s" → rơi gTTS. Nhưng thứ tự sweep [0.9.0] tự
nó KHÔNG sai — `pick_slot()` đúng như thiết kế: chỉ chuyển model kế khi
TOÀN BỘ key của model hiện tại bị block. Vấn đề là con số không khớp thực
tế: model REST-1 bị outage thật (mọi key đều timeout 8s), mà pool có 76
key → vét hết 1 model cần 76×8s ≈ 608s, trong khi `GEMINI_POOL_BUDGET`
chỉ 65s. Kết quả: sweep về mặt lý thuyết đúng thứ tự, nhưng về mặt thời
gian KHÔNG BAO GIỜ đủ ngân sách để chạm tới model kế khi model đầu bị
outage diện rộng — luôn rơi thẳng gTTS sau ~9 lần thử.

### Đã sửa

**`core/gemini_pool.py`**
- Thêm `MAX_CONSECUTIVE_FAIL_PER_MODEL = 20` (bro chọn, N=3 ban đầu đề
  xuất bị bro từ chối vì "bỏ cuộc sớm quá") — đếm dồn số lần fail LIÊN
  TIẾP trên 1 model (cộng dồn qua các key khác nhau, không phân biệt
  rate-limit/lỗi khác). Chạm ngưỡng → block TOÀN BỘ model đó (mọi key,
  `RETRY_AFTER_ERROR`=60s) để sweep rớt xuống model kế trong thời gian
  hợp lý, thay vì phải vét cạn 76 key mới chuyển. Reset về 0 mỗi khi
  model có lại 1 lần thành công (`record_success()`).
- Đổi thứ tự 2 model Live trong `TTS_PRIORITY` theo yêu cầu bro:
  `gemini-3.1-flash-live-preview` (Live-1) thử trước
  `gemini-2.5-flash-native-audio-preview-12-2025` (Live-2) — trước đây
  ngược lại. 2 model REST không đổi thứ tự.

**`core/tts.py`** — bỏ hẳn fallback gTTS (bro: "giọng đọc của nó không
thể nghe nổi"):
- Xoá `_call_gtts_sync()`, `_call_gtts()`, `_decode_mp3_to_pcm()`,
  constant `_GTTS_LANG`, import `gtts`.
- `synthesize()`: khi pool cạn slot (cả 4 model) → raise thẳng
  `TTSError` thay vì gọi gTTS. Đã kiểm tra `news_engine.py`/
  `news_digest.py`: cả 2 nơi gọi `synthesize()` đã bắt sẵn `TTSError`
  (log lỗi + notify user + bỏ qua tin đó) — không cần sửa gì thêm ở 2
  file này.
- Cập nhật lại các log message/docstring còn nhắc "fallback gTTS" cho
  khớp thực tế (cùng file đang sửa).

**`requirements.txt`** — bỏ dòng `gTTS==2.5.3` + comment liên quan.

### Đối chiếu scope
Chỉ đụng đúng 3 file: `core/gemini_pool.py`, `core/tts.py`,
`requirements.txt`. KHÔNG đổi `core/news_engine.py`/`core/news_digest.py`
(logic bắt lỗi ở đó đã đúng sẵn) — 2 file này vẫn còn vài dòng comment cũ
nhắc tới gTTS (giải thích outer timeout 110s), để nguyên vì ngoài scope
yêu cầu, không ảnh hưởng hành vi chạy thật.

### Verify
`py_compile` PASS cả `core/gemini_pool.py` + `core/tts.py`. Grep xác
nhận sạch mọi tham chiếu `gtts`/`gTTS` trong code Python (`requirements.txt`
cũng đã bỏ). 🔴 Chưa test mạng Gemini thật — cần bro deploy Railway,
nghe thử lúc model REST-1 die diện rộng, xem log
`[GeminiPool] model=... fail 20 lần liên tiếp → block TOÀN BỘ model` xuất
hiện và sweep có chạm được REST-2/Live trong 1 lần đọc tin hay không (vì
không còn gTTS, nếu cả 4 model đều die thật thì tin đó sẽ bị bỏ qua hẳn —
đúng thiết kế mới, cần bro xác nhận chấp nhận được).

---

## [0.9.0] — 2026-09-16 — Fix round-robin TTS sai thứ tự (Live test trước REST) + fallback gTTS không bao giờ chạy khi cả pool treo

### Bug report (từ bro)
Bản tin liên tục KHÔNG được đọc: nhạc nền phát xong, có tiếng chime báo tin
tới, nhưng không đọc được, rồi quay lại phát nhạc — lặp lại liên tục. Bro
nghi ngờ đúng: cơ chế round-robin TTS (sửa sáng cùng ngày, [0.8.0]/[0.8.1])
hoạt động sai.

### Nguyên nhân #1 — thứ tự model bị đảo ngược (xác nhận từ code, không đoán)
`core/gemini_pool.py` [0.8.0] port nguyên xi cơ chế "weighted cycle" từ
project VDDubb (`TTS_WEIGHTS`), trong đó 2 model Live có trọng số cao hơn
(5, 4) đứng TRƯỚC 2 model REST (2, 1) trong dict, và `_build_cycle()` duyệt
đúng theo thứ tự khai báo dict đó. Kết quả: mọi round-robin luôn vét cạn 2
model Live (76 key) TRƯỚC, chỉ chạm REST sau khi Live hết key — trong khi
yêu cầu thật của bro (và của ReadAloud, khác VDDubb) là 2 model REST (nhanh,
tin cậy hơn) phải luôn được thử TRƯỚC, 2 model Live chỉ là fallback.

### Nguyên nhân #2 — fallback gTTS bị outer timeout huỷ ngang, không bao giờ chạy
`SLOT_TIMEOUT=20s` (mỗi slot) × outer timeout `90s` (`news_engine.py`/
`news_digest.py`) → khi 1 tier model bị treo hàng loạt (đúng tình huống Live
không trả `turn_complete`, đã log ở [0.8.1]), toàn bộ 90s bị ăn hết bởi
vòng lặp thử slot BÊN TRONG `synthesize()`, khiến `asyncio.wait_for(...,
timeout=90.0)` ở caller huỷ NGANG cả coroutine `synthesize()` — kể cả nhánh
fallback gTTS nằm bên trong hàm đó cũng bị huỷ theo, không bao giờ kịp
chạy. Tin bị bỏ hoàn toàn thay vì được đọc bằng giọng gTTS (còn hơn im
lặng, đúng thiết kế ban đầu [0.8.0] nhưng chưa từng hoạt động thật vì lỗi
này).

### Đối chiếu với VDDubb gốc (bro gửi lại project thật để tham khảo)
VDDubb tự nó CŨNG ưu tiên Live trước (đúng nhu cầu riêng: Live unlimited-RPD
cho job dub video dài) — không sai với VDDubb, nhưng KHÔNG khớp yêu cầu của
ReadAloud (REST trước). VDDubb cũng không dùng "weighted cycle" để chọn
slot theo từng lần gọi — nó LOCK 1 model cho cả job rồi vét cạn key của
đúng model đó (`_pick_tts_preferred_locked`), chỉ chuyển model khi có tín
hiệu fail thật rõ ràng qua `_get_next_model()`. ReadAloud không cần lock
model xuyên suốt (mỗi chunk tin độc lập — đã chốt từ [0.8.0]), nên áp dụng
đúng tinh thần "vét cạn key trước khi chuyển model" nhưng KHÔNG cần cơ chế
lock qua Redis như VDDubb (không có khái niệm "job" nhiều segment ở đây).

### Đã sửa

**`core/gemini_pool.py`** — viết lại hoàn toàn cơ chế chọn slot:
- Bỏ hẳn `TTS_WEIGHTS`, `_build_cycle()`, `_cycle`/`_cycle_idx`/
  `_cycle_expires`, `CYCLE_CACHE_TTL`.
- Thêm `TTS_PRIORITY` — danh sách thứ tự CỨNG: REST-1 → REST-2 → Live-1 →
  Live-2 (đúng yêu cầu bro).
- `pick_slot()` viết lại: LUÔN quét từ đầu `TTS_PRIORITY` mỗi lần gọi — hết
  key rảnh của model hiện tại (do đang bị `retry_after` block, không phải
  do đếm số lần thử) mới rơi xuống model kế. Trong từng model, vẫn
  round-robin qua key theo con trỏ riêng `_key_idx[model]` (persist giữa
  các lần gọi) để trải đều tải, không phải luôn bắt đầu từ key đầu.
- `SlotState`/`can_use()`/`record_usage()`/`record_success()`/
  `record_failure()`/`blacklist_model()`/`prune()`: giữ NGUYÊN, không đổi
  logic — 429 vẫn block toàn bộ model của đúng key đó, lỗi khác chỉ block
  đúng 1 slot 60s.

**`core/tts.py`**
- `SLOT_TIMEOUT`: `20.0` → `8.0`. Lý do (bro chỉ ra đúng): 429/lỗi HTTP
  thật fail gần như tức thời (<1-2s), timeout lớn không có tác dụng "chống
  429" — chỉ có tác dụng (bất lợi) khi 1 slot treo thật, làm mất quá nhiều
  budget cho 1 lần treo, không kịp quét hết key khi có nhiều key.
- Thêm `GEMINI_POOL_BUDGET = 65.0` — ngân sách thời gian NỘI BỘ cho toàn bộ
  vòng quét GeminiPool (tách khỏi outer timeout ở caller), đảm bảo vòng lặp
  LUÔN tự dừng đúng lúc để nhường thời gian cho nhánh fallback gTTS chạy
  trọn vẹn trước khi outer timeout kịp huỷ — fix triệt để nguyên nhân #2.
- `synthesize()`: thêm check ngân sách đầu mỗi vòng lặp, log rõ khi dừng
  sớm do hết ngân sách (phân biệt với dừng do cạn slot thật).

**`core/news_engine.py::_synth_and_convert()`** và
**`core/news_digest.py::_synth_digest_chunk()`**
- Outer timeout: `90.0` → `110.0` (65s ngân sách Gemini + ~45s dư cho gTTS
  network call + decode ffmpeg + biên an toàn) — đồng bộ đúng 2 nơi như
  trước.
- Message lỗi cập nhật theo: `"TTS timeout (110s)"` / `"TTS timeout (110s)
  [digest]"`.

**`config.py`** — sửa 1 dòng comment tham chiếu `TTS_WEIGHTS` (đã xoá)
thành `TTS_PRIORITY` cho khớp tên biến mới, không đổi giá trị/logic gì.

### Verify
- `python3 -m py_compile` + `ast.parse` toàn bộ 5 file bị đổi: PASS.
- Unit test độc lập cho `GeminiPool.pick_slot()` (không cần API key/mạng
  thật): xác nhận đúng thứ tự vét cạn REST-1 → REST-2 → Live-1 → Live-2 →
  `None` (để `synthesize()` rơi gTTS); xác nhận key rotation trong 1 model
  đúng round-robin (không lặp key đầu); xác nhận 429 block đúng toàn bộ 4
  model của đúng 1 key, không đụng key khác.
- Test end-to-end `GeminiTTS.synthesize()` (mock `_call_rest`/`_call_live`/
  `_call_gtts`, không gọi mạng thật):
  - Case lỗi fail NHANH (giả lập HTTP 500) trên toàn bộ 4 model × 4 key:
    xác nhận gọi ĐÚNG thứ tự REST1(x4 key) → REST2(x4 key) → Live1(x4 key)
    → Live2(x4 key) → gTTS, và tổng thời gian ~0s (không tốn oan thời gian
    khi lỗi trả về nhanh — đúng ý bro).
  - Case TOÀN BỘ slot treo (giả lập `asyncio.sleep(999)`, budget/timeout
    rút nhỏ để test nhanh): xác nhận vòng lặp tự dừng đúng lúc theo
    `GEMINI_POOL_BUDGET`, và **gTTS fallback vẫn chạy được** — fix triệt để
    bug "mất tin hoàn toàn" khi pool bị treo diện rộng.
- Diff đối chiếu: chỉ 5 file trên bị đổi (`core/gemini_pool.py`,
  `core/tts.py`, `core/news_engine.py`, `core/news_digest.py`,
  `config.py`), không file nào khác trong project bị đụng tới.
- 🔴 Chưa test được gọi mạng Gemini/Telegram/pytgcalls thật (ngoài domain
  whitelist sandbox) — cần bro deploy Railway nghe thử với 76 key thật.

### Cần bro tự verify trên Railway
- Log `[TTS/Pool] model=... key=...` phải luôn bắt đầu bằng 2 model REST
  (`gemini-2.5-flash-preview-tts`, `gemini-3.1-flash-tts-preview`) trước
  khi thấy log nhắc tới 2 model Live.
- Tình huống nhiều key REST bị rate-limit (429) cùng lúc — bản tin vẫn nên
  được đọc (bằng REST key khác, hoặc Live, hoặc gTTS) thay vì im lặng.
- Nếu vẫn thấy pattern "chime kêu nhưng không đọc" lặp lại, gửi log
  `[TTS/Pool]` đầy đủ của đúng lượt đó (không phải toàn bộ log) để soi tiếp.

---

## [phụ lục — bổ sung docs còn thiếu] — cơ chế idle/pause khi vắng người
Ghi chú lại cho đầy đủ lịch sử (fix này đã có trong code nhận được từ bro
đầu phiên, nhưng chưa kịp xuất docs vì hết quota — không phải do phiên
này thực hiện): `core/news_engine.py` đã có cơ chế phát hiện "vắng người
trong voice chat" (`self._idle`) để tự pause nhạc nền + tin tức khi không
ai nghe, tránh làm việc thừa (convert nhạc/TTS mà không ai nghe). Điểm mấu
chốt: `_on_stream_end_locked()` check thêm `self._idle` (không chỉ
`state.get_playback()`) — nếu đang idle thì set cờ `_pending_advance_on_resume
= True` rồi return sớm, KHÔNG tự ý phát tiếp/chuyển bài ngay; việc chuyển
bài kế thật sự chỉ xảy ra trong `_resume_after_idle()` khi có người quay
lại. Phiên này KHÔNG sửa gì thêm ở phần này — chỉ ghi chú lại theo yêu cầu
bro để không mất lịch sử. Vẫn cần bro tự verify live trên Railway phần này
(theo đúng yêu cầu gốc: "AI kia chưa kịp verify").

---

## [0.8.1] — 2026-09-16 — Fix "TTS timeout (60s)" kẹt cứng ở đúng 1 slot, không bao giờ cycle sang slot khác

### Bug report (từ bro, log thật Railway sau khi deploy [0.8.0])
Đúng mục checklist 🔴 QUAN TRỌNG đầu tiên trong ROADMAP [0.8.0] ("nghe
thử vài tin, xem log `[TTS/Pool]` xác nhận có xoay qua nhiều model/key
không") — kết quả: KHÔNG ổn định. Bro nghe live thấy nhạc nền phát xong
không đọc tiếp, log báo lỗi speak tin, một lúc sau nghe chime nhưng
không đọc, có lúc đọc cụt. Log gửi kèm cho thấy pattern lặp lại:
```
02:54:14 [INFO] Gộp 15 tin thành 1 lượt đọc (4927 ký tự).
... (im lặng đúng 60s, KHÔNG có dòng [TTS/Pool] ... fail nào) ...
02:55:14 [ERROR] Lỗi phát tin '...': TTS timeout (60s):
```
Lặp lại y hệt ở 03:29:50, 03:30:50, 03:33:36, 03:35:30.

### Nguyên nhân (xác nhận từ log, không phải đoán)
`keys=76` × 4 model = 304 slot khả dụng trong `GeminiPool`, nhưng
`synthesize()` [0.8.0] không hề có timeout riêng cho TỪNG lần thử 1 slot
(model, key) — hoàn toàn phụ thuộc vào timeout NGOÀI CÙNG 60s ở
`news_engine.py`/`news_digest.py`:
- `_call_rest_sync()`: `requests.post(..., timeout=60)` — bằng ĐÚNG
  outer timeout, nên 1 key REST bị treo (network chậm/key có vấn đề)
  chiếm trọn 60s.
- `_call_live()`: KHÔNG có timeout nào cả — nếu Live API không trả
  `turn_complete`, `session.receive()` treo vô thời hạn.
→ Log KHÔNG có bất kỳ dòng `[TTS/Pool] model=... key=... fail` nào
trước khi "TTS timeout (60s)" nổ ra — bằng chứng pool CHƯA TỪNG thử tới
slot thứ 2, kẹt cứng ở đúng slot đầu tiên suốt 60s cho tới khi outer
timeout ép huỷ. Thiết kế round-robin coi như vô dụng trong tình huống
này. Bản trước [0.8.0] ít lộ hơn vì tách 2 budget riêng (REST 45s + Live
35s độc lập) nên 1 nhánh treo không ăn hết budget của nhánh kia.

### Đã chốt trước khi sửa (hỏi & xác nhận với bro)
- Thêm timeout riêng cho MỖI lần thử 1 slot (model, key), hết thời gian
  này mới coi là fail và chuyển slot khác → chọn **20s/slot** (gần với
  budget REST/Live tách riêng trước đây, thử được ~3 slot).
- Nâng timeout tổng ngoài cùng (`news_engine.py`/`news_digest.py`) từ
  60s → **90s** để đủ chỗ thử ~3-4 slot + rơi xuống fallback gTTS trước
  khi bỏ tin.

### Đã sửa
**`core/tts.py`**
- Thêm hằng `SLOT_TIMEOUT = 20.0`.
- `synthesize()`: bọc `asyncio.wait_for(..., timeout=SLOT_TIMEOUT)`
  quanh CẢ 2 nhánh `_call_live()` và `_call_rest()` (trước đây Live
  không timeout, REST timeout=60 trần bên trong `requests.post`).
  Timeout riêng → `record_failure(is_rate_limit=False)` rồi
  `pick_slot()` lấy NGAY slot khác (không chờ lại 5s, giữ đúng behavior
  cũ cho các lần thử lại sau lần đầu).

**`core/news_engine.py::_synth_and_convert()`**
- `timeout=60.0` → `timeout=90.0`.
- `TTSError(f"TTS timeout (60s): ...")` → `TTSError(f"TTS timeout (90s): ...")`.
- Đây là điểm gọi DUY NHẤT của `tts.synthesize()` trong file này — mọi
  nhánh lỗi bro thấy trong log ("Lỗi phát tin", "Lỗi synth đoạn kế tiếp
  giữa 1 tin", "Lỗi chuẩn bị tin sau nhạc nền") đều đi qua đúng hàm này
  nên sửa 1 chỗ là đồng bộ hết, không sót nhánh nào.

**`core/news_digest.py::_synth_digest_chunk()`**
- Cùng pattern y hệt `news_engine.py` (2 nơi cùng gọi chung 1 điểm vào
  `tts.synthesize()` từ [0.8.0]) — đồng bộ `timeout=60.0` → `90.0` và
  message lỗi `"TTS timeout (60s) [digest]"` → `"TTS timeout (90s)
  [digest]"` cho khớp.

### Verify
- Đối chiếu diff: CHỈ 3 file trên bị đổi, không file nào khác trong
  project bị đụng tới (không refactor lan, không đổi behavior ngoài
  scope).
- `python3 -m py_compile` cả 3 file — PASS, không lỗi cú pháp.
- Đã xác nhận `core/gemini_pool.py` (không đổi) có đủ `pick_slot()`,
  `wait_and_pick()`, `record_success()`, `record_failure()` khớp với
  cách `tts.py` mới gọi — không cần sửa gì thêm ở đây.
- 🔴 Chưa test được gọi mạng thật (Gemini API/gTTS ngoài domain
  whitelist sandbox) — cần bro deploy Railway nghe thử.

### Cần bro tự verify trên Railway
- Khi 1 slot bị treo, log có xuất hiện dòng
  `[TTS/Pool] model=... key=... slot timeout (20s) → chuyển slot khác.`
  trong vòng ~20s (KHÔNG phải im lặng 60-90s như trước) không.
- Tình huống 1-2 slot đầu chết nhưng slot thứ 3-4 sống — có nghe được
  bản tin đọc bình thường (chỉ trễ hơn ~20-40s) thay vì bị bỏ qua tin
  hoàn toàn không.
- Case xấu nhất (toàn bộ pool đều treo/rate-limit) — 90s có đủ để rơi
  xuống gTTS và đọc được (dù giọng khác Kore) thay vì im lặng luôn
  không.

---

## [0.8.0] — 2026-09-16 — Round-robin TTS đúng chuẩn (model + key) thay vì fallback REST→Live cố định, port từ project "VDDubb"

### Bối cảnh (yêu cầu từ bro)
Thiết kế TTS cũ chỉ dùng đúng 2 model cố định qua env (`TTS_MODEL` REST +
`TTS_LIVE_MODEL` Live) — REST luôn thử trước, fail/timeout mới fallback
Live cứng theo if/except. Round-robin THẬT SỰ chỉ áp dụng cho KEY
(`_KeyPool` cũ), không áp dụng cho MODEL. Bro yêu cầu tận dụng lại cơ chế
`GeminiPool` đã chạy ổn định trong project "VDDubb" (dubbing): round-robin
CẢ model LẪN key theo weighted cycle, có rate-limit tracking riêng từng
cặp (model, key).

### Đã chốt trước khi code (hỏi & xác nhận với bro)
- Bộ model: giữ đúng 4 model như VDDubb (2 live unlimited-rpm ưu tiên cao
  + 2 REST rate-limited ưu tiên thấp, weighted cycle tự nhiên fallback).
- Không lock model theo từng tin (khác VDDubb — VDDub lock model xuyên
  suốt 1 job dub video để giữ giọng nhất quán; ReadAloud mỗi chunk tin
  tức độc lập nên để tự do round-robin từng chunk).
- Chờ tối đa 5s cho lần tìm slot ĐẦU TIÊN nếu chưa có slot rảnh; các lần
  thử lại sau 1 slot fail thì lấy NGAY slot khác đang rảnh (không chờ
  thêm 5s nữa mỗi lần).
- Thêm gTTS (Google Translate TTS, free, không cần API key) làm fallback
  CUỐI CÙNG khi cả 4 model × N key trong pool đều fail/rate-limit — chấp
  nhận giọng đọc khác hẳn Kore, còn hơn im lặng.

### Đã sửa
**Mới:** `core/gemini_pool.py`
- Port từ `managers/gemini_pool.py` của VDDubb — `SlotState` (rpm log +
  interval throttle + `retry_after` backoff) theo từng cặp (model, key),
  `GeminiPool` với weighted cycle round-robin qua `TTS_WEIGHTS`.
- Bỏ phần Translation (VDDub dùng Gemini dịch, ReadAloud không cần) và bỏ
  cơ chế `preferred_model`/lock-theo-job (theo quyết định trên).
- `record_failure(is_rate_limit=True)`: block TOÀN BỘ model TTS của đúng
  key đó (parse "retry in Xs" từ error, hoặc 60 phút nếu daily quota).
  `is_rate_limit=False`: chỉ block đúng 1 slot (model, key) 60s.

**Viết lại:** `core/tts.py`
- Bỏ hẳn `_KeyPool` (round-robin key đơn thuần) + logic if/else
  REST-rồi-Live cứng trong `synthesize_chunk()`/`synthesize_chunk_live()`.
- API mới duy nhất: `GeminiTTS.synthesize(text_chunk, voice, accent)` —
  xin slot từ `GeminiPool`, gọi Live hoặc REST tuỳ `model in
  LIVE_TTS_MODELS`, fail thì `record_failure()` + xin slot khác ngay, hết
  pool thì fallback `_call_gtts()` (gTTS → MP3 → decode PCM bằng ffmpeg
  để khớp interface cũ, `pcm_to_pytgcalls()` không đổi gì).

**Sửa gọi:** `core/news_engine.py::_synth_and_convert()`,
`core/news_digest.py::_synth_digest_chunk()`
- Cả 2 nơi giờ gọi chung 1 điểm vào `tts.synthesize()` (trước đây
  `news_digest.py` cố tình COPY logic REST→Live riêng để tránh đụng
  `news_engine.py` — giờ không còn lý do giữ 2 bản copy nữa vì cả 2 cùng
  gọi thẳng `synthesize()`, không còn if/else phân nhánh ở tầng gọi).
- Timeout nâng lên 60s (dùng chung cho cả luồng pool + fallback gTTS,
  thay vì 45s REST + 35s Live tách rời như cũ).

**Khác**
- `requirements.txt`: thêm `gTTS==2.5.3`.
- `config.py`: `TTS_MODEL`/`TTS_LIVE_MODEL` KHÔNG còn được đọc nữa (model
  cụ thể giờ hardcode trong `gemini_pool.py`) — giữ lại 2 dòng đọc env cũ
  (không phá `.env.example`/Railway hiện có) nhưng có comment rõ KHÔNG
  còn tác dụng.

### Verify (mock test, không gọi mạng thật vì sandbox không có domain
Google trong whitelist)
- `pick_slot()` xoay đúng cả model lẫn key theo trọng số.
- `record_failure(is_rate_limit=True)` block đúng toàn bộ model của 1
  key, không ảnh hưởng key khác.
- `record_failure(is_rate_limit=False)` chỉ block đúng 1 slot.
- `wait_and_pick(timeout=5.0)` trả `None` đúng sau ~5s khi hết slot.
- `synthesize()`: thử đúng hết 4×N slot (mock fail toàn bộ) rồi mới rơi
  xuống gTTS, không lặp vô hạn, không bỏ sót slot; dừng ngay khi có 1
  slot thành công, không thử thêm slot thừa.
- gTTS thật (network call tới `translate.google.com`) KHÔNG test được
  trong sandbox (không nằm trong domain whitelist mạng) — bro deploy lên
  Railway rồi test thật, gửi log nếu gTTS fail để check tiếp.

### Cần bro tự verify trên Railway
- Nghe thử vài tin xem có xoay qua đủ các model live/REST không (log
  `[TTS/Pool] model=... key=...` sẽ hiện rõ model+key nào được dùng).
- Trường hợp rate-limit thật (429) có đúng parse "retry in Xs" từ Google
  không, hay rơi về mặc định 60s.
- Trường hợp gTTS thật kích hoạt (cố tình để tất cả key sai/hết quota để
  test) — giọng đọc, độ trễ, và ffmpeg decode MP3→PCM có ổn không.

---

## [0.7.8] — 2026-09-15 — Fix traceback thô "Task exception was never retrieved" từ task prefetch TTS lỗi

### Bug report (từ bro, log thật Railway)
```
2026-09-15T09:39:04 [WARNING] news_engine: REST TTS fail/timeout, fallback Live: 
Task exception was never retrieved
future: <Task finished name='Task-7370' coro=<NewsEngine._synth_and_convert() 
done, defined at /app/core/news_engine.py:218> exception=TTSError(...)>
... (traceback thô đầy đủ từ asyncio/websockets/google-genai)
core.tts.TTSError: TTS timeout/fail REST+Live: 
```
Bro hỏi lại: tưởng đã có file lọc log để không hiện lỗi "hệ thống" —
tại sao lỗi này vẫn hiện thô như vậy?

### Nguyên nhân
- Lỗi TTS timeout (REST + Live/WebSocket đều timeout) là lỗi THẬT, có ý
  nghĩa (không phải noise hệ thống) — nhưng cách nó SURFACE ra log mới
  là bug: traceback đến từ **task prefetch nền**
  (`_kick_off_prefetch()` → `asyncio.create_task(self._synth_and_convert(...))`
  để tải trước đoạn kế tiếp trong lúc đoạn hiện tại đang đọc).
- `_cancel_chunk_prefetch()` / `_cancel_inflight_prefetch_only()` khi
  huỷ task chỉ gọi `.cancel()` rồi bỏ tham chiếu — nếu lúc đó task **đã
  lỡ chạy xong VÀ đã fail** (chưa kịp bị huỷ thật), `.cancel()` trên
  task đã `done()` là vô tác dụng, exception bên trong không bao giờ
  được ai đọc tới → khi Python GC task đó, asyncio tự in traceback thô
  "Task exception was never retrieved" thay vì đi qua log gọn sẵn có.
- File lọc log `main.py::_custom_asyncio_exception_handler` bro nhắc CÓ
  tồn tại, nhưng chỉ lọc 2 pattern cụ thể đã biết trước (Telethon/
  pytgcalls disconnect noise: "Task was destroyed but it is pending" +
  `aclose()`) — KHÔNG liên quan tới lỗi TTS này (khác loại, không nên
  lọc câm luôn vì vẫn là lỗi app-relevant thật).

### Đã sửa
`core/news_engine.py`:
- Thêm `_on_prefetch_task_done()` — done-callback gắn vào MỌI task
  prefetch ngay lúc tạo ở `_kick_off_prefetch()`. Khi task xong, tự đọc
  `.exception()` (nếu có, và task không bị cancelled) để asyncio không
  còn coi là "chưa ai đọc" — chỉ log 1 dòng DEBUG gọn để truy vết khi
  cần, KHÔNG log to/không notify trùng lặp (log chi tiết + notify bro
  thật vẫn do nơi tiêu thụ kết quả thật đảm nhiệm y như cũ, VD
  `_on_stream_end_locked()`).
- Đọc `.exception()` trước KHÔNG ảnh hưởng đường tiêu thụ bình thường —
  `_on_stream_end_locked()` sau đó vẫn `await task` y hệt cũ, vẫn nhận
  đúng kết quả/raise đúng exception, vẫn log + xử lý y như hiện tại.

### Đã verify (mock, dùng ĐÚNG code thật trong `news_engine.py`)
- Mô phỏng đúng kịch bản log thật (prefetch fail do TTSError, rồi bị
  huỷ/bỏ qua trước khi được consume — như bro bấm `/skip` đúng lúc) →
  bắt bằng `loop.set_exception_handler` thật (cách asyncio production sẽ
  thấy) → **KHÔNG còn** "Task exception was never retrieved" nào lọt ra
  — PASS.
- Có log DEBUG gọn ghi nhận lỗi để truy vết khi cần — PASS.
- Đường tiêu thụ bình thường (`await task` giống `_on_stream_end_locked()`)
  vẫn nhận đúng y `TTSError` như cũ — PASS (không đổi hành vi xử lý
  thật).
- **Sanity-check ngược:** chạy ĐÚNG bộ test này trên bản CHƯA fix —
  assertion fail đúng với message `"Task exception was never
  retrieved"` y hệt log thật → xác nhận test bắt đúng bug, không phải
  test giả.
- `py_compile` + diff toàn file: chỉ cộng thêm code mới, không đổi 1
  dòng logic cũ nào khác — không hồi quy.
- 🔴 CHƯA test thật trên Railway — cần bro xác nhận không còn thấy
  traceback thô "Task exception was never retrieved" nữa (log TTS
  fail/timeout thật vẫn hiện bình thường, chỉ gọn hơn).

---

## [0.7.7] — 2026-09-15 — Thêm watchdog RAM (CHỈ để đào bằng chứng OOM, chưa fix)

### Bối cảnh
Bro báo Railway báo "Out of memory" thật (dashboard xác nhận, kèm log
Railway ~9 tiếng hoạt động trước khi restart). Đã đối chiếu kỹ log hoạt
động gửi kèm — nghi vấn đầu tiên (buffer ghép PCM ở `news_digest.py`
dùng `combined += chime + seg` lặp nhiều lần) đã bị LOẠI TRỪ bằng test
thực nghiệm riêng (mô phỏng 15 chu kỳ digest liên tiếp — RSS tăng 2 chu
kỳ đầu rồi giữ phẳng, không tăng dần theo thời gian như log thật cho
thấy). Log hoạt động hiện tại KHÔNG có số liệu RAM nào để chỉ đúng thủ
phạm thật — cần thêm quan sát trước khi fix, tránh sửa sai chỗ.

### Đã thêm — CHỈ log, không đổi hành vi
`main.py`:
- `_container_memory_watchdog()` (mới, chạy song song watchdog CPU
  `[ContainerCPU]` sẵn có từ [0.6.12]): mỗi 10s đọc VmRSS tiến trình
  (`/proc/self/status`) + RAM toàn cgroup (`/sys/fs/cgroup/memory.current`
  hoặc v1 `memory.usage_in_bytes`) + giới hạn cgroup (`memory.max`/
  `memory.limit_in_bytes`).
  - Log `[ContainerMemory]` mức INFO mỗi khi RAM đổi ≥20MB so với lần
    log gần nhất (env `MEMORY_LOG_DELTA_MB`, tránh spam log 10s/lần suốt
    nhiều giờ).
  - Log WARNING riêng khi vượt các mốc 70/85/95% giới hạn cgroup (có
    hysteresis 10% tránh cảnh báo lặp khi dao động quanh mốc).
  - Tuỳ chọn `MEMORY_ENABLE_TRACEMALLOC=1` (mặc định TẮT vì tracemalloc
    có overhead CPU thật, app vốn đã bị Railway throttle CPU sẵn — xem
    `[ContainerCPU]`): khi bật, mỗi lần vượt mốc % sẽ dump top 10
    allocation qua `tracemalloc` — chỉ bật tạm thời khi cần đào sâu 1
    đợt cụ thể.
  - Không đọc được cgroup (môi trường không hỗ trợ) → chỉ log RSS tuyệt
    đối, không tính %, không crash.

### Đã verify
- `python3 -m py_compile main.py core/news_engine.py` — PASS.
- Chạy thử độc lập watchdog (mock môi trường không có cgroup) — không
  exception, tự fallback đúng như thiết kế.
- Chạy thử độc lập watchdog với cgroup giả lập (limit 100MB, usage 76MB)
  — log đúng cả dòng INFO định kỳ lẫn WARNING vượt mốc 70%.
- Diff toàn bộ project (đối chiếu đúng bản zip Railway đang chạy thật,
  không phải bản cũ): chỉ `main.py` (thêm watchdog RAM) + `core/news_engine.py`
  (xem [0.7.6]) — không đụng gì tới `news_digest.py`, `_call_health_poll_loop`
  ([0.7.3]) hay bất kỳ logic audio/voice/redis nào khác.
- 🔴 CHƯA có dữ liệu RAM thật từ Railway — cần bro deploy bản này, chạy
  tới khi có dấu hiệu RAM cao (hoặc OOM lần nữa) rồi gửi lại log —
  lúc đó mới đủ căn cứ định vị đúng module gây leak để fix chuẩn xác.

---

## [0.7.6] — 2026-09-14 — Fix: vắng người nghe vẫn tự phát nhạc nền đều đều

### Bro báo lỗi (kèm log Railway thật)
Thiết kế đúng ra là: không ai nghe "Phát trực tiếp" (không tính userbot)
→ tự pause TOÀN BỘ (đọc tin lẫn nhạc nền). Log thật cho thấy tin mới bị
bỏ đúng như thiết kế (`Bỏ qua tin mới ... đã tự pause vì vắng người`),
nhưng nhạc nền vẫn tiếp tục convert file + phát đều — cứ hết bài nhạc
này là tự chuyển sang bài nhạc kế, dù không có ai nghe (`tg_35` →
`tg_34` → `tg_33` → `tg_32`, mỗi lần cách nhau đúng bằng độ dài 1 bài).

### Nguyên nhân (đã verify bằng đọc code, đối chiếu từng dòng log)
`core/news_engine.py::_on_stream_end_locked()` — hàm xử lý mỗi khi 1
bài/nhạc phát hết (`on_stream_end`) — chỉ check `state.get_playback()`
(flag admin bấm `/play` `/stop`), **không hề check `self._idle`** (flag
tự-pause khi vắng người, set ở `_enter_idle()`). Vì 2 flag này độc lập
nhau, lúc vắng người `state.get_playback()` vẫn = `"playing"` → hàm vẫn
chạy tiếp, gọi `_play_background_music()` → `voice.play_file()` →
`self._app.play(...)` tạo STREAM MỚI, đè lên `voice.pause()` đã gọi
trước đó ở `_enter_idle()`. Kết quả: nhạc nền coi như miễn nhiễm với cơ
chế tự-pause.

### Đã sửa
`core/news_engine.py`:
- `_on_stream_end_locked()`: thêm check `if self._idle: return` ngay từ
  đầu — không đọc tiếp/không chuyển bài kế/không phát nhạc nền khi đang
  idle. Set cờ mới `self._pending_advance_on_resume = True` để nhớ lại
  việc bị bỏ qua.
- `_resume_after_idle()`: nếu `_pending_advance_on_resume` đang bật
  (nghĩa là bài/nhạc trước đã hết THẬT trong lúc idle, không còn gì để
  `voice.resume()`) → chủ động gọi lại `_on_stream_end_locked()` để
  chuyển bài kế, thay vì chỉ gọi `voice.resume()` (vốn sẽ không có tác
  dụng gì vì stream cũ đã kết thúc).
- Reset `_pending_advance_on_resume` ở `cmd_stop`/`_rejoin` (dừng hẳn/
  rejoin — bản thật đã có thêm `_rejoin_lock` từ [0.7.3], patch áp đúng
  vào bên trong khối `async with` đó) để tránh treo cờ sai qua phiên
  phát tiếp theo.
- Không đổi logic nào khác (kể cả `_call_health_poll_loop` [0.7.3] hay
  digest [0.7.0]-[0.7.5]) — chỉ đúng 1 file, đúng phạm vi bug đã báo.

### Đã verify
- `python3 -m py_compile core/news_engine.py` — PASS, không lỗi syntax.
- Diff toàn bộ project trước/sau (trên đúng bản zip Railway đang chạy
  thật): chỉ `core/news_engine.py` thay đổi, không file nào khác bị đụng.
- Đọc lại toàn bộ luồng idle→resume bằng tay để đối chiếu 2 case:
  - Native pause đang giữa chừng 1 đoạn (chưa hết bài) → không bị ảnh
    hưởng bởi fix này, `voice.resume()` vẫn hoạt động như cũ.
  - Bài/nhạc hết thật trong lúc idle (đúng bug bro báo) → giờ dừng hẳn,
    không convert/không phát gì thêm; khi có người vào lại, tự chuyển
    bài kế đúng qua nhánh `pending_advance` mới thêm.
- 🔴 CHƯA test thật trên Railway — cần bro deploy, để im voice chat
  không ai nghe qua ít nhất 1-2 bài nhạc, xác nhận log KHÔNG còn thấy
  `convert_file`/`Đang phát file nhạc nền` lặp lại trong lúc vắng người,
  và khi có người vào lại thì tự phát tiếp bình thường.

---

## [0.7.5] — 2026-09-15 — Fix thiếu "..." khi cắt tiêu đề tin trong danh sách kèm bản audio tổng hợp

### Bug report (từ bro, kèm ảnh chụp thật)
Danh sách 20 tin gửi kèm bản audio tổng hợp: tiêu đề bị cắt đúng ~60 ký
tự (đúng như thiết kế) nhưng KHÔNG có dấu "..." báo hiệu bị cắt — câu
cụt trơ ra không dấu hiệu, dễ hiểu lầm là tin gốc vốn ngắn vậy (ảnh chụp
thật: `"1. GM3.1: Amazon Prime Video đối đầu TikTok với các đoạn tin tứ"`
— cụt giữa từ, không "...").

### Nguyên nhân
`core/news_digest.py::_build_list_message()`: dòng cắt chuỗi
`item["text"]...[:_TITLE_PREVIEW_CHARS]` chỉ cắt, chưa từng có code nối
thêm `"..."` — thiếu ngay từ đầu (không phải hồi quy).

### Đã sửa
`core/news_digest.py::_build_list_message()`: chỉ nối `"..."` khi câu
gốc THẬT SỰ dài hơn `_TITLE_PREVIEW_CHARS` (60), tránh nối thừa vào câu
vốn đã ngắn sẵn hơn 60 ký tự.

### Đã verify (mock, trích đúng hàm thật từ `news_digest.py` ra test, không viết lại logic riêng)
- Câu 80 ký tự → cắt đúng 60 + có `"..."` — PASS.
- Câu ngắn (< 60 ký tự) → giữ nguyên, KHÔNG thêm `"..."` thừa — PASS.
- Câu đúng biên 60 ký tự → không cắt, không thêm `"..."` thừa — PASS.
- `py_compile` — syntax hợp lệ.
- 🔴 CHƯA test thật trên Railway — cần bro xác nhận lần đăng digest kế
  tiếp: tin nào bị cắt phải thấy "..." ở cuối, tin ngắn thì không.

---

## [0.7.4] — 2026-09-15 — Bỏ fast-path thừa cho ảnh quảng cáo (luôn fail, gây warning vô ích mỗi lần tải)

### Yêu cầu
Bro hỏi log warning `[FastTelethon] Tải đa luồng thất bại ('Photo'
object has no attribute 'size')` — xác nhận: WARNING không phải lỗi
crash, đã tự fallback thành công, nhưng xảy ra MỌI LẦN tải ảnh quảng
cáo (không phải ngẫu nhiên). Bro xác nhận sửa phần ảnh trước, video để
dành test sau khi kiếm được video quảng cáo thật.

### Nguyên nhân
`FastTelethonhelper` (thư viện đa luồng bên thứ 3) chỉ hỗ trợ
`Document` (có `.size`) — `Photo` Telegram lưu nhiều `.sizes` khác
nhau, không có `.size` đơn → `download_media_fast()` LUÔN thử fast-path
trước cho cả Photo lẫn Document, Photo LUÔN fail, tốn 1 lượt thử vô ích
+ log warning mỗi lần, rồi mới fallback `download_media` mặc định
(vẫn tải được, chỉ chậm hơn 1 chút do đơn luồng).
- **Video quảng cáo (đã phân tích, KHÔNG đổi code):** cả 2 kiểu gửi
  video Telegram ("Video" hay "File") đều là `MessageMediaDocument` →
  `Document` CÓ `.size`, cùng loại object với audio (đã chạy tốt qua
  fast-path, xác nhận qua log thật) — về cấu trúc SẼ tải nhanh bình
  thường, không rơi vào lỗi này. 🔴 Pool hiện có 0 video quảng cáo nên
  chưa test bằng video thật — bro gửi log khi có video để xác nhận
  100%.

### Đã sửa
`core/fast_telethon.py::download_media_fast()`:
- Nhận diện `MessageMediaPhoto` NGAY TỪ ĐẦU (trước khi vào nhánh thử
  fast-path) → bỏ qua hẳn fast-path, tải thẳng bằng `client.download_media()`
  mặc định — KHÔNG còn log warning "thất bại" (đây giờ là đường đi BÌNH
  THƯỜNG cho ảnh, không phải lỗi bất ngờ cần cảnh báo).
- `MessageMediaDocument` (audio/video) **hoàn toàn không đổi** — vẫn thử
  fast-path trước như cũ, vẫn fallback + log warning nếu fast-path lỗi
  thật (giữ nguyên hành vi cũ cho trường hợp lỗi bất ngờ thật sự).

### Đã verify (mock, dùng ĐÚNG code thật trong `fast_telethon.py`)
- Photo → bỏ qua fast-path hẳn (0 lần gọi `FastTelethonhelper`), tải
  thẳng `download_media`, KHÔNG có log warning — PASS.
- Document hợp lệ (mô phỏng video/audio) → vẫn thử fast-path trước, tải
  thành công qua fast-path, không cần fallback — PASS (không hồi quy).
- Document lỗi thật (mô phỏng lỗi bất ngờ khác, không phải do Photo) →
  vẫn fallback `download_media` + vẫn log warning như cũ — PASS (không
  mất khả năng cảnh báo lỗi thật).
- `py_compile` + diff toàn file: chỉ thêm nhánh early-return cho Photo,
  nhánh Document giữ nguyên 100% code cũ — không hồi quy.
- 🔴 CHƯA test thật trên Railway — cần bro xác nhận lần đăng digest kế
  tiếp có ảnh quảng cáo: không còn thấy log warning FastTelethon nữa,
  ảnh vẫn đăng kèm bình thường.

---

## [0.7.3] — 2026-09-15 — Thêm lưới an toàn tự-rejoin khi bro lỡ tay tự đụng chính mình (bấm "Tham gia" bằng chính userbot)

### Bug report (từ bro, log thật Railway)
Bro lỡ tay bấm nút "Tham gia" trong lúc đang dùng CHÍNH account userbot
(account đang host "Phát trực tiếp") → banner "Phát trực tiếp" tắt hẳn
ngay sau đó, không còn nút tham gia, app KHÔNG tự load lại.

```
18:51:46 [WARNING] Lỗi resume khi có người vào lại: The userbot is not in a call
18:52:19 [WARNING] Lỗi pause khi vắng người: The userbot is not in a call
        ... (im lặng hơn 1 phút, KHÔNG có log "bị đóng NGOÀI Ý MUỐN" nào)
18:53:59 [INFO] cmd_reconnect(): call thực sự đã bị đóng — dọn state cũ trước khi rejoin
```
(dòng cuối chỉ xuất hiện vì bro tự gõ `/reconnect` tay ~2.5 phút sau).

### Nguyên nhân
Khác kịch bản gốc đã fix ở [0.6.10] (bấm tắt "Phát trực tiếp" thẳng — CÓ
bắn event `ChatUpdate.Status.LEFT_CALL`). Lần này bro "tự đụng chính
mình": 1 session Telegram vừa host (join_as_channel ẩn danh) vừa tự bấm
"Tham gia" (tài khoản thật) → Telegram/pytgcalls âm thầm ngắt kết nối
theo đường KHÔNG sinh event `LEFT_CALL` chuẩn (log xác nhận: không có
dòng "Voice chat bị đóng NGOÀI Ý MUỐN" nào — handler đó chưa từng
chạy). Cơ chế tự-rejoin [0.6.10] hoàn toàn dựa vào đúng 1 event này nên
không có đường dự phòng nào khác → treo im tới khi bro tự bấm
`/reconnect`.

(🔴 Lưu ý: không có Railway shell để đào raw update Telegram thật lúc
đó — đây là suy luận từ log + đọc lại source, đã xác nhận với bro trước
khi sửa, không phải đoán mò vô căn cứ.)

### Đã sửa
`core/news_engine.py`:
- Thêm `_call_health_poll_loop()` — task chạy suốt vòng đời `NewsEngine`
  (tạo trong `__init__`, huỷ trong `close()`), mỗi
  `CALL_HEALTH_POLL_INTERVAL_S` (20s, cùng chu kỳ `IDLE_POLL_INTERVAL_S`)
  hỏi lại `voice.is_in_call()` THẬT — nếu `state.get_playback() ==
  "playing"` (bro chưa `/stop` rời hẳn) mà call đã chết, tự gọi lại
  `_rejoin()` sẵn có (KHÔNG viết logic rejoin mới) + notify riêng cho bro.
  Đây là lưới an toàn THỨ 2, không thay thế event `LEFT_CALL` (vẫn là
  đường CHÍNH, nhanh hơn) — cùng nguyên lý đã dùng ở `_idle_poll_loop()`
  ([0.6.13]) cho vấn đề "event không đáng tin 100%" tương tự.
- Nếu `playback != "playing"` (bro đã `/stop`) → **cố tình bỏ qua**, dù
  `is_in_call()` trả False mãi mãi cũng không coi là lỗi — tránh tự
  rejoin thừa phá ý `/stop` của bro.
- Thêm `self._rejoin_lock` (asyncio.Lock) bọc quanh `_rejoin()` — do giờ
  có 3 nguồn có thể gọi `_rejoin()` cùng lúc (event, `/reconnect` tay,
  poll mới) thay vì 2 như trước, cần khoá tránh rejoin trùng lặp gây
  giật nếu 2 nguồn trigger gần như đồng thời. Có check lại `is_in_call()`
  ngay sau khi có lock để bỏ qua nếu nguồn khác vừa xử lý xong.

### Đã verify (mock, dùng ĐÚNG code thật trong `news_engine.py`, không viết lại logic riêng để test)
- Call chết mà KHÔNG có event `LEFT_CALL` nào bắn (đúng mô phỏng log
  thật) — poll tự phát hiện + tự rejoin + notify đúng — PASS.
- Đã `/stop` (`playback="idle"`) — poll **KHÔNG** tự rejoin dù
  `is_in_call()` mãi mãi False — PASS (không phá ý `/stop`).
- Call vẫn sống bình thường — poll **KHÔNG** rejoin thừa — PASS.
- 3 lần gọi `/reconnect` tay + poll backup trigger gần như cùng lúc —
  chỉ rejoin **ĐÚNG 1 lần** nhờ lock, không giật lặp — PASS.
- `py_compile` + so sánh diff toàn file với bản trước: chỉ CỘNG THÊM
  code mới, không đổi 1 dòng logic cũ nào (idle-pause/resume, `/stop`,
  `/skip`, digest, cmd_reconnect nhánh cũ...) — không hồi quy.
- 🔴 CHƯA test thật trên Railway — cần bro: (1) thử lại đúng kịch bản lỡ
  tay bấm "Tham gia" bằng chính userbot, đợi tối đa ~20s xem có tự bật
  lại "Phát trực tiếp" không cần bấm `/reconnect` nữa không; (2) `/stop`
  bình thường xác nhận KHÔNG bị tự rejoin lại (đúng ý muốn dừng thật).

---

## [0.7.2] — 2026-09-15 — Fix crash digest: `_build_caption` không tồn tại (bug indentation từ [0.7.1])

### Bug report (từ bro, log thật Railway)
```
2026-09-14T18:00:14 [ERROR] news_digest: [-1001630229219] [digest]
Lỗi tạo/đăng bản audio tổng hợp: 'NewsDigestBuffer' object has no
attribute '_build_caption'
```

### Nguyên nhân
Lỗi thụt lề (indentation) trong `core/news_digest.py`, class
`NewsDigestBuffer` — lọt từ bản sửa [0.7.1]:
- `_build_caption()` và `_build_list_message()` bị thụt 8 spaces thay
  vì 4 → nằm LỒNG bên trong `_synth_digest_chunk()` (nested function
  chết, không bao giờ chạy tới vì `_synth_digest_chunk` đã `return`
  trước đó) thay vì là method của class → `self._build_caption(...)`
  ở `_build_and_post()` văng `AttributeError`.
- `_post_to_channel()` bị thụt 0 spaces → nằm NGOÀI class (module-level
  function) dù vẫn nhận tham số `self` → cùng loại bug, chưa kịp lộ vì
  code đã crash ở `_build_caption` trước đó.
- Xác nhận bằng AST parse: trước fix, `NewsDigestBuffer` chỉ có 5
  method (`__init__, pending_count, add, _synth_digest_chunk,
  _build_and_post`) — thiếu đúng 3 hàm trên.

### Đã sửa
Chỉ sửa thụt lề — kéo `_build_caption`, `_build_list_message`,
`_post_to_channel` về đúng level 4-space (ngang hàng các method khác
của class). Không đổi 1 ký tự logic nào bên trong 3 hàm.

### Đã verify
- AST parse lại: `NewsDigestBuffer` giờ có đủ 8 method (`__init__,
  pending_count, add, _synth_digest_chunk, _build_caption,
  _build_list_message, _build_and_post, _post_to_channel`) — PASS.
- `py_compile` — syntax hợp lệ — PASS.
- So sánh nội dung từng dòng (bỏ khoảng trắng đầu dòng) giữa bản trước
  và sau fix: giống hệt 100%, đúng 279/279 dòng — xác nhận CHỈ đổi
  indentation, không đổi bất kỳ logic/behavior nào khác — PASS.
- 🔴 CHƯA test thật trên Railway — cần bro deploy và đợi lô 20 tin tiếp
  theo để xác nhận bản audio tổng hợp đăng thành công, không còn crash.

---

## [0.7.1] — 2026-09-14 — Câu giới thiệu chỉ đọc ở đầu + cuối audio, không lặp lại mỗi tin

### Yêu cầu
Bro test thật v0.7.0, xác nhận chạy tốt (19/20 tin, do 1 tin lỗi TTS bị
bỏ qua đúng như thiết kế). Góp ý: câu giới thiệu *"Đây là các bản tin
thời sự được đọc bằng giọng phát thanh viên chuyên nghiệp, nghiêm túc"*
đang bị đọc thành tiếng ở ĐẦU MỖI tin (20 lần/bản audio) — nghe rườm.
Đề xuất: chỉ đọc đúng 1 lần ở đầu tin đầu tiên, và lặp lại y nguyên 1
lần nữa ở cuối cùng audio — các tin ở giữa chỉ cần phân biệt bằng tiếng
chime sẵn có là đủ.

### Đã sửa
`core/news_digest.py::_build_and_post()`:
- Chỉ prepend `_NEWSREADER_INSTRUCTION` vào tin ĐẦU TIÊN của lô (idx==0
  trong vòng lặp) — 19 tin còn lại gửi TTS với nội dung thuần, không còn
  câu giới thiệu.
- Thêm 1 đoạn TTS riêng ở CUỐI (sau khi xử lý xong toàn bộ tin trong lô)
  — đọc lại Y NGUYÊN câu giới thiệu, tách bằng chime như mọi đoạn khác
  (không gắn dính vào tin cuối). Lỗi TTS ở câu kết → bỏ qua, KHÔNG huỷ
  bản audio đã có sẵn (giữ nguyên các tin đã xử lý thành công).
- Caption + danh sách tin vẫn đếm đúng số TIN THẬT (không tính đoạn câu
  kết là 1 "tin" trong danh sách/caption).

### Đã verify
- Test riêng: xác nhận tin đầu tiên (lần gọi TTS #1) có chứa câu giới
  thiệu; 19 tin giữa (lần gọi TTS #2-20) HOÀN TOÀN không chứa câu giới
  thiệu; lần gọi TTS cuối cùng (#21) đúng y nguyên câu giới thiệu, không
  lẫn nội dung tin nào — PASS.
- Caption/danh sách vẫn đúng 20 tin, không bị đoạn câu kết làm lệch số
  thứ tự (không có dòng "21." nào) — PASS.
- Chạy lại toàn bộ test cũ của [0.7.0] (pcm_to_mp3, full pipeline, edge
  case lỗi TTS 1 phần/toàn bộ, worst-case độ dài caption) — không hồi
  quy.
- 🔴 CHƯA test thật trên Railway — cần bro nghe lại bản digest kế tiếp,
  xác nhận câu giới thiệu chỉ còn xuất hiện đúng 2 lần (đầu + cuối), các
  tin ở giữa chỉ có chime phân cách.

---

## [0.7.0] — 2026-09-14 — Tính năng mới: Bản tin audio tổng hợp (digest 20 tin)

### Yêu cầu
Bro muốn mở rộng project: cứ mỗi 20 tin vắn mới, tự động tổng hợp thành
1 file audio duy nhất, đăng thẳng lên chính kênh đang chạy — như 1
"podcast archive" ngắn, không cần mở kênh mới, không phụ thuộc trạng
thái phiên Live (pause hay không).

### Thiết kế đã chốt qua nhiều vòng trao đổi với bro
- Đăng lên **chính kênh đang chạy**, không reply vào tin nào — file độc
  lập.
- Trigger tự động sau **đúng 20 tin**, không theo lịch giờ.
- Chạy **hoàn toàn độc lập** với phiên Live — không bị ảnh hưởng bởi cơ
  chế tự pause/idle ([0.6.3]), không dùng chung hàng đợi Redis đọc live.
- Description gồm khung giờ (giờ tin đầu — giờ tin cuối trong lô, tính
  theo lúc tin **tới bot**) + danh sách 20 tin đánh số, mỗi tin cắt còn
  tối đa 60 ký tự.
- **Giới hạn kỹ thuật phát hiện + đã xác nhận cách xử lý với bro**:
  Telegram giới hạn caption media 1024 ký tự — 20 dòng x tối đa 60 ký tự
  dễ vượt (worst-case ~1300+ ký tự). Giải pháp: caption trên file audio
  CHỈ ngắn gọn (tiêu đề + khung giờ), danh sách đầy đủ 20 tin gửi thành 1
  tin nhắn TEXT riêng, reply ngay vào tin audio vừa đăng để nhóm hiển thị
  liền nhau trong kênh.
- Giọng đọc: **random mỗi bản tổng hợp** (không đổi giữa 20 tin trong
  cùng 1 lô, để nghe liền mạch) — accent (Bắc/Nam) cũng random cùng lúc.
  Tốc độ: theo đúng cấu hình kênh hiện tại (không random).
  Có chèn thêm style instruction *"Đây là các bản tin thời sự, đọc bằng
  giọng phát thanh viên chuyên nghiệp..."* trước mỗi tin khi gửi TTS
  (cùng cơ chế prefix ngôn ngữ tự nhiên đã verify ở `tts.py::_apply_accent`).
  Chèn tiếng chime có sẵn (`generate_news_stinger_pcm()`) giữa mỗi tin.
- Restart giữa chừng lô đang gom dở → **mất phần dở, đếm lại từ 0** (đã
  xác nhận với bro — bộ đệm chỉ sống trong bộ nhớ tiến trình, KHÔNG dùng
  Redis, vì đây là tính năng phụ trợ, không phải luồng chính).

### File mới
`core/news_digest.py` — `NewsDigestBuffer`, 1 instance/channel, sống
trong `NewsEngine`:
- `add(text)`: đẩy tin vào bộ đệm in-memory, tự trigger `_build_and_post()`
  (chạy nền, KHÔNG chặn `handle_new_message()`/luồng đọc live) khi đủ 20.
- `_build_and_post()`: TTS từng tin riêng (REST, fallback Live API nếu
  lỗi/timeout — pattern giống `NewsEngine._synth_and_convert()` nhưng
  **cố tình viết riêng, không dùng chung hàm** để không đụng vào code
  luồng đọc live đang chạy ổn định). 1 tin lỗi TTS chỉ bỏ qua đúng tin
  đó, KHÔNG huỷ cả lô — cả lô lỗi hết mới bỏ qua toàn bộ (có báo qua
  `notify_cb`). Ghép PCM + chime, áp tốc độ 1 LẦN cho cả khối đã ghép
  (không áp từng đoạn, đỡ méo tiếng hơn), encode MP3, đăng file + tin
  danh sách riêng.
- Nhân bản cục bộ `_clean_for_speech()` (y hệt bản trong `news_engine.py`)
  — không import chéo để tránh circular import VÀ tránh đụng file đang
  chạy ổn định. **Lưu ý bảo trì:** sửa 1 bên nhớ sửa bên còn lại cho khớp.

### File sửa (đều chỉ CỘNG THÊM, không đổi logic cũ)
- `core/audio_convert.py`: thêm `pcm_to_mp3()` — encode PCM s16le thô
  sang MP3 qua `ffmpeg`/`libmp3lame` (khác hẳn `pcm_to_pytgcalls()`,
  không liên quan luồng phát trực tiếp).
- `core/voice_manager.py`: thêm property `telethon_client` — trả về
  Telethon client thô để `news_digest.py` tự `send_file()`/`send_message()`,
  không thêm method mới nào khác lên `VoiceManager` (nó vẫn chỉ lo đúng
  phần voice chat như từ trước tới giờ).
- `core/news_engine.py`: khởi tạo `self.digest` trong `__init__()`, gọi
  `self.digest.add(text)` ở ĐẦU `handle_new_message()` (TRƯỚC guard
  `_idle` — luôn ghi nhận bất kể trạng thái live), thêm 1 dòng tiến độ
  digest vào `cmd_status()`.

### ⚠️ Cần bro tự kiểm tra trước khi dùng thật
Userbot cần quyền **"Post messages"** trong kênh đang chạy để đăng được
file audio + tin danh sách (trước giờ chỉ cần quyền đọc tin + quản lý
voice chat). Nếu thiếu quyền, code sẽ bắt lỗi gọn gàng (không crash cả
engine) và báo qua `notify_cb`, nhưng vẫn cần bro cấp quyền thì tính
năng mới thật sự hoạt động.

### Đã verify (test thật với ffmpeg cài trong sandbox, không giả lập)
- `pcm_to_mp3()`: encode PCM giả lập (sine wave) ra MP3 thật, `ffprobe`
  đọc lại xác nhận đúng thời lượng, đúng định dạng phát được.
- `NewsDigestBuffer` full pipeline (mock TTS + Telethon client, ffmpeg
  thật): gom đủ 20 tin mới trigger, dưới 20 thì chưa đăng gì; file đăng
  lên đúng là MP3 hợp lệ; caption đúng định dạng và < 1024 ký tự; tin
  danh sách reply đúng vào tin audio, đủ 20 dòng đúng thứ tự; giọng +
  accent giống nhau xuyên suốt 1 lô; TTS được gọi đúng 20 lần kèm đúng
  style instruction; lô kế tiếp tự tích luỹ lại từ 0.
- Edge case: 20 tin dài tối đa (worst-case) → caption vẫn < 1024, tin
  danh sách vẫn < 4096 (giới hạn tin nhắn thường), mỗi dòng cắt đúng 60
  ký tự. 2/20 tin lỗi TTS → vẫn đăng được 18 tin còn lại (không huỷ cả
  lô). Cả 20 tin lỗi TTS → không đăng gì, có báo lỗi.
- 🔴 CHƯA test thật trên Railway (cần Telegram/Gemini API thật) — cần
  bro: (1) xác nhận userbot có quyền "Post messages" trong kênh, (2) đợi
  đủ 20 tin thật, xác nhận file audio + tin danh sách lên đúng kênh,
  nghe thử chất lượng/tốc độ/chime, (3) `/status` xem dòng tiến độ digest
  có đúng không.

---

## [0.6.14] — 2026-09-13 — Fix "toàn bộ đứng luôn" sau lỗi GeneratorExit/Connection._recv_loop

### Yêu cầu
Bro báo: mỗi lần gặp lỗi
```
Exception ignored in: <coroutine object Connection._recv_loop ...>
RuntimeError: coroutine ignored GeneratorExit
```
là toàn bộ app đứng im, không phát gì thêm nữa (không tự hồi phục).

### Nguyên nhân (verify bằng đọc source Telethon 1.43.2 cài thật, không đoán)
`TelegramClient` khởi tạo ở `main.py` KHÔNG truyền `connection_retries` →
dùng mặc định thư viện Telethon: **`connection_retries=5`**. Lỗi
`GeneratorExit`/`Connection._recv_loop` là dấu hiệu 1 lần rớt kết nối
mạng (network hiccup). Docstring chính thức của Telethon xác nhận: quá
5 lần tự reconnect KHÔNG thành công → Telethon **âm thầm dừng hẳn việc
tự kết nối lại** — process không crash, không tự restart, nhưng mọi thao
tác cần mạng (đọc tin, phát nhạc, mọi lệnh) treo vĩnh viễn. Khớp chính
xác với "toàn bộ đứng luôn không phát gì thêm" bro mô tả.

### Đã sửa (đã xác nhận số lần retry + khoảng cách với bro trước khi làm)
`main.py`: cả 2 `TelegramClient` (userbot `client` và `bot_client` điều
khiển) thêm `connection_retries=None` (vô hạn — theo đúng docstring
chính thức của Telethon, khuyến nghị cho bot chạy 24/7) và
`retry_delay=4` (giãn từ mặc định 1s lên 4s, đỡ dồn dập request lúc mạng
chập chờn kéo dài). Không đụng `tools/generate_session.py` (script chạy
tay 1 lần, không cần khả năng phục hồi dài hạn).

### Đã verify
- Test trực tiếp trên `TelegramClient` thật (Telethon 1.43.2, không cần
  connect mạng): xác nhận `client._connection_retries is None` và
  `client._retry_delay == 4` đúng như truyền vào; đối chứng không truyền
  gì thì vẫn ra mặc định gốc 5 lần — đúng như phân tích, không đoán mò.
- 🔴 CHƯA có log Railway thật xác nhận hết hẳn "đứng luôn" — bản chất lỗi
  này phụ thuộc network thật (không tái hiện được trong sandbox), cần
  bro theo dõi qua thời gian: lần tới gặp lại dòng
  `GeneratorExit`/`Connection._recv_loop`, xác nhận app có tự hồi phục
  (tự đọc/phát tiếp bình thường sau vài giây/phút) thay vì đứng im like
  trước.

---

## [0.6.13] — 2026-09-13 — Fix tự resume treo im sau lần vắng người thứ 2 trở đi

### Yêu cầu
Bro báo: cơ chế tự pause khi vắng người (v0.6.3) hoạt động đúng, nhưng
lúc vào lại thì "im luôn không chạy" — không tự bật lại như mong đợi.

### Bằng chứng từ log thật bro gửi
- `04:48:46` — hết người nghe → tự pause đúng. ✅
- `05:10:33` — có người vào lại → **"Có người vào nghe lại — đã resume."**
  ✅ (lần vắng người ĐẦU TIÊN, event JOINED của pytgcalls bắn đúng).
- `05:20:48` — hết người nghe LẦN 2 → tự pause đúng lần nữa. ✅
- Từ `05:21:39` tới hết log (hơn 1 tiếng sau, `06:32:17`) — liên tục
  "Bỏ qua tin mới... không có ai đang nghe", **KHÔNG BAO GIỜ** xuất hiện
  lại dòng "Có người vào nghe lại" dù bro xác nhận đã vào lại nghe. ❌

### Phân tích
Cơ chế tự resume (v0.6.3) hoàn toàn phụ thuộc vào 1 sự kiện đẩy
(push event) duy nhất từ pytgcalls: `filters.call_participant()` bắn
JOINED khi có người tham gia. Log cho thấy event này hoạt động đúng ở
lần vắng người đầu tiên nhưng **không bao giờ bắn lại** từ lần thứ 2 trở
đi, dù `pause()` vẫn chạy đúng mỗi lần (không phải lỗi ở khâu pause/dọn
state). Nghi ngờ hợp lý (chưa thể verify 100% vì không có shell vào
Railway để soi native binding của ntgcalls): khi call đang ở trạng thái
`pause()` native, thư viện có thể không còn đẩy đều đặn participant
update như lúc đang phát bình thường — dựa hoàn toàn vào 1 event duy
nhất để phát hiện "có người quay lại" là không đủ tin cậy trong trạng
thái paused.

### Đã sửa (đã xác nhận hướng + khoảng poll với bro trước khi làm)
`core/news_engine.py`: thêm lưới an toàn **polling định kỳ mỗi 20 giây**
(`IDLE_POLL_INTERVAL_S`) trong lúc đang idle — chủ động hỏi lại
participants THẬT qua `voice.refresh_listeners()` (method đã có sẵn từ
[0.6.3], trước giờ chỉ dùng đúng 1 lần lúc mới join, giờ tái dùng thêm ở
đây), KHÔNG phụ thuộc hoàn toàn vào event JOINED nữa:
- `_enter_idle()`: bật `_idle_poll_task` song song với debounce/pause.
- `_idle_poll_loop()`: mỗi 20s hỏi lại `refresh_listeners()`, phát hiện
  có người thật thì tự gọi `_resume_after_idle()` ngay, không cần đợi
  event.
- `_resume_after_idle()`: luôn hủy `_idle_poll_task` (dù resume tới từ
  event hay từ chính poll loop) — tránh 2 đường cùng gọi `resume()`.
- `_cancel_idle_poll()` (helper dùng chung): hủy sạch ở mọi lối ra khỏi
  idle — resume thật, `/stop`, `/reconnect`/tự rejoin do call bị đóng
  ngoài ý muốn ([0.6.10]) — không để task rơi rớt chạy ngầm vô ích.
- Cơ chế event JOINED CŨ vẫn giữ nguyên làm đường chính (resume tức
  thì khi hoạt động, như log lần 1 đã chứng minh) — polling chỉ là lưới
  dự phòng, tối đa chậm thêm ~20s so với event nếu event không bắn.

### Đã verify (mock, không cần Railway)
- Tái hiện đúng kịch bản bug: event JOINED không bao giờ bắn lại →
  polling PHẢI tự phát hiện và resume trong vòng 1 chu kỳ poll — PASS.
- Đối chứng: event JOINED vẫn hoạt động bình thường → resume xảy ra TỨC
  THÌ qua event (không đợi hết chu kỳ poll), poll task bị huỷ sạch ngay
  sau đó — PASS.
- Race condition: event và poll cùng lúc phát hiện gần như đồng thời →
  chỉ gọi `voice.resume()` ĐÚNG 1 LẦN, không resume trùng lặp — PASS.
- Chạy lại toàn bộ test cũ (idle-pause debounce, tôn trọng music_muted,
  cmd_reconnect sau fix [0.6.10]) — không hồi quy.
- 🔴 CHƯA có log Railway thật xác nhận hết hẳn — cần bro: để vắng người
  đủ lâu cho tự pause, đợi qua lần vắng người THỨ 2 (đúng kịch bản lỗi
  cũ), vào lại nghe thử xem có tự resume trong vòng ~20s không (thay vì
  treo im như trước).

---

## [0.6.11] — 2026-09-12 — Thêm watchdog đo độ trễ event loop (chỉ để verify nghi vấn CPU host bị throttle, KHÔNG fix gì)

### Bối cảnh
Đã thử đủ mức `PYTGCALLS_RATE` (24000 / 41000 / 48000Hz) qua các bản
0.6.5–0.6.6, hiện tượng khựng-rồi-tua-nhanh vẫn y hệt ở cả 3 mức — dấu
hiệu mạnh cho thấy nguyên nhân không nằm ở khối lượng dữ liệu/CPU mã
hoá audio, mà khả năng cao là **toàn bộ tiến trình bị host (Railway)
tạm dừng cấp CPU định kỳ** (cgroup CPU quota throttling). Bro không có
shell/SSH vào Railway để tự chạy `cat /sys/fs/cgroup/cpu.stat` như đề
xuất ở ROADMAP v0.6.5 → cần cách verify khác ngay trong log ứng dụng.

### Thay đổi
- `main.py`: thêm task nền `_event_loop_lag_watchdog()` — mỗi giây tự đo
  độ trễ thực tế của vòng lặp asyncio bằng `time.monotonic()` (`await
  asyncio.sleep(1.0)` rồi so sánh thời gian trôi qua thực tế với 1.0s
  kỳ vọng). Bản thân phép đo gần như không tốn CPU. Nếu độ lệch (lag)
  vượt `EVENT_LOOP_LAG_THRESHOLD_MS` (mặc định 300ms, chỉnh qua env)
  → log WARNING kèm số ms lệch.
  - Ý nghĩa: nếu lệch lớn xuất hiện, nghĩa là **CẢ tiến trình Python**
    (không riêng gì audio pipeline/NTgCalls) đã bị hệ điều hành/
    container tạm dừng cấp CPU trong đúng khoảng đó — vì code đo lường
    này cực nhẹ, không có lý do gì tự nó chậm được.
  - KHÔNG đổi hành vi phát nhạc/đọc tin/bất kỳ logic nào khác — chỉ
    thêm 1 task log độc lập.
  - Task được giữ ref trong `async_main()`, tự cancel cùng các task
    khác lúc shutdown qua `_cleanup_pending_tasks()` sẵn có (không cần
    thêm code dọn dẹp riêng).

### Verify
- Compile sạch `main.py`.
- Test giả lập: vòng lặp sleep bình thường → lag ~0.3–0.4ms, KHÔNG
  warning. Giả lập block CPU thật bằng `time.sleep(0.5)` đồng bộ (chặn
  hẳn event loop, giống hệt kiểu "đơ" mà cgroup throttling gây ra) →
  watchdog phát hiện đúng lag ~400ms, ĐÚNG log WARNING. Xác nhận cơ chế
  đo hoạt động chính xác cho đúng loại sự cố cần tìm.
- Diff chỉ thêm code mới trong `main.py`, không sửa file nào khác.
- 🔴 CHƯA có log Railway thật sau khi deploy — cần bro nghe nhạc/tin
  đến lúc thấy khựng-tua-nhanh, RỒI xem đúng lúc đó log có xuất hiện
  `[EventLoopLag] Event loop bị đơ ...ms` không:
  - **Có, trùng thời điểm** → xác nhận gần như chắc chắn do CPU host bị
    giới hạn/throttle, không phải lỗi trong code audio — lúc đó việc
    tiếp tục chỉnh rate/tối ưu audio pipeline sẽ không giải quyết được,
    cần đổi hướng (nâng plan hoặc đổi host).
  - **Không thấy log này dù đang khựng** → nghĩa là event loop KHÔNG bị
    đơ, sự cố nằm ở tầng khác (native NTgCalls xử lý riêng, hoặc mạng),
    cần điều tra tiếp hướng khác, KHÔNG phải giới hạn CPU host.

## [0.6.10] — 2026-09-12 — Fix "Bật lại Phát trực tiếp" không hoạt động sau khi lỡ tay tắt call + tự động phát hiện/rejoin

### Yêu cầu
Bro báo: lỡ tay tắt "Phát trực tiếp" bằng chính account userbot. Banner
không tự bật lại (trước kia thi thoảng tự bật lại được), bấm nút "🔄 Bật
lại Phát trực tiếp" trên bot cũng không ăn thua. Xác nhận làm cả 2: (1)
fix nút bấm tay, (2) thêm cơ chế tự động phát hiện + tự rejoin ngay,
không cần bro tự bấm.

### Nguyên nhân (đã tái hiện bằng test TRƯỚC khi sửa)
`cmd_reconnect()` (xử lý nút "Bật lại Phát trực tiếp") chỉ kiểm tra 2 cờ
nội bộ `is_playing_music`/`now_playing` — 2 cờ này CHỈ được dọn khi tin
đọc xong bình thường (`on_stream_end`) hoặc khi `/stop`. Khi call bị đóng
ĐỘT NGỘT từ chính userbot (ngoài luồng code, Telegram không báo gì cho
bot biết), **không có sự kiện nào dọn 2 cờ này** — chúng vẫn treo y như
đang phát thật. `cmd_reconnect()` thấy cờ đó tưởng "vẫn ổn" → **không hề
gọi lại rejoin** → banner không bao giờ lên lại kể cả bấm nút. Test tái
hiện xác nhận: gọi `cmd_reconnect()` đúng tình huống này trả về "Đang đọc
tin rồi — không cần bật lại" nhưng 0 lần rejoin thật.

### Cơ chế mới (verify qua đọc source `py-tgcalls==3.0.0rc3` cài thật)
- `pytgcalls` có sẵn event `filters.chat_update(ChatUpdate.Status.LEFT_CALL)`
  — gộp `KICKED`/`LEFT_GROUP`/`CLOSED_VOICE_CHAT`/`DISCARDED_CALL`/
  `BUSY_CALL`, đúng loại sự kiện báo "call vừa kết thúc", kể cả do bị
  đóng ngoài ý muốn. Trước bản này KHÔNG hề đăng ký lắng nghe event này.
- **Vấn đề khi thêm listener này**: đọc source
  `handle_mtproto_updates.py` xác nhận event `LEFT_CALL` cũng tự bắn khi
  CHÍNH code mình chủ động `leave_call()` (VD `/stop`, `/skip` — cả 2 đều
  gọi `voice.stop()` rồi rejoin lại ngay sau đó) — nếu không lọc, thêm
  listener này sẽ biến `/stop`/`/skip` thành vòng lặp tự rejoin ngay sau
  khi vừa rời, phá hỏng 2 lệnh đang chạy tốt. Giải pháp: `VoiceManager`
  đánh dấu `_expected_leave[channel_id] = time.time()` NGAY TRƯỚC khi tự
  gọi `leave_call()` trong `stop()`; handler event `LEFT_CALL` nếu thấy
  timestamp này còn trong vòng 5 giây thì coi là hệ quả của chính mình,
  bỏ qua — quá 5 giây (hoặc không có timestamp nào) mới coi là thật sự
  ngoài ý muốn và tự rejoin.
- `VoiceManager.is_in_call(channel_id)` mới — kiểm tra THẬT qua
  `PyTgCalls.group_calls` (property có sẵn, cũng đang dùng lại ở
  `stop_all()` từ [0.6.8]) thay vì tin vào cờ nội bộ có thể bị treo sai.

### Đã sửa
- `core/voice_manager.py`: thêm `is_in_call()`, `set_call_ended_callback()`,
  đăng ký handler `chat_update(LEFT_CALL)` (lọc qua `_expected_leave` như
  trên), đánh dấu `_expected_leave` trong `stop()`, dọn cờ này khi rejoin
  thành công (`play_pcm()`/`play_file()`).
- `core/channel_manager.py`: nối callback `on_call_ended` tới đúng
  `NewsEngine` của channel đó (giống cách `on_stream_end`/
  `on_listener_change` đã làm).
- `core/news_engine.py`:
  - `cmd_reconnect()`: kiểm tra `voice.is_in_call()` THẬT trước — nếu
    call đã chết dù cờ nội bộ nói gì, vẫn dọn sạch state cũ rồi rejoin.
    Nếu call thật sự còn sống, giữ nguyên hành vi cũ (không rejoin thừa).
  - Thêm `on_call_ended()` (tự động, do `ChannelManager` gọi) + `_rejoin()`
    (helper dùng chung, dọn state cũ + `_play_background_music()` hoặc
    `join_silent()`) — dùng chung logic với `cmd_reconnect()`, tránh lặp
    code. Tự rejoin xong có báo qua `notify_cb` (DM riêng) để bro biết
    ngay cả khi không đang mở /menu; nếu tự rejoin thất bại cũng báo rõ
    để bro biết cần bấm tay.

### Đã verify (mock, không cần Railway thật)
- Tái hiện ĐÚNG bug gốc trước khi sửa: `cmd_reconnect()` không rejoin
  khi `now_playing` còn treo — xác nhận bug thật, không đoán mò.
- Sau khi sửa: `/stop` và `/skip` (mô phỏng gọi `voice.stop()`) —
  **KHÔNG** trigger auto-rejoin (đúng ý, không phá 2 lệnh này).
- Call bị đóng ngoài ý muốn (không qua `stop()`) — **CÓ** trigger
  callback `on_call_ended`, dọn sạch `_listeners` cũ.
- `_expected_leave` hết hạn >5s vẫn coi là ngoài ý muốn (không bị treo
  cờ vĩnh viễn nếu event đến trễ/không đến).
- `cmd_reconnect()` sau fix: call đã chết dù `now_playing` còn treo →
  rejoin được thật + dọn sạch `now_playing`; call còn sống thật + đang
  đọc tin thật → KHÔNG rejoin thừa (giữ nguyên hành vi cũ, không hồi quy).
- Chạy lại toàn bộ test cũ (idle-pause, listener tracking, stop_all,
  background task ref) — không hồi quy tính năng nào.
- 🔴 CHƯA có test thật trên Railway — cần bro: (1) thử lỡ tay tắt "Phát
  trực tiếp" từ userbot xem có tự bật lại trong vài giây không (không
  cần bấm gì), (2) bấm "🔄 Bật lại Phát trực tiếp" thử trường hợp cũ xem
  còn ăn không, (3) thử `/stop` và `/skip` bình thường xác nhận KHÔNG bị
  tự rejoin lại ngay sau đó (đúng ý muốn dừng thật).

---

## [0.6.9] — 2026-09-12 — Giữ cache nhạc nền giữa các lần restart

### Yêu cầu
Bro xác nhận hiện tượng khựng nhẹ + tua nhanh vẫn còn trên Free tier.
Đồng ý giữ cache nhạc nền (chỉ dọn khi vượt 300 MB), không giảm filter,
không hạ rate thêm.

### Thay đổi (scope hẹp)
- `core/background_music.py`:
  - Bỏ `self.clear_cache()` trong `__init__`.
  - Cache WAV đã convert được giữ lại giữa các lần restart/deploy.
  - Cơ chế LRU `_check_and_cleanup_cache(max 300 MB)` vẫn chạy sau mỗi
    lần convert thành công (không đổi).
  - Cập nhật docstring cho khớp hành vi mới.

### Lý do
Mỗi lần start trước đây xoá sạch `/tmp/bgmusic_cache` → mọi bài đều phải
download + convert lại lần đầu → spike CPU đúng lúc bắt đầu phát trên
Free tier → dễ gây underrun (khựng rồi dồn tiếng). Giữ cache giúp bài
đã từng phát sẵn sàng ngay, giảm tải convert on-demand.

### Không đụng
- Rate, filter soxr/highpass/treble, volume logic, prefetch, audio_parameters.

---

## [0.6.8] — 2026-09-12 — Fix VoiceManager không dọn dẹp lúc shutdown + 2 task background không giữ ref + dọn rác

### Yêu cầu
Bro báo 2 lỗi:
1. `RuntimeError: coroutine ignored GeneratorExit` ở `Connection._recv_loop`
   ngay sau lúc "Hết hàng đợi — chờ bài mới".
2. Restart cứ báo thiếu `ffmpeg`/`ffprobe` (xem log Railway thật đính kèm).

Bro yêu cầu rà soát kỹ toàn bộ code tìm lỗi + rác, xác nhận scope xong mới fix.

### Bug #2 (ffmpeg) — CHƯA fix, cần bro cung cấp thêm
`nixpacks.toml` hiện tại (`nixPkgs = ["...", "ffmpeg"]`) đúng bản đã từng
verify bằng build log thật ở [0.3.6] — không có Dockerfile nào đè builder
NIXPACKS. Đây là log **Deploy/Runtime**, không phải **Build log** — chưa
verify được có phải nix cache/build lần đó lỗi hay không. Đã hỏi bro xem
Build Logs (tab riêng trên Railway) + thử "Clear cache and deploy" —
CHƯA có phản hồi, KHÔNG đụng `nixpacks.toml` cho tới khi có bằng chứng cụ
thể (file này từng bị các phiên khác sửa hỏng nhiều lần, xem ghi chú
[0.4.x]).

### Rà soát code tìm được (verify từng cái, không đoán)

**Bug #1 — `main.py`: `VoiceManager` không hề được dọn dẹp lúc shutdown**
```python
if hasattr(voice, "stop_all"):
    await voice.stop_all()
```
`VoiceManager.stop_all()` **chưa từng được định nghĩa** (grep toàn repo:
0 kết quả) — `hasattr` luôn `False`, dòng dọn dẹp này bị bỏ qua âm thầm
từ trước tới giờ. Hậu quả: mọi voice chat/group call (PyTgCalls) đang
tham gia KHÔNG được `leave_call()` trước khi Telethon client bị
`disconnect()` ngay sau đó trong cùng khối `finally` — client bị ngắt
đột ngột trong khi pytgcalls vẫn còn kết nối/task sống trên đó. Khớp
đúng pattern lỗi cộng đồng Telethon hay gặp nhất khi có
`GeneratorExit`/`Connection._recv_loop` lúc disconnect giữa chừng (đã
search + đối chiếu nhiều report GitHub/gist thật, không đoán mò) — càng
củng cố bởi `core/fast_telethon.py` ĐÃ có sẵn 1 lớp phòng thủ riêng cho
đúng lỗi này ở tầng tải file (`except (asyncio.CancelledError,
GeneratorExit)`) nhưng lỗi vẫn lọt ra ngoài, cho thấy nguồn gốc thật nằm
ở tầng cao hơn (shutdown flow) chứ không phải ở tầng tải file.

**Bug #2 — `core/telethon_bot.py`: 2 chỗ `asyncio.create_task()` không
giữ reference** (dòng cũ 378, 428 — action `play/resume/skip/reconnect`
và `pick`). Đúng y hệt bug class đã từng gây lỗi thật ở CHANGELOG
[0.6.2] ("Task was destroyed but it is pending") — task chạy nền gọi
thẳng TTS/voice (thao tác mạng thật) mà không được giữ ref rất dễ bị GC
giữa chừng. Toàn bộ `create_task` khác trong repo (`news_engine.py`,
`voice_manager.py`, `main.py`) đều đã giữ ref đúng, chỉ sót 2 chỗ này.

### Đã sửa
- `core/voice_manager.py`: thêm `stop_all()` — dùng `PyTgCalls.group_calls`
  (property có sẵn, verify qua đọc source `py-tgcalls==3.0.0rc3` cài
  thật) liệt kê mọi voice chat đang active, gọi `self.stop(channel_id)`
  (đã có sẵn, tái dùng luôn) cho từng cái — dọn file tạm + listener state
  + `leave_call()` sạch trước khi `main.py` disconnect Telethon client.
  Đổi tên biến local `config = None` trong `play_pcm()` → `cfg` (đè tên
  module `config` đã import đầu file — chưa gây lỗi vì hàm này không
  đọc `config.XXX` ở đâu khác, nhưng là bẫy chờ sẵn; `play_file()` đã
  đặt tên `cfg` đúng từ trước, giờ nhất quán cả 2 hàm).
- `main.py`: gọi thẳng `await voice.stop_all()`, bỏ `hasattr()` guard vô
  nghĩa (method giờ đã tồn tại thật).
- `core/telethon_bot.py`: thêm `_bg_tasks: set` + helper `_track_bg_task()`
  giữ ref mọi task nền (tự dọn khỏi set qua `add_done_callback` khi task
  xong, không phình vô hạn) — thay `asyncio.create_task(...)` trần bằng
  `_track_bg_task(...)` ở đúng 2 chỗ tìm được.

### Dọn rác (bro xác nhận dọn hết, không phải bug nhưng để sạch code)
- `config.py`: xoá `MODE_ACCOUNT` (khai báo từ trước, 0 code nào đọc —
  Phase 2 multi-account BYO chưa triển khai) và `TTS_SPEED_MIN/MAX/DEFAULT`
  (0 nơi dùng — giá trị clamp thật nằm cứng trong `audio_convert.py`,
  đã ghi chú rõ trong comment để không lạc mất lần sau).
- `core/sound_effects.py`: xoá `generate_ping_pong_pcm()` (alias legacy)
  và `pad_tts_pcm_head()` — cả 2 đều 0 caller trong toàn repo (verify
  bằng grep).
- `core/state_store.py`, `core/tts.py`: sửa 2 chỗ comment/docstring
  không khớp thực tế nữa (playback không có state "paused"; hàm TTS
  REST tên thật là `synthesize_chunk()` không phải `synthesize()`).

### Đã loại trừ (nghi ngờ ban đầu, verify xong thấy KHÔNG phải bug)
`core/audio_convert.py::convert_file_to_wav48k()` dùng `-resampler soxr
-precision 28 -cheby 1` như flag CLI trần (khác cách nhúng vào filter
`aresample=...` ở `pcm_to_pytgcalls()`) — nghi ngờ đây là cú pháp sai.
Đã cài ffmpeg thật trong sandbox, chạy nguyên văn command này trên 1 file
test — chạy đúng, resample chính xác 44100Hz mono → 48000Hz stereo,
KHÔNG có warning "unrecognized option" nào. Đây là cú pháp global-option
hợp lệ của ffmpeg CLI cho resampler, không phải bug — loại khỏi danh
sách.

### Verify đã làm
- `py_compile` sạch cả 7 file đã sửa.
- Test mock `stop_all()`: rời đúng hết N voice chat đang active qua
  `group_calls`, gọi lại lần 2 khi đã rời hết thì không leave gì thêm
  (an toàn, không lỗi) — PASS.
- Test mock `_track_bg_task`: task được giữ ref ngay khi tạo, ép
  `gc.collect()` ngay sau đó task KHÔNG bị mất (đúng kịch bản bug đã
  từng gặp), tự dọn khỏi set khi chạy xong — PASS.
- Grep xác nhận sạch: không còn `MODE_ACCOUNT`/`TTS_SPEED_MIN/MAX/DEFAULT`/
  `generate_ping_pong_pcm`/`pad_tts_pcm_head`/`hasattr(voice` ở đâu trong
  repo (ngoại trừ 1 dòng comment giải thích lý do xoá).
- 🔴 CHƯA có log Railway thật sau deploy — cần bro xác nhận: (1) restart/
  redeploy có còn thấy `GeneratorExit`/`Connection._recv_loop` trong log
  Deploy nữa không, (2) mọi tính năng cũ (đọc tin, nhạc nền, menu, chọn
  giọng, tự pause/resume khi vắng người) vẫn chạy bình thường không đổi
  hành vi gì ngoài ý muốn.

---

## [0.6.7] — 2026-09-12 — Dọn code: xoá stub rỗng prefetch_next() (background_music.py)

### Yêu cầu
Bro rà soát confirm: cơ chế prefetch nhạc nền đã bỏ hoàn toàn từ trước
(pick_random() tải+convert đồng bộ, không buffer). Chỉ còn 1 hàm stub
rỗng `prefetch_next()` giữ lại "để tương thích API cũ" nhưng không ai
gọi — bro yêu cầu xoá cho sạch.

### Thay đổi
- `core/background_music.py`: xoá hàm `prefetch_next()` (return None,
  không làm gì, 0 caller trong toàn repo — verify bằng grep).

### Không đụng
- `core/news_engine.py::_kick_off_prefetch()` — đây là prefetch CHUNK
  VĂN BẢN kế tiếp của cùng 1 tin dài (TTS đoạn 2 khi đang phát đoạn 1),
  KHÁC bản chất với prefetch nhạc nền đã bỏ. Bro xác nhận giữ nguyên vì
  thực tế đọc tin dài ít bị khựng/dồn tiếng — không có bằng chứng nó gây
  vấn đề CPU giống prefetch nhạc nền trước đây.

### Verify
- `py_compile` sạch `core/background_music.py`.
- Grep toàn repo: `prefetch_next` không còn xuất hiện ở đâu nữa.

---

## [0.6.6] — 2026-09-12 — Nâng chất lượng âm thanh (24000Hz → 41000Hz) + fix desync rate ở sound_effects.py

### Yêu cầu
Bro báo: sau fix 0.6.5, hết khựng/tua nhanh nhưng nhạc nền nghe tối đi,
không trong như trước. Nghi ngờ do rate 24000Hz.

### Nguyên nhân
- `PYTGCALLS_RATE=24000` (audio_convert.py) → Nyquist chỉ giữ tần số tới
  12kHz, cắt hết dải treble nhạc nền (giọng đọc ít bị ảnh hưởng vì thoại
  không có nhiều năng lượng trên 8kHz).
- Phát hiện thêm bug đồng bộ: `core/sound_effects.py` tự khai báo
  `PYTGCALLS_RATE = 48000` RIÊNG, không liên quan gì tới hằng số cùng tên
  ở `audio_convert.py` (=24000). PCM tiếng "beng" sinh ra thật ở 48kHz,
  nhưng `voice_manager.play_pcm()` lại ghi header WAV theo
  `PYTGCALLS_RATE` import từ `audio_convert.py` (24000) — không quan tâm
  data thực tế bao nhiêu Hz → tiếng chime bị phát chậm/trầm sai.

### Thay đổi
- `core/audio_convert.py` dòng 19: `PYTGCALLS_RATE` 24000 → **41000**
  (nguồn DUY NHẤT cho toàn bộ project — điều chỉnh giá trị này là đủ,
  không cần sửa nơi khác).
- `core/sound_effects.py`: xoá hằng số `PYTGCALLS_RATE`/`PYTGCALLS_CHANNELS`
  tự khai báo, import thẳng từ `core/audio_convert.py` thay thế → hết
  desync, chime luôn phát đúng tốc độ dù `PYTGCALLS_RATE` đổi bao nhiêu.
- `core/voice_manager.py`: KHÔNG đổi gì (đã import `PYTGCALLS_RATE` từ
  `audio_convert.py` sẵn từ bản 0.6.5 → tự ăn theo giá trị mới).
- Giọng đọc TTS (`config.TTS_SAMPLE_RATE=24000`, rate input từ Gemini) —
  giữ nguyên theo yêu cầu bro, không đụng.

### Verify
- `python3 -m py_compile` sạch 4 file liên quan (audio_convert, sound_effects,
  voice_manager, news_engine).
- Import runtime thật: `sound_effects.PYTGCALLS_RATE == audio_convert.PYTGCALLS_RATE
  == 41000` — confirm đồng bộ.
- Grep toàn repo: chỉ còn ĐÚNG 1 chỗ khai báo literal `PYTGCALLS_RATE = <số>`
  (audio_convert.py dòng 19), mọi nơi khác đều import.
- 🔴 CHƯA có log Railway thật sau deploy — cần bro nghe thử ở 41000Hz,
  nếu còn giật/lắc thì tự hạ xuống 32000Hz (chỉ cần sửa 1 dòng
  `core/audio_convert.py` dòng 19).

---

## [0.6.5] — 2026-09-12 — Fix khựng-rồi-tua-nhanh: pytgcalls tự resample ngược lên 48kHz bất kể file mình đã hạ rate

### Yêu cầu
Bro báo: đã hạ `PYTGCALLS_RATE` từ 48000Hz xuống 24000Hz để giảm tải
CPU nhưng hiện tượng khựng tiếng rồi chạy dồn dập như tua nhanh vẫn
xảy ra thường xuyên, không cải thiện chút nào.

### Nguyên nhân (verify bằng đọc source thật `py-tgcalls==3.0.0rc3` +
`ntgcalls==3.0.0rc2`, đúng bản pin trong `requirements.txt`, không đoán)
- `core/voice_manager.py` gọi `MediaStream(path)` ở CẢ 2 chỗ
  (`play_pcm()` và `play_file()`) mà KHÔNG truyền `audio_parameters`.
- Đọc `pytgcalls/types/stream/media_stream.py`: mặc định
  `audio_parameters = AudioQuality.HIGH`, và `AudioQuality.HIGH =
  (48000, 2)` (48kHz/stereo) — hard-code trong thư viện.
- Đọc `pytgcalls/ffmpeg.py`: pytgcalls tự spawn **1 tiến trình ffmpeg
  RIÊNG của nó** (hoàn toàn tách biệt, không liên quan gì tới
  `convert_file_to_wav48k()` của mình ở `core/audio_convert.py`) đọc
  lại file mình đưa vào, luôn ép `-ar <bitrate> -ac <channels>` theo
  đúng `audio_parameters` đang set — BẤT KỂ file input đã sẵn đúng rate
  hay chưa — trước khi đưa PCM vào NTgCalls mã hoá Opus gửi lên WebRTC.
- **Hệ quả:** hạ `PYTGCALLS_RATE` xuống 24000 chỉ có tác dụng ở file
  `.wav` tạm mình tự tạo ra (đúng là 24kHz thật). Nhưng lúc PHÁT,
  pytgcalls lại tự đọc lại file 24kHz đó rồi **upsample NGƯỢC lên
  48kHz/stereo** (vì mặc định HIGH) trước khi mã hoá — tốn CPU y hệt
  (thậm chí hơn, vì phải upsample) như chưa hề hạ rate. Đây là lý do
  chính xác vì sao hạ rate mà hiện tượng khựng/tua nhanh không đổi.

### Thay đổi
- `core/voice_manager.py`:
  - Import thêm `AudioParameters` từ `pytgcalls.types.raw` (KHÔNG export
    ở `pytgcalls.types` top-level — đã verify đường import đúng bằng
    cách cài thật package rồi thử import).
  - Thêm hằng số module-level `_STREAM_AUDIO_PARAMS = AudioParameters(
    bitrate=PYTGCALLS_RATE, channels=PYTGCALLS_CHANNELS)` — dùng đúng
    2 hằng số đã có sẵn ở `core/audio_convert.py`, đảm bảo LUÔN khớp
    giữa bước convert nội bộ và audio_parameters thật truyền cho
    pytgcalls, tránh lệch nhau về sau nếu đổi `PYTGCALLS_RATE`.
  - Truyền `audio_parameters=_STREAM_AUDIO_PARAMS` vào `MediaStream(...)`
    ở CẢ 2 chỗ: `play_pcm()` (đọc tin) và `play_file()` (nhạc nền).
  - Theo bro xác nhận: giữ nguyên 24000Hz/2 kênh (stereo) — khớp đúng
    cấu hình hiện tại, không đổi số kênh.

### Verify
- Compile sạch `core/voice_manager.py`.
- Cài đúng bản `py-tgcalls==3.0.0rc3` + `ntgcalls==3.0.0rc2` (đúng pin
  trong `requirements.txt`) trong sandbox, import
  `from pytgcalls.types.raw import AudioParameters` và khởi tạo
  `MediaStream(path, audio_parameters=AudioParameters(bitrate=24000,
  channels=2))` thật — không lỗi, thuộc tính `_audio_parameters.bitrate
  == 24000`, `.channels == 2` đúng như truyền vào.
- Diff chỉ đúng phạm vi 2 lời gọi `MediaStream` + import/hằng số liên
  quan, không đụng logic khác.
- 🔴 CHƯA có log Railway thật SAU khi deploy bản này — cần bro nghe thử
  xem hiện tượng khựng-tua-nhanh có giảm/hết hẳn không. Đây là fix
  trúng đúng điểm nghẽn CPU thật (pytgcalls tự ffmpeg + NTgCalls mã hoá
  Opus ở mức pytgcalls THẬT SỰ dùng, không phải ở bước convert nội bộ
  vô nghĩa như trước), nhưng KHÔNG cam kết hết 100% vì Railway
  Free/Hobby vẫn là CPU thấp/shared (đã ghi nhận nghi vấn từ ROADMAP
  trước) — nếu vẫn còn sau bản này, bước tiếp theo là kiểm tra cgroup
  CPU throttling thật (`cat /sys/fs/cgroup/cpu.stat`, xem `nr_throttled`/
  `throttled_time` có tăng đúng lúc bị khựng không) hoặc cân nhắc nâng
  plan Railway.

## [0.6.4] — 2026-09-12 — Bỏ `BGMUSIC_URLS`, đọc link nhạc trực tiếp từ kênh Telegram (live, không cần restart)

### Yêu cầu
Bro muốn bỏ biến env `BGMUSIC_URLS` (link nhạc cấu hình cứng — mỗi lần
thêm/đổi link phải redeploy mới nhận) vì bất tiện, phải quản lý nguồn
nhạc ở 2 nơi (env var + kênh Telegram file audio). Chuyển hẳn sang đọc
link nhạc TRỰC TIẾP trong nội dung tin nhắn đăng trên kênh Telegram
nhạc, dán 1 tin nhiều link hay 1 tin 1 link đều được (không ép format
cố định), và cần nhận link/file mới đăng thêm NGAY, không cần restart
app.

### Thay đổi
- `core/background_music.py`:
  - Bỏ hẳn `_url_tracks` + `_download_urls()` (tải link từ
    `config.BGMUSIC_URLS` lúc khởi tạo).
  - Thêm `_extract_urls(text)` — regex `https?://\S+`, tách được nhiều
    link trong cùng 1 tin (mỗi link 1 dòng hay cách nhau bởi khoảng
    trắng) hoặc chỉ 1 link.
  - `load_telegram_source()`: quét kênh nhạc lúc khởi động lấy CẢ file
    audio đính kèm (`_tg_message_ids`, giữ nguyên cơ chế cũ) LẪN link
    dán trong nội dung tin (`_tg_urls`, mới) — vẫn đúng 1 lần, tối đa
    500 tin gần nhất.
  - Thêm `_register_live_listener()`: đăng ký `events.NewMessage(chats=
    <kênh nhạc>)` ngay sau khi quét xong baseline — tin mới đăng thêm
    (file audio hoặc link) được thêm vào pool NGAY LẬP TỨC, không cần
    restart/redeploy. Có cờ `_live_listener_registered` chống đăng ký
    trùng, dedup theo id/url tránh thêm lặp.
  - Thêm `_download_url_track(url)` — tải + convert 1 link nhạc, tương
    tự `_download_telegram_message()` nhưng dùng `requests.get` (chạy
    trong `asyncio.to_thread` để không chặn event loop) thay vì
    Telethon download. Cache theo hash SHA1 của URL, không tải lại nếu
    đã có sẵn.
  - Generalize `_finish_convert()` để dùng chung cho cả 2 nguồn (nhận
    `cache_key` thay vì `message_id` cố định).
  - `_pool_size()` / `pick_random()` cập nhật dùng `_tg_urls` thay
    `_url_tracks`, round-robin xuyên suốt cả 2 loại nguồn.
- `config.py`: xoá `_load_bgmusic_urls()` + biến `BGMUSIC_URLS`. Cập
  nhật comment mô tả nguồn nhạc chỉ còn 1 nơi duy nhất:
  `BGMUSIC_TELEGRAM_CHANNEL`.
- `.env.example`: xoá dòng `BGMUSIC_URLS=` đã lỗi thời, cập nhật mô tả
  `BGMUSIC_TELEGRAM_CHANNEL` (hỗ trợ cả file audio lẫn link dán trong
  tin).

### Verify
- Compile sạch cả `config.py` và `core/background_music.py`.
- Rà toàn bộ codebase: không còn nơi nào tham chiếu `BGMUSIC_URLS` /
  `_url_tracks` / `_download_urls` (chỉ còn trong comment giải thích đã
  bỏ).
- Đối chiếu handler catch-all `@user_client.on(events.NewMessage())` ở
  `core/telethon_bot.py` (dùng cho tin kênh tin tức đã `/attach`): tự
  lọc `channels.get(event.chat_id)` → trả `None` với kênh nhạc (không
  `/attach` như kênh tin) → **không xung đột** với live listener mới
  của kênh nhạc.
- Test giả lập (mock Telethon client + `requests.get` + ffmpeg
  convert), verify:
  - Quét baseline đúng: bắt cả file audio lẫn nhiều link trong 1 tin.
  - Live listener bắt tin mới (audio + link), dedup đúng khi tin trùng
    lặp đăng lại.
  - `pick_random()` round-robin đủ vòng qua tất cả nguồn, không lặp
    trước khi hết 1 vòng.
  - Cache hoạt động đúng: gọi lại `pick_random()` vòng 2 không tải lại
    file đã cache (đếm số lần gọi `requests.get`/tải Telethon không
    tăng).
- 🔴 CHƯA có log Railway thật SAU khi deploy bản này — cần bro xác
  nhận: xoá `BGMUSIC_URLS` khỏi env Railway (không còn dùng nữa), đăng
  thử 1 link nhạc mới vào kênh nhạc mà KHÔNG restart app, nghe xem có
  phát bài đó không (xác nhận live listener hoạt động thật trên
  Railway, không chỉ đúng trong test giả lập).

## [0.6.3] — 2026-09-12 — Tự pause/resume khi vắng người nghe (tiết kiệm tài nguyên)

### Yêu cầu
Bro muốn: khi không còn ai đang nghe voice chat (trừ chính userbot), toàn
bộ hoạt động ngầm dừng lại để tiết kiệm tài nguyên — nhưng KHÔNG bao giờ
tắt banner "Phát trực tiếp". Chỉ tạm dừng (pause) tới khi có người bấm
"Tham gia" nghe lại thì tự chạy tiếp.

### Cơ chế phát hiện người nghe (verify qua đọc source `py-tgcalls==3.0.0rc3`
cài thật trong sandbox, không đoán)
- `PyTgCalls` có sẵn event `filters.call_participant()` bắn
  JOINED/LEFT/KICKED/UPDATED mỗi khi participant trong call thay đổi
  (`update.chat_id`, `update.participant.user_id`, `update.action`), và
  method `get_participants(chat_id)` để lấy snapshot hiện tại.
- **Vấn đề then chốt:** vì `play_pcm()`/`play_file()` luôn gọi
  `join_as_channel=True` (join dưới danh nghĩa channel, không phải tài
  khoản cá nhân — xem `voice_manager.py`), chính userbot CŨNG xuất hiện
  trong danh sách participants. Đọc source
  `pytgcalls/methods/internal/handle_mtproto_updates.py` xác nhận: khi
  join_as là 1 channel, participant tương ứng với chính mình có
  `user_id` được chuẩn hoá đúng theo công thức
  `-1000000000000 - channel.id` — TRÙNG với biến `channel_id` mà code
  đang dùng ở khắp nơi. Vậy lọc "chính mình" chỉ cần so sánh
  `participant.user_id == channel_id`, không cần biết `me.id` của userbot.

### Thay đổi
- `core/voice_manager.py`: thêm tracking `_listeners: dict[channel_id ->
  set(user_id)]`, cập nhật qua event `call_participant()` (lọc bỏ chính
  userbot theo công thức trên), cộng thêm `refresh_listeners()` +
  `_seed_listener_snapshot()` để lấy đúng số người đang nghe NGAY sau khi
  vừa join (phòng trường hợp restart/redeploy vào lại 1 call đã sẵn có
  người nghe từ trước — event JOINED không tự bắn lại cho người đã ở
  trong call từ trước). Task seed có giữ reference trong
  `self._seed_tasks` — tránh lặp lại đúng bug GC task ở CHANGELOG [0.6.2].
  Thêm callback `set_listener_change_callback(cb)` báo
  `(channel_id, has_listener)` mỗi khi trạng thái rỗng<->không rỗng đổi
  thật sự (không báo vặt mỗi lần join/leave nếu vẫn còn người khác).
- `core/channel_manager.py`: nối callback trên tới đúng `NewsEngine` của
  channel đó (giống cách `_on_stream_end` đã làm).
- `core/news_engine.py`: thêm `on_listener_change(has_listener)`:
  - Hết người nghe → KHÔNG pause ngay, chờ debounce **15 giây** (xác nhận
    với bro, để chịu được rớt mạng chập chờn rời/vào lại gần như ngay,
    tránh pause/resume nháy liên tục) rồi mới gọi `voice.pause()` — pause
    đúng vị trí đang phát (tin đang đọc dở HOẶC nhạc nền), không rời call
    nên banner không đổi. Đồng thời huỷ (không xoá nội dung) task TTS
    đang chuẩn bị sẵn đoạn kế tiếp để không tốn API Gemini vô ích.
  - Có người vào lại → resume NGAY (không debounce) đúng vị trí đã pause,
    và tự prefetch lại đoạn TTS kế tiếp nếu đang đọc dở 1 tin nhiều đoạn.
    **Ngoại lệ:** nếu thứ bị pause là nhạc nền nhưng admin đã chủ động
    tắt nhạc nền bằng lệnh `/pause` (`music_muted=True`) — tôn trọng lựa
    chọn đó, KHÔNG tự bật lại nhạc chỉ vì có người vào nghe.
  - Tin nhắn mới đến ĐÚNG LÚC đang pause vì vắng người: xác nhận với bro
    — **BỎ HẲN, không lưu vào hàng đợi, không đọc bù** kể cả sau khi có
    người vào lại.
  - `/stop` (rời voice chat hẳn) reset sạch trạng thái idle/debounce —
    lần `/play` sau sẽ join lại từ đầu và tự seed lại danh sách người
    nghe.

### Đã verify
- Test giả lập (mock `VoiceManager`/`StateStore`, không cần Railway
  thật) trong sandbox, cả 5 kịch bản: (1) không pause ngay khi vừa vắng
  người — đợi đúng debounce; (2) tin đến TRONG lúc debounce (chưa idle
  thật) vẫn xử lý bình thường; (3) tin đến SAU khi đã idle thật bị bỏ hẳn
  không lưu; (4) có người vào lại trong lúc đang debounce (chưa kịp
  pause) → huỷ debounce, không pause; (5) resume tôn trọng
  `music_muted`. Cả 5 đều PASS.
- Logic lọc "chính userbot" khỏi danh sách người nghe: test riêng xác
  nhận userbot (user_id == channel_id) không được tính, và callback chỉ
  bắn đúng lúc trạng thái rỗng<->không rỗng thật sự đổi (không bắn vặt
  khi còn người khác đang nghe).
- 🔴 CHƯA có log Railway thật — cần bro deploy + thử thật: rời hết voice
  chat xem có tự pause sau ~15s không (banner phải còn nguyên), rồi bấm
  "Tham gia" lại xem có tự đọc/phát nhạc tiếp đúng chỗ không.

---

## [0.6.2] — 2026-09-11 — Fix "Task was destroyed but it is pending" lúc khởi động (background music)

### Bối cảnh
Bro gửi log Railway thật ngay sau khi deploy v0.6.1. ~10s sau khi kênh
được restore, log phun ra 1 loạt lỗi:
```
Task was destroyed but it is pending!
task: <Task pending name='Task-20' coro=<BackgroundMusicLibrary.ensure_buffer() ...
      wait_for=<Task pending name='Task-55' coro=<DownloadSender.next() ...FastTelethon.py:87>>>
...
RuntimeError: aclose(): asynchronous generator is already running
```
kèm nhiều task `Connection._recv_loop`/`MTProtoSender._send_loop`/`_recv_loop`
(các kết nối con FastTelethon mở song song để tải nhạc) cũng bị hủy theo.
Lần này app tự hồi được (~7s sau vẫn convert xong nhạc, phát bình thường
suốt phần log còn lại) nhưng lượt tải đầu bị hủy giữa chừng — lãng phí
kết nối/băng thông, trên Railway free tier (CPU/network hạn chế) có thể
góp phần vào tình trạng chập chờn lúc khởi động.

### Nguyên nhân (verify bằng đọc code, khớp code với log)
`core/background_music.py`, hàm `load_telegram_source()` — 2 chỗ gọi
`asyncio.create_task(self.ensure_buffer())` **không giữ reference** (kết
quả `create_task()` bị bỏ, không gán vào biến nào). Đây là bẫy kinh điển
của `asyncio`: task không có gì giữ tham chiếu có thể bị garbage-collect
**giữa chừng khi đang chạy** → đúng là nguồn gốc log "Task was destroyed
but it is pending!". Task-20 trong log chính là task tạo lúc
`main.py` gọi `await music.load_telegram_source()` khi khởi động, đang
tải nhạc Telegram qua FastTelethon thì bị GC hủy giữa chừng.

So sánh: `_kick_refill()` (đã có sẵn trong cùng file, dùng cho
`pick_random()`) làm ĐÚNG — gán kết quả vào `self._fill_task` nên không
bị GC, và log không hề thấy lỗi này ở các lượt refill sau. Chỉ 2 chỗ
trong `load_telegram_source()` là thiếu.

### Fix
`core/background_music.py` — thay cả 2 chỗ
`asyncio.create_task(self.ensure_buffer())` bằng `self._kick_refill()`
(tái dùng cơ chế đã có sẵn, giữ reference vào `self._fill_task` + tự
tránh tạo chồng task nếu đã có task đang chạy). Không đổi gì khác.

### Verify
✅ `py_compile` qua. ✅ Grep xác nhận trong file chỉ còn đúng 1 chỗ gọi
`asyncio.create_task()` thật sự (bên trong `_kick_refill()`, có giữ
reference) — 2 chỗ ở `load_telegram_source()` đã chuyển hết sang gọi
`self._kick_refill()`. ✅ Đối chiếu logic: lúc khởi động `self._fill_task`
đang là `None` (khởi tạo ở `__init__`) nên `_kick_refill()` vẫn tạo và
chạy task như cũ, chỉ khác là có giữ reference — không đổi hành vi nào
khác ngoài việc fix GC.

🔴 CHƯA có log Railway thật sau khi deploy bản này — cần bro xác nhận
hết hẳn lỗi "Task was destroyed" lúc khởi động.

---

## [0.6.1] — 2026-09-11 — Fix trùng Gemini API key khi nhiều kênh gọi TTS đồng thời

### Bối cảnh
Bro hỏi: gắn thêm nhiều kênh (5 kênh) thì các kênh đọc song song thật
(đã đúng từ trước, mỗi kênh 1 `NewsEngine` riêng qua
`core/channel_manager.py`), nhưng tất cả dùng CHUNG 1 `GeminiTTS`
instance (tạo 1 lần ở `main.py`) → chung 1 vòng xoay key. Bro lo đúng:
nếu 5 kênh gọi TTS gần như đồng thời, có thể bị phát TRÙNG key đang
"bay" (đang có request chưa trả lời) → fail đồng loạt → retry lại vẫn
có thể trùng tiếp, lặp tới khi hết key hoặc bị Google chặn.

### Nguyên nhân (verify bằng đọc code, không đoán)
`core/tts.py` trước bản này dùng `itertools.cycle(self.api_keys)` xoay
vòng key — cơ chế này chỉ biết THỨ TỰ GỌI, không biết key nào đang
in-flight. 2 chỗ tiêu thụ:
- `_call_sync()` (đường REST) chạy trong `loop.run_in_executor()` —
  **thread pool thật**, nhiều kênh gọi cùng lúc = nhiều thread thật cùng
  gọi `next()` trên 1 cycle dùng chung → không đảm bảo an toàn, đặc biệt
  khi có retry (key fail làm cycle bị xoay global, không tính theo
  kênh).
- `synthesize_chunk_live()` (đường Live API) chạy trong event loop, đa
  task async, cùng vấn đề.

### Fix
`core/tts.py` — thêm class `_KeyPool` (mới, đặt ngay trước `GeminiTTS`):
- Giữ 1 set các key đang "busy" (đang có request bay) + 1 con trỏ
  round-robin.
- `acquire()`: trả về key RẢNH đầu tiên theo thứ tự round-robin, bỏ qua
  key đang busy. Nếu số cuộc gọi đồng thời > số key cấu hình (toàn bộ
  key đang busy) thì fallback trả key theo vòng bình thường, chấp nhận
  dùng trùng tạm + log cảnh báo — không block vô hạn.
- `release()`: trả key về pool, gọi trong `finally` ở cả `_call_sync()`
  và `synthesize_chunk_live()` — key được thả ra NGAY khi request đó
  xong (dù thành công hay lỗi), không giữ suốt cả hàm.
- Dùng `threading.Lock` (không dùng `asyncio.Lock`) vì phải an toàn xuyên
  cả thread pool executor lẫn event loop.
- Bỏ `import itertools` (không còn dùng).

### Verify
✅ `py_compile` qua. ✅ Test cô lập `_KeyPool` bằng
`concurrent.futures.ThreadPoolExecutor` thật (không mock):
- 5 thread gọi đồng thời trên pool 5 key (dùng `threading.Barrier` ép
  acquire cùng lúc) → xác nhận **0 collision**, mỗi thread nhận đúng 1
  key riêng, `_busy` rỗng sau khi tất cả xong.
- 12 thread đồng thời trên pool 5 key (cố tình vượt quá số key) → xác
  nhận fallback hoạt động đúng (không crash, không deadlock), `_busy`
  vẫn rỗng sau khi tất cả xong — key luôn được release đúng.
- Grep toàn project xác nhận không còn chỗ nào tham chiếu `_key_cycle`
  cũ.

🔴 CHƯA verify bằng log Railway thật với nhiều kênh chạy song song thật
— cần bro deploy + gắn thử ≥3 kênh cùng lúc, xem tỉ lệ 429 có giảm hẳn
không.

---

## [0.6.0] — 2026-09-09 — FastTelethon (tải nhạc đa luồng thật) + fix khựng/tăng tốc do tranh CPU

### Bối cảnh
Từ [0.5.7] đến bản này bro tự sửa nhiều commit không kịp ghi changelog đầy
đủ (`bfcb60b`..`4ae2bc3`). Phiên này AI đã diff lại toàn bộ code so với
[0.5.7] để đối chiếu, xác nhận đúng những gì thực sự đổi, rồi gộp lại
thành 1 mục duy nhất cho dễ theo dõi.

### 1. Fix thứ tự phát nhạc nền (round-robin) bị nhảy/lặp bài
`core/background_music.py` — `prefetch_next()` đổi từ tải đồng bộ (block
tới lúc xong mới trả) sang chạy ngầm bằng `asyncio.Task`, có guard không
cho tạo prefetch chồng lên prefetch đang chạy. Mấu chốt: `_seq_index`
(chỉ số vòng lặp qua danh sách bài) tăng NGAY khi bắt đầu prefetch thay vì
tăng sau khi tiêu thụ ở `pick_random()` như bản cũ — bản cũ có race: task
prefetch chạy ngầm (fire-and-forget từ `news_engine.py`) chưa kịp xong thì
`pick_random()` đã rơi vào nhánh fallback, tính lại index CHƯA đổi → lệch
với task ngầm đang chạy → nhảy/lặp bài. Đã `py_compile` + đọc lại logic,
hợp lý về race condition; CHƯA có log Railway thật xác nhận hết hẳn.

Đi kèm: bản sửa đầu tiên thiếu `import asyncio` ở đầu file → chắc chắn
crash `NameError` khi gọi `prefetch_next()` — bro đã tự phát hiện và thêm
dòng import (verify: code hiện tại đã có).

### 2. Tải nhạc/quảng cáo từ kênh Telegram bằng FastTelethon (đa kết nối song song)
`core/fast_telethon.py` (mới) + `requirements.txt` (+`cryptg`,
+`FastTelethonhelper`). `download_media_fast()` dùng
`FastTelethonhelper.download_file()` — tải file bằng NHIỀU kết nối DC
song song (nhanh hơn hẳn `client.download_media()` mặc định với file
lớn), fallback về `download_media()` mặc định nếu lỗi bất kỳ lý do gì
(không được phép làm crash luồng phát nhạc).

⚠️ Lưu ý: bản đầu tiên của `fast_telethon.py` (khi AI mới kiểm tra) thực
ra CHỈ gọi `client.download_media()` như cũ dù có tên/docstring là
"FastTelethon" — không có tải đa luồng thật. Bro đã tự sửa lại đúng bằng
`download_file()` thật ở các commit `021eb1e`→`4ae2bc3`. Tốc độ tải nhanh
hơn trước đó (nếu có) chỉ đến từ `cryptg` (Telethon tự dùng để tăng tốc
mã hoá/giải mã MTProto) — đã verify qua tài liệu cộng đồng, KHÔNG phải từ
"đa luồng" chưa wire.

### 3. Fix khựng rồi tăng tốc như bắt kịp livestream khi phát nhạc nền
**Bug report (bro, 2026-09-09):** nhạc nền đang phát bị khựng, sau đó tốc
độ phát bị đẩy nhanh bất thường như kiểu "chạy bù cho kịp" giống hiện
tượng đồng bộ livestream.

**Nguyên nhân (suy luận từ đọc code + xác nhận Railway đang chạy plan
Free/Hobby CPU thấp/shared — CHƯA có log CPU/audio Railway thật lúc xảy
ra khựng để verify 100%):** `prefetch_next()` chạy `asyncio.Task` NGẦM
trong lúc track hiện tại đang phát real-time, và task đó làm CẢ 2 việc
nặng CÙNG LÚC: (a) tải đa kết nối song song (FastTelethon, tốn
network+CPU cho crypto dù có cryptg), (b) convert bằng `ffmpeg`
(`convert_file_to_wav48k()`, CPU-bound). Trên container CPU thấp, 2 việc
này tranh CPU với tiến trình đang đẩy audio real-time vào voice chat →
rớt frame → cơ chế đồng bộ của tgcalls tự đẩy nhanh lại để bắt kịp mốc
thời gian → đúng triệu chứng "khựng rồi tăng tốc".

**Fix (theo lựa chọn bro xác nhận — giữ FastTelethon, hoãn convert):**
tách `prefetch_next()` thành 2 giai đoạn:
- Trong lúc track hiện tại đang phát: CHỈ tải raw bằng FastTelethon
  (`_prefetch_telegram_raw()`), KHÔNG convert.
- Khi `pick_random()` cần bài tiếp theo (lúc track trước đã phát xong,
  không còn tranh CPU với audio real-time nữa): mới chạy `ffmpeg` convert
  (`_finish_convert()`).
- Nếu bài đã có sẵn trong cache (`tg_{id}_converted.wav` — trường hợp
  thường gặp nhất vì playlist quay vòng round-robin, chỉ lần đầu mỗi bài
  mới cần tải+convert) → dùng luôn, không tốn gì thêm, hành vi y hệt bản
  trước.

File thay đổi: `core/background_music.py` (thêm `_finish_convert()`,
`_prefetch_telegram_raw()`, sửa `prefetch_next()`/`pick_random()`, thêm
field `_prefetch_message_id`).

🔴 **CHƯA verify bằng log/nghe thật trên Railway** — sandbox không có
network/không deploy được. Đây là fix dựa trên suy luận kỹ thuật có căn
cứ (đúng cơ chế tgcalls catch-up + đúng thời điểm bug xuất hiện trùng lúc
áp FastTelethon thật), không phải đoán mò, nhưng cần bro nghe thử lại sau
khi deploy để xác nhận hết hẳn hay chỉ đỡ hơn. Nếu vẫn còn, khả năng cần
thêm bước giới hạn số kết nối song song của FastTelethon hoặc cân nhắc
nâng cấp Railway plan (giới hạn hạ tầng, không fix được thuần code).

---

## [0.5.7] — 2026-09-09 — Thử nghiệm bù treble cho nhạc nền khi giảm volume

### Bug (report từ bro: sau fix [0.5.6], volume giảm đúng nhưng tiếng "bí", mất nhiều treble)

### Đã điều tra bằng đo đạc thật (không đoán, có phản biện qua lại với 1 AI khác)
Dựng thí nghiệm đo năng lượng dải >8kHz (`ffmpeg highpass=f=8000 + volumedetect`)
qua từng bước pipeline, dùng tín hiệu test có nội dung treble rõ (12kHz) trên
nguồn 44.1kHz (bắt buộc phải resample thật):
- File gốc chưa qua gì: -30.5dB (>8kHz).
- Qua đúng pipeline hiện tại (`aresample=async=1`) nhưng KHÔNG áp volume:
  -30.6dB — gần như y hệt gốc → **bước resample của mình KHÔNG làm mất
  treble**, kể cả dùng resampler mặc định (không cần soxr — đã test thêm
  soxr, kết quả giống hệt, không cải thiện gì).
- Qua pipeline + `volume=0.3`: -41.0dB = đúng bằng gốc trừ
  `20×log10(0.3)≈-10.45dB` → filter `volume=` giảm treble ĐÚNG BẰNG lượng
  nó giảm toàn dải (tuyến tính hoàn toàn, đúng bản chất toán học của
  filter này), không giảm treble nhiều hơn mid/bass.

**Kết luận:** pipeline ffmpeg tự viết hoàn toàn "sạch", không phải nguồn
gây mất treble. Nghi vấn còn lại (không verify được trực tiếp — sandbox
không nghe được qua Telegram thật): AGC/noise-suppression phía
Telegram/tgcalls hiểu nhầm treble của tín hiệu đã giảm nhỏ là tiếng
hiss/noise nền rồi xén bớt. Đã tra `AudioDescription` struct của ntgcalls
(binding gốc pytgcalls dùng) — chỉ có `MediaSource/Input/SampleRate/
ChannelCount`, **không có field nào để tắt AGC/ANS** → không có cách tắt
qua code/API, chỉ có thể "đối phó" bằng cách bù trước.

### Đã sửa (1 file: `core/audio_convert.py`, hàm `convert_file_to_wav48k`)
- Khi `volume < 1.0`: thêm `highpass=f=60` (cắt siêu trầm, nhường
  headroom) + `treble=g=4:f=8000` (bù trước +4dB dải ≥8kHz) trước khi áp
  `volume=`. Giữ nguyên `aresample=async=1` sẵn có (không xoá — filter
  này chống giật/dồn tiếng khi buffer thiếu, không liên quan gì tới bug
  treble, xoá đi sẽ regress tính năng cũ).
- ⚠️ ĐÂY LÀ THỬ NGHIỆM (trial & error) đối phó thuật toán AGC/ANS phía
  Telegram — không có gì đảm bảo hết hẳn "bí", có thể cần chỉnh lại
  `g=`/`f=` sau khi bro nghe thật.

### Verify đã làm (ffmpeg thật trong sandbox, không đoán)
- Treble (>8kHz) sau khi thêm boost: -37.4dB (so với -41.0dB nếu chỉ
  `volume=0.3` thuần) — phục hồi được ~3.6dB, gần khớp +4dB yêu cầu.
- Test chống clipping/méo: chạy thêm 1 tín hiệu gần full-scale (mean
  -21.1dB, max -15.1dB) qua đúng chuỗi filter mới → output max -23.3dB,
  KHÔNG có clipping (`max_volume` vẫn cách xa 0dB).
- `python3 -m py_compile` cả 2 file — OK. Chạy trực tiếp hàm
  `convert_file_to_wav48k(volume=0.3)` qua code thật (không mock) — kết
  quả đo khớp chính xác thí nghiệm độc lập ở trên (-37.4dB).
- 🔴 CHƯA verify được bằng tai qua Telegram thật (giới hạn sandbox, không
  có voice chat thật để nghe) — cần bro xác nhận có bớt "bí" không, và
  báo lại nếu cần chỉnh `g=`/`f=`.

## [0.5.6] — 2026-09-09 — Fix: `BGMUSIC_VOLUME` chỉnh trên Railway không có tác dụng

### Bug (report từ bro: chỉnh `BGMUSIC_VOLUME=0.3` mà tiếng nhạc nền vẫn to y như cũ)
Có bro trao đổi trước với 1 phiên Claude khác (không phải phiên này) —
phiên đó claim đã đọc source thật `py-tgcalls==3.0.0rc3` và kết luận
`ffmpeg_parameters="-filter:a volume=..."` truyền cho `MediaStream` bị
dựng sai vị trí trong câu lệnh ffmpeg nội bộ của pytgcalls nên filter
`volume=` chưa từng thực sự có tác dụng.

**Claim đó KHÔNG được verify lại trong phiên này** — sandbox không có
network, không cài được `py-tgcalls==3.0.0rc3` để tự đọc source thật,
search web cũng không tìm thấy `ffmpeg_parameters` xuất hiện trong bất kỳ
doc/example chính thức nào của pytgcalls. Vì vậy fix dưới đây **cố tình
không phụ thuộc đúng/sai của claim đó** — bỏ hẳn cách nhờ pytgcalls tự áp
volume, chuyển sang tự làm bằng ffmpeg do mình kiểm soát hoàn toàn.

### Nguyên nhân (ở phần verify được, trong code của bro)
- KHÔNG phải do biến env `BGMUSIC_VOLUME` không được đọc — đã verify
  `config.py` → `voice_manager.play_file()` đọc đúng `config.BGMUSIC_VOLUME`,
  không bị override/shadow bởi chỗ nào khác trong `news_engine.py`.
- Nghi vấn nằm ở `voice_manager.py::play_file()`: volume được truyền qua
  `MediaStream(file_path, ffmpeg_parameters=f"-filter:a volume={volume}")`
  — cơ chế "nhờ" pytgcalls tự dựng lệnh ffmpeg nội bộ có áp filter này hay
  không là 1 hộp đen, không kiểm chứng được nếu không đọc source thật.

### Đã sửa (1 file: `core/voice_manager.py`)
- Bỏ hẳn `ffmpeg_parameters=f"-filter:a volume={volume}"` khi tạo
  `MediaStream`.
- Thêm hàm `_get_volume_adjusted_file()`: TỰ chạy ffmpeg subprocess (dùng
  lại đúng `convert_file_to_wav48k()` sẵn có ở `core/audio_convert.py`,
  hàm này ĐÃ verify chạy đúng ở v0.5.4) để bake `volume=` thẳng vào 1 file
  `.wav` cache riêng (`/tmp/bgmusic_cache/vol_<hash>.wav`), rồi phát file
  đã áp volume đó bằng `MediaStream(play_path)` — không còn phụ thuộc
  pytgcalls xử lý đúng tham số volume hay không.
- Cache theo (đường dẫn file gốc + giá trị volume): bài nhạc nào đã áp
  volume rồi thì các lượt phát lặp lại (round-robin) sau dùng thẳng cache,
  không chạy lại ffmpeg. Cache nằm trong `/tmp/bgmusic_cache` — thư mục
  này đã được `BackgroundMusicLibrary.clear_cache()` dọn sạch mỗi lần
  khởi động, nên đổi `BGMUSIC_VOLUME` trên Railway có hiệu lực từ lần
  **khởi động/deploy** tiếp theo (không cần đợi hết bài đang cache).
- `volume=1.0` (không giảm âm lượng): trả nguyên file gốc, không tốn
  ffmpeg vô ích.
- Nếu ffmpeg lỗi khi áp volume: fallback phát file gốc (100% âm lượng),
  ghi log warning, KHÔNG chặn luồng phát nhạc nền.

### Verify đã làm (ffmpeg thật trong sandbox, không đoán)
- Tạo file test 1000Hz 2s, đo `ffmpeg -af volumedetect`: gốc mean -24.1dB.
- Chạy qua đúng `convert_file_to_wav48k(..., volume=0.3)`: kết quả
  mean -34.5dB → giảm đúng 10.4dB, khớp chính xác công thức
  `20*log10(0.3) ≈ -10.46dB`.
- Verify cache hoạt động đúng: gọi lần 2 cùng (file, volume) → cache hit,
  không chạy lại ffmpeg. `volume=1.0` → trả đúng nguyên file gốc.
- `python3 -m py_compile core/voice_manager.py` — OK.
- 🔴 CHƯA deploy thử nghe thật trên Railway — cần bro xác nhận
  `BGMUSIC_VOLUME=0.3` (hoặc giá trị khác) nghe đúng nhỏ hơn sau khi lên
  bản này.

## [0.5.5] — 2026-09-09 — Fix: khựng + dồn tiếng khi tin mới ngắt ngang nhạc nền

### Bug (report từ bro: "khựng một cái, sau đó âm thanh dồn/cố chạy")
Xảy ra MỌI LẦN có tin mới về giữa lúc đang phát nhạc nền (không phải ngẫu
nhiên). Verify bằng log Railway thật bro gửi (không đoán):
```
09:48:26  +1 tin mới ... Tin mới về giữa lúc phát nhạc nền — ngắt nhạc, đọc tin ngay.
09:48:42  Đang phát (97920 bytes PCM)      <- tiếng bíp chuyển tiếp (~0.51s)
09:48:43  Hết bài — trigger callback ... on_stream_end bỏ qua (còn ignore=0)
09:48:44  Đang phát (3506216 bytes PCM)    <- tin thật bắt đầu đọc
```
Lặp lại y hệt pattern ở mốc 09:52:34→09:52:41 trong cùng log.

### Nguyên nhân
`NewsEngine._interrupt_music_and_speak()` gọi `await self.voice.stop(...)`
trước khi phát bíp — hàm `stop()` (`core/voice_manager.py`) gọi thẳng
`self._app.leave_call(channel_id)`, tức RỜI HẲN voice chat, rồi phải JOIN
LẠI 2 lần liên tiếp trong 1-2s (1 lần cho bíp, 1 lần cho tin) — khác hẳn
luồng tin→tin bình thường (qua `on_stream_end`) vốn KHÔNG rời call, chỉ
gọi `play()` đổi stream trực tiếp nên mượt. Rời+join lại call quá nhanh
gây renegotiate kết nối media giữa chừng → khựng (lúc rời) + dồn/cố chạy
(lúc join lại, client catch-up buffer).

### Đã sửa (1 file: `core/news_engine.py`, đúng 1 hàm `_interrupt_music_and_speak`)
- Bỏ hẳn dòng `await self.voice.stop(self.channel_id)`.
- `_play_transition_chime()` (gọi `play_pcm()`) giờ tự đổi stream trực
  tiếp trong cùng phiên đang join — không rời call ở bước chuyển
  nhạc→tin nữa, giống hệt cơ chế mượt sẵn có của luồng tin→tin.
- `voice.stop()` (leave_call) VẪN giữ nguyên cho `cmd_skip()`/`cmd_stop()`
  — 2 lệnh người dùng chủ động, rời call 1 lần chấp nhận được, KHÔNG đụng
  gì ở đó.
- Bookkeeping `_ignore_stream_ends` giữ nguyên logic cũ (vẫn `+= 1`, chỉ
  đổi comment) — verify từ log: chỉ có ĐÚNG 1 sự kiện `stream_end` xảy ra
  trong toàn bộ chuỗi cũ (từ tiếng bíp kết thúc tự nhiên), việc rời/join
  call không tự sinh thêm sự kiện `stream_end` nào, nên bỏ `stop()` không
  ảnh hưởng gì tới cơ chế ignore-counter này.

### Verify
- `py_compile`: PASS.
- Đối chiếu log Railway thật bro gửi để xác nhận đúng thời điểm/nguyên
  nhân trước khi sửa (không đoán mò).
- Diff: CHỈ `core/news_engine.py` bị đổi, đúng 1 hàm, không lan sang chỗ
  khác (`voice.stop()` ở `cmd_skip`/`cmd_stop` không đụng).
- 🔴 CHƯA verify lại bằng log/nghe thật sau khi deploy bản này — cần bro
  xác nhận hết hẳn hiện tượng khựng/dồn tiếng khi tin mới ngắt nhạc.

---

## [0.5.4] — 2026-09-09 — Fix: âm lượng nhạc nền bị giảm 2 lần + thêm biến env `BGMUSIC_VOLUME`

### Đồng bộ lại (retroactive) — bro tự sửa trước đó trong ngày, CHƯA ghi log
Trước khi Claude vào phiên này, bro đã tự chỉnh 3 việc trực tiếp trên
code, chưa ghi changelog (đã đối chiếu qua `git log` để lấy lại đúng nội
dung, không đoán):
- Đổi `background_music.py` sang phát **tuần tự (round-robin)** theo
  `_seq_index % pool_size` thay vì random như trước.
- Chỉnh hệ số giảm âm lượng nhạc nền từ 0.25 → 0.40 (tưởng là 40% âm
  lượng gốc — thực tế KHÔNG đúng, xem bug bên dưới).
- `BackgroundMusicLibrary.clear_cache()` — xoá cache nhạc nền cũ trong
  `/tmp/bgmusic_cache` mỗi lần app khởi động (KHÔNG phải Redis Cloud —
  đây là cache file tạm trên đĩa container, Redis chỉ giữ state
  queue/playback/mode).

### Bug phát hiện được (verify bằng ffmpeg thật, không đoán)
Âm lượng nhạc nền bị áp giảm **2 LẦN chồng nhau**:
1. `core/audio_convert.py::convert_file_to_wav48k()` bake `volume=0.40`
   thẳng vào file WAV lúc convert/cache.
2. `core/voice_manager.py::play_file()` áp thêm 1 lớp filter
   `volume=0.40` nữa lúc phát file đó ra kênh.

→ Âm lượng thực tế phát ra = 0.40 × 0.40 = **16% âm lượng gốc**, không
phải 40% như comment/log ghi. Verify bằng `ffmpeg -af volumedetect` với
file sine wave test: mean_volume tụt xuống **-40dB** (bug) thay vì đúng
**-32dB** (40% thật, tính theo công thức 20×log10(0.4) ≈ -7.96dB so với
gốc -24.1dB).

### Đã sửa (3 file: `config.py`, `core/audio_convert.py`, `core/voice_manager.py`)
- Thêm `config.BGMUSIC_VOLUME` — đọc từ biến env `BGMUSIC_VOLUME` (Railway
  → Settings → Variables), mặc định `0.40`, tự clamp về khoảng 0.0–1.0
  nếu set giá trị sai.
- `convert_file_to_wav48k()`: bỏ hẳn việc bake volume lúc convert (default
  đổi thành `1.0` = giữ nguyên âm lượng gốc trong file cache).
- `play_file()`: đây là **NƠI DUY NHẤT** áp giảm âm lượng, mặc định lấy
  từ `config.BGMUSIC_VOLUME` thay vì hardcode `0.40`.
- Lý do áp ở bước phát thay vì bước convert: file convert được cache lại
  trên đĩa, nếu bake volume vào cache thì đổi biến env xong mà cache cũ
  chưa bị xoá sẽ không có tác dụng ngay. Áp ở bước phát thì đổi biến env
  trên Railway có hiệu lực NGAY từ lần phát tiếp theo, không phụ thuộc
  cache.

### Verify
- `py_compile` toàn bộ project: PASS.
- Test thật bằng `ffmpeg -af volumedetect` với file sine wave 1s:
  - Sau convert (fix mới): mean_volume giữ nguyên -24.1dB (KHÔNG bị giảm,
    đúng kỳ vọng volume=1.0).
  - Áp filter volume=0.40 1 lần (fix mới, mô phỏng `play_file`):
    -32.0dB — đúng khớp tính toán lý thuyết cho mức 40%.
  - So sánh: áp volume=0.40 2 lần (hành vi bug cũ): -40.0dB — xác nhận
    đúng bug đã tìm ra.
- Đọc env var qua code thật: set `BGMUSIC_VOLUME=0.7` → đọc đúng 0.7; để
  trống → mặc định 0.40; set `5` (ngoài khoảng) → tự clamp về 1.0.
- Diff so với bản trước khi vào phiên: CHỈ 3 file code + `.env.example`
  (thêm doc biến mới) bị đổi, không đụng gì khác ngoài scope.
- 🔴 CHƯA deploy thử nghe thật trên Railway — cần bro set
  `BGMUSIC_VOLUME` (hoặc để mặc định 0.40) rồi xác nhận nghe vừa tai,
  không còn quá nhỏ như trước.

---

## [0.5.3] — 2026-09-09 — Fix: nhạc nền Telegram nhảy bài sớm + tốc độ phát không ổn định

### Bug (report từ bro + verify bằng log Railway thật)
Nhạc nền phát tuần tự (bản 0.5.2) bị: 1 bài chỉ phát 1 đoạn ngắn rồi tự
nhảy sang bài kế, tiếng bị dồn/nén, tốc độ phát không ổn định (có đoạn
chạy rất nhanh). Log Railway xác nhận rõ: lỗi CHỈ xảy ra với nguồn
Telegram (`tg_*.mp3/.m4a`) — có lúc `voice_manager` bắn "Hết bài — trigger
callback chuyển bài kế." 2 LẦN liền trong đúng 1 giây, có đoạn 4 bài
Telegram bị đổi liên tiếp trong vòng 10 giây. Nguồn URL (`url_*.mp3`)
trong CÙNG log phát hoàn toàn bình thường, đúng độ dài thật, không lỗi.

### Nguyên nhân
File Telegram trả về giữ nguyên định dạng gốc (mp3/m4a) do Telegram tự
encode lại — nhiều khả năng thiếu/lệch metadata `duration` trong
container. pytgcalls (`ffmpeg.py::check_stream()`) khi ffprobe không thấy
field `duration` sẽ coi file là LIVE STREAM thay vì file có độ dài cố
định → lớp native (ntgcalls) tính nhịp đọc/mốc kết thúc sai.

### Đã code (1 file: `core/background_music.py`)
- `_download_telegram_message()`: sau khi tải file gốc, CONVERT NGAY bằng
  ffmpeg sang `.wav` chuẩn 48kHz/stereo (`PYTGCALLS_RATE/CHANNELS`) —
  ffmpeg tự mux RIFF header với duration ĐÚNG 100% (đếm byte thật lúc ghi
  xong), pytgcalls không còn hiểu nhầm live-stream nữa. Test thật bằng
  ffmpeg + ffprobe xác nhận: file .wav sau convert luôn có `duration`
  chính xác, `codec_name=pcm_s16le`, `sample_rate=48000`, `channels=2`.
  File gốc bị xoá ngay sau khi convert xong (chỉ giữ đúng 1 bản .wav).
  Nếu ffmpeg convert lỗi (hiếm) → fallback phát file gốc, không chặn hẳn
  bài đó, chỉ log warning.
- Dọn cache theo yêu cầu bro: KHÔNG cache dài hạn file `.wav` nguồn
  Telegram như nguồn URL (vì .wav nặng hơn nhiều so với mp3/m4a gốc) —
  `pick_random()` tự xoá file `.wav` của LƯỢT TRƯỚC (coi như đã phát
  xong, dù hết tự nhiên hay bị tin mới ngắt giữa chừng) ngay khi được gọi
  xin bài kế tiếp. Đánh đổi: mỗi lần bài đó quay lại vòng round-robin
  phải tải + convert lại từ đầu — chấp nhận được vì nhạc nền phát ngầm,
  không cần tức thời. Nguồn URL (`self._url_tracks`) KHÔNG bị đụng gì,
  vẫn cache vĩnh viễn dùng lại mãi như cũ.
- Đã test thật: convert file mp3 mẫu → .wav (verify bằng ffprobe), luồng
  download→convert→dọn cache lượt trước (mock Telethon client, xác nhận
  cache dir luôn chỉ còn đúng 1 file tại mọi thời điểm), nguồn URL không
  bị đụng, và trường hợp file hỏng convert lỗi → fallback đúng.

---

## [0.5.1] — 2026-09-09 — Fix: tiếng bíp xong vẫn im lặng lâu mới đọc (không "real-time")

### Bug (report từ bro, verify được qua code)
Ở cả 2 chỗ chuyển tiếp nhạc nền → đọc tin (tin mới về giữa lúc đang phát
nhạc, và nhạc nền tự hết), code cũ phát tiếng bíp NGAY rồi mới bắt đầu chạy
TTS phía sau (`_interrupt_music_and_speak()`) hoặc chạy TTS song song
nhưng không đồng bộ thời điểm phát (`_on_stream_end_locked()` nhánh
`was_music`). Hệ quả: sau tiếng bíp là khoảng lặng dài NGẮN/DÀI tùy thời
gian TTS chạy xong (không cố định, không đoán trước được) — nghe không
liền mạch, mất cảm giác real-time.

### Yêu cầu bro (2026-09-09)
Không bíp ngay khi có tin — xử lý TTS ngầm trước; chỉ khi audio đã sẵn
sàng mới bíp; bíp xong chờ đúng ~5 giây (cố định) rồi đọc ngay.

### Đã code (1 file: `core/news_engine.py`)
- Thêm hằng số `_CHIME_TO_READ_DELAY_S = 5.0` — khoảng chờ CỐ ĐỊNH sau khi
  bíp phát xong, trước khi đọc.
- Tách logic "chuẩn bị audio" (TTS đoạn đầu + convert 48kHz, KHÔNG phát)
  ra hàm dùng chung mới `_prepare_item_audio()` — trước đây nằm nguyên
  trong `_speak_item()`. `_speak_item()` giờ chỉ còn gọi hàm này rồi phát,
  hành vi bên ngoài giữ nguyên y hệt cũ (đã diff xác nhận không đổi logic
  khi không có nhạc nền).
- `_interrupt_music_and_speak()` (tin mới về giữa lúc đang phát nhạc): đảo
  thứ tự — pop tin + `_prepare_item_audio()` chạy NGẦM trong lúc nhạc nền
  VẪN ĐANG PHÁT (không cắt nhạc, không bíp). Chỉ khi audio sẵn sàng mới:
  dừng nhạc → bíp → `asyncio.sleep(_CHIME_TO_READ_DELAY_S)` → phát tin.
- `_on_stream_end_locked()` nhánh `was_music` (nhạc nền tự hết, còn tin
  trong hàng đợi): bỏ cơ chế chạy `play_next_sequential()` song song với
  chime bằng `asyncio.create_task` (không đồng bộ thời điểm) — thay bằng
  cùng thứ tự: chuẩn bị audio trước → bíp → chờ cố định → phát. Đơn giản
  hoá, bỏ hẳn race giữa `speak_task` và chime.
- Tin rỗng/lỗi TTS trong lúc chuẩn bị: bỏ qua, thử tin kế tiếp qua
  `play_next_sequential()` bình thường — KHÔNG bíp cho trường hợp lỗi này
  (giữ đúng tinh thần bíp chỉ báo hiệu khi THẬT SỰ sắp đọc).

### Verify trước khi xuất
- `python3 -m ast` parse OK, không lỗi cú pháp.
- Diff phạm vi: CHỈ `core/news_engine.py` thay đổi, không đụng file khác.
- Đã soát lại toàn bộ 3 điểm gọi cũ (`_speak_item`, `_interrupt_music_and_speak`,
  nhánh `was_music`) để đảm bảo state (`now_playing`, `_chunk_queue`,
  `_ignore_stream_ends`, `_playing_chime`) được set/dọn đúng như logic cũ,
  chỉ đổi THỨ TỰ chime vs TTS.
- CHƯA deploy thử nghe thật — cần bro xác nhận cảm giác "liền mạch" sau
  khi deploy, và tinh chỉnh lại `_CHIME_TO_READ_DELAY_S` (hiện 5s) nếu
  thấy dài/ngắn quá.

---

## [0.5.0] — 2026-09-08/09 — Đồng bộ lại các thay đổi CHƯA từng ghi doc (Live API TTS, nhạc nền, fix InputPeer, graceful shutdown...)

### Bối cảnh
Giữa v0.4.0 (08/09) và bản zip bro gửi hôm nay có **15 commit** không được
ghi vào CHANGELOG/PROJECT_STATE/ROADMAP (đổi hơn 1000 dòng code, nhiều
file). Mục này ghi lại RETROACTIVE toàn bộ để tài liệu khớp code thật —
không phải code mới làm hôm nay, chỉ là chép lại đúng những gì đã có sẵn
trong bản zip bro gửi.

### Đã đổi (theo file, tổng hợp từ git log + diff thật)
- **`core/tts.py` — thêm nhánh Gemini Live API cho TTS streaming**
  (`synthesize_chunk_live()`, model `gemini-3.1-flash-live-preview`, cấu
  hình qua `TTS_LIVE_MODEL` trong `config.py`), chạy SONG SONG với REST
  `generateContent` cũ (`synthesize_chunk()`) — REST thử trước, Live là
  fallback khi REST lỗi/timeout (xem `_synth_and_convert()` trong
  `news_engine.py`). Lý do: REST rate-limit thấp (~3 req/phút) gây delay
  cộng dồn cho bài dài nhiều đoạn (~30s). Model Live ép đọc nguyên văn qua
  system instruction (không tóm tắt/hỏi lại — đặc thù model hội thoại).
- **`core/background_music.py` (mới) + `core/sound_effects.py` (mở
  rộng)** — tính năng nhạc nền/quảng cáo phát khi hàng đợi rỗng, nguồn từ
  `BGMUSIC_URLS` (link tải 1 lần, cache `/tmp`) hoặc
  `BGMUSIC_TELEGRAM_CHANNEL` (kênh Telegram riêng Zosh tự up, bot quét +
  tải khi cần) — KHÔNG đóng gói file nhạc kèm project (né giới hạn dung
  lượng build image Railway). Tự ngắt ngay khi có tin mới. Tiếng "ping-pong"
  chuyển tiếp (`generate_news_stinger_pcm()`, sinh bằng sóng sine thuần
  Python, không cần file audio ngoài) phát ĐÚNG lúc chuyển nhạc→tin.
- **`core/voice_manager.py` — fix gốc lỗi `'int' object has no attribute
  'chat_id'`** (bug lặp lại nhiều lần từ trước, chưa rõ nguyên nhân): xác
  định `join_as` trong `GroupCallConfig` phải là `InputPeer` thật (qua
  `_resolve_join_as()` → `client.get_input_entity()`), không phải raw int
  như code cũ — áp dụng cho cả `play_pcm()` và `play_file()` (mới, dùng
  cho phát file nhạc nền không qua `audio_convert.py`).
- **`main.py` — graceful shutdown + né `AuthKeyDuplicatedError`**: bắt
  `SIGTERM`/`SIGINT`, disconnect sạch client trước khi thoát; thêm
  `STARTUP_DELAY_SECONDS` (mặc định 8s) chờ trước khi connect — tránh 2
  container (cũ/mới) cùng dùng 1 session lúc Railway deploy chồng; bắt
  riêng `AuthKeyDuplicatedError` (session bị Telegram huỷ vĩnh viễn) —
  KHÔNG retry, log rõ hướng dẫn generate session mới.
- **`core/news_engine.py` — gộp tin khi hàng đợi dồn** thay vì bỏ bớt tin
  cũ (`_pop_coalesced_from_queue()`), và bỏ đọc tag phiên bản dịch (vd
  `GM3.1:`) + đọc nguyên văn link (thay bằng "Xem link ở bản tin").
- **`requirements.txt`**: nâng `py-tgcalls` → `3.0.0rc3` / `ntgcalls` →
  `3.0.0rc2` (bản REST cũ dính lại lỗi `TypeError`/`AttributeError` nội bộ
  `BridgedClient`); thêm `google-genai==2.8.0` (SDK cho Live API TTS).
- **`nixpacks.toml`** — 1 dòng (`nixPkgs`), sửa qua lại vài lần (xem ghi
  chú authorship bên dưới) — bản hiện tại: `["...", "ffmpeg"]` để nối
  thêm package mặc định thay vì ghi đè mất.

### Ghi chú quan trọng (theo bro xác nhận 2026-09-09)
- Sửa `nixpacks.toml` KHÔNG phải do phiên làm việc "sáng nay" — bản gốc
  do Grok AI sửa, 1 phiên Claude khác sửa đè lên và gây lỗi, nên đã revert
  lại đúng bản Grok AI (chính là bản trong zip bro gửi hiện tại). Đã
  deploy lại, chạy bình thường — nhưng CHƯA chắc chắn ổn định dài hạn
  (nixpacks tự động resolve version gói theo thời điểm build, có thể đổi
  hành vi không báo trước). Bro sẽ tự theo dõi thêm, báo lại nếu phát sinh
  lỗi mới — KHÔNG cần hành động gì thêm lúc này.
- Fix InputPeer (`chat_id` bug) và graceful shutdown/`AuthKeyDuplicatedError`
  — bro xác nhận ĐÃ verify ổn (log Railway thật), không còn vướng.

---

## [0.4.0] — 2026-09-08 — Tính năng mới: chọn giọng đọc / accent / tốc độ

### Yêu cầu
Bro yêu cầu thêm menu cho phép chọn giọng đọc, accent, tốc độ đọc — gửi
kèm 2 project tham khảo (`AI_voice_chat_system`, `ai_dub`/VDDubb) đã có
sẵn tính năng tương tự để tham khảo kỹ thuật.

### Phân tích trước khi code (đã verify qua docs chính thức + 2 project
tham khảo, KHÔNG đoán mò)
- **Giọng đọc**: Gemini TTS hỗ trợ 30 giọng dựng sẵn (`voiceConfig.
  prebuiltVoiceConfig.voiceName`) — `core/tts.py` đã hỗ trợ sẵn tham số
  `voice` theo từng lần gọi từ trước, chỉ thiếu UI.
- **Accent**: verify qua `ai.google.dev/gemini-api/docs/speech-generation`
  — TTS 1 chiều hỗ trợ điều khiển accent/tone/pace bằng style instruction
  ngôn ngữ tự nhiên chèn ĐẦU prompt (vd `"Say cheerfully: ..."`),
  **KHÔNG bị đọc thành tiếng** (model hiểu là instruction, khớp đúng kỹ
  thuật cả 2 project tham khảo đang dùng cho accent Bắc/Nam).
- **Tốc độ**: cả 2 project tham khảo đều xử lý bằng `ffmpeg atempo`
  filter SAU khi có PCM (post-process), KHÔNG dùng instruction bằng lời
  (kém ổn định hơn) — áp dụng đúng kỹ thuật này, gộp chung vào lệnh
  ffmpeg resample đã có sẵn trong `core/audio_convert.py` (đỡ tốn thêm 1
  lần gọi subprocess riêng).

Đã hỏi xác nhận thiết kế trước khi code — chốt: setting theo TỪNG KÊNH
(không phải toàn bot), 3 chế độ giọng đọc:
- **Auto**: mỗi tin chọn NGẪU NHIÊN 1 trong 30 giọng, không cố định
  accent — mặc định cho kênh mới, đỡ nhàm chán mà không cần cấu hình gì.
- **Single**: chọn cố định đúng 1 giọng + 1 accent, dùng xuyên suốt.
- **Dual**: chọn 2 giọng (kèm accent riêng từng giọng) — mỗi tin chọn
  NGẪU NHIÊN giữa 2 giọng này (không luân phiên theo thứ tự cố định, đã
  chốt với admin) — đỡ nhàm chán mà vẫn giữ được nhận diện quen thuộc
  hơn Auto (chỉ 2 lựa chọn thay vì 30).

Quyết định giọng/accent CHỈ 1 LẦN cho mỗi tin (kể cả tin dài phải chia
nhiều đoạn TTS) để giữ nhất quán trong cùng 1 tin — không đổi giọng giữa
chừng 1 bài.

### Đã code (5 file)
- `config.py`: `VALID_VOICES` (30 giọng), `VALID_ACCENTS` (Bắc/Nam),
  `TTS_SPEED_MIN/MAX/DEFAULT/PRESETS`.
- `core/state_store.py`: `get_voice_config()`/`set_voice_config()` —
  lưu `{mode, single, dual_a, dual_b, speed}` theo từng kênh (Redis).
- `core/tts.py`: `_apply_accent()` + tham số `accent` mới trong
  `synthesize()` — chèn style instruction vào ĐẦU MỖI chunk (mỗi lần gọi
  `generateContent` độc lập, không có context giữa các đoạn, phải lặp
  lại instruction ở từng đoạn để giữ accent nhất quán cho bài dài).
- `core/audio_convert.py`: tham số `speed` mới trong `pcm_to_pytgcalls()`
  — áp `atempo` filter (tự clamp 0.5–2.0) gộp chung lệnh ffmpeg resample.
- `core/news_engine.py`: `_pick_voice_accent(cfg)` (static method) — logic
  chọn giọng theo 3 chế độ; `_speak_item()` gọi hàm này + đọc `speed` từ
  voice_config, truyền xuống `synthesize()`/`pcm_to_pytgcalls()`.
- `core/telethon_bot.py`: nút "🎙️ Giọng đọc" mới trong menu chính, dẫn
  tới submenu đầy đủ — chọn mode → danh sách 30 giọng (phân trang 10/
  trang) → chọn accent (Bắc/Nam/Không chọn) → (nếu Dual: lặp lại cho
  giọng B) → chọn tốc độ đọc (preset 0.75x–2.0x).

### Chưa verify được
Chưa deploy thử thật để nghe kết quả thực tế (đặc biệt: accent instruction
có thực sự tạo ra khác biệt rõ rệt trong giọng đọc tiếng Việt hay không —
đây là hành vi model, không đảm bảo 100% từ phía code; atempo ở tốc độ xa
1.0x có thể ảnh hưởng nhẹ chất lượng âm thanh, cần nghe thử để đánh giá).
Đề nghị bro deploy, thử cả 3 chế độ + vài mức tốc độ, báo lại cảm nhận
thực tế.

---

## [0.3.14] — 2026-09-08 — Fix crash khi Telegram sự cố phía server

### Bối cảnh
Telegram gặp sự cố toàn cầu sáng 8/9/2026 (verify qua tin tức thật —
Singapore, Indonesia... nhiều nguồn báo cùng lúc, đúng khung giờ log).
Bro gửi log lỗi kèm hướng khắc phục tham khảo (không khớp hoàn toàn cấu
trúc code thật) — tự viết lại theo đúng code hiện có.

### Bug (log thật)
```
RpcCallFailError: Telegram is having internal issues, please try again
later. (caused by GetStateRequest)
... (lặp lại 6 lần liên tiếp, cách nhau ~2s — Telethon tự retry nội bộ)
ValueError: Request was unsuccessful 6 time(s)
  File "main.py", line 69, in async_main
    await bot_client.start(bot_token=config.BOT_TOKEN)
```
`bot_client.start()` chỉ bắt `FloodWaitError`, KHÔNG bắt `RpcCallFailError`
/`ValueError` — nên khi Telegram lỗi phía server, sau khi Telethon tự thử
nội bộ 6 lần đều fail, `ValueError` propagate lên KHÔNG được bắt → crash
toàn app → Railway restart ngay → lặp lại chu kỳ ~17s/lần liên tục hàng
chục phút (đúng thời lượng sự cố Telegram thật).

### Đã sửa (`main.py`, đúng 1 file)
Thêm `_login_with_retry()`: bắt cả `FloodWaitError` (chờ đúng
`e.seconds`) lẫn `(RpcCallFailError, ValueError, ConnectionError,
OSError)` (lỗi tạm thời phía server — backoff tăng dần 5s→60s, retry
**vô hạn**, không giới hạn số lần). Áp dụng cho CẢ 2 lần login (userbot
`client.start()` VÀ bot điều khiển `bot_client.start()`) — trước đó
userbot hoàn toàn không có bảo vệ gì.

Chủ động KHÔNG giới hạn số lần retry (khác với đoạn code tham khảo bro
gửi, dùng `max_retries=5` rồi bỏ cuộc) — sự cố toàn cục phía Telegram có
thể kéo dài rất lâu, giới hạn cứng sẽ chỉ trì hoãn crash-loop chứ không
giải quyết tận gốc.

### Chưa verify được
Chưa deploy thử thật để xác nhận hết crash khi Telegram còn đang sự cố
(sự cố tại thời điểm viết vẫn chưa rõ đã hết hẳn chưa). Đề nghị bro
deploy và theo dõi — nếu Telegram vẫn lỗi, app giờ phải chỉ log cảnh báo
lặp lại + tự retry, KHÔNG crash/restart liên tục nữa.

---

## [0.3.13] — 2026-09-07 — Fix: "Phát trực tiếp" không kích hoạt ngay lúc deploy

### Yêu cầu
Bro báo mới deploy lên, "Phát trực tiếp" (live voice chat) không kích
hoạt ngay — phải đợi có bản tin mới mới thấy bật.

### Nguyên nhân
`VoiceManager` chỉ JOIN voice chat bên trong `play_pcm()` — tức là chỉ
join khi có content THẬT để phát. `restore_from_state()`
(`core/channel_manager.py`) sau restart: nếu `playback == "playing"`
nhưng **hàng đợi đang rỗng** lúc đó, `play_next_sequential()` không có
gì để phát nên không gọi `play_pcm()`, nên không join — "Phát trực tiếp"
chỉ bật lên khi có tin MỚI tới kích hoạt lần đầu, có thể rất lâu sau khi
deploy, dù kênh thực chất đang ở trạng thái "đang on air"
(`playback=playing`, chỉ là tạm hết hàng đợi).

### Đã sửa
- `core/voice_manager.py`: thêm `join_silent(channel_id, seconds=3.0)` —
  chủ động join voice chat ngay bằng 1 đoạn PCM im lặng ngắn (không cần
  content thật). Tái dùng `play_pcm()` sẵn có (không phải request riêng).
- `core/channel_manager.py`, `restore_from_state()`: nếu
  `playback == "playing"` mà `play_next_sequential()` trả về `False`
  (hàng đợi rỗng lúc restart), gọi `join_silent()` ngay để "Phát trực
  tiếp" bật ngay lập tức thay vì chờ tin mới.

### Chưa verify được
Chưa deploy thử thật để xác nhận "Phát trực tiếp" bật ngay đúng như mong
đợi (chỉ verify qua đọc code + `py_compile`). Đề nghị bro deploy lúc
hàng đợi đang rỗng (hoặc detach hết tin cũ trước), xem có bật ngay không
cần đợi tin mới.

---

## [0.3.12] — 2026-09-07 — Fix: panel `/menu` mới mở không hiện "Đang đọc"

### Bug
Ảnh chụp bro gửi cho thấy panel `/menu` hiện "Đang đọc" là tin cũ hơn tin
thực tế đang phát.

### Nguyên nhân
`_cmd_menu` (`core/telethon_bot.py`) gửi text TĨNH
`"🎙 Bảng điều khiển — kênh {channel_id}"`, không gọi `cmd_status()` —
nên panel vừa mở **không có dòng "Đang đọc" ngay**, phải chờ tới lúc
track KẾ TIẾP bắt đầu (`_speak_item()` gọi `_refresh_panel`, thêm ở
[0.3.11]) mới có. Nếu admin mở `/menu` giữa lúc 1 track đang phát dở
(không phải lúc track vừa bắt đầu), panel mới mở sẽ thiếu thông tin
"Đang đọc" cho tới track sau — dễ nhầm thành "tin cũ không cập nhật".

### Đã sửa (`core/telethon_bot.py`, đúng 1 hàm `_cmd_menu`)
Dùng `cmd_status()` (đã có sẵn dòng "Đang đọc") thay cho text tĩnh, hiển
thị đúng trạng thái THẬT ngay khi mở panel.

### Chưa verify được
⚠️ Log + ảnh chụp bro gửi cho bug gốc [0.3.11] có dấu hiệu KHÔNG khớp
hoàn toàn với code trong `ReadAloud.zip` bro đã gửi (panel trong ảnh có
"Đang đọc" ngay từ 1 `/menu` mới mở — điều mà bản code trước khi sửa
lỗi này không thể làm được) — nghi ngờ bản đang chạy thật trên Railway
khác với bản zip bro gửi cho tao. Đã hỏi bro xác nhận lại, CHƯA có câu
trả lời. Đề nghị xác nhận version đang chạy thật trước khi tiếp tục fix
thêm, tránh sửa nhầm trên nền sai.

---

## [0.3.11] — 2026-09-07 — Fix: im lặng khi hết hàng đợi + menu hiện tin cũ

### Bối cảnh
Bro gửi project cập nhật (`ReadAloud.zip`, đã lên tới [0.3.10] — có
`.git`, coi đây là bản gốc mới nhất để làm tiếp) kèm log thật + ảnh chụp
báo 2 hiện tượng.

### Bug 1 — Có tin mới tới mà không tự đọc, phải vào bấm Resume tay
**Log thật:** hết hàng đợi lúc `06:58:17` ("Hết hàng đợi — chờ bài
mới"), 5 tin mới đến liên tục từ `07:00:47` → `07:08:03` không được đọc,
đến `07:09:31` mới có tiếng trở lại (trùng thời điểm bro chắc đã thao
tác menu).

**Nguyên nhân:** `play_next_sequential()` (`core/news_engine.py`) khi
hết hàng đợi tự ý `set_playback("idle")`. `handle_new_message()` (xử lý
tin nhắn mới) chỉ tự đọc tiếp khi `playback == "playing"` — nên ngay khi
hết hàng đợi, điều kiện này bị phá, tin mới tới sau đó không đủ điều
kiện tự trigger đọc nữa. Trái với chính thông báo code đưa ra ngay dòng
dưới ("sẽ tự đọc khi có tin mới").

**Đã sửa:** bỏ dòng `set_playback("idle")` khi hết hàng đợi — chỉ xoá
`now_playing`, GIỮ NGUYÊN `playback` (vẫn "playing" nếu đang ở chế độ
đọc). `cmd_stop()` (bấm Stop tay) vẫn set "idle" riêng, không đổi hành
vi này.

### Bug 2 — Menu hiện "Đang đọc" là tin cũ, không cập nhật theo tin thật
**Ảnh chụp:** panel `/menu` vẫn hiện tin từ lâu dù AI đã tự động đọc qua
nhiều tin khác sau đó (không ai bấm nút gì trong lúc đó).

**Nguyên nhân:** cơ chế cập nhật lại panel (`_refresh_menu_after`, thêm
ở [0.3.10]) chỉ được gọi SAU khi có thao tác bấm nút (`play`/`resume`/
`skip`/`pick`). Khi bot tự chuyển bài qua `on_stream_end` (hoàn toàn tự
động, không qua nút bấm nào), không có bước nào đẩy cập nhật vào đúng
message panel đang mở.

**Đã sửa (4 file, đúng scope cho tính năng auto-refresh):**
- `core/state_store.py`: thêm `get_panel()`/`set_panel(chat_id,
  message_id)` — lưu vị trí message panel `/menu` đang mở gần nhất.
- `core/news_engine.py`: `NewsEngine` nhận thêm `panel_refresh_cb`
  (optional). Gọi callback này ngay trong `_speak_item()` mỗi khi 1 tin
  BẮT ĐẦU phát (bao phủ CẢ đường tự động lẫn thủ công, vì mọi lượt phát
  đều đi qua hàm này) và khi hết hàng đợi.
- `core/channel_manager.py`: `ChannelManager` giữ 1
  `panel_refresh_cb` dùng chung, truyền vào mỗi `NewsEngine` lúc tạo
  (`set_panel_refresh_cb()`, gọi trước mọi lần tạo engine).
- `core/telethon_bot.py`: định nghĩa callback thật (dùng
  `bot_client.edit_message()` + `_menu_buttons()`, chỉ có sẵn ở file
  này), gắn vào `channels` ngay đầu `register_handlers()`. `_cmd_menu`
  lưu lại `(chat_id, message_id)` của panel vừa mở qua `set_panel()`.

### Chưa verify được
Chưa deploy thử thật để xác nhận cả 2 hành vi đúng như mong đợi trên
Railway + Telegram thật (chỉ verify được qua đọc code + đối chiếu chặt
với log/ảnh chụp bro gửi + `py_compile`). Đề nghị bro deploy, để bot tự
đọc qua vài tin KHÔNG bấm nút gì, kiểm tra panel có tự cập nhật đúng tin
đang đọc không; và thử để hàng đợi trống một lúc rồi gửi tin mới vào
kênh, xem có tự đọc ngay không cần bấm Resume.

---

## [0.3.10] — 2026-09-07 — Fix `QueryIdInvalidError`: callback "pick" block quá lâu, không nghe được audio

### Bug (log thật)
```
telethon.errors.rpcerrorlist.QueryIdInvalidError: The query ID is invalid
(caused by SetBotCallbackAnswerRequest)
File "core/telethon_bot.py", line 220, in _cmd_callback
    await event.answer()
```
Từ lúc bấm chọn bài đến lúc TTS xong mất **~2 phút** (bài dài 2 đoạn,
5.3MB + 1.3MB PCM). `_cmd_callback` (nhánh `pick`) await
`engine.play_selected()` chạy hết TTS + convert + bắt đầu play **rồi
mới** gọi `event.answer()` — quá hạn callback query bên Telegram, bị từ
chối → unhandled exception → không nghe được gì (đã đúng như phân tích
giả thuyết trước đó, giờ có log xác nhận).

### Đã sửa (`core/telethon_bot.py`)
- `action == "pick"`: `event.answer()` + `event.edit()` (chuyển menu
  sang "🎧 Đang đọc tin đã chọn...") chạy **NGAY LẬP TỨC**.
- `engine.play_selected()` chạy trong `asyncio.create_task()` (không
  block callback nữa) — lỗi bên trong (nếu có) vẫn được `_speak_item`
  log + báo qua DM như cũ (`notify_cb`), thêm wrapper
  `_run_pick_background()` chặn exception để tránh cảnh báo thừa
  "Task exception was never retrieved".
- Thêm bước kiểm tra guid còn tồn tại trong hàng đợi TRƯỚC khi tách
  task (dùng `queue_peek_all`, không pop) để vẫn báo được ngay
  "Không tìm thấy tin" nếu bài đã bị đọc/xoá — không phải đợi task chạy
  xong mới biết.

### Chưa verify được
Không có Railway/Telegram thật trong sandbox. Cần deploy + bấm chọn 1
bài dài (test đúng trường hợp TTS lâu) để xác nhận: (1) menu chuyển
trạng thái ngay khi bấm, không còn đứng hình; (2) audio phát ra được
sau khi TTS xong ở background.

---

## [0.3.9] — 2026-09-07 — Fix audio rè + crash nội bộ pytgcalls (nâng lên bản đã verify ổn định)

### Bug (log thật)
Sau khi phát được ~5 giây (`Đang phát (1799224 bytes PCM)`), lỗi nội bộ
thư viện:
```
AttributeError: 'int' object has no attribute 'chat_id'
  File ".../pytgcalls/mtproto/bridged_client.py", line 265, in chat_id
  File ".../pytgcalls/mtproto/telethon_client.py", line 210, in on_update
Unhandled exception on on_update
```
Kèm theo audio nghe toàn tiếng rè, không nghe được nội dung.

### Nguyên nhân
Bug nằm TRONG `NTgCalls v2.2.5` (bundled theo `py-tgcalls==2.3.3` đang
pin) — không phải lỗi code của mình, exception xảy ra ngay trong hàm
nội bộ `on_update`/`chat_id` của thư viện khi xử lý update mtproto giữa
lúc đang stream, làm hỏng luôn pipeline audio đang phát → nghe rè.

Đối chiếu với project "AI Voice Chat" (đã chạy ổn định thật trên
Railway theo xác nhận trước đó): project đó dùng
`py-tgcalls==3.0.0.dev2` + pin cứng `ntgcalls==3.0.0b4` — KHÔNG dùng
`2.3.3`. Đã verify bằng cách cài đúng 2 bản này và soi API: chữ ký
`play()`/`pause()`/`resume()`/`MediaStream`/`GroupCallConfig` **giống
hệt** bản 2.3.3 đang dùng → nâng version an toàn, không cần sửa lại
`voice_manager.py`.

### Đã sửa (`requirements.txt`)
```diff
- py-tgcalls==2.3.3
+ py-tgcalls==3.0.0.dev2
+ ntgcalls==3.0.0b4
```

### Chưa verify được
Không có Railway/voice chat thật trong sandbox để chạy full luồng
phát audio và nghe thật. Cần deploy + nghe thử để xác nhận hết rè.

---

## [0.3.8] — 2026-09-07 — Fix: menu "Chọn tin muốn nghe" không có nút quay lại

### Bug
Bấm "📃 Danh sách tin chưa đọc" → vào menu chọn bài → không có cách nào
quay lại menu chính (play/pause/skip/...) ngoài gõ tay lại `/menu`.

### Đã sửa (`core/telethon_bot.py`)
- Thêm nút "⬅️ Quay lại menu chính" ở cuối danh sách chọn bài (action
  `list`), gọi callback action mới `back`.
- `back` dùng chung logic với `status` (chỉ hiện lại trạng thái +
  render menu chính bình thường, không đổi state gì cả).

---

## [0.3.7] — 2026-09-07 — Fix `TypeError` khi tạo MediaStream (audio_parameters sai API)

### Bug (log thật)
```
TypeError: Argument 'audio_parameters' has incorrect type. Expected
AudioParameters or AudioQuality, got 'NoneType'
File "core/voice_manager.py", line 101, in play_pcm
    stream = MediaStream(...)
```
Build/ffmpeg/pause/resume/play đã fix ở v0.3.5-0.3.6 đều chạy tốt, TTS
sinh PCM thành công (540046 bytes) — nhưng tạo `MediaStream` để phát
thì crash ngay trước khi kịp vào voice chat.

### Nguyên nhân
Code cũ check `hasattr(MediaStream, "Audio")` để quyết định gọi
`MediaStream.Audio.Parameters(bitrate=48000)` — nhưng `py-tgcalls==2.3.3`
KHÔNG có thuộc tính `MediaStream.Audio` (đã verify bằng cách cài đúng
bản pin và `dir(MediaStream)`), nên `hasattr` luôn `False` → code truyền
`audio_parameters=None`, trong khi hàm yêu cầu kiểu `AudioParameters`
hoặc `AudioQuality`, không nhận `None`.

### Đã sửa (`core/voice_manager.py`)
Bỏ hẳn việc tự truyền `audio_parameters`, để `MediaStream` dùng giá trị
mặc định của bản pin: `AudioQuality.HIGH` = `(48000, 2)` — đã verify
đúng khớp định dạng PCM 48kHz/stereo mà `audio_convert.py` convert sẵn,
không cần chỉ định lại.

---

## [0.3.6] — 2026-09-07 — Fix build failed: `python: command not found`

### Bug (log build Railway thật)
```
/bin/bash: line 1: python: command not found
Build Failed ... exit code: 127
```
Build log xác nhận Nixpacks ĐÃ đọc đúng `nixpacks.toml` và cài `ffmpeg`
thành công (`copying path '...ffmpeg-7.1-bin' from cache.nixos.org`),
nhưng bước cài `pip install -r requirements.txt` fail vì thiếu `python`.

### Nguyên nhân
`nixpacks.toml` ở v0.3.4/0.3.5:
```toml
[phases.setup]
nixPkgs = ["ffmpeg"]
```
Theo docs Nixpacks, khai báo `nixPkgs` trong file config sẽ **GHI ĐÈ**
hoàn toàn danh sách package mặc định do provider (Python) tự thêm —
mất luôn `python3` khỏi môi trường build. Phải dùng token đặc biệt
`"..."` để **nối thêm** vào danh sách mặc định thay vì thay thế.

### Đã sửa
```toml
[phases.setup]
nixPkgs = ["...", "ffmpeg"]
```

---

## [0.3.5] — 2026-09-07 — Fix pause/resume/play sai API pytgcalls 2.3.3 + ép builder Nixpacks

### Bug (log thật)
```
'PyTgCalls' object has no attribute 'pause_stream'
'PyTgCalls' object has no attribute 'resume_stream'
```
Và ffmpeg vẫn thiếu (`FileNotFoundError: 'ffmpeg'`) dù đã thêm `nixpacks.toml` ở
v0.3.4 — nghi Railway project đang dùng builder Railpack (mặc định mới),
bỏ qua `nixpacks.toml`.

### Đã sửa (`core/voice_manager.py`)
- `pause()`/`resume()`: gọi đúng tên hàm thật đã verify bằng cách cài
  đúng `py-tgcalls==2.3.3` (pin trong requirements.txt) và kiểm tra
  `dir(PyTgCalls)` — API thật là `pause(chat_id)`/`resume(chat_id)`,
  KHÔNG có hậu tố `_stream`.
- `play_pcm()`: bỏ kwarg `join_as=` (không tồn tại trong chữ ký
  `play(chat_id, stream=None, config=None)` của bản pin — sẽ luôn
  `TypeError`, ngăn MỌI lần phát audio thành công dù ffmpeg đã có).
  Đổi sang đúng API: `GroupCallConfig(join_as=channel_id)` truyền qua
  `config=`.
- Thêm `railway.toml` (`builder = "NIXPACKS"`) để ép Railway dùng đúng
  Nixpacks, đảm bảo đọc `nixpacks.toml` đã thêm ở v0.3.4.

### Chưa verify được
Không có Railway/Telegram thật trong sandbox để chạy full luồng play/
pause/resume. Cần deploy + test thật; nếu vẫn báo thiếu `ffmpeg` sau khi
có `railway.toml`, có thể project đã chuyển hẳn qua Railpack — cần kiểm
tra Settings → Build trên Railway dashboard.

---

## [0.3.4] — 2026-09-07 — Fix crash phát tin: thiếu `ffmpeg` trên build image

### Bug (từ log Railway thật)
```
File "/app/core/audio_convert.py", line 40, in pcm_to_pytgcalls
    proc = await asyncio.create_subprocess_exec(...)
FileNotFoundError: [Errno 2] No such file or directory: 'ffmpeg'
```
Xảy ra ngay lần đầu có tin trong hàng đợi + user bấm phát: TTS chạy xong
(785806 bytes PCM) nhưng `pcm_to_pytgcalls()` gọi `ffmpeg` qua subprocess
thì binary không tồn tại trong container → unhandled exception văng lên
tận `_cmd_callback` (telethon_bot.py:210), bot không phát được tin nào.

### Nguyên nhân
Container Railway build bằng Nixpacks (provider Python mặc định) không
cài sẵn `ffmpeg` — đây là dependency hệ thống, không nằm trong
`requirements.txt` (pip). Rủi ro này đã được ghi nhận trước ở
`ROADMAP_MASTER.md` (`🔴 Verify ffmpeg có sẵn trên Railway build image`)
nhưng chưa từng được xử lý — repo thiếu file cấu hình build tương ứng.

### Đã sửa
- Thêm file `nixpacks.toml` (mới) ở root project:
  ```toml
  [phases.setup]
  nixPkgs = ["ffmpeg"]
  ```
  → Railway sẽ cài `ffmpeg` vào build image qua Nix trước khi chạy app.
- `core/news_engine.py` — mở rộng `except` trong `_speak_item()` để bắt
  thêm `AudioConvertError` và `OSError` (bao gồm `FileNotFoundError`),
  cùng nhóm xử lý với `TTSError`/`VoiceManagerError` hiện có (log lỗi +
  báo cho admin qua DM + reset `now_playing`), thay vì để văng thành
  unhandled exception lên tận Telethon dispatcher.

### Chưa verify được
Không có Railway thật trong sandbox để build lại và xác nhận Nixpacks
đọc đúng `nixpacks.toml` + cài `ffmpeg` thành công. Cần deploy bản này
và xem log build có dòng cài `ffmpeg` không, sau đó test lại đúng luồng
gây lỗi (đẩy 1 tin vào hàng đợi, bấm phát) để xác nhận hết crash.

---

## [0.3.3] — 2026-09-07 — Chính thức pin `telethon==1.43.2` vào requirements.txt

### Bối cảnh
Ở v0.3.1-0.3.2, `telethon==1.43.2` mới chỉ là **đề xuất** (bro báo đã tự
sửa + deploy thành công ở môi trường Railway thật), nhưng file
`requirements.txt` trong repo/zip làm việc của tao vẫn giữ nguyên
`telethon==1.36.0` — không ghi đè theo đề xuất vì tôn trọng việc bro nói
tự xử lý rồi. Hệ quả: file zip fix bro tải (`v0.3.2`) vẫn còn version cũ,
lệch với bản bro đang chạy thật, dễ gây nhầm lẫn khi áp fix tiếp theo.

### Đã sửa
```diff
- telethon==1.36.0
+ telethon==1.43.2
```
Từ nay file trong repo làm việc khớp đúng version cần thiết để fix
`ImportError: cannot import name 'InputGroupCallSlug'` (xem CHANGELOG
[trước, mục ImportError] — layer TL schema của 1.36.0 quá cũ, cần từ
telethon có layer ≥202).

### Chưa verify được
Không có sandbox network để `pip install telethon==1.43.2` + import thử
`voice_manager.py`/`telethon_bot.py`/`tools/generate_session.py` — chỉ
dựa vào việc bro báo đã chạy thật thành công với version tương đương
trên Railway. Nếu phát sinh lỗi import khác sau khi deploy bản này, gửi
log để tao xem tiếp.

---

## [0.3.2] — 2026-09-07 — Fix: TTS lỗi 404 toàn bộ key (sai tên model)

### Bug
Log Railway thật cho thấy **toàn bộ 56/56 Gemini API key** đều fail đọc tin
cùng 1 lỗi:
```
HTTP 404: "models/gemini-2.5-flash-tts is not found for API version
v1beta, or is not supported for generateContent."
```
`_cmd_callback` (nút Resume/Pick trong `/menu` — xác nhận nút BẤM ĐƯỢC,
không còn bug ẩn của v0.3.0) crash theo, tin không đọc được.

### Nguyên nhân
Toàn bộ 56 key cùng fail 1 lỗi giống hệt → loại trừ nguyên nhân key
(hết quota/sai key) → do path model trong URL sai. `config.py` default
`TTS_MODEL = "gemini-2.5-flash-tts"` — tên này **không tồn tại** trên
endpoint `v1beta/models/{model}:generateContent` của Gemini API. Theo
tài liệu chính thức Google (ai.google.dev/gemini-api/docs/models), tên
model đúng cho TTS 1 chiều (text→audio, không phải Live API) là
`gemini-2.5-flash-preview-tts`.

### Đã sửa (đúng scope: chỉ `config.py`, 1 dòng)
```python
TTS_MODEL = _env("TTS_MODEL", "gemini-2.5-flash-preview-tts")
```

⚠️ Nếu Railway đang set biến môi trường `TTS_MODEL` thủ công (override
default trong code), phải sửa luôn giá trị đó trên Railway — sửa code
không đủ trong trường hợp này.

### Chưa verify được
Chưa deploy thử thật để xác nhận hết lỗi 404 — chỉ verify được qua đối
chiếu tài liệu chính thức Google + log lỗi thực tế khớp 100% với giả
thuyết (path model sai). Đề nghị bro deploy và gửi log nếu vẫn lỗi.

---

## [0.3.1] — 2026-09-07 — Fix: crash-loop khi deploy (FloodWaitError bot_client)

### Bug
Deploy production restart liên tục, log lặp vô hạn:
```
telethon.errors.rpcerrorlist.FloodWaitError: A wait of NNNN seconds is
required (caused by ImportBotAuthorizationRequest)
```
crash ngay tại `main.py:66` (`await bot_client.start(bot_token=...)`),
container restart (~5s/lần), số giây FloodWait giảm dần đều theo thời
gian thực (2355 → 2350 → 2345...) — xác nhận qua log thực tế
(`1788744412425_logs_1788744388711.log`).

### Nguyên nhân (reproduce/verify được từ log + code)
`bot_client` dựng bằng `StringSession()` **rỗng** (main.py, dòng 62 bản
0.3.0) → mỗi lần process khởi động (kể cả mỗi lần platform tự restart)
đều phải gọi lại `ImportBotAuthorizationRequest` để login lại bot từ đầu.
API này bị Telegram giới hạn tần suất gọi. Khi dính FloodWaitError, code
không catch lỗi → toàn bộ app crash → platform restart ngay lập tức →
gọi lại `ImportBotAuthorizationRequest` trong lúc đang bị khoá → vòng
lặp crash-loop, deploy không bao giờ ổn định.

### Đã sửa (đúng scope: chỉ `main.py`, `config.py`, `.env.example`)
- `config.py`: thêm `BOT_SESSION` (env var mới, mặc định rỗng) để lưu lại
  session của `bot_client` giữa các lần restart.
- `main.py`:
  - `bot_client` dùng `StringSession(config.BOT_SESSION)` thay vì
    `StringSession()` rỗng → login lại 1 lần duy nhất, các lần restart
    sau tái sử dụng session cũ, không gọi `ImportBotAuthorizationRequest`
    nữa.
  - Bọc `bot_client.start(...)` trong `try/except FloodWaitError`: nếu
    vẫn dính (vd. lần setup đầu), `sleep(e.seconds)` rồi retry 1 lần
    thay vì crash toàn app.
  - Sau khi login bot thành công lần đầu (khi `BOT_SESSION` đang rỗng),
    log ra session string để copy vào biến môi trường `BOT_SESSION`.
- `.env.example`: thêm `BOT_TOKEN`, `BOT_SESSION` kèm chú thích.

### Việc cần làm sau khi deploy bản này
1. Deploy `news_voice_bot_v0_3_1_fix.zip`, để `BOT_SESSION` **rỗng** ở
   lần deploy đầu tiên.
2. Sau khi container chạy được (dù có thể vẫn phải chờ hết FloodWait cũ
   1 lần), xem log dòng `BOT_SESSION đang trống — set biến môi trường...`,
   copy giá trị session in ra.
3. Set biến môi trường `BOT_SESSION` = giá trị vừa copy trên platform
   deploy, sau đó restart lại — từ đây các lần restart sau sẽ không còn
   gọi `ImportBotAuthorizationRequest` nữa, không còn nguy cơ crash-loop
   FloodWait do restart.

### Chưa verify được (do không truy cập được platform deploy thật)
- Chưa chạy thử thực tế trên môi trường Railway của bro để xác nhận hết
  hẳn crash-loop — chỉ verify được: syntax hợp lệ (`py_compile`), diff
  đúng phạm vi 3 file nêu trên, logic khớp với nguyên nhân đã trace từ
  log. Đề nghị bro deploy thử và gửi lại log nếu vẫn còn lỗi.

---

## [0.3.0] — 2026-09-07 — Fix: nút bấm /menu không hiện (thiếu Bot API riêng)

### Bug
Sau khi fix xong crash pytgcalls (v0.2.1), `/attach` và `/menu` chạy được,
account trả lời đúng text, nhưng **bảng điều khiển không hiện nút bấm nào
cả** — chỉ có dòng "🎙 Bảng điều khiển — kênh ..." trơn (ảnh chụp màn hình
Telegram xác nhận: tin nhắn gửi thành công, nhưng phần buttons trống).

### Nguyên nhân
Đây KHÔNG phải bug code — là giới hạn cứng của server Telegram, xác nhận
qua nhiều nguồn kỹ thuật (docs Pyrogram, cộng đồng Telethon): **chỉ tài
khoản Bot API (đăng nhập bằng `bot_token`, tạo qua @BotFather) mới được
phép gửi nút (keyboard/inline keyboard)**. Tài khoản userbot thường (login
bằng số điện thoại + session, như account A) gửi nút sẽ bị server Telegram
**âm thầm bỏ qua** phần `buttons` — tin nhắn text vẫn tới bình thường, chỉ
riêng nút bị lọc mất trước khi tới máy người nhận. Toàn bộ code cũ dùng 1
account duy nhất (userbot A) cho cả việc join voice chat lẫn gửi menu nút
bấm → nút không bao giờ hiện được, bất kể code đúng hay sai.

### Đã sửa — tách 2 client (Hướng A đã chọn, giữ được UX bấm nút)
- `config.py`: thêm `BOT_TOKEN` (bắt buộc, tạo bot mới qua @BotFather).
- `main.py`: dựng thêm 1 `TelegramClient` thứ 2 đăng nhập bằng
  `bot_token=config.BOT_TOKEN` (`bot_client`), chạy song song với userbot
  qua `asyncio.gather(...)`. `_check_config()` thêm check bắt buộc
  `BOT_TOKEN`.
- `core/telethon_bot.py`: `register_handlers()` đổi chữ ký, nhận thêm
  `bot_client`. Phân chia lại:
  - **user_client (userbot A)**: `/attach`, `/detach`, listener tin nhắn
    mới trong channel/group — giữ nguyên như cũ (bot_client không join
    được channel nên không thể đảm nhiệm phần này).
  - **bot_client (Bot API)**: `/menu` (gửi kèm nút) + `CallbackQuery`
    (nhận sự kiện bấm nút) — chuyển hẳn sang đây, đây là 2 chỗ DUY NHẤT
    trong code có gửi `buttons=...`.
  - `_resolve_channel()` LUÔN dùng `user_client` dù được gọi từ handler
    nào — vì channel/group riêng tư chỉ userbot (đã join) mới đủ thông tin
    peer để resolve, bot_client (chưa từng join) sẽ không resolve được.
- Không đụng `core/news_engine.py`, `core/channel_manager.py`,
  `core/voice_manager.py` — các action play/pause/skip/... không phụ
  thuộc Telegram client cụ thể nào, chạy đúng y hệt dù nhận callback từ
  client nào.

### Thay đổi vận hành (cần biết khi dùng)
- `/attach`, `/detach`: vẫn DM cho userbot A như cũ, KHÔNG đổi.
- `/menu <channel>`: **giờ phải DM cho BOT MỚI** (không phải userbot A) —
  vì chỉ bot mới gửi nút được. Phải `/start` bot ít nhất 1 lần trước khi
  dùng `/menu` lần đầu (yêu cầu chung Bot API: bot không tự nhắn trước cho
  người lạ được).
- Cần thêm biến môi trường mới trên Railway: `BOT_TOKEN`.

### Verify
- `py_compile` + `pyflakes` PASS toàn project, diff scope đúng 3 file code
  (`config.py`, `main.py`, `core/telethon_bot.py`).
- Test thật bằng mock 2 client (`MagicMock(spec=TelegramClient)`), gọi
  `register_handlers()`, xác nhận: `user_client.on()` được gọi đúng 3 lần
  (2 `NewMessage` lệnh + 1 listener), `bot_client.on()` được gọi đúng 2 lần
  (`NewMessage` /menu + `CallbackQuery`) — không lẫn lộn.
- `_cb()`/`_parse_cb()` round-trip verify không đổi hành vi cũ (callback
  data format giữ nguyên).
- CHƯA test được thật trên Telegram (cần `BOT_TOKEN` thật từ @BotFather —
  Zosh đang tự tạo).

---

## [0.2.1] — 2026-09-07 — Fix crash loop: `on_stream_end` không tồn tại ở pytgcalls 2.3.3

### Bug
Deploy Railway crash-loop liên tục (log `logs_1788739041163.log`, restart
mỗi ~3s):
```
File "core/voice_manager.py", line 59, in start
    @self._app.on_stream_end()
AttributeError: 'PyTgCalls' object has no attribute 'on_stream_end'
```

### Nguyên nhân
`requirements.txt` pin `py-tgcalls==2.3.3`. Đã tải đúng wheel bản này về
kiểm tra source thật (không đoán): class `PyTgCalls` ở bản 2.3.3 chỉ có
decorator `on_update(filters=None)`, KHÔNG có `on_stream_end()`. Sự kiện
hết bài phải bắt bằng `on_update(filters.stream_end())` với type
`StreamEnded` (`pytgcalls/filters.py`).

### Đã sửa
- `core/voice_manager.py`:
  - Import thêm `filters as pytgcalls_filters` từ `pytgcalls`.
  - Đổi `@self._app.on_stream_end()` → `@self._app.on_update(pytgcalls_filters.stream_end())`.
  - Logic bên trong handler giữ nguyên 100% (`update.chat_id` vẫn đúng vì
    `StreamEnded` kế thừa `Update(chat_id)`).
- Không đổi version `py-tgcalls`, không đổi file nào khác.

### Verify
- `py_compile` + `pyflakes` PASS, diff scope: đúng 2 dòng thay đổi, đúng 1
  file.
- Cài thật `py-tgcalls==2.3.3` trong sandbox (không đoán API qua tài liệu):
  xác nhận `hasattr(PyTgCalls, 'on_update') == True`,
  `hasattr(PyTgCalls, 'on_stream_end') == False` (khớp đúng lỗi trong log),
  `filters.stream_end()` khởi tạo thành công.
- ⚠️ CHƯA verify được `VoiceManager.start()` chạy trót lọt end-to-end
  trong sandbox do vướng 1 vấn đề khác (xem PROJECT_STATE.md — mục
  `voice_manager.py`, phần cảnh báo `InputGroupCallSlug`). Vấn đề này KHÔNG
  xuất hiện trong log Railway thật đang có, nên KHÔNG sửa trong bản này —
  chỉ ghi nhận để theo dõi ở lần deploy tiếp theo.

---

## [0.2.0] — 2026-09-07 — Pivot kiến trúc: BỎ RSS, đọc trực tiếp tin nhắn Telegram

### Lý do
Hiểu sai yêu cầu gốc từ đầu (cả bản 0.1.0 lẫn lần review đầu của bản 0.1.1):
tưởng bot cần lấy tin từ RSS feed (qua app RSS Feed Reader mà Zosh gửi làm
MẪU tham khảo code). Thực tế **project này không liên quan gì tới RSS/feed
tin tức nào cả** — yêu cầu đúng là: bot chỉ cần lắng nghe tin nhắn **mới**
xuất hiện trong chính channel/group Telegram đã gắn (không quan tâm nguồn —
tự tay đăng hay hệ thống khác tự động đăng vào), rồi đọc to lên. Xin lỗi vì
suy diễn sai, đã sửa lại đúng theo giải thích lần 2 của Zosh.

### Đã sửa — kiến trúc mới (event-driven, không polling)
- **Xoá hẳn** `core/rss_client.py` và mọi biến `RSS_API_*`, `POLL_INTERVAL_SEC`.
- `core/news_engine.py`: bỏ vòng lặp poll RSS, thay bằng `handle_new_message()`
  — nhận trực tiếp tin nhắn mới, đẩy vào hàng đợi, đọc theo 2 chế độ y hệt
  yêu cầu gốc (tuần tự / chọn bài).
- `core/telethon_bot.py`:
  - `/attach <channel>` giờ chỉ cần tên/link kênh, KHÔNG cần feed URL nữa.
  - Bỏ hẳn lệnh `/feeds` (không còn khái niệm feed).
  - Thêm handler `events.NewMessage()` toàn cục: có tin mới trong kênh đã
    attach (có text hoặc caption ảnh/video — tin trơn không chữ thì bỏ qua,
    theo đúng yêu cầu) → đẩy thẳng vào hàng đợi để đọc.
  - **Tiện sửa luôn 1 lỗi phát hiện được trong lúc làm:** `_resolve_channel()`
    tính channel_id bằng cách tự đảo dấu (`-entity.id`) — sai với
    channel/supergroup (thiếu tiền tố `-100` theo đúng chuẩn Telethon), khiến
    ID lưu lúc `/attach` không khớp với `event.chat_id` lúc có tin nhắn mới.
    Đã đổi sang dùng `telethon.utils.get_peer_id()` (hàm chuẩn của thư viện)
    để luôn khớp.
- `core/state_store.py`: bỏ `get_feeds`/`set_feeds`, thay bằng cờ đơn giản
  `attached` (đánh dấu kênh đang được lắng nghe, dùng để khôi phục sau
  restart). Field item trong hàng đợi đổi từ `{title, desc, link, category}`
  (kiểu RSS) sang `{guid, text}` (guid = Telegram message id).
- `core/text_utils.py`: `build_reading_text()` giờ nhận thẳng nội dung tin
  nhắn, bỏ khái niệm title/desc/nguồn riêng.
- `core/channel_manager.py`, `main.py`: bỏ mọi tham chiếu `RssClient`.
- `config.py`: bỏ luôn `SUMMARIZE_BEFORE_READ` — biến chết, đã kiểm tra
  không được dùng ở bất kỳ đâu trong code kể cả bản RSS cũ.
- `.env.example`, `README.md`: viết lại theo đúng kiến trúc mới, thêm lưu ý
  bắt buộc: userbot phải đã JOIN sẵn channel/group muốn gắn (quyền Admin
  "Manage Voice Chats" chỉ đủ để PHÁT âm thanh, không giúp NHẬN tin nhắn mới).

### Giữ nguyên (đã đúng từ trước, không đụng)
`core/voice_manager.py`, `core/audio_convert.py`, `core/tts.py`, cơ chế
queue FIFO/dedup theo guid, 2 mode sequential/pick, toàn bộ nút bấm `/menu`.

### Verify
- `py_compile` toàn bộ `.py`: PASS.
- Grep toàn bộ project xác nhận sạch hoàn toàn tham chiếu
  `rss/RSS_API/POLL_INTERVAL/get_feeds/set_feeds/SUMMARIZE_BEFORE_READ/start_polling/stop_polling`.

### 🔴 Rủi ro còn lại — CHƯA verify được (cần Zosh test thật trên Telegram)
- Chưa test thật `events.NewMessage()` toàn cục có nhận đúng/đủ/kịp tin của
  NHIỀU kênh cùng lúc khi traffic thật không.
- Runtime thật của `pytgcalls` (`MediaStream`, `on_stream_end`...) vẫn CHƯA
  verify được — kế thừa hạn chế đã ghi từ [0.1.1].
- ffmpeg trên Railway build image — chưa xác nhận có sẵn.

---

## [0.1.1] — 2026-09-07 — Fix build failed trên Railway (requirements.txt sai package)

### Lỗi
Deploy Railway fail ở bước `pip install -r requirements.txt`:
```
ERROR: Could not find a version that satisfies the requirement pytgcalls==2.1.5
ERROR: No matching distribution found for pytgcalls==2.1.5
```

### Nguyên nhân (đã verify)
- `requirements.txt` dòng 2 pin `pytgcalls==2.1.5` — version này **không tồn tại**
  trên PyPI cho package `pytgcalls`.
- Package `pytgcalls` (không gạch nối) trên PyPI là project cũ của MarshalX,
  ngừng phát triển từ 2023, cao nhất là `2.1.0` (bản ổn định, API
  `GroupCallFactory` — khác hoàn toàn API code đang dùng) hoặc
  `3.0.0.dev1`→`dev24` (thử nghiệm, dừng 01/2023).
- API thực tế mà `core/voice_manager.py` đang dùng (`PyTgCalls`, `MediaStream`,
  `on_stream_end`, `play`, `leave_call`, `pause_stream`, `resume_stream`) thuộc
  về project đang được maintain bởi team Laky-64, publish trên PyPI dưới
  **tên package khác: `py-tgcalls`** (có gạch nối, import vẫn là `pytgcalls`).

### Đã sửa
- `requirements.txt`: `pytgcalls==2.1.5` → `py-tgcalls==2.3.3` (bản ổn định
  mới nhất tính đến 2026-09-07, yêu cầu Python ≥3.10 — khớp Python 3.13.15
  Railway đang dùng).
- Không đổi gì trong code Python — API code đang gọi khớp đúng `py-tgcalls` 2.3.x.

### Verify
- `py_compile` toàn bộ `.py` trong project: PASS.
- Diff toàn bộ project so với bản trước: chỉ khác đúng 1 dòng
  (`requirements.txt`).

### 🔴 Rủi ro còn lại — CHƯA verify được (cần Zosh test thật trên Railway)
- `py-tgcalls` cần build native (NTgCalls) theo OS/kiến trúc — có khả năng
  phát sinh lỗi build khác (thiếu wheel cho manylinux cụ thể) ở bước cài đặt
  tiếp theo. Nếu deploy lại vẫn fail, gửi log mới để xem tiếp.
- Chưa verify runtime thật của `voice_manager.py` với `py-tgcalls` 2.3.3
  (MediaStream, join_as, on_stream_end...) vì cần Telegram API credentials +
  userbot thật + channel thật — kế thừa hạn chế đã ghi trong [0.1.0].

---

## [0.1.0] — 2026-09-06 — MVP Phase 1: pipeline đầy đủ, chạy 1 tài khoản, N kênh song song

### Bối cảnh
Ý tưởng: bot đọc tin RSS bằng giọng nói vào voice chat channel/group Telegram,
tái dùng kinh nghiệm 2 project trước (AI Voice Chat, RSS Feed Reader) nhưng
**hoàn toàn độc lập** — không dùng chung server/Redis/code.

### Đã làm
- `core/rss_client.py` — HTTP client gọi `/fetch` + `/api/feeds` của RSS app
  (đã xác nhận API sẵn có qua đọc `proxy.py`, không cần sửa RSS app).
- `core/text_utils.py` — strip HTML từ `desc`, chunk văn bản dài theo giới
  hạn ký tự/lần gọi TTS. **Đã test thật** (không chỉ đọc code).
- `core/tts.py` — Gemini TTS one-shot (`generateContent`, responseModalities
  AUDIO), xoay vòng nhiều API key khi rate-limit. QUYẾT ĐỊNH KIẾN TRÚC quan
  trọng: KHÔNG dùng Gemini Live (hội thoại 2 chiều, thừa phức tạp cho nhu
  cầu đọc tin 1 chiều — xem lý do chi tiết trong docstring file này).
- `core/audio_convert.py` — resample PCM output của TTS (24kHz mono) sang
  48kHz/stereo cho PyTgCalls, dùng ffmpeg subprocess. **Đã test thật với
  ffmpeg thật** (sine wave giả lập 1 giây → verify đúng tỷ lệ byte kỳ vọng).
- `core/state_store.py` — state Redis riêng (namespace `newsvoice:`), mỗi
  kênh: feeds, mode, playback, hàng đợi (dedup theo guid, FIFO, giới hạn
  `MAX_QUEUE_SIZE` tự trim bài cũ nhất). **Đã test thật bằng fakeredis** —
  dedup, FIFO, pop-by-guid, now_playing, trim đều đúng.
- `core/voice_manager.py` — quản lý N phiên PyTgCalls song song trên 1
  account Telethon (đã verify qua tài liệu chính thức pytgcalls: nhiều
  `GroupCall` instance chạy đồng thời được, không giới hạn "1 lúc 1 kênh").
  ⚠️ CHƯA test được với Telegram/pytgcalls thật (cần credentials thật) — đã
  cô lập toàn bộ lời gọi pytgcalls-specific vào đúng file này, dễ chỉnh nếu
  API thực tế lệch so với version đã pin.
- `core/news_engine.py` — engine điều phối 1 kênh: poll định kỳ, 2 chế độ
  (sequential tự động nối bài / pick chỉ đọc bài được chọn), play/pause/
  skip/stop.
- `core/channel_manager.py` — quản lý N `NewsEngine` (1/kênh), khôi phục
  danh sách kênh từ Redis sau restart.
- `core/telethon_bot.py` — điều khiển qua DM tới chính userbot (channel là
  broadcast 1 chiều, không gõ lệnh thẳng được) — `/attach`, `/detach`,
  `/feeds`, `/menu` (bảng nút bấm Play/Pause/Skip/Stop/đổi mode/danh sách
  bài).
- `tools/generate_session.py` — tạo Telethon StringSession riêng cho app
  này (không dùng chung session AI Voice Chat).
- `main.py` — entrypoint wiring toàn bộ, khôi phục kênh từ Redis lúc start.

### Quyết định thiết kế quan trọng
- **Quyền admin tối thiểu**: README hướng dẫn chủ kênh chỉ cần cấp ĐÚNG 1
  quyền `manage_call` ("Manage Voice Chats") cho userbot — đã verify đây là
  quyền admin granular riêng biệt của Telegram, không kèm quyền khác.
- **Không tóm tắt trước khi đọc** — đọc nguyên văn `desc`/summary từ RSS,
  theo đúng yêu cầu Zosh.
- **Concurrency đa kênh**: KHÔNG cần hàng đợi liên-kênh (đã sửa sai lầm ban
  đầu của Claude — Zosh chỉ ra đúng: pytgcalls hỗ trợ nhiều voice chat song
  song trên 1 account). Queue chỉ tồn tại TRONG từng kênh (thứ tự bài đọc).

### Verify
- `py_compile` + `pyflakes` toàn bộ file: PASS, 0 cảnh báo.
- Test runtime thật (không chỉ đọc code): `text_utils` (strip HTML, chunk),
  `audio_convert` (ffmpeg thật, sine wave 1s → đúng tỷ lệ byte), `state_store`
  (fakeredis — dedup/FIFO/pick/trim đều đúng).
- 🔴 CHƯA test được: `voice_manager.py` + `telethon_bot.py` (cần Telegram
  API credentials thật + tài khoản userbot thật + channel thật để verify) —
  đây là việc CẦN LÀM ĐẦU TIÊN khi Zosh có server/credentials thật.
- 🔴 CHƯA test: `tts.py` gọi Gemini TTS thật (cần API key thật, model đang
  preview nên format response có thể lệch so với tài liệu đã tra cứu).

### Việc cần làm tiếp (xem ROADMAP_MASTER.md)
1. Zosh setup Railway project riêng + Redis riêng + tạo session Telethon
   riêng (`tools/generate_session.py`) + Gemini API key.
2. Test thật với 1 kênh của Zosh: `/attach` → `/menu` → Play → nghe thử.
3. Test concurrency thật: gắn 2 kênh cùng lúc, xác nhận đọc song song không
   đá nhau (đúng giả thuyết đã verify qua tài liệu, nhưng cần xác nhận thực
   tế trên account/server thật).
4. Sau khi Phase 1 chạy ổn: Phase 2 (multi-tenant "tự vận hành" — user khác
   tự cung cấp session riêng).
