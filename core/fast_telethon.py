# -*- coding: utf-8 -*-
"""
core/fast_telethon.py — Module hỗ trợ tải file Telegram đa luồng (Parallel DC connections).
Sử dụng thư viện FastTelethonhelper để tăng tối đa tốc độ tải file media/audio từ Telegram.
"""
import os
from typing import Optional
from telethon import TelegramClient
from telethon.tl.types import Message, MessageMediaDocument, MessageMediaPhoto
from FastTelethonhelper import download_file

from logger import get_logger

log = get_logger("fast_telethon")


async def download_media_fast(client: TelegramClient, message: Message, output_path: str) -> Optional[str]:
    """Tải file đa luồng từ Telegram bằng FastTelethon.
    
    Fallback về `client.download_media` mặc định nếu xảy ra lỗi.
    """
    if not message or not message.media:
        return None

    try:
        # Bóc tách đối tượng Document/Photo thực sự từ MessageMedia
        media_obj = None
        if isinstance(message.media, MessageMediaDocument):
            media_obj = message.media.document
        elif isinstance(message.media, MessageMediaPhoto):
            media_obj = message.media.photo

        if media_obj:
            with open(output_path, "wb") as out_file:
                # FastTelethonhelper download_file cần đối tượng Document/Photo trực tiếp
                await download_file(client, media_obj, out_file)
                
            if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
                return output_path
    except Exception as e:
        log.warning(f"[FastTelethon] Tải đa luồng thất bại ({e}), thử lại với download_media mặc định...")

    # Fallback về download_media chuẩn của Telethon nếu FastTelethon gặp sự cố hoặc không trích xuất được Document
    try:
        return await client.download_media(message, file=output_path)
    except Exception as e:
        log.error(f"[FastTelethon] Lỗi tải media Telegram: {e}")
        return None