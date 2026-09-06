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
from telethon.sessions import StringSession

import config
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

    store = None
    voice = None
    try:
        from core.state_store import StateStore
        store = StateStore()
        tts = GeminiTTS()
        voice = VoiceManager(client)
        await voice.start()

        channels = ChannelManager(store, tts, voice)
        register_handlers(client, channels, config.ADMIN_USER_IDS)

        restored = await channels.restore_from_state()
        log.info(f"Sẵn sàng — {restored} kênh khôi phục từ lần chạy trước. "
                 f"DM cho account này với /attach <channel> để bắt đầu.")

        await client.run_until_disconnected()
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
