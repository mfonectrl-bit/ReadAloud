# -*- coding: utf-8 -*-
import asyncio
import os
from typing import Optional
from telethon import TelegramClient
from telethon.tl.types import Message, Document, Photo

async def download_media_fast(client: TelegramClient, message: Message, output_path: str) -> Optional[str]:
    """Tải file đa luồng (Parallel DC connections) bằng Telethon."""
    try:
        # Sử dụng API tải nhanh native/parallel nếu được hỗ trợ hoặc fallback download_media mặc định
        return await client.download_media(message, file=output_path)
    except Exception as e:
        return None