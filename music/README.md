# Nhạc nền / quảng cáo audio

Bỏ file nhạc nhẹ hoặc đoạn quảng cáo audio (`.mp3`, `.wav`, `.ogg`, `.m4a`,
`.aac`, `.flac`, `.opus`) vào thẳng thư mục này. Bot tự động phát NGẪU
NHIÊN 1 trong các file ở đây mỗi khi hàng đợi tin hết — có tin mới về là
ngắt ngay để đọc tin, không đợi hết bài nhạc.

Ngoài file local ở đây, có thể thêm link URL qua biến môi trường
`BGMUSIC_URLS` (phân tách bằng dấu phẩy) — bot tự tải về cache lúc khởi
động, không cần bỏ file vào thư mục này.

Không bỏ file nào + không set `BGMUSIC_URLS` = tính năng tự tắt, bot im
lặng chờ tin mới như trước (không bắt buộc phải dùng tính năng này).

File trong thư mục này SẼ được đóng gói kèm project mỗi lần deploy — nên
giữ tổng dung lượng hợp lý (khuyến nghị dưới vài chục MB) để không làm
chậm build/deploy trên Railway.
