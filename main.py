# -*- coding: utf-8 -*-
"""
main.py — Entrypoint của News Voice Bot.

Chạy độc lập: `python main.py`. Bot hoàn toàn thụ động với nguồn tin — không
tự đi lấy dữ liệu ở đâu cả, chỉ lắng nghe tin nhắn mới trong channel/group
Telegram đã /attach.
"""
import asyncio
import sys

from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession

import config
from core.background_music import BackgroundMusicLibrary
from core.channel_manager import ChannelManager
from core.telethon_bot import register_handlers
from core.tts import GeminiTTS
from core.voice_manager import VoiceManager
from logger import get_logger

log = get_logger("main")


def _check_config() -> bool:
    missing = []
    if not config.TELEGRAM_API_ID:
        missing.append("TELEGRAM_API_ID")
    if not config.TELEGRAM_API_HASH:
        missing.append("TELEGRAM_API_HASH")
    if not config.TELEGRAM_SESSION:
        missing.append("TELEGRAM_SESSION (tạo bằng tools/generate_session.py)")
    if not config.GEMINI_API_KEYS:
        missing.append("GEMINI_API_KEYS (hoặc GEMINI_API_KEY)")
    if not config.BOT_TOKEN:
        missing.append("BOT_TOKEN (tạo bot qua @BotFather — bắt buộc để /menu hiện được nút bấm)")
    if missing:
        log.error("Thiếu cấu hình bắt buộc: " + ", ".join(missing))
        return False
    return True


async def async_main() -> None:
    if not _check_config():
        sys.exit(1)

    client = TelegramClient(
        StringSession(config.TELEGRAM_SESSION),
        config.TELEGRAM_API_ID,
        config.TELEGRAM_API_HASH,
    )
    await client.start()
    me = await client.get_me()
    log.info(f"[Telethon] Đăng nhập thành công: {me.first_name} (id={me.id})")

    # Client thứ 2, đăng nhập bằng Bot API (BOT_TOKEN) — CHỈ dùng để gửi
    # /menu (kèm nút bấm) và nhận callback khi bấm nút. Lý do cần riêng: xem
    # chú thích BOT_TOKEN trong config.py — userbot thường gửi nút bị
    # Telegram lờ đi, chỉ tài khoản Bot API mới gửi nút được. Bot này không
    # join channel/group nào cả.
    bot_client = TelegramClient(
        StringSession(config.BOT_SESSION),
        config.TELEGRAM_API_ID,
        config.TELEGRAM_API_HASH,
    )
    try:
        await bot_client.start(bot_token=config.BOT_TOKEN)
    except FloodWaitError as e:
        # Không crash toàn app — nếu không, platform sẽ restart container
        # ngay lập tức, gọi lại ImportBotAuthorizationRequest trong lúc
        # đang bị khoá và tự tạo vòng lặp crash-loop vô hạn (xem CHANGELOG).
        log.error(f"[Telethon] Bot điều khiển dính FloodWait, chờ {e.seconds}s rồi thử lại...")
        await asyncio.sleep(e.seconds)
        await bot_client.start(bot_token=config.BOT_TOKEN)
    bot_me = await bot_client.get_me()
    log.info(f"[Telethon] Bot điều khiển đăng nhập thành công: @{bot_me.username} (id={bot_me.id})")
    if not config.BOT_SESSION:
        log.info(
            "[Telethon] BOT_SESSION đang trống — set biến môi trường BOT_SESSION "
            f"bằng giá trị sau để các lần restart sau không phải login lại bot "
            f"(tránh dính FloodWait): {bot_client.session.save()}"
        )

    store = None
    voice = None
    try:
        from core.state_store import StateStore
        store = StateStore()
        tts = GeminiTTS()
        voice = VoiceManager(client)
        await voice.start()
        music = BackgroundMusicLibrary()

        channels = ChannelManager(store, tts, voice, music_library=music)
        register_handlers(client, bot_client, channels, config.ADMIN_USER_IDS)

        restored = await channels.restore_from_state()
        log.info(f"Sẵn sàng — {restored} kênh khôi phục từ lần chạy trước. "
                 f"DM cho account này với /attach <channel> để bắt đầu, "
                 f"rồi DM cho @{bot_me.username} với /menu <channel> để mở bảng điều khiển.")

        await asyncio.gather(
            client.run_until_disconnected(),
            bot_client.run_until_disconnected(),
        )
    finally:
        if store:
            await store.close()


def main() -> None:
    try:
        asyncio.run(async_main())
    except KeyboardInterrupt:
        log.info("Đã dừng theo yêu cầu (Ctrl+C).")


if __name__ == "__main__":
    main()
