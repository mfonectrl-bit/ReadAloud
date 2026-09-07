# PROJECT STATE — News Voice Bot

**Last updated:** 2026-09-07
**Current version:** v0.2.1 (fix crash `on_stream_end` — xem CHANGELOG
[0.2.1]. Kế thừa pivot kiến trúc v0.2.0: BỎ RSS hoàn toàn, chuyển sang
lắng nghe trực tiếp tin nhắn mới trong channel/group Telegram đã /attach —
xem CHANGELOG [0.2.0] để rõ lý do và scope thay đổi. CHƯA test thật trên
Telegram/Railway sau pivot này.)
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
  (`events.NewMessage()` toàn cục)** thật trên Telegram. Đây là phần MỚI
  nhất (v0.2.0), rủi ro cao nhất hiện tại vì chưa có lần chạy thật nào.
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
