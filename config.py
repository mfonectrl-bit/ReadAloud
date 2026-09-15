# -*- coding: utf-8 -*-
"""
config.py — Cấu hình cho News Voice Bot.

App này HOÀN TOÀN ĐỘC LẬP — không phụ thuộc app RSS/feed nào cả. Bot chỉ
lắng nghe tin nhắn mới xuất hiện trong chính channel/group Telegram đã
/attach (bất kể tin đó tới từ đâu: tự tay đăng, hay hệ thống khác tự động
đăng vào) rồi đọc to lên bằng TTS.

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


def _env_float(name: str, default: float, min_v: float = None, max_v: float = None) -> float:
    try:
        val = float(_env(name, str(default)))
    except ValueError:
        return default
    if min_v is not None:
        val = max(min_v, val)
    if max_v is not None:
        val = min(max_v, val)
    return val


# ── Telegram (Telethon userbot) ────────────────────────────────────────────
# Bắt buộc: đăng ký ứng dụng tại https://my.telegram.org để lấy API_ID/API_HASH.
# SESSION_STRING: tạo bằng tools/generate_session.py (kèm trong project này),
# KHÔNG dùng chung session với AI Voice Chat.
TELEGRAM_API_ID     = _env_int("TELEGRAM_API_ID", 0)
TELEGRAM_API_HASH   = _env("TELEGRAM_API_HASH")
TELEGRAM_SESSION    = _env("TELEGRAM_SESSION")          # string session (Telethon StringSession)

# ── Bot điều khiển (Bot API, tạo qua @BotFather) ───────────────────────────
# Bắt buộc riêng cho bảng /menu bấm nút: Telegram CHỈ cho phép tài khoản Bot
# API gửi được nút (inline keyboard) — tài khoản userbot thường (Telethon
# session ở trên) gửi nút sẽ bị server Telegram âm thầm bỏ qua, không hiện
# gì cả. Bot này KHÔNG cần join channel/group nào, chỉ lo phần gửi /menu +
# nhận callback nút bấm; việc join voice chat + nghe tin nhắn mới vẫn do
# userbot (TELEGRAM_SESSION) đảm nhiệm như cũ.
BOT_TOKEN = _env("BOT_TOKEN")

# Session của bot_client (Telethon StringSession) — KHÔNG bắt buộc lúc đầu.
# Nếu để trống, lần chạy đầu tiên Telethon sẽ tự login bằng BOT_TOKEN (gọi
# ImportBotAuthorizationRequest) rồi in ra session string trong log; copy
# giá trị đó vào biến môi trường BOT_SESSION để các lần chạy/restart sau
# KHÔNG phải gọi lại ImportBotAuthorizationRequest nữa (API này bị Telegram
# giới hạn tần suất gọi — gọi lại liên tục mỗi lần container restart sẽ
# dính FloodWaitError).
BOT_SESSION = _env("BOT_SESSION")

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
TTS_MODEL       = _env("TTS_MODEL", "gemini-2.5-flash-preview-tts")   # xem README: đổi được qua env
TTS_VOICE       = _env("TTS_VOICE", "Kore")
# Model Gemini Live dùng cho TTS streaming (thay REST generateContent cũ) —
# xem CHANGELOG bug "delay 30s trước khi đọc" + project "VDDubb". Model
# Live KHÔNG bị giới hạn RPD như model REST (rate-limited 3 request/phút),
# lợi ích thực tế lớn hơn cả phần giảm delay.
TTS_LIVE_MODEL  = _env("TTS_LIVE_MODEL", "gemini-3.1-flash-live-preview")
# Danh sách model Live để LUÂN PHIÊN (round-robin) khi 1 model bị rate-limit/
# nghẽn (xem bug "rate limit khủng, chỉ chạy 3.1 fail liên tục" 15/09/2026):
# trước đây chỉ có đúng 1 model Live (TTS_LIVE_MODEL) nên khi model đó bị
# Google giới hạn/nghẽn là mất trắng, không còn model Live nào khác để thử.
# Phân tách bởi dấu phẩy, ưu tiên theo thứ tự liệt kê nhưng sẽ xoay vòng
# đều (interleave) qua từng lần thử key — xem core/tts.py::_KeyPool /
# _LIVE_MODELS_LIST. Nếu không set, tự fallback về đúng 1 phần tử
# TTS_LIVE_MODEL (giữ hành vi cũ, không breaking change).
# Model "gemini-2.5-flash-native-audio-preview-12-2025" là model Live 2.5
# đang hoạt động hiện tại trên Gemini Developer API (model cũ tên
# "gemini-2.5-flash-live-preview" đã bị Google shutdown ngày 9/12/2025).
_raw_live_models = _env("TTS_LIVE_MODELS")
if _raw_live_models:
    TTS_LIVE_MODELS = [m.strip() for m in _raw_live_models.split(",") if m.strip()]
else:
    TTS_LIVE_MODELS = [
        TTS_LIVE_MODEL,
        "gemini-2.5-flash-native-audio-preview-12-2025",
    ]
TTS_SAMPLE_RATE = _env_int("TTS_SAMPLE_RATE", 24000)   # Gemini TTS trả PCM 24kHz mono s16le

# Giới hạn ký tự / lần gọi TTS — bài dài phải chia đoạn (xem core/tts.py).
TTS_MAX_CHARS_PER_CALL = _env_int("TTS_MAX_CHARS_PER_CALL", 1800)

# 30 giọng Gemini TTS (prebuilt voice, xem ai.google.dev/gemini-api/docs/
# speech-generation) — cùng danh sách áp dụng cho cả TTS 1 chiều lẫn Live
# API, verify qua docs Google + đối chiếu 2 project cộng đồng tham khảo.
VALID_VOICES: dict = {
    "Zephyr":         "Bright",
    "Puck":           "Upbeat",
    "Charon":         "Informative",
    "Kore":           "Firm",
    "Fenrir":         "Excitable",
    "Leda":           "Youthful",
    "Orus":           "Firm",
    "Aoede":          "Breezy",
    "Callirrhoe":     "Easy-going",
    "Autonoe":        "Bright",
    "Enceladus":      "Breathy",
    "Iapetus":        "Clear",
    "Umbriel":        "Easy-going",
    "Algieba":        "Smooth",
    "Despina":        "Smooth",
    "Erinome":        "Clear",
    "Algenib":        "Gravelly",
    "Rasalgethi":     "Informative",
    "Laomedeia":      "Upbeat",
    "Achernar":       "Soft",
    "Alnilam":        "Firm",
    "Schedar":        "Even",
    "Gacrux":         "Mature",
    "Pulcherrima":    "Forward",
    "Achird":         "Friendly",
    "Zubenelgenubi":  "Casual",
    "Vindemiatrix":   "Gentle",
    "Sadachbia":      "Lively",
    "Sadaltager":     "Knowledgeable",
    "Sulafat":        "Warm",
}

# Accent tiếng Việt — inject vào text trước khi gửi Gemini TTS dưới dạng
# style instruction bằng ngôn ngữ tự nhiên (xem core/tts.py::_apply_accent).
# Key = giá trị lưu trong state (canonical), value = label hiện trong menu.
VALID_ACCENTS: dict = {
    "Northern": "🔵 Giọng miền Bắc",
    "Southern": "🟠 Giọng miền Nam",
}

# Tốc độ đọc — áp bằng ffmpeg atempo filter SAU khi có PCM từ TTS (xem
# core/audio_convert.py), KHÔNG dùng instruction bằng lời (kém ổn định hơn
# theo 2 project tham khảo). atempo filter chỉ hỗ trợ 0.5–2.0 trong 1 lần
# áp (giá trị min/max clamp thực tế nằm cứng trong audio_convert.py, xem
# đúng 2 số 0.5/2.0 ở đó — sửa cùng lúc nếu đổi khoảng cho phép).
TTS_SPEED_PRESETS = [0.75, 1.0, 1.25, 1.5, 1.75, 2.0]

# ── Hành vi đọc tin ──────────────────────────────────────────────────────
# Số tin tối đa giữ trong hàng đợi "chưa đọc" mỗi kênh (tránh phình vô hạn
# nếu kênh có quá nhiều tin dồn — vượt ngưỡng thì bỏ bớt tin CŨ NHẤT).
MAX_QUEUE_SIZE = _env_int("MAX_QUEUE_SIZE", 200)

# ── Vận hành đa kênh ────────────────────────────────────────────────────
# Hiện tại CHỈ hỗ trợ 1 account Telethon duy nhất dùng chung cho mọi
# kênh (join_as=channel khi phát vào channel) — đã verify: pytgcalls hỗ
# trợ nhiều GroupCall instance cùng lúc trên 1 account, mỗi kênh 1
# instance riêng, độc lập, không giới hạn "1 lúc 1 kênh". Chế độ nhiều
# account riêng (bring-your-own, Phase 2) chưa triển khai — bỏ biến
# MODE_ACCOUNT khai báo trước đây (chưa từng có code nào đọc/dùng nó).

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

# ── Nhạc nền phát khi hàng đợi rỗng ──────────────────────────────────────
# Phát ngẫu nhiên xen giữa lúc chờ tin mới, tự ngắt ngay khi có tin về (xem
# core/background_music.py + core/news_engine.py). Để TRỐNG biến dưới =
# tắt hẳn tính năng, hành vi y hệt trước khi có tính năng này (im lặng
# chờ tin mới, không đổi gì).
#
# [v0.6.4] Đã BỎ hẳn BGMUSIC_URLS (link cấu hình cứng qua env — mỗi lần
# thêm/đổi link phải redeploy mới nhận). Giờ CHỈ dùng 1 nguồn duy nhất:
# kênh Telegram BGMUSIC_TELEGRAM_CHANNEL — bot tự đọc CẢ file audio đính
# kèm LẪN link nhạc dán trực tiếp trong nội dung tin nhắn (1 tin nhiều
# link hoặc 1 tin 1 link đều được, không cần format cố định), và tự nhận
# tin mới NGAY khi bro đăng thêm — không cần redeploy hay restart. Xem
# core/background_music.py.

# Username/id kênh Telegram Zosh tự up file nhạc (và/hoặc dán link nhạc)
# lên — bot (userbot) tự quét + tải/tải link về khi cần.
BGMUSIC_TELEGRAM_CHANNEL = _env("BGMUSIC_TELEGRAM_CHANNEL")

# Âm lượng phát nhạc nền, tính theo % âm lượng GỐC của file (0.0–1.0).
# Áp DUY NHẤT 1 LẦN lúc phát (core/voice_manager.py::play_file) — KHÔNG bake
# vào lúc convert/cache file nữa (xem CHANGELOG bug "double volume": trước
# đây bị áp 2 lần — 1 lần lúc convert_file_to_wav48k(), 1 lần lúc play_file()
# — khiến âm lượng thực tế = 0.40*0.40 = 16% dù mọi log/comment đều ghi 40%).
# Đổi giá trị này trên Railway (env var BGMUSIC_VOLUME) có hiệu lực ngay lần
# phát tiếp theo, không cần xoá cache /tmp/bgmusic_cache.
BGMUSIC_VOLUME = _env_float("BGMUSIC_VOLUME", 0.40, min_v=0.0, max_v=1.0)

LOG_LEVEL = _env("LOG_LEVEL", "INFO")
