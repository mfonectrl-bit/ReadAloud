# ROADMAP MASTER — News Voice Bot

## Phase 1 — MVP, 1 account, N kênh của Zosh (code xong ở v0.1.0, CHƯA deploy)
- [x] Pipeline đầy đủ: fetch → queue → TTS → audio → voice chat.
- [x] 2 chế độ: đọc tuần tự / đọc bản tin được chọn.
- [x] Điều khiển qua DM (nút bấm).
- [x] Đa kênh song song trên 1 account (thiết kế + verify qua tài liệu).
- [ ] 🔴 Setup Railway project riêng + Redis riêng + Gemini API key.
- [ ] 🔴 Tạo Telethon session riêng (`tools/generate_session.py`), KHÔNG
      dùng chung với AI Voice Chat.
- [ ] 🔴 Test thật: `/attach` 1 kênh của Zosh, nghe thử cả 2 mode.
- [ ] 🔴 Test concurrency thật: 2 kênh của Zosh cùng lúc, xác nhận đọc
      song song không đá nhau (verify giả thuyết kiến trúc bằng thực tế).
- [x] Verify ffmpeg có sẵn trên Railway build image — KHÔNG có sẵn (log
      thật: `FileNotFoundError: 'ffmpeg'`), đã thêm `nixpacks.toml` để
      Nixpacks cài qua Nix (xem CHANGELOG [0.3.4]). CẦN deploy lại để
      xác nhận build log có cài `ffmpeg` thành công.
- [x] Đối chiếu API `pytgcalls` thật đang cài với code trong
      `voice_manager.py`, sửa nếu version lệch — đã fix `on_stream_end` →
      `on_update(filters.stream_end())` ở v0.2.1 (crash-loop trên Railway).
- [ ] 🔴 Theo dõi log Railway sau khi deploy v0.2.1: xác nhận không xuất
      hiện lỗi `ImportError: InputGroupCallSlug` (nghi vấn xung đột
      `telethon==1.36.0` × `py-tgcalls==2.3.3`, phát hiện trong sandbox khi
      verify fix trên — CHƯA thấy trong log Railway thật nên chưa sửa, xem
      PROJECT_STATE.md).
- [ ] 🔴 Test thật: bot join voice chat + phát audio + tự chuyển bài qua
      `on_stream_end` callback sau khi fix v0.2.1 (chưa có lần chạy thành
      công nào từ trước tới giờ).
- [ ] 🔴 Deploy v0.3.1, xác nhận hết crash-loop `FloodWaitError` khi
      restart container (xem CHANGELOG [0.3.1] + PROJECT_STATE) — nhớ set
      `BOT_SESSION` sau lần chạy đầu thành công.
- [x] Chính thức pin `telethon==1.43.2` vào `requirements.txt` (xem
      CHANGELOG [0.3.3]) — trước đó chỉ là đề xuất, chưa ghi vào file.
- [x] Xác nhận nút bấm `/menu` (`Button.inline` + callback) hoạt động
      đúng qua log Railway thật (traceback `_cmd_callback` = callback đã
      nhận được) — không còn nghi vấn "nút không hiện" nữa.
- [ ] 🔴 Test thật v0.3.0: tạo `BOT_TOKEN` qua @BotFather, set biến Railway,
      xác nhận `/menu` (DM cho BOT, không phải userbot) hiện đúng nút bấm
      và bấm nút hoạt động (play/pause/skip/mode/list/pick).

## Phase 2 — Multi-tenant "tự vận hành" (BYO session)
- [ ] Luồng cho user khác tự tạo session riêng qua bot (không chỉ chạy tay
      `generate_session.py` — cần UI/luồng OTP an toàn hơn nếu mở rộng cho
      người ngoài).
- [ ] `MODE_ACCOUNT=byo`: mỗi tenant 1 Telethon client riêng, quản lý N
      client đồng thời trong 1 process (hoặc tách process/container riêng
      mỗi tenant — cần quyết định khi tới phase này).
- [ ] Mã hoá lưu trữ session string của user khác (KHÔNG lưu plaintext).
- [ ] Cảnh báo rõ ràng cho user về rủi ro khi đưa session string cho bên
      thứ 3 custody.

## Phase 3 — Chế độ "dùng chung" mở cho kênh người khác
- [ ] Onboarding flow: hướng dẫn chủ kênh cấp đúng quyền `manage_call`.
- [ ] Giới hạn/gói dịch vụ nếu mở public (số kênh tối đa, tần suất đọc...).
- [ ] Theo dõi chi phí TTS (tỷ lệ theo ký tự) nếu số lượng kênh/tin tăng.

## Ý tưởng chưa quyết định, để đó
- Tóm tắt bài trước khi đọc — HIỆN TẠI: không làm (Zosh quyết đọc nguyên
  văn). Có thể xem lại nếu bài quá dài gây trải nghiệm mệt mỏi thật.
- Lọc/ưu tiên tin theo mức độ quan trọng nếu 100+ nguồn đổ tin quá nhanh so
  với tốc độ đọc — hiện MVP xử lý bằng `MAX_QUEUE_SIZE` (chỉ tự trim bài cũ
  khi quá tải, chưa có ưu tiên thông minh).
- Bot tự ngắt ngang đọc tin đang phát khi có tin "nóng" mới về hay xếp cuối
  hàng đợi như bình thường — chưa quyết, hiện MVP xếp cuối hàng đợi.
