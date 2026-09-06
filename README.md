# News Voice Bot

Bot đọc to tin nhắn bằng giọng nói vào voice chat của Telegram channel/group
— **hoàn toàn độc lập, không tự đi lấy tin từ bất kỳ đâu**. Bot chỉ lắng
nghe tin nhắn **mới** xuất hiện trong chính channel/group đã gắn (bất kể tin
đó do mày tự tay đăng, hay 1 hệ thống khác của mày tự động đăng vào) rồi đọc
to lên. Tin cũ có sẵn từ trước khi gắn sẽ KHÔNG được đọc lại.

## Vì sao độc lập
- Server/Railway project riêng.
- Redis riêng (`REDIS_URL` trỏ instance riêng).
- Tài khoản Telegram (Telethon session) riêng.
- Không dùng Gemini Live — chỉ Gemini TTS one-shot (text → audio 1 lần gọi,
  không có state/WebSocket/reconnect phức tạp như Live API).

## Cài đặt

1. `pip install -r requirements.txt`
2. Đăng ký app tại https://my.telegram.org lấy `TELEGRAM_API_ID`/`TELEGRAM_API_HASH`.
3. Tạo session: `python tools/generate_session.py` (chạy trên máy cá nhân,
   KHÔNG chạy trên server production) → dán kết quả vào `TELEGRAM_SESSION`.
4. Copy `.env.example` → `.env`, điền đủ giá trị (xem chú thích từng biến).
5. Cài `ffmpeg` trên server (Railway: thêm vào `nixpacks.toml` hoặc dùng
   buildpack có sẵn ffmpeg — kiểm tra khi deploy, đây là dependency hệ thống
   không nằm trong `requirements.txt`).
6. **Quan trọng:** tài khoản Telethon (userbot) phải **đã là thành viên/đã
   tham gia (join)** channel hoặc group muốn gắn — chỉ add quyền Admin
   "Manage Voice Chats" thôi KHÔNG đủ để bot nhận được tin nhắn mới. Bot
   hiện chưa tự join hộ, mày tự join account đó vào kênh trước khi `/attach`.
7. `python main.py`

## Cấp quyền cho channel/group muốn gắn bot

Chủ kênh vào **Administrators → Add Admin**, chọn tài khoản userbot, và
**CHỈ CẦN TICK ĐÚNG 1 QUYỀN: "Manage Voice Chats"** (bỏ hết các quyền khác —
xoá tin, ban, đăng bài hộ... không cần và không nên cấp). Đây là quyền
granular riêng của Telegram, tách biệt hoàn toàn khỏi các quyền admin khác.
Nhắc lại: quyền admin này chỉ để bot **phát được âm thanh vào voice chat**,
KHÔNG giúp bot nhận tin nhắn mới — muốn nhận tin nhắn mới bot vẫn phải là
thành viên/đã tham gia kênh (xem bước 6 ở trên).

## Sử dụng

Điều khiển bằng cách **nhắn tin riêng (DM) cho chính tài khoản userbot**
(channel là kênh 1 chiều, không gõ lệnh thẳng vào channel được):

```
/attach @ten_channel     # bắt đầu lắng nghe tin nhắn mới của kênh này
/menu   @ten_channel     # mở bảng điều khiển (nút bấm)
/detach @ten_channel     # dừng & gỡ kênh khỏi quản lý
```

Trong `/menu`: Play/Pause/Skip/Stop, đổi giữa 2 chế độ **"Đọc tuần tự"**
(tự động đọc lần lượt hết hàng đợi, hết tin tự chuyển tin kế) và **"Đọc bản
tin được chọn"** (không tự chuyển, chỉ đọc đúng tin admin bấm chọn qua nút
"Danh sách tin chưa đọc").

Tin nhắn tính là "có nội dung để đọc" nếu có text hoặc caption (tin kèm
ảnh/video có chú thích) — tin chỉ có ảnh/video/sticker trơn không kèm chữ
sẽ bị bỏ qua, không đọc.

## Kiến trúc

```
Telegram channel/group đã /attach
        |  (Telethon events.NewMessage — có tin mới là biết ngay, KHÔNG poll)
        v
core/telethon_bot.py  --guid+text-->  core/news_engine.py  (1 instance / kênh)
                                              |
                                       hàng đợi (Redis) -> TTS -> audio
                                              |
                                       core/tts.py (Gemini TTS one-shot)
                                              |
                                       core/audio_convert.py (ffmpeg resample -> 48kHz)
                                              |
                                       core/voice_manager.py (PyTgCalls, N kênh song song)
```

Nhiều kênh chạy **song song thật sự** trên 1 tài khoản Telethon — đã verify
qua tài liệu chính thức pytgcalls (`GroupCall` cho phép nhiều instance cùng
lúc trên 1 client). Trần thực tế là tài nguyên server (CPU/băng thông cho N
stream cùng lúc), không phải giới hạn "1 lúc 1 kênh" của Telegram.

## ⚠️ Điểm cần verify khi triển khai thật (chưa test được với Telegram/API thật)

- **`core/voice_manager.py`**: API chính xác của `pytgcalls.play()`/tham số
  `join_as`/`MediaStream.Audio.Parameters` có thể lệch nhẹ so với version
  cài thật (thư viện đổi API khá nhanh) — đã cô lập toàn bộ lời gọi
  pytgcalls-specific vào đúng 1 file này để dễ sửa nếu cần, xem comment đầu
  file.
- **`core/telethon_bot.py` — `events.NewMessage()` toàn cục**: chưa test
  thật việc account nhận đúng, đủ, kịp thời tin nhắn mới của TẤT CẢ kênh đã
  /attach cùng lúc khi có nhiều kênh hoạt động song song — cần theo dõi log
  khi chạy thật với traffic thật.
- **`core/tts.py`**: model `gemini-2.5-flash-tts` đang ở dạng preview theo
  Google (không SLA) — nếu Google đổi format response, cần cập nhật đoạn
  parse JSON trong `_call_sync()`.
- **ffmpeg trên Railway**: cần đảm bảo có sẵn trong image build.
