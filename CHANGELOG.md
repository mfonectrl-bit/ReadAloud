# CHANGELOG — News Voice Bot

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
