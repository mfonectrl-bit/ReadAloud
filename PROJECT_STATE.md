# PROJECT STATE — News Voice Bot

## [0.9.23] — 2026-11-24 — Fix Railway build lỗi ntgcalls
- Bug: build fail, `ntgcalls==3.0.0` không tồn tại trên PyPI.
- Fix: `requirements.txt` pin `ntgcalls==3.0.7`. Cài thật + import OK trong venv sạch.
- Chưa deploy Railway thật — cần bro verify build pass và bot join voice chat bình thường (ntgcalls 3.0.7 chưa test runtime).

## [0.9.22] — 2026-09-18 — Fix nhạc nền im sau digest / hết tin
- Bug: sau đăng digest 20 tin, nhạc nền im đến khi có tin mới.
- Log: sau "Hết bài" thiếu "Hết hàng đợi" + "Đang phát file nhạc nền".
- Nguyên nhân: nhánh hết-tin trong `_on_stream_end_locked` phụ thuộc
  `play_next_sequential` fallback; khi digest heavy/CPU throttle/race
  thì nhạc không start lại.
- Fix: `core/news_engine.py` — sau `play_next_sequential()` nếu queue
  trống và `_playing_music=False` → force `_play_background_music(force_new=True)`.
  Áp cả nhánh except. Scope đúng 1 file.
- Compile OK. Chưa deploy nghe thật — cần bro verify sau khi có tin cuối
  lô + digest post xong thì nhạc phải chạy liên tục.

## [0.9.21] — 2026-09-17 — Chống Live TTS đọc lặp câu
- Bug: sau thêm gemini-3.8-live, một số câu trong tin bị đọc 2 lần.
- Nguyên nhân: Live model tự lặp phrase (không phải race play/queue — log không có cùng guid play 2 lần).
- Fix: siết system instruction Live trong `core/tts.py` — CRITICAL đọc mỗi câu đúng 1 lần, không restart/re-read.
- Scope chỉ 1 file. Chưa verify nghe thật sau deploy.

## [0.9.2] Hotfix 2026-09-16
- Fixed ImportError: next_model_in_chain missing from gemini_pool.py
- Added locked_model support to pick_slot / wait_and_pick
- Deploy should start without import crash

cho thấy nghe được nhưng TOÀN bằng giọng gTTS (không phải Gemini), tin tới
phải chờ khá lâu. Soi log xác nhận đúng nghi ngờ của bro: 9-10 lần thử
liên tiếp 100% rơi vào đúng model REST-1 (`gemini-2.5-flash-preview-tts`),
chưa từng chạm REST-2 hay 2 model Live trước khi rớt gTTS. Nguyên nhân
thật: `pick_slot()` [0.9.0] đúng thiết kế (chỉ chuyển model khi vét cạn
hết key) NHƯNG với 76 key × `SLOT_TIMEOUT=8s`, vét hết 1 model cần ~608s
trong khi `GEMINI_POOL_BUDGET` chỉ 65s → không ngân sách nào đủ chạm
model kế khi model đầu outage diện rộng. Đã sửa: `core/gemini_pool.py`
thêm `MAX_CONSECUTIVE_FAIL_PER_MODEL=20` (bro chọn) — fail 20 lần liên
tiếp trên 1 model (đếm dồn mọi key) thì block toàn bộ model đó 60s, sweep
rớt xuống model kế thay vì phải vét hết key; đổi thứ tự 2 model Live
(3.1-live trước 2.5-native-audio, theo yêu cầu bro), REST giữ nguyên thứ
tự. `core/tts.py` — bỏ hẳn fallback gTTS (bro: giọng nghe không nổi):
pool cạn slot → raise thẳng `TTSError`, caller (`news_engine.py`/
`news_digest.py`) đã bắt sẵn, không cần sửa. `requirements.txt` bỏ
`gTTS==2.5.3`. Scope đúng 3 file, không đụng `news_engine.py`/
`news_digest.py` (còn vài comment cũ nhắc gTTS, không ảnh hưởng hành vi,
để bro quyết có cần dọn không). Verify: `py_compile` PASS, grep sạch
gtts trong code. 🔴 Chưa test mạng thật — cần bro deploy nghe thử lúc
REST-1 die diện rộng, xác nhận sweep chạm được model kế + chấp nhận rủi
ro "cả 4 model đều die thì bỏ tin" (không còn gTTS chống lưng). Xem
CHANGELOG [0.9.1].

---

**Trước đó (v0.9.0):** — Bro báo bản tin liên tục KHÔNG đọc được:
nhạc nền phát xong, chime báo tin tới, nhưng không TTS, quay lại nhạc —
lặp lại liên tục. Đối chiếu code + project "VDDubb" gốc (bro gửi lại để
tham khảo), xác nhận 2 nguyên nhân: (1) `core/gemini_pool.py` [0.8.0] port
nguyên "weighted cycle" từ VDDubb — 2 model Live trọng số cao hơn (5,4)
đứng TRƯỚC 2 model REST (2,1) trong dict `TTS_WEIGHTS`, khiến round-robin
LUÔN vét cạn Live (76 key) trước REST, ngược hẳn yêu cầu thật của
ReadAloud (REST phải thử trước, Live chỉ là fallback) — khi Live treo/lỗi
thật, toàn bộ budget bị ăn hết trước khi chạm được tới REST; (2)
`SLOT_TIMEOUT=20s` × outer timeout `90s` quá hẹp, khiến khi cả pool treo
diện rộng, `asyncio.wait_for(...,90s)` ở `news_engine.py`/`news_digest.py`
huỷ NGANG cả `synthesize()` — kể cả nhánh fallback gTTS bên trong cũng bị
huỷ theo, tin bị bỏ hoàn toàn thay vì đọc bằng gTTS. Đã sửa: viết lại
`core/gemini_pool.py` — bỏ hẳn weighted cycle, thay bằng `TTS_PRIORITY`
(danh sách thứ tự cứng REST-1→REST-2→Live-1→Live-2), `pick_slot()` LUÔN
quét từ đầu danh sách mỗi lần gọi, round-robin key riêng từng model để
trải tải; `core/tts.py` — `SLOT_TIMEOUT` 20s→8s (429 fail nhanh không cần
timeout lớn, timeout lớn chỉ có hại khi cần quét nhiều key), thêm
`GEMINI_POOL_BUDGET=65s` (ngân sách nội bộ, tách khỏi outer timeout, đảm
bảo LUÔN nhường thời gian cho gTTS chạy trước khi outer timeout huỷ);
`news_engine.py`/`news_digest.py` — outer timeout 90s→110s cho khớp.
Verify: `py_compile`+AST toàn bộ 5 file PASS; unit test độc lập
`GeminiPool.pick_slot()` (thứ tự vét cạn đúng, key rotation đúng, 429
block đúng phạm vi); test end-to-end `synthesize()` mock (case fail nhanh
→ đúng thứ tự REST→Live→gTTS, ~0s; case treo toàn bộ → vẫn rơi được gTTS,
không mất tin). 🔴 Chưa test mạng Gemini/Telegram/pytgcalls thật (ngoài
whitelist sandbox) — cần bro deploy Railway nghe thử với 76 key thật, xem
log `[TTS/Pool]` luôn bắt đầu bằng 2 model REST trước khi tới Live. Xem
CHANGELOG [0.9.0].

---

**Trước đó (v0.8.1):** — Sau khi deploy [0.8.0], log Railway thật
cho thấy TTS timeout (60s) lặp lại nhiều lần, gây gián đoạn live (nhạc
nền phát xong không đọc tiếp, chime nhưng im lặng, đọc cụt). Xác nhận từ
log: `synthesize()` [0.8.0] không có timeout riêng cho từng lần thử 1
slot (model, key) — `_call_live()` không timeout, `_call_rest()`
timeout=60 trùng đúng outer timeout — nên 1 slot treo là chiếm trọn
budget, pool KHÔNG BAO GIỜ kịp cycle sang slot khác (log không có dòng
`[TTS/Pool] ... fail` nào trước khi timeout nổ ra). Đã sửa: thêm
`SLOT_TIMEOUT=20s` cho mỗi lần thử 1 slot trong `core/tts.py`, timeout
fail thì chuyển slot khác NGAY (không chờ lại 5s); nâng outer timeout
`core/news_engine.py::_synth_and_convert()` và
`core/news_digest.py::_synth_digest_chunk()` từ 60s → 90s để đủ chỗ thử
~3-4 slot + fallback gTTS trước khi bỏ tin. CHỈ sửa đúng 3 file này,
không đụng `core/gemini_pool.py` (đã tương thích sẵn). Verify:
`py_compile` cả 3 file PASS, diff xác nhận không lan sang file khác. 🔴
Chưa test gọi mạng thật (ngoài domain whitelist sandbox) — cần bro
deploy Railway nghe thử, xem log `[TTS/Pool] ... slot timeout (20s)`
xuất hiện đúng ~20s thay vì im lặng 60-90s. Xem CHANGELOG [0.8.1].

---

**Trước đó (v0.8.0):** — Bro yêu cầu tận dụng lại cơ chế round-robin
đã chạy ổn định của project "VDDubb" thay vì thiết kế TTS cũ chỉ cố định
2 model (1 REST fallback 1 Live). Đã port `managers/gemini_pool.py` của
VDDubb thành `core/gemini_pool.py` mới: weighted cycle round-robin CẢ 4
model TTS (2 live unlimited-rpm + 2 REST rate-limited) LẪN toàn bộ
`GEMINI_API_KEYS`, rate-limit tracking riêng từng cặp (model, key), bỏ
đúng 2 phần không cần cho ReadAloud (Translation của VDDub, và
`preferred_model` lock-theo-job — mỗi chunk tin tức độc lập nên round-
robin tự do, đã chốt với bro trước khi code). `core/tts.py` viết lại
hoàn toàn: bỏ `_KeyPool` cũ + if/else REST-rồi-Live cứng, thay bằng 1 API
duy nhất `synthesize()` gọi qua pool, thêm gTTS (free, không cần API key)
làm fallback CUỐI CÙNG khi cả pool cạn slot (bro xác nhận: thà có giọng
khác Kore còn hơn im lặng). `core/news_engine.py` và `core/news_digest.py`
giờ cùng gọi chung `tts.synthesize()` (trước đây `news_digest.py` cố tình
COPY riêng logic REST→Live để tránh đụng `news_engine.py` — nay không còn
lý do giữ bản copy vì cả 2 cùng gọi 1 điểm vào duy nhất). Verify bằng 8
mock test (round-robin đúng cả model+key, rate-limit block đúng phạm vi
key/model, timeout `wait_and_pick` đúng ~5s, thử đúng hết pool trước khi
fallback gTTS không lặp/không sót, dừng ngay khi có slot thành công) —
PASS cả 8. 🔴 gTTS network call THẬT không test được trong sandbox
(`translate.google.com` không nằm trong domain whitelist mạng) — cần bro
deploy Railway test thật. 🔴 `TTS_MODEL`/`TTS_LIVE_MODEL` trong
`config.py` giờ KHÔNG còn tác dụng (model hardcode trong
`gemini_pool.py`) — có comment cảnh báo tại chỗ, không xoá biến để không
phá `.env.example`/Railway hiện có. Sửa: `core/gemini_pool.py` (mới),
`core/tts.py` (viết lại), `core/news_engine.py`,
`core/news_digest.py`, `requirements.txt`, `config.py`. Xem CHANGELOG
[0.8.0].

---

**Trước đó (v0.7.8):** — Bro hỏi lại về traceback thô "Task
exception was never retrieved" trong log (TTSError do REST+Live TTS
đều timeout). Xác nhận: lỗi TTS là thật (không phải noise hệ thống),
nhưng traceback thô là do task prefetch nền (`_kick_off_prefetch()`)
fail rồi bị huỷ/bỏ qua trước khi được `await` tiêu thụ — exception
không ai đọc tới, asyncio tự in traceback lúc GC. File lọc log
`main.py` có sẵn KHÔNG áp dụng cho lỗi này (chỉ lọc 2 pattern
Telethon/pytgcalls disconnect noise khác). Đã sửa: thêm done-callback
`_on_prefetch_task_done()` tự đọc exception ngay khi task xong, chỉ log
DEBUG gọn, không đổi đường tiêu thụ bình thường. Verify bằng test mock
dùng `loop.set_exception_handler` thật + sanity-check ngược trên bản
chưa fix (xác nhận test bắt đúng bug) — PASS. 🔴 *Lưu ý riêng:* zip lần
này DZosh gửi làm base MỚI đã có sẵn [0.7.6] (fix nhạc nền tự phát khi
vắng người) và [0.7.7] (watchdog RAM, MỚI CHỈ đào bằng chứng OOM, CHƯA
fix — xem CHANGELOG [0.7.7], làm ở phiên khác không phải phiên này) —
`PROJECT_STATE.md`/`ROADMAP_MASTER.md` 2 file này trước đó KHÔNG được
cập nhật theo kịp CHANGELOG cho [0.7.6]/[0.7.7] (chỉ CHANGELOG.md có),
ngoài phạm vi sửa của bản vá này nên giữ nguyên, chỉ nối thêm [0.7.8]
lên trên. Chỉ sửa 1 file `core/news_engine.py`. 🔴 Cần bro xác nhận hết
traceback thô trên Railway. Xem CHANGELOG [0.7.8].

---

**Trước đó (v0.7.5, xem CHANGELOG cho [0.7.6]-[0.7.7] chưa được ghi lại ở đây):** — Bro báo (kèm ảnh thật): danh sách 20 tin
kèm bản audio tổng hợp bị cắt ~60 ký tự nhưng KHÔNG có "..." báo hiệu —
câu cụt trơ, thiếu code nối dấu ba chấm ngay từ đầu (không phải hồi
quy). Đã sửa `_build_list_message()`: chỉ nối "..." khi câu gốc THẬT
SỰ dài hơn 60 ký tự (không thêm thừa vào câu vốn ngắn sẵn). Verify 3
test mock trích đúng hàm thật (câu dài có "...", câu ngắn không thêm
thừa, biên đúng 60 ký tự) — PASS cả 3. Chỉ sửa 1 file
`core/news_digest.py`. 🔴 Cần bro xác nhận lần đăng digest kế tiếp thấy
"..." đúng chỗ. Xem CHANGELOG [0.7.5].

---

**Trước đó (v0.7.4):** — Bro hỏi về warning `[FastTelethon] Tải đa
luồng thất bại ('Photo' object has no attribute 'size')` trong log —
xác nhận không phải crash (đã tự fallback OK), nguyên nhân: thư viện
`FastTelethonhelper` chỉ hỗ trợ `Document`, không hỗ trợ `Photo` (không
có `.size`) → MỌI lần tải ảnh quảng cáo đều thử-rồi-fail trước khi
fallback, tốn thời gian + log warning thừa. Đã sửa: nhận diện Photo
ngay từ đầu, bỏ qua fast-path, tải thẳng `download_media` mặc định —
không còn warning thừa. Video quảng cáo (`MessageMediaDocument`, cùng
loại đã chạy tốt với audio) **không cần sửa** — về cấu trúc sẽ tải
nhanh bình thường, nhưng 🔴 CHƯA test bằng video thật (pool hiện có 0
video) — bro sẽ gửi log khi kiếm được video quảng cáo để xác nhận. Đã
verify bằng 3 test mock dùng code thật (Photo bỏ fast-path sạch;
Document hợp lệ vẫn fast-path bình thường; Document lỗi thật vẫn
fallback+warning như cũ) — PASS cả 3, diff xác nhận chỉ thêm nhánh mới
cho Photo, không đổi code Document. Chỉ sửa 1 file
`core/fast_telethon.py`. 🔴 Cần bro xác nhận lần đăng digest kế tiếp có
ảnh quảng cáo — hết warning FastTelethon, ảnh vẫn đăng bình thường. Xem
CHANGELOG [0.7.4].

---

**Trước đó (v0.7.3):** — Thêm lưới an toàn tự-rejoin cho kịch bản
bro lỡ tay bấm "Tham gia" bằng CHÍNH account userbot trong lúc đang host
"Phát trực tiếp" — khác kịch bản gốc [0.6.10] (bấm tắt thẳng, CÓ bắn
event `LEFT_CALL`), lần này Telegram ngắt kết nối theo đường KHÔNG sinh
event đó (log thật xác nhận: không dòng nào báo "bị đóng NGOÀI Ý MUỐN"),
khiến cơ chế tự-rejoin cũ (chỉ dựa đúng 1 event) treo im ~2.5 phút tới
khi bro tự `/reconnect`. Đã thêm task poll dự phòng `_call_health_poll_loop()`
(mỗi 20s, cùng chu kỳ với poll "có người nghe" của [0.6.13]) hỏi lại
`is_in_call()` THẬT, chỉ hành động khi `playback=="playing"` (tôn trọng
`/stop`, không rejoin thừa). Thêm `_rejoin_lock` tránh 3 nguồn gọi
`_rejoin()` (event/`/reconnect`/poll) trùng lặp. Verify bằng 4 test mock
dùng đúng code thật (call chết không event → tự rejoin; đã `/stop` →
không rejoin thừa; call sống bình thường → không rejoin thừa; nhiều
nguồn trigger cùng lúc → chỉ rejoin đúng 1 lần) — PASS cả 4, diff xác
nhận chỉ cộng thêm code, không đổi logic cũ. Chỉ sửa 1 file
`core/news_engine.py`. 🔴 Cần bro test lại đúng kịch bản lỡ tay trên
Railway. Xem CHANGELOG [0.7.3].

---

**Trước đó (v0.7.2):** — Fix crash: bản sửa [0.7.1] bị lỗi thụt lề
(indentation) khiến `_build_caption()`, `_build_list_message()`,
`_post_to_channel()` không còn là method của class `NewsDigestBuffer`
(2 hàm đầu lồng chết bên trong `_synth_digest_chunk`, hàm cuối rơi ra
ngoài class) → mọi lần đăng bản audio tổng hợp đều crash với
`AttributeError: 'NewsDigestBuffer' object has no attribute
'_build_caption'` (log thật từ bro, Railway 2026-09-14 18:00:14). Đã
sửa đúng thụt lề, verify bằng AST parse (đủ 8/8 method) + so sánh nội
dung từng dòng giống 100% bản trước fix (chỉ đổi indentation, không đổi
logic). Chỉ sửa 1 file `core/news_digest.py`. 🔴 Cần bro deploy, đợi lô
20 tin tiếp theo xác nhận bản digest đăng thành công không crash. Xem
CHANGELOG [0.7.2].

---

**Trước đó (v0.7.1):** — Bro test thật v0.7.0 THÀNH CÔNG (19/20 tin
lên đúng kênh, 1 tin lỗi TTS bị bỏ qua đúng thiết kế). Góp ý 1 điểm:
câu giới thiệu "giọng phát thanh viên" bị đọc lặp lại ở ĐẦU MỖI tin (20
lần/bản) nghe rườm — đã sửa: giờ chỉ đọc đúng 1 lần ở đầu tin đầu tiên +
lặp lại y nguyên 1 lần ở CUỐI audio (đoạn riêng, tách bằng chime); 19
tin ở giữa chỉ phân biệt bằng chime, không còn câu giới thiệu. Đã verify
bằng test riêng (xác nhận đúng vị trí xuất hiện, không lẫn tin nào) +
chạy lại toàn bộ test [0.7.0] — không hồi quy. Chỉ sửa đúng 1 file
`core/news_digest.py`. 🔴 Cần bro nghe thử bản digest kế tiếp trên
Railway xác nhận đúng ý. Xem CHANGELOG [0.7.1].

---

**Trước đó (v0.7.0):** Tính năng mới: **Bản tin audio tổng hợp**
(digest). Cứ 20 tin vắn mới (đếm độc lập, KHÔNG dùng chung hàng đợi đọc
live, KHÔNG bị ảnh hưởng bởi tự-pause/idle [0.6.3]) → tự TTS + ghép
thành 1 file MP3 (chèn chime có sẵn giữa mỗi tin, giọng+accent random
cho cả lô, tốc độ theo cấu hình kênh, có style instruction "giọng phát
thanh viên") → đăng thẳng lên chính kênh đang chạy: caption ngắn (tiêu
đề + khung giờ) trên file audio, danh sách đầy đủ 20 tin đánh số gửi
thành 1 tin nhắn text riêng reply vào (Telegram giới hạn caption media
1024 ký tự, 20 dòng dễ vượt nên tách ra — đã xác nhận cách xử lý với
bro). Bộ đệm chỉ sống trong bộ nhớ tiến trình, restart giữa lô thì mất
phần dở, đếm lại từ 0 (đã xác nhận, chấp nhận được vì là tính năng phụ
trợ). File mới `core/news_digest.py`; các file cũ chỉ CỘNG THÊM
(`pcm_to_mp3()` ở `audio_convert.py`, property `telethon_client` ở
`voice_manager.py`, 3 điểm nối nhỏ ở `news_engine.py`), không đổi logic
đọc live đang chạy ổn định. Đã verify bằng test thật với ffmpeg (không
giả lập): encode MP3 phát được, đúng thứ tự, đúng giới hạn ký tự
caption/tin nhắn, xử lý đúng khi 1 phần hoặc toàn bộ lô lỗi TTS. 🔴
CHƯA test thật trên Railway — **cần bro tự xác nhận userbot đã có quyền
"Post messages" trong kênh trước khi dùng** (trước giờ chỉ cần quyền đọc
+ quản lý voice chat). Xem đầy đủ CHANGELOG [0.7.0].

*(Ghi chú thêm cho [0.6.14]: bro xác nhận sau khi có `connection_retries=None`,
lỗi `GeneratorExit` vẫn thỉnh thoảng xảy ra nhưng app tự hồi phục được
— chỉ hơi chậm. Bro chọn KHÔNG cần thêm cơ chế timeout/circuit-breaker
đã đề xuất, coi như tạm ổn với mức này.)*

---

**Trước đó (v0.6.14):** Fix "toàn bộ đứng luôn" mỗi lần gặp lỗi
`GeneratorExit`/`Connection._recv_loop`. Nguyên nhân xác nhận qua đọc
source Telethon thật: `TelegramClient` không truyền `connection_retries`
→ dùng mặc định thư viện = 5 lần, quá 5 lần reconnect thất bại thì
Telethon âm thầm bỏ cuộc vĩnh viễn (process không crash nhưng mọi thao
tác cần mạng treo chết). Đã thêm `connection_retries=None` (vô hạn,
đúng khuyến nghị chính thức của Telethon cho service 24/7) +
`retry_delay=4` (giãn từ 1s mặc định) cho cả 2 TelegramClient
(userbot + bot điều khiển). Đã verify tham số áp dụng đúng vào
TelegramClient thật (Telethon 1.43.2).

---

**Trước đó (v0.6.13):** Fix tự resume treo im sau lần vắng người thứ 2 trở đi.

---

**Trước đó (v0.6.11):** Thêm watchdog đo độ trễ event loop, CHỈ
để verify (không fix gì) nghi vấn CPU host Railway bị giới hạn/throttle
đúng lúc khựng-tua-nhanh. Bối cảnh: đã thử đủ 3 mức `PYTGCALLS_RATE`
(24000/41000/48000Hz qua các bản 0.6.5-0.6.6) mà hiện tượng khựng vẫn y
hệt nhau — dấu hiệu mạnh nguyên nhân không phải khối lượng dữ liệu audio
mà là cả tiến trình bị host tạm dừng CPU định kỳ. Bro không có shell
Railway để tự chạy lệnh cgroup như đề xuất trước → thêm task
`_event_loop_lag_watchdog()` trong `main.py`: mỗi giây tự đo lag thực
tế bằng `time.monotonic()`, lệch quá 300ms (chỉnh qua env
`EVENT_LOOP_LAG_THRESHOLD_MS`) thì log WARNING. Nếu warning này trùng
đúng lúc nghe khựng → xác nhận chắc chắn do CPU host, không phải lỗi
code audio. Đã verify bằng test giả lập block CPU thật (`time.sleep()`
đồng bộ) — watchdog phát hiện đúng lag. KHÔNG đổi hành vi phát
nhạc/đọc tin gì. Xem CHANGELOG [0.6.11]. 🔴 CHƯA có log Railway thật —
cần bro đối chiếu log warning này với đúng thời điểm nghe khựng.

**Trước đó (v0.6.10):**
  tự rejoin ngay, có báo qua DM riêng. Có cơ chế `_expected_leave`
  (cửa sổ 5s) để KHÔNG nhầm với việc chính `/stop`/`/skip` tự rời call
  (nếu không lọc sẽ biến 2 lệnh đó thành vòng lặp tự rejoin — đã test kỹ
  để đảm bảo không xảy ra).
- Đã verify bằng test mock đầy đủ: tái hiện bug gốc, `/stop`+`/skip`
  KHÔNG bị auto-rejoin nhầm, call chết ngoài ý muốn THÌ có auto-rejoin,
  cmd_reconnect() không rejoin thừa khi call còn sống thật. Chạy lại toàn
  bộ test cũ — không hồi quy.
- 🔴 CHƯA có test thật trên Railway — cần bro xác nhận cả 3: tự bật lại
  khi lỡ tắt, nút bấm tay vẫn ăn, `/stop`+`/skip` không bị rejoin nhầm.

Xem đầy đủ CHANGELOG [0.6.10].

---

**Trước đó (v0.6.9):** Giữ cache nhạc nền giữa các lần restart.

- Bỏ `clear_cache()` lúc `__init__` của `BackgroundMusicLibrary`.
- Cache WAV đã convert được giữ lại sau restart/deploy.
- Chỉ dọn LRU khi tổng dung lượng vượt 300 MB (cơ chế cũ `_check_and_cleanup_cache` vẫn giữ nguyên).
- Mục tiêu: giảm convert on-demand lần đầu → giảm spike CPU → giảm khựng/tua nhanh trên Free tier.
- Không đụng rate, filter, volume, audio_parameters.

Xem CHANGELOG [0.6.9].

---

**Trước đó (v0.6.8):** Rà soát toàn bộ code theo yêu cầu bro, tìm
được 2 bug thật + dọn rác:
- **Bug đã fix**: `main.py` gọi `voice.stop_all()` qua `hasattr()` guard
  nhưng method này CHƯA TỪNG tồn tại — toàn bộ voice chat không được
  `leave_call()` sạch lúc shutdown trước khi Telethon client bị
  disconnect. Nghi ngờ cao đây là nguyên nhân (hoặc góp phần lớn) gây lỗi
  bro báo `RuntimeError: coroutine ignored GeneratorExit` ở
  `Connection._recv_loop`. Đã thêm `VoiceManager.stop_all()` thật (dùng
  `PyTgCalls.group_calls` liệt kê + rời hết). 🔴 CHƯA có log Railway thật
  xác nhận hết hẳn lỗi này sau deploy.
- **Bug đã fix**: `core/telethon_bot.py` có 2 chỗ `asyncio.create_task()`
  không giữ ref (action play/resume/skip/reconnect/pick chạy nền) — đúng
  bug class đã gây lỗi ở [0.6.2]. Đã thêm `_track_bg_task()` giữ ref +
  tự dọn khi xong.
- **Rác đã dọn**: `config.py` xoá `MODE_ACCOUNT`/`TTS_SPEED_MIN/MAX/DEFAULT`
  (0 nơi dùng); `core/sound_effects.py` xoá `generate_ping_pong_pcm()` +
  `pad_tts_pcm_head()` (0 caller); sửa 2 comment/docstring lạc hậu ở
  `state_store.py`/`tts.py`.
- **Đã loại trừ** (verify bằng ffmpeg thật, KHÔNG phải bug):
  `-resampler/-precision/-cheby` dạng flag CLI trần trong
  `audio_convert.py::convert_file_to_wav48k()` — chạy thử đúng, không
  phải cú pháp sai.
- **CHƯA fix — cần bro cung cấp thêm**: lỗi thiếu `ffmpeg`/`ffprobe` lúc
  restart. `nixpacks.toml` hiện đúng bản đã verify trước đây, nghi ngờ là
  build/cache lỗi phía Railway chứ không phải source code — đang chờ bro
  gửi **Build Logs** (không phải Deploy Logs) hoặc thử "Clear cache and
  deploy". KHÔNG tự sửa `nixpacks.toml` khi chưa có bằng chứng cụ thể.

Xem đầy đủ ở CHANGELOG [0.6.8].

---

**Trước đó (v0.6.7):** Dọn code: xoá stub rỗng `prefetch_next()`
ở `core/background_music.py` (0 caller trong repo, cơ chế prefetch nhạc
nền đã bỏ hoàn toàn từ trước, hàm này chỉ còn là xác chết `return None`).
Không đụng `core/news_engine.py::_kick_off_prefetch()` (prefetch CHUNK
văn bản kế tiếp của cùng 1 tin dài — KHÁC bản chất, bro xác nhận giữ
nguyên vì thực tế ít gây khựng). Xem CHANGELOG [0.6.7].

**Trước đó (v0.6.6):** — Nâng chất lượng âm thanh (24000Hz →
41000Hz) + fix desync rate ở `core/sound_effects.py`. Sau fix 0.6.5 hết
khựng/tua nhanh nhưng nhạc nền nghe tối/đục do `PYTGCALLS_RATE=24000`
(Nyquist cắt hết treble trên 12kHz). Nâng `PYTGCALLS_RATE`
(`core/audio_convert.py` dòng 19) lên **41000** — đây là nguồn DUY NHẤT
cho toàn bộ project, `voice_manager.py` đã import sẵn từ 0.6.5 nên tự ăn
theo, không cần sửa thêm. Đồng thời fix bug đồng bộ phát hiện thêm:
`core/sound_effects.py` trước đây tự khai báo `PYTGCALLS_RATE=48000`
RIÊNG (không liên quan hằng số cùng tên ở audio_convert.py) — PCM chime
sinh thật ở 48kHz nhưng `play_pcm()` ghi header WAV theo rate của
audio_convert.py (24000) → phát sai tốc độ/tông; đã sửa thành import
thẳng từ `audio_convert.py`. Giọng đọc TTS (`config.TTS_SAMPLE_RATE`,
rate INPUT từ Gemini) giữ nguyên 24000Hz theo yêu cầu bro — không liên
quan tới `PYTGCALLS_RATE` (rate OUTPUT khi phát vào voice chat). Đã
verify: compile sạch, import runtime confirm
`sound_effects.PYTGCALLS_RATE == audio_convert.PYTGCALLS_RATE == 41000`,
grep toàn repo chỉ còn đúng 1 chỗ khai báo literal. 🔴 CHƯA có log Railway
thật sau deploy — cần bro nghe thử ở 41000Hz; nếu còn giật/lắc CPU, tự hạ
xuống 32000Hz (chỉ sửa 1 dòng `core/audio_convert.py` dòng 19). Xem
CHANGELOG [0.6.6].

**Trước đó (v0.6.5):** — Fix khựng-rồi-tua-nhanh: pytgcalls tự
resample ngược lên 48kHz/stereo bất kể file mình đã hạ rate. Nguyên
nhân (verify bằng đọc source thật `py-tgcalls==3.0.0rc3` +
`ntgcalls==3.0.0rc2`): `MediaStream(path)` trong `core/voice_manager.py`
không truyền `audio_parameters` → pytgcalls mặc định `AudioQuality.HIGH
= (48000, 2)`, tự spawn 1 tiến trình ffmpeg RIÊNG (tách biệt hoàn toàn
khỏi bước convert nội bộ ở `audio_convert.py`) đọc lại file rồi ép về
đúng 48kHz/stereo trước khi mã hoá Opus — nên việc hạ `PYTGCALLS_RATE`
xuống 24000 trước đây KHÔNG có tác dụng thật ở bước phát, chỉ đúng ở
file `.wav` tạm tự tạo. Fix: truyền thẳng
`audio_parameters=AudioParameters(bitrate=PYTGCALLS_RATE,
channels=PYTGCALLS_CHANNELS)` vào `MediaStream(...)` ở cả `play_pcm()`
và `play_file()`, giữ nguyên 24000Hz/2 kênh (stereo) theo bro xác nhận.
Đã verify import + khởi tạo `MediaStream` với `audio_parameters` thật
bằng cách cài đúng bản package trong sandbox — chạy được, giá trị đúng
như truyền vào. 🔴 CHƯA có log Railway thật SAU khi deploy — cần bro
nghe thử xem hiện tượng khựng/tua nhanh có giảm/hết không (đây là fix
trúng đúng điểm nghẽn CPU thật, nhưng không cam kết hết 100% vì Railway
Free/Hobby vẫn CPU thấp/shared — nếu còn, bước tiếp theo là kiểm tra
cgroup throttling thật qua `/sys/fs/cgroup/cpu.stat` hoặc nâng plan).
Xem CHANGELOG [0.6.5].

**Trước đó (v0.6.4):** — Bỏ `BGMUSIC_URLS`, đọc link nhạc trực tiếp
từ kênh Telegram (live, không cần restart). Trước bản này, nhạc nền lấy
từ 2 nguồn: kênh Telegram (file audio) + biến env `BGMUSIC_URLS` (link
cấu hình cứng, đổi/thêm phải redeploy) — bro thấy bất tiện vì phải quản
lý nhạc ở 2 nơi. Giờ CHỈ CÒN 1 nguồn duy nhất: `BGMUSIC_TELEGRAM_CHANNEL`,
đọc CẢ file audio đính kèm LẪN link nhạc dán trực tiếp trong nội dung
tin (1 tin nhiều link hay 1 tin 1 link đều được, tự dò bằng regex,
không ép format). Quét baseline lúc khởi động (như cũ, tối đa 500 tin
gần nhất) SAU ĐÓ tự đăng ký live listener (Telethon `NewMessage`) để
nhận file/link đăng thêm NGAY LẬP TỨC — không cần restart/redeploy nữa.
Đã verify bằng test giả lập (mock Telethon client + HTTP + ffmpeg
convert): quét baseline đúng, live listener bắt tin mới + dedup đúng,
round-robin đủ vòng không lặp, cache không tải lại file đã có. Đã xoá
sạch `BGMUSIC_URLS` khỏi `config.py`/`.env.example`, rà lại toàn bộ
codebase không còn nơi nào tham chiếu biến/hàm cũ. 🔴 CHƯA có log
Railway thật SAU khi deploy bản này — cần bro xác nhận: xoá
`BGMUSIC_URLS` khỏi env Railway (không còn dùng), đăng thử 1 link nhạc
mới vào kênh nhạc mà KHÔNG restart app, nghe xem có phát bài đó không.
Xem CHANGELOG [0.6.4].

**Trước đó (v0.6.3):** — Tự pause/resume khi vắng người nghe (tiết
kiệm tài nguyên). Cơ chế: dùng event `filters.call_participant()` +
`get_participants()` có sẵn của `py-tgcalls==3.0.0rc3` để biết ai đang
thật sự nghe voice chat, LỌC BỎ chính userbot (do `join_as_channel=True`
nên userbot cũng xuất hiện trong participants với
`user_id == channel_id` — verify bằng đọc source
`handle_mtproto_updates.py` thật, không đoán). Khi 0 người nghe thật →
đợi debounce 15s (né rớt mạng chập chờn) rồi `voice.pause()` (giữ
nguyên banner "Phát trực tiếp", không rời call); có người vào lại →
`voice.resume()` ngay lập tức đúng vị trí đã dừng. Tin nhắn mới đến lúc
đang pause vì vắng người: BỎ HẲN theo yêu cầu bro, không lưu hàng đợi,
không đọc bù. Đã verify bằng test giả lập (mock, 5+ kịch bản: debounce,
tin đến giữa lúc debounce, tin đến lúc đã idle thật, huỷ debounce khi
rejoin sớm, tôn trọng `music_muted` lúc admin đã tắt nhạc nền thủ công)
— đều PASS. 🔴 CHƯA có log Railway thật SAU khi deploy bản này — cần bro
xác nhận: rời hết voice chat, đợi >15s xem có tự pause (banner còn) rồi
bấm "Tham gia" lại xem tự đọc/phát tiếp đúng chỗ không. Xem CHANGELOG
[0.6.3].

**Trước đó (v0.6.2):** — Fix "Task was destroyed but it is pending"
lúc khởi động, phát hiện qua log Railway thật ngay sau khi deploy
v0.6.1. Nguyên nhân: `core/background_music.py` `load_telegram_source()`
tạo task fill-buffer bằng `asyncio.create_task()` mà không giữ
reference → bị garbage-collect giữa chừng khi đang tải nhạc Telegram
qua FastTelethon (kéo theo các connection con bị hủy giữa chừng, log
báo `RuntimeError: aclose(): asynchronous generator is already
running`). Fix: đổi sang gọi `self._kick_refill()` (cơ chế có sẵn, giữ
reference vào `self._fill_task`). Đã verify bằng đọc code + đối chiếu
đúng với log lỗi bro gửi. 🔴 CHƯA có log Railway thật SAU khi deploy
bản này — cần bro xác nhận hết hẳn. Xem CHANGELOG [0.6.2].

**Trước đó (v0.6.1):** — Fix trùng Gemini API key khi nhiều kênh
đọc tin song song. Trước bản này, mọi kênh dùng chung 1 `GeminiTTS`
instance với `itertools.cycle` xoay vòng key — không biết key nào đang
in-flight, nên nhiều kênh gọi TTS gần như đồng thời có thể bị phát
TRÙNG key đang bay (đặc biệt đường REST `_call_sync()` chạy trong thread
pool executor thật). Fix: thêm `_KeyPool` — round-robin nhưng né key
đang busy, có fallback an toàn khi số kênh đồng thời > số key cấu hình.
Đã verify bằng test đa luồng thật trong sandbox (0 collision khi số
cuộc gọi ≤ số key). 🔴 CHƯA verify bằng log Railway thật khi chạy nhiều
kênh song song — bro cần deploy + gắn thử vài kênh, báo lại tỉ lệ 429.
Xem CHANGELOG [0.6.1] để biết chi tiết.

**Trước đó (v0.6.0):** — Tải nhạc/quảng cáo từ kênh Telegram bằng
FastTelethon thật (đa kết nối song song, xem CHANGELOG [0.6.0] mục 2) +
fix thứ tự phát nhạc nền nhảy/lặp bài (mục 1) + fix khựng-rồi-tăng-tốc
kiểu bắt kịp livestream khi phát nhạc nền trên Railway Free/Hobby (CPU
thấp) — do prefetch chạy tải+convert nặng CÙNG LÚC với audio real-time,
đã tách convert ra khỏi lúc đang phát (mục 3). 🔴 CHƯA nghe thật qua
Railway để xác nhận hết khựng hẳn — bro cần deploy + nghe thử báo lại.
Xem CHANGELOG [0.6.0] để biết chi tiết từng phần.

**Trước đó (v0.5.7):** — THỬ NGHIỆM bù treble cho nhạc nền khi
`BGMUSIC_VOLUME` < 1.0. Sau [0.5.6], bro báo volume giảm đúng nhưng tiếng
"bí"/mất treble. Đo đạc thật xác định: pipeline ffmpeg của mình tuyến
tính hoàn toàn, KHÔNG phải nguồn gây mất treble (đã loại trừ bằng đo
năng lượng >8kHz trước/sau resample, kể cả thử soxr cũng không khác gì).
Nghi vấn còn lại — không verify trực tiếp được (sandbox không nghe qua
Telegram thật) — là AGC/noise-suppression phía Telegram/tgcalls xén
treble của tín hiệu đã nhỏ đi; ntgcalls không expose API tắt AGC/ANS (đã
tra `AudioDescription` struct, không có field này). Fix: thêm
`highpass=f=60` + `treble=g=4:f=8000` bù trước khi áp volume trong
`convert_file_to_wav48k()` — ĐÂY LÀ THỬ-SAI đối phó thuật toán bên thứ 3,
không đảm bảo hết hẳn. Đã verify treble phục hồi ~3.6dB + không clipping
bằng ffmpeg thật. Xem CHANGELOG [0.5.7]. 🔴 CHƯA nghe thật qua Telegram —
cần bro xác nhận, có thể phải chỉnh `g=`/`f=` tiếp.

Kế thừa v0.5.6 — fix `BGMUSIC_VOLUME` chỉnh trên Railway
không có tác dụng (tiếng nhạc nền vẫn to y như cũ dù đổi env). Nghi vấn:
`voice_manager.play_file()` từng nhờ pytgcalls tự áp volume qua
`MediaStream(..., ffmpeg_parameters="-filter:a volume=...")` — cơ chế này
là hộp đen, KHÔNG verify được trong phiên sửa (sandbox không có network,
không đọc được source thật `py-tgcalls==3.0.0rc3`). Fix: bỏ hẳn phụ thuộc
đó, TỰ chạy ffmpeg subprocess bake volume ra file cache riêng rồi phát
file đó (dùng lại `convert_file_to_wav48k()` đã verify đúng từ v0.5.4).
Đã verify bằng `ffmpeg -af volumedetect` thật trong sandbox (giảm đúng
10.4dB ở volume=0.3, khớp công thức `20*log10(0.3)`) + verify cache
hit/miss + `volume=1.0` passthrough. Xem CHANGELOG [0.5.6]. 🔴 CHƯA deploy
thử nghe thật trên Railway — cần bro xác nhận `BGMUSIC_VOLUME` chỉnh có
hiệu lực sau khi lên bản này (lưu ý: hiệu lực từ lần **khởi động/deploy**
tiếp theo, không phải giữa chừng khi app đang chạy).

Kế thừa v0.5.5 — fix khựng+dồn tiếng khi tin mới ngắt ngang
nhạc nền: `_interrupt_music_and_speak()` từng gọi `voice.stop()`
(=leave_call) rồi join lại 2 lần liên tiếp (bíp + tin) trong 1-2s — verify
đúng bằng log Railway thật bro gửi (mốc bíp 97920 bytes → tin thật cách
nhau đúng lúc âm thanh lỗi). Fix: bỏ `stop()`, đổi stream trực tiếp qua
`play_pcm()` như luồng tin→tin vẫn làm, không rời call giữa chừng nữa.
`voice.stop()` vẫn giữ nguyên cho lệnh `/skip`, `/stop` (chủ động của
người dùng). Xem CHANGELOG [0.5.5]. 🔴 CHƯA verify lại bằng log/nghe thật
sau deploy — cần bro xác nhận.

Kế thừa v0.5.4 — fix bug âm lượng nhạc nền bị giảm 2 lần
(0.40×0.40=16% thay vì 40% thật) + thêm biến env `BGMUSIC_VOLUME` để chỉnh
âm lượng từ Railway, không cần sửa code. Đồng thời đồng bộ lại doc cho 3
việc bro tự sửa trong ngày chưa ghi log (phát nhạc nền tuần tự thay vì
random, chỉnh hệ số 0.25→0.40, clear cache nhạc nền cũ trong `/tmp` mỗi
lần khởi động — LƯU Ý: đây là cache đĩa local, KHÔNG phải Redis Cloud).
Đã verify bug + fix bằng `ffmpeg -af volumedetect` thật (không đoán) —
xem CHANGELOG [0.5.4]. 🔴 CHƯA deploy thử nghe thật, cần bro xác nhận sau
khi lên bản này.

Kế thừa v0.5.3 — fix nhạc nền nguồn Telegram nhảy bài sớm +
tốc độ phát không ổn định (log Railway thật xác nhận lỗi chỉ ở nguồn
Telegram, nguồn URL luôn ổn) — nguyên nhân nghi vấn: file Telegram thiếu/
lệch metadata `duration`, bị pytgcalls hiểu nhầm live-stream. Fix: convert
file Telegram sang `.wav` chuẩn 48kHz/stereo bằng ffmpeg ngay lúc tải (đã
verify convert + duration đúng bằng ffprobe thật trong sandbox); đồng thời
dọn cache Telegram sau mỗi lượt phát (theo yêu cầu bro, tránh phình dung
lượng /tmp vì .wav nặng hơn mp3/m4a gốc) — nguồn URL không đổi gì, vẫn
cache vĩnh viễn như cũ. ⚠️ Đã verify kỹ bằng ffmpeg thật + mock Telethon
client trong sandbox (convert đúng, cache dọn đúng, fallback khi convert
lỗi đúng) — **CHƯA deploy thử nghe thật trên Railway**, cần bro xác nhận
hết hẳn hiện tượng nhảy bài/tốc độ không ổn định sau khi lên bản này. Xem
CHANGELOG [0.5.3].

Kế thừa v0.5.1: fix tiếng bíp chuyển tiếp nhạc nền→tin phát
NGAY rồi mới chờ TTS (khoảng lặng dài, không đoán trước được) → giờ TTS
chạy ngầm TRƯỚC, bíp chỉ phát khi audio đã sẵn sàng, bíp xong chờ đúng 5s
cố định rồi đọc — CHƯA deploy thử nghe thật, cần bro xác nhận cảm giác
"liền mạch" + tinh chỉnh lại mốc 5s nếu cần. Xem CHANGELOG [0.5.1].

⚠️ **Ghi chú quan trọng về quy trình:** giữa v0.4.0 và bản zip bro gửi
09/09 có 15 commit KHÔNG được ghi vào docs (Live API TTS, nhạc nền, fix
InputPeer, graceful shutdown...) — đã phát hiện qua diff + `git log` lúc
bắt đầu phiên này, và đã đồng bộ lại đầy đủ ở CHANGELOG [0.5.0] (retroactive,
không phải code mới). Từ nay **mỗi lần bro gửi zip mới, AI sẽ luôn diff +
soát `git log` trước khi bắt đầu việc** để không lặp lại tình trạng lệch
docs — nhưng bro cũng nên hạn chế để nhiều AI khác (Grok...) sửa trực tiếp
mà không thông qua phiên làm việc này, tránh nhầm lẫn nguồn gốc thay đổi
(xem case `nixpacks.toml` ở CHANGELOG [0.5.0]).

Kế thừa v0.5.0 (retroactive, xem CHANGELOG để đủ chi tiết): TTS có thêm
nhánh Gemini Live API (`gemini-3.1-flash-live-preview`) song song REST cũ
để né rate-limit + giảm delay bài dài; tính năng nhạc nền/quảng cáo phát
khi hàng đợi rỗng (nguồn URL hoặc kênh Telegram riêng); fix gốc lỗi
`'int' object has no attribute 'chat_id'` (join_as phải resolve InputPeer
thật); graceful shutdown (SIGTERM) + `STARTUP_DELAY_SECONDS` né
`AuthKeyDuplicatedError` khi Railway deploy chồng; gộp tin khi hàng đợi
dồn thay vì bỏ bớt; bỏ đọc tag phiên bản dịch + link. Bro đã xác nhận
(09/09): fix InputPeer và graceful shutdown ĐÃ verify ổn qua log thật;
nixpacks.toml đang theo dõi thêm (chưa chắc ổn định dài hạn, do resolve
version tự động). py-tgcalls nâng lên `3.0.0rc3` / ntgcalls `3.0.0rc2`.

Kế thừa v0.4.0: tính năng mới: menu chọn giọng đọc/accent/
tốc độ, theo từng kênh riêng — 3 chế độ Auto/Single/Dual, xem CHANGELOG
[0.4.0] để rõ thiết kế + kỹ thuật (accent qua style instruction, tốc độ
qua ffmpeg atempo — cả 2 đã verify qua docs Google + 2 project tham
khảo). Đã deploy, chạy tương đối ổn định theo xác nhận của bro (09/09).
Kế thừa v0.3.14: fix crash khi Telegram sự cố phía server —
thêm `_login_with_retry()` bắt `RpcCallFailError`/`ValueError`/
`ConnectionError`/`OSError` với backoff vô hạn cho cả 2 lần login, không
chỉ `FloodWaitError` như trước. Xem CHANGELOG [0.3.14]. CHƯA deploy thử
để xác nhận (Telegram đang sự cố toàn cầu tại thời điểm fix, 8/9/2026).
Kế thừa v0.3.13: fix "Phát trực tiếp" không bật ngay lúc
deploy khi hàng đợi rỗng — thêm `VoiceManager.join_silent()`, gọi trong
`restore_from_state()` nếu `playback="playing"` mà không có content để
tự join qua đường thường. Xem CHANGELOG [0.3.13]. CHƯA deploy thử để xác
nhận.
Kế thừa v0.3.12: fix `_cmd_menu` gửi text tĩnh, không có
"Đang đọc" — panel mới mở phải chờ tới track kế tiếp mới hiện đúng
trạng thái; giờ dùng `cmd_status()` ngay khi mở. Xem CHANGELOG [0.3.12].
⚠️ CHƯA xác nhận được version code bro đang chạy thật trên Railway có
khớp với bản zip bro gửi tao không — có dấu hiệu lệch (xem CHANGELOG
[0.3.12]), đã hỏi bro xác nhận, đang chờ trả lời. Kế thừa v0.3.11: fix
(1) hết hàng đợi tự hạ `playback` về "idle" chặn tự đọc tin mới, (2)
panel không tự cập nhật khi bot tự chuyển bài tự động — thêm cơ chế
`panel_refresh_cb`.
Kế thừa v0.3.10: fix `QueryIdInvalidError` — callback
"pick" block tới ~2 phút (TTS bài dài) mới `answer()`, quá hạn Telegram
→ crash, không nghe được audio. Sửa: answer/edit ngay lập tức, chạy
`play_selected()` ở background task. Xem CHANGELOG [0.3.10]. Kế thừa
v0.3.9: fix audio rè + crash nội bộ
`AttributeError: 'int' object has no attribute 'chat_id'` — bug nằm
trong `NTgCalls v2.2.5` bundled theo `py-tgcalls==2.3.3`; nâng lên
`py-tgcalls==3.0.0.dev2` + pin `ntgcalls==3.0.0b4` — đúng bản project
"AI Voice Chat" đã verify ổn định thật. Đã verify API
play/pause/resume/MediaStream/GroupCallConfig giống hệt bản cũ, không
cần sửa `voice_manager.py`. CHƯA verify nghe thật trên Railway. Xem
CHANGELOG [0.3.9]. Kế thừa v0.3.8: fix menu "Chọn tin muốn nghe" không có
nút quay lại menu chính — thêm nút "⬅️ Quay lại menu chính". Xem
CHANGELOG [0.3.8]. Kế thừa v0.3.7: fix `TypeError` khi tạo `MediaStream`:
`MediaStream.Audio` không tồn tại ở `py-tgcalls==2.3.3` nên
`audio_parameters=None` bị truyền sai kiểu; bỏ tự truyền, dùng default
`AudioQuality.HIGH` (48000/stereo) — đúng khớp PCM đã convert. Xem
CHANGELOG [0.3.7]. Kế thừa v0.3.6: fix build failed `python: command not
found` — `nixpacks.toml` khai `nixPkgs = ["ffmpeg"]` đã ghi đè mất
package python mặc định; sửa thành `["...", "ffmpeg"]` để nối thêm thay
vì thay thế. Xem CHANGELOG [0.3.6]. Kế thừa v0.3.5: fix `voice_manager.py`: `pause()`/`resume()`
gọi sai tên hàm pytgcalls (`pause_stream`/`resume_stream` không tồn
tại); `play_pcm()` truyền sai kwarg `join_as` — luôn `TypeError`, ngăn
MỌI lần phát audio. Đã verify bằng cách cài đúng `py-tgcalls==2.3.3` và
soi API thật. Thêm `railway.toml` ép builder NIXPACKS. Xem CHANGELOG
[0.3.5]. Kế thừa v0.3.4: fix crash khi phát tin: container Railway
thiếu binary `ffmpeg` hệ thống → `FileNotFoundError` unhandled văng lên
`_cmd_callback`, bot không phát được tin nào dù TTS đã chạy xong. Thêm
`nixpacks.toml` để Nixpacks cài `ffmpeg`; mở rộng except trong
`_speak_item()` bắt thêm `AudioConvertError`/`OSError` để không còn
unhandled exception nếu ffmpeg lỗi lần nữa. CHƯA verify build Railway
thật sau khi thêm `nixpacks.toml` — xem CHANGELOG [0.3.4]. Kế thừa
v0.3.3: chính thức pin `telethon==1.43.2` vào `requirements.txt` trong
repo làm việc — trước đó chỉ là đề xuất, chưa ghi vào file; xem
CHANGELOG [0.3.3]. Kế thừa v0.3.2: fix TTS 404 toàn bộ
56 key — sai tên model `gemini-2.5-flash-tts` → đúng
`gemini-2.5-flash-preview-tts`. Kế thừa v0.3.1: fix crash-loop
`FloodWaitError` (persist `BOT_SESSION`). Xác nhận qua log thật:
`/attach`, `/menu` và **nút bấm** (`_cmd_callback`) đều hoạt động tốt.
Kế thừa v0.3.0: tách 2 Telegram client — userbot + Bot API. Kế thừa fix
crash `on_stream_end` ở v0.2.1 và pivot kiến trúc v0.2.0: BỎ RSS hoàn
toàn, chuyển sang lắng nghe trực tiếp tin nhắn mới trong channel/group
Telegram đã /attach.)
**Độc lập:** App này KHÔNG tự đi lấy tin từ bất kỳ nguồn nào — không RSS,
không gọi app ngoài nào cả. Nguồn tin DUY NHẤT là tin nhắn tự phát sinh
trong chính channel/group đã gắn.

## Trạng thái hiện tại

Pipeline: Telegram channel/group đã /attach → `events.NewMessage()` (event-
driven, KHÔNG polling) → hàng đợi Redis (dedup theo message id/FIFO) →
Gemini TTS (one-shot, không dùng Live API) → resample ffmpeg → PyTgCalls
(N kênh song song trên 1 account) → điều khiển qua DM (nút bấm).

**Đã test thật (runtime, không chỉ đọc code) — kế thừa từ v0.1.0, chưa
retest lại phần này sau pivot vì không đụng tới các file này:**
- `text_utils.py` — strip HTML, chunk văn bản dài (đã đổi signature
  `build_reading_text()` ở v0.2.0 nhưng logic chunk/strip bên trong giữ
  nguyên).
- `audio_convert.py` — ffmpeg resample PCM 24kHz mono → 48kHz stereo, verify
  đúng tỷ lệ byte với dữ liệu sine wave giả lập.
- `py_compile` toàn bộ file Python sau pivot: PASS.

**CHƯA test được (cần Telegram/Gemini credentials thật):**
- `background_music.py` (v0.5.3) — convert file Telegram sang `.wav` +
  dọn cache sau mỗi lượt: đã verify ffmpeg convert + luồng cleanup bằng
  mock Telethon client trong sandbox (PASS), nhưng CHƯA verify với file
  Telegram THẬT + nghe thật trên Railway xem hết hẳn nhảy bài/tốc độ
  không ổn định chưa.
- `voice_manager.py` — lời gọi PyTgCalls thật (join voice chat, phát audio,
  `on_stream_end` callback). Rủi ro kỹ thuật lớn nhất còn lại — API
  pytgcalls đổi khá nhanh giữa các version, đã cô lập toàn bộ lời gọi
  thư viện vào đúng 1 file để dễ sửa nếu lệch.
  ⚠️ 2026-09-07: `requirements.txt` đã đổi từ `pytgcalls==2.1.5` (sai, không
  tồn tại) sang `py-tgcalls==2.3.3` (đúng package đang maintain, khớp API
  code đang dùng). Build pip lỗi đã fix.
  🔴 v0.2.1: Đã fix crash `AttributeError: 'PyTgCalls' object has no
  attribute 'on_stream_end'` (log Railway thật 2026-09-06, crash-loop liên
  tục) — xem CHANGELOG [0.2.1]. Verify được: cài đúng `py-tgcalls==2.3.3`
  thật trong sandbox, xác nhận class không có `on_stream_end` (đúng khớp
  log), có `on_update` + `filters.stream_end()`, và filter object khởi tạo
  thành công. CHƯA verify được `vm.start()` chạy trót lọt end-to-end trong
  sandbox vì vướng 1 vấn đề KHÁC, CHƯA XÁC NHẬN có xảy ra trên Railway hay
  không: khi dựng `PyTgCalls(TelegramClient)` thật với đúng bản `telethon
  ==1.36.0` đang pin, sandbox báo `ImportError: cannot import name
  'InputGroupCallSlug' from 'telethon.tl.types'` (type này chỉ có ở bản
  telethon mới hỗ trợ conference-call link — 1.36.0 chưa có). ⚠️ Log Railway
  thật (2026-09-06) lại cho thấy `PyTgCalls(client)` KHÔNG hề lỗi ở bước
  này (crash luôn xảy ra ở dòng `on_stream_end()` sau đó) — tức môi trường
  Railway thật có vẻ KHÔNG gặp lỗi này, mâu thuẫn với test sandbox. CHƯA rõ
  nguyên nhân chênh lệch (khác resolve dependency? cache build?). KHÔNG tự
  sửa gì thêm ở đây (ngoài scope lần fix này) — chỉ theo dõi: nếu sau khi
  deploy bản v0.2.1 mà log Railway xuất hiện lỗi `InputGroupCallSlug`, quay
  lại xử lý (khả năng phải nâng version `telethon`).
- `tts.py` — gọi Gemini TTS thật (model đang preview, response format có
  thể lệch nhẹ so với tài liệu Google đã tra cứu lúc viết code).
- `telethon_bot.py` — luồng DM + nút bấm + **listener tin nhắn mới
  (`events.NewMessage()` toàn cục)** thật trên Telegram. Đây là phần rủi ro
  cao nhất hiện tại vì chưa có lần chạy thật nào (từ v0.2.0 tới giờ).
  🔴 v0.3.0: Phát hiện qua ảnh chụp Telegram thật (2026-09-07) — nút bấm
  `/menu` KHÔNG hiện, do userbot thường gửi `buttons=...` bị server
  Telegram âm thầm bỏ qua (chỉ Bot API mới gửi nút được — xác nhận qua
  nhiều nguồn kỹ thuật, xem CHANGELOG [0.3.0]). Đã sửa: tách thêm 1
  `bot_client` (Bot API, `BOT_TOKEN`) chỉ lo `/menu` + callback nút bấm;
  userbot A giữ nguyên việc `/attach`/`/detach`/nghe tin nhắn kênh. Verify
  được bằng mock 2 client (đúng handler → đúng client, không lẫn). CHƯA
  verify được thật trên Telegram vì cần `BOT_TOKEN` thật (Zosh đang tự
  tạo qua @BotFather) — rủi ro còn lại: chưa chắc chắn 100% việc admin
  phải `/start` bot trước khi dùng `/menu` có đủ rõ ràng trong luồng thật
  hay không, cần Zosh test và phản hồi.
- `state_store.py` — sau khi đổi field item từ `{title, desc, link}` (RSS)
  sang `{guid, text}` (Telegram message), chưa retest lại bằng fakeredis.

## Kiến trúc & quyết định quan trọng

- **KHÔNG RSS, KHÔNG poll bất kỳ đâu.** Đã pivot ở v0.2.0 sau khi hiểu sai
  yêu cầu gốc — chi tiết xem CHANGELOG [0.2.0]. Nguồn tin = tin nhắn mới
  phát sinh trực tiếp trong channel/group đã /attach, bắt bằng
  `events.NewMessage()` (event-driven, có tin là biết ngay).
- **Tin nhắn không có text và không có caption → bỏ qua, không đọc** (quyết
  định của Zosh, chốt ở v0.2.0).
- **Khi /attach kênh mới: KHÔNG đọc lại tin cũ đã có sẵn**, chỉ đọc tin phát
  sinh SAU thời điểm /attach (quyết định của Zosh, chốt ở v0.2.0).
- **Userbot phải đã JOIN sẵn channel/group muốn gắn** — quyền Admin "Manage
  Voice Chats" chỉ đủ để PHÁT âm thanh vào voice chat, KHÔNG giúp nhận được
  tin nhắn mới của kênh. Trách nhiệm join thuộc về Zosh (đã xác nhận tự lo,
  bot KHÔNG tự động join hộ ở bản này).
- **TTS = Gemini TTS one-shot, KHÔNG phải Gemini Live.** Đọc tin là tác vụ
  1 chiều (text → audio), dùng Live API (thiết kế cho hội thoại 2 chiều real
  -time) sẽ thừa phức tạp.
- **Quyền admin tối thiểu cho channel người khác:** chỉ cần `manage_call`
  ("Manage Voice Chats") — đã verify đây là quyền Telegram tách biệt hoàn
  toàn khỏi các quyền admin khác (xoá tin, ban, đăng bài hộ...).
- **Concurrency đa kênh: không cần queue liên-kênh.** 1 account Telethon +
  PyTgCalls chạy được nhiều `GroupCall` instance song song thật sự (đã
  verify qua tài liệu chính thức pytgcalls) — mỗi kênh có `NewsEngine` hoàn
  toàn độc lập. Queue chỉ tồn tại TRONG từng kênh.
- **Không tóm tắt tin trước khi đọc** — đọc nguyên văn nội dung tin nhắn.
- **2 mode vận hành account** (thiết kế cho tương lai, MVP chỉ làm mode
  "shared"): "shared" (1 account của Zosh, chủ kênh khác cấp quyền
  `manage_call`) vs "byo" (user tự cung cấp session riêng — Phase 2, CHƯA
  code trong bản này).

## Việc cần làm tiếp — xem ROADMAP_MASTER.md