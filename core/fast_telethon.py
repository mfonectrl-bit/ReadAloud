# -*- coding: utf-8 -*-
"""
core/fast_telethon.py — Module hỗ trợ tải file Telegram đa luồng (Parallel DC connections).
Sử dụng thư viện FastTelethonhelper để tăng tối đa tốc độ tải file media/audio từ Telegram.
"""
import asyncio
import os
from typing import Optional
from telethon import TelegramClient
from telethon.tl.types import Message, MessageMediaDocument, MessageMediaPhoto
from FastTelethonhelper import download_file

from logger import get_logger

log = get_logger("fast_telethon")


async def download_media_fast(client: TelegramClient, message: Message, output_path: str) -> Optional[str]:
    """Tải file đa luồng từ Telegram bằng FastTelethon.

    Fallback về `client.download_media` mặc định nếu xảy ra lỗi hoặc bị cancel.

    [v0.7.4] `Photo` (ảnh, `MessageMediaPhoto`) KHÔNG được thử qua fast-path
    nữa — đã xác nhận `FastTelethonhelper.download_file()` LUÔN fail với
    ảnh (`'Photo' object has no attribute 'size'` — thư viện chỉ hỗ trợ
    `Document`, ảnh Telegram lưu nhiều `.sizes` chứ không có `.size` đơn,
    xem CHANGELOG [0.7.4]). Trước bản này mọi ảnh quảng cáo đều thử
    fast-path trước rồi mới fail → fallback, tốn 1 lượt thử vô ích + log
    warning mỗi lần. Giờ nhận diện Photo NGAY TỪ ĐẦU, tải thẳng bằng
    `download_media` mặc định, không qua bước thử-rồi-fail nữa.
    `Document` (audio/video quảng cáo) KHÔNG đổi — vẫn thử fast-path trước
    như cũ, vì `Document` CÓ `.size`, đã xác nhận chạy tốt qua log thật."""
    if not message or not message.media:
        return None

    if isinstance(message.media, MessageMediaPhoto):
        # [v0.7.4] Biết trước chắc chắn fast-path sẽ fail — bỏ qua hẳn,
        # tải thẳng bằng download_media mặc định (KHÔNG log warning, vì
        # đây là đường đi BÌNH THƯỜNG cho Photo, không phải lỗi bất ngờ).
        try:
            return await client.download_media(message, file=output_path)
        except Exception as e:
            log.error(f"[FastTelethon] Lỗi tải ảnh Telegram: {e}")
            return None

    try:
        # Bóc tách đối tượng Document thực sự từ MessageMedia
        media_obj = None
        if isinstance(message.media, MessageMediaDocument):
            media_obj = message.media.document

        if media_obj:
            # Mở file an toàn với context manager
            with open(output_path, "wb") as out_file:
                await download_file(client, media_obj, out_file)
                
            if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
                return output_path

    except (asyncio.CancelledError, GeneratorExit):
        # Bắt dọn dẹp khi Task bị hủy giữa chừng (tránh tràn GeneratorExit log)
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
            except OSError:
                pass
        raise  # Re-raise để asyncio quản lý luồng ngắt mượt mà

    except Exception as e:
        log.warning(f"[FastTelethon] Tải đa luồng thất bại ({e}), dọn dẹp và thử lại với download_media mặc định...")
        # Xóa file rác/dở dang trước khi fallback
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
            except OSError:
                pass

    # Cho Event Loop 0.05s để giải phóng các Task/Sender ngầm cũ của FastTelethon
    await asyncio.sleep(0.05)

    # Fallback về download_media chuẩn của Telethon nếu FastTelethon gặp sự cố
    try:
        return await client.download_media(message, file=output_path)
    except Exception as e:
        log.error(f"[FastTelethon] Lỗi tải media Telegram: {e}")
        return None