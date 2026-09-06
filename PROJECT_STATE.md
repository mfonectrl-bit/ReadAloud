# PROJECT STATE — News Voice Bot

**Last updated:** 2026-09-06
**Current version:** v0.1.0 (MVP Phase 1 — code hoàn chỉnh, CHƯA deploy/test thật)
**Độc lập:** App này KHÔNG dùng chung server, Redis, hay code với "AI Voice
Chat" và "RSS Feed Reader" — chỉ tham khảo kiến trúc, và gọi RSS Feed Reader
qua HTTP API sẵn có (`/fetch`, `/api/feeds`, header `X-API-Key`).

## Trạng thái hiện tại

Toàn bộ pipeline đã viết xong: RSS fetch → hàng đợi Redis (dedup/FIFO) →
Gemini TTS (one-shot, không dùng Live API) → resample ffmpeg → PyTgCalls
(N kênh song song trên 1 account) → điều khiển qua DM (nút bấm).

**Đã test thật (runtime, không chỉ đọc code):**
- `text_utils.py` — strip HTML, chunk văn bản dài.
- `audio_convert.py` — ffmpeg resample PCM 24kHz mono → 48kHz stereo, verify
  đúng tỷ lệ byte với dữ liệu sine wave giả lập.
- `state_store.py` — dùng fakeredis, verify dedup theo guid, FIFO,
  pop-by-guid (mode pick), now_playing, tự trim khi vượt `MAX_QUEUE_SIZE`
  (giữ đúng các bài MỚI NHẤT).
- `py_compile` + `pyflakes` toàn bộ 14 file Python: PASS, 0 cảnh báo.

**CHƯA test được (cần Telegram/Gemini credentials thật):**
- `voice_manager.py` — lời gọi PyTgCalls thật (join voice chat, phát audio,
  `on_stream_end` callback). Đây là rủi ro kỹ thuật lớn nhất còn lại — API
  pytgcalls đổi khá nhanh giữa các version, đã cô lập toàn bộ lời gọi
  thư viện vào đúng 1 file để dễ sửa nếu lệch.
- `tts.py` — gọi Gemini TTS thật (model đang preview, response format có
  thể lệch nhẹ so với tài liệu Google đã tra cứu lúc viết code).
- `telethon_bot.py` — luồng DM + nút bấm thật trên Telegram.

## Kiến trúc & quyết định quan trọng

- **TTS = Gemini TTS one-shot, KHÔNG phải Gemini Live.** Đọc tin là tác vụ
  1 chiều (text → audio), dùng Live API (thiết kế cho hội thoại 2 chiều real
  -time) sẽ thừa phức tạp và dễ dính lại đúng các lỗi reconnect/turn-taking
  đã tốn nhiều công sức fix ở project AI Voice Chat.
- **Quyền admin tối thiểu cho channel người khác:** chỉ cần `manage_call`
  ("Manage Voice Chats") — đã verify đây là quyền Telegram tách biệt hoàn
  toàn khỏi các quyền admin khác (xoá tin, ban, đăng bài hộ...).
- **Concurrency đa kênh: không cần queue liên-kênh.** 1 account Telethon +
  PyTgCalls chạy được nhiều `GroupCall` instance song song thật sự (đã
  verify qua tài liệu chính thức pytgcalls) — mỗi kênh có `NewsEngine` +
  polling task hoàn toàn độc lập. Queue chỉ tồn tại TRONG từng kênh.
- **Không tóm tắt bài trước khi đọc** — đọc nguyên văn `desc` từ RSS app
  (đã có sẵn bản dịch nếu RSS app bật translate).
- **2 mode vận hành account** (thiết kế cho tương lai, MVP chỉ làm mode
  "shared"): "shared" (1 account của Zosh, chủ kênh khác cấp quyền
  `manage_call`) vs "byo" (user tự cung cấp session riêng — Phase 2, CHƯA
  code trong bản này).

## Việc cần làm tiếp — xem ROADMAP_MASTER.md
