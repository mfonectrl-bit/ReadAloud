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
- [ ] 🔴 Deploy v0.3.11, xác nhận: (1) để hàng đợi trống 1 lúc rồi gửi tin
      mới vào kênh — tự đọc ngay, KHÔNG cần bấm Resume tay; (2) để bot tự
      đọc qua vài tin liên tiếp KHÔNG bấm nút gì — panel `/menu` tự cập
      nhật đúng tin đang đọc theo thời gian thực (xem CHANGELOG [0.3.11]).
- [ ] 🔴 Xác nhận version code thật đang chạy trên Railway KHỚP với bản
      zip bro gửi cho AI làm việc — có dấu hiệu lệch (xem CHANGELOG
      [0.3.12] + PROJECT_STATE). Nếu Railway có commit/deploy trực tiếp
      không qua zip gửi cho AI, cần đồng bộ lại để tránh fix nhầm nền.
- [ ] 🔴 Deploy v0.3.12, xác nhận panel `/menu` hiện đúng "Đang đọc" NGAY
      khi vừa mở, kể cả lúc mở giữa chừng 1 track đang phát dở.
- [ ] 🔴 Deploy v0.3.13, xác nhận "Phát trực tiếp" bật NGAY sau restart
      kể cả khi hàng đợi đang rỗng lúc đó (không cần đợi tin mới tới).
- [ ] 🔴 Deploy v0.3.14, xác nhận app không còn crash khi Telegram sự cố
      phía server (retry + log cảnh báo, không restart liên tục).
- [ ] 🔴 Deploy v0.4.0, thử cả 3 chế độ giọng đọc (Auto/Single/Dual) +
      vài mức tốc độ, đánh giá accent tiếng Việt có rõ rệt không, atempo
      ở tốc độ xa 1.0x có ảnh hưởng chất lượng âm thanh không.
- [ ] 🟡 `AttributeError: 'int' object has no attribute 'chat_id'` (log
      2026-09-07, lặp lại nhiều lần) — ĐÃ xác nhận KHÔNG phải do pin
      `ntgcalls==3.0.0b4` sai (log mới nhất in đúng
      `NTgCalls v3.0.0b4+dev.62d5919`, đúng bản đã pin) — đây là lỗi
      THẬT nằm trong chính bản `pytgcalls==3.0.0.dev2`/`ntgcalls==3.0.0b4`
      (bản dev/beta). Chưa chặn hoạt động (bài kế vẫn phát bình thường
      ngay sau đó) nên chưa xử lý, cần theo dõi thêm nếu gây hậu quả rõ
      hơn.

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

## Phase 4 — Tính năng dự kiến tiếp theo (Zosh xác nhận muốn làm, 2026-09-07)

Chưa code, mới ghi lại ý để không quên. Thứ tự liệt kê KHÔNG phải thứ tự ưu
tiên — cần bàn lại với Zosh trước khi bắt tay vào cái nào.

- [ ] **Đọc tin "nóng" ngắt ngang** — hiện tin mới luôn xếp cuối hàng đợi,
      đọc tuần tự lần lượt. Cần: (1) cách xác định tin nào là "nóng" (theo
      emoji nguồn tự gắn sẵn như 🔴/❗, theo từ khoá, hay theo tag riêng?),
      (2) hành vi ngắt: dừng ngay bài đang đọc giữa chừng hay đọc xong câu/
      đoạn hiện tại rồi mới chen ngang, (3) sau khi đọc xong tin nóng có
      quay lại đúng chỗ đang dở của bài bị ngắt hay bỏ qua luôn bài đó.
- [ ] **Tóm tắt bài trước khi đọc** — thay vì đọc nguyên văn như hiện tại.
      Cần quyết: tóm tắt toàn bộ bài luôn, hay chỉ tóm tắt nếu bài dài quá
      1 ngưỡng nào đó (giữ đọc nguyên văn cho bài ngắn)? Dùng chung Gemini
      key đang có hay cần thêm bước gọi API riêng (tốn thêm quota/tiền)?
- [ ] **Lọc/ưu tiên tin khi quá tải** — hàng đợi dài quá nhanh so với tốc
      độ đọc (log thật 2026-09-07: 6 tin trong 9 phút, đọc 1 tin ~1-2 phút
      → không đuổi kịp nếu nhiều kênh/nguồn cùng đổ tin). Cần quyết tiêu
      chí ưu tiên (theo nguồn, theo từ khoá, theo độ dài, theo thời gian
      đăng...) và hành vi khi vượt `MAX_QUEUE_SIZE` (hiện tại: tự trim bài
      CŨ NHẤT — có thể cần đổi thành trim bài ÍT QUAN TRỌNG NHẤT).
- [ ] **Test đa kênh song song thật** — kiến trúc đã hỗ trợ từ đầu
      (`ChannelManager`, xem Phase 1) nhưng CHƯA test thật với ≥2 kênh tin
      khác nhau `/attach` cùng lúc trên cùng 1 account — cần xác nhận
      không đá nhau khi cả 2 cùng có tin mới gần như đồng thời.
- [ ] **Điều chỉnh tốc độ đọc / đổi giọng đọc** — giống tính năng `/speed`
      đã có ở project "AI Voice Chat" (`gemini_live.py`/`session_manager.py`
      bên đó, mặc định 1.3x). Cần quyết: tốc độ set theo TỪNG KÊNH hay
      chung toàn bot? Đổi giọng đọc (nếu Gemini TTS hỗ trợ nhiều giọng) có
      cần thiết hay chỉ cần chỉnh tốc độ là đủ?
- [ ] **Phát nhạc nền / audio quảng cáo giữa lúc không có bản tin** — nhạc
      nhẹ hoặc đoạn quảng cáo audio, phát xen kẽ khi hàng đợi rỗng (thay vì
      im lặng hoàn toàn như hiện tại — xem `play_next_sequential()`: hết
      hàng đợi chỉ log + thông báo DM, không phát gì cả). Cần quyết: (1)
      nguồn nhạc/quảng cáo lấy từ đâu (upload sẵn file, hay link ngoài?),
      (2) phát ngẫu nhiên hay theo playlist tuần tự, (3) khi có tin mới về
      giữa lúc đang phát nhạc nền thì ngắt nhạc ngay hay đợi hết bài nhạc,
      (4) có cần lặp lại nhạc nền liên tục hay chỉ phát 1 lượt rồi im lặng
      tiếp tới khi có tin.

## Ý tưởng chưa quyết định, để đó
(Trống — 3 ý cũ ở đây đã chuyển thành mục chính thức ở Phase 4 phía trên:
đọc tin nóng ngắt ngang, tóm tắt trước khi đọc, lọc/ưu tiên khi quá tải.)
