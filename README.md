# News Voice Bot

Bot đọc tin RSS bằng giọng nói vào voice chat của Telegram channel/group —
**hoàn toàn độc lập** với 2 project khác (RSS Feed Reader, AI Voice Chat).
Không dùng chung server, Redis, hay code với 2 project đó — chỉ gọi RSS
Feed Reader qua HTTP (xem `core/rss_client.py`).

## Vì sao độc lập
- Server/Railway project riêng.
- Redis riêng (`REDIS_URL` trỏ instance riêng).
- Tài khoản Telegram (Telethon session) riêng — không dùng chung với AI
  Voice Chat để tránh xung đột (dù đã xác nhận 1 account join được nhiều
  voice chat song song, tách riêng vẫn an toàn hơn về vận hành/bảo mật).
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
6. `python main.py`

## Cấp quyền cho channel/group muốn gắn bot

Chủ kênh vào **Administrators → Add Admin**, chọn tài khoản userbot, và
**CHỈ CẦN TICK ĐÚNG 1 QUYỀN: "Manage Voice Chats"** (bỏ hết các quyền khác —
xoá tin, ban, đăng bài hộ... không cần và không nên cấp). Đây là quyền
granular riêng của Telegram, tách biệt hoàn toàn khỏi các quyền admin khác.

## Sử dụng

Điều khiển bằng cách **nhắn tin riêng (DM) cho chính tài khoản userbot**
(channel là kênh 1 chiều, không gõ lệnh thẳng vào channel được):

```
/attach @ten_channel https://example.com/rss.xml     # gắn 1 feed vào kênh
/attach @ten_channel https://example2.com/feed        # gắn thêm feed khác
/feeds  @ten_channel                                   # xem feed đã gắn
/menu   @ten_channel                                   # mở bảng điều khiển (nút bấm)
/detach @ten_channel                                   # dừng & gỡ kênh khỏi quản lý
```

Trong `/menu`: Play/Pause/Skip/Stop, đổi giữa 2 chế độ **"Đọc tuần tự"** và
**"Đọc bản tin được chọn"**, và nút xem danh sách bài chưa đọc để chọn bài
muốn nghe (mode chọn bài).

## Kiến trúc

```
RSS Feed Reader (app khác) --HTTP+X-API-Key--> core/rss_client.py
                                                      |
                                              core/news_engine.py  (1 instance / kênh)
                                          poll feed -> hàng đợi (Redis) -> TTS -> audio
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
  file. Nên đối chiếu với cách project "AI Voice Chat" đang gọi (đã chạy ổn
  định) nếu khác.
- **`core/tts.py`**: model `gemini-2.5-flash-tts` đang ở dạng preview theo
  Google (không SLA) — nếu Google đổi format response, cần cập nhật đoạn
  parse JSON trong `_call_sync()`.
- **ffmpeg trên Railway**: cần đảm bảo có sẵn trong image build.
"# ReadAloud" 
