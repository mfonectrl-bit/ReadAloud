# -*- coding: utf-8 -*-
"""
core/fast_telethon.py — Module hỗ trợ tải file Telegram đa luồng (Parallel DC connections).
Sử dụng thư viện FastTelethonhelper để tăng tối đa tốc độ tải file media/audio từ Telegram.
"""
import os
from typing import Optional
from telethon import TelegramClient
from telethon.tl.types import Message
from FastTelethonhelper import FastTelethon

from logger import get_logger

log = get_logger("fast_telethon")


async def download_media_fast(client: TelegramClient, message: Message, output_path: str) -> Optional[str]:
    """Tải file đa luồng từ Telegram bằng FastTelethon.
    
    Fallback về `client.download_media` mặc định nếu xảy ra lỗi.
    """
    if not message or not message.media:
        return None

    try:
        # FastTelethon hỗ trợ truyền message hoặc location để tải đa luồng
        res = await FastTelethon.download_media(client, message, output_path)
        if res and os.path.exists(output_path):
            return output_path
    except Exception as e:
        log.warning(f"[FastTelethon] Tải đa luồng thất bại ({e}), thử lại với download_media mặc định...")

    # Fallback về download_media chuẩn của Telethon nếu FastTelethon gặp sự cố
    try:
        return await client.download_media(message, file=output_path)
    except Exception as e:
        log.error(f"[FastTelethon] Lỗi tải media Telegram: {e}")
        return None