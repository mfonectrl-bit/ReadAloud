# -*- coding: utf-8 -*-
"""
config.py — Cấu hình cho News Voice Bot.

App này HOÀN TOÀN ĐỘC LẬP với "AI Voice Chat" và "RSS Feed Reader":
- Không import code từ 2 project đó.
- Không dùng chung server/Railway project/Redis instance.
- Chỉ nói chuyện với RSS Feed Reader qua HTTP (X-API-Key), y hệt 1 client
  bên ngoài bất kỳ nào cũng có thể gọi.

Mọi giá trị đọc từ biến môi trường — không hardcode gì nhạy cảm ở đây.
"""
import os


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    v = _env(name, "").lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    return default


# ── Telegram (Telethon userbot) ────────────────────────────────────────────
# Bắt buộc: đăng ký ứng dụng tại https://my.telegram.org để lấy API_ID/API_HASH.
# SESSION_STRING: tạo bằng tools/generate_session.py (kèm trong project này),
# KHÔNG dùng chung session với AI Voice Chat.
TELEGRAM_API_ID     = _env_int("TELEGRAM_API_ID", 0)
TELEGRAM_API_HASH   = _env("TELEGRAM_API_HASH")
TELEGRAM_SESSION    = _env("TELEGRAM_SESSION")          # string session (Telethon StringSession)

# ── RSS Feed Reader (app khác, chỉ gọi qua HTTP) ───────────────────────────
RSS_API_BASE_URL = _env("RSS_API_BASE_URL").rstrip("/")   # vd: https://your-rss-app.onrender.com
RSS_API_KEY      = _env("RSS_API_KEY")                    # khớp APP_API_KEY bên RSS app
RSS_FETCH_TIMEOUT_SEC = _env_int("RSS_FETCH_TIMEOUT_SEC", 20)

# ── Redis (state riêng của app này — KHÔNG dùng chung Redis với 2 app kia) ──
REDIS_URL = _env("REDIS_URL", "redis://localhost:6379/0")

# ── TTS (Gemini TTS one-shot — KHÔNG dùng Gemini Live) ─────────────────────
# Nhiều key phân tách bởi dấu phẩy để xoay vòng khi 1 key bị rate-limit.
def _load_gemini_keys() -> list:
    raw = _env("GEMINI_API_KEYS")
    if raw:
        return [k.strip() for k in raw.split(",") if k.strip()]
    single = _env("GEMINI_API_KEY")
    return [single] if single else []


GEMINI_API_KEYS = _load_gemini_keys()
TTS_MODEL       = _env("TTS_MODEL", "gemini-2.5-flash-tts")   # xem README: đổi được qua env
TTS_VOICE       = _env("TTS_VOICE", "Kore")
TTS_SAMPLE_RATE = _env_int("TTS_SAMPLE_RATE", 24000)   # Gemini TTS trả PCM 24kHz mono s16le

# Giới hạn ký tự / lần gọi TTS — bài dài phải chia đoạn (xem core/tts.py).
TTS_MAX_CHARS_PER_CALL = _env_int("TTS_MAX_CHARS_PER_CALL", 1800)

# ── Hành vi đọc tin ──────────────────────────────────────────────────────
# Bao nhiêu giây poll RSS app 1 lần để tìm bài mới cho từng kênh đang active.
POLL_INTERVAL_SEC = _env_int("POLL_INTERVAL_SEC", 120)
# Số bài tối đa giữ trong hàng đợi "chưa đọc" mỗi kênh (tránh phình vô hạn
# nếu kênh có quá nhiều nguồn/tin — vượt ngưỡng thì bỏ bớt bài CŨ NHẤT).
MAX_QUEUE_SIZE = _env_int("MAX_QUEUE_SIZE", 200)
# Đọc nguyên văn desc/summary từ RSS — KHÔNG tóm tắt (quyết định của Zosh).
SUMMARIZE_BEFORE_READ = _env_bool("SUMMARIZE_BEFORE_READ", False)

# ── Vận hành đa kênh ────────────────────────────────────────────────────
# "shared": 1 account Telethon duy nhất, join_as=channel khi phát vào channel.
#           Concurrency KHÔNG bị giới hạn "1 lúc 1 kênh" (đã verify: pytgcalls
#           hỗ trợ nhiều GroupCall instance cùng lúc trên 1 account — mỗi
#           kênh 1 instance riêng, độc lập).
MODE_ACCOUNT = _env("MODE_ACCOUNT", "shared")   # "shared" | "byo" (bring-your-own, Phase 2)

# ── Quyền điều khiển ────────────────────────────────────────────────────
# Danh sách user_id Telegram được phép gõ lệnh điều khiển (phân tách dấu
# phẩy). Để RỖNG = không giới hạn (bất kỳ ai DM được cho userbot đều điều
# khiển được — CHỈ nên để rỗng lúc test cá nhân, sản phẩm thật PHẢI set).
def _load_admin_ids() -> set:
    raw = _env("ADMIN_USER_IDS")
    if not raw:
        return set()
    out = set()
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            out.add(int(part))
    return out


ADMIN_USER_IDS = _load_admin_ids()

LOG_LEVEL = _env("LOG_LEVEL", "INFO")
